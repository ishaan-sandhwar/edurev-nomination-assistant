"""The model that rewrites notes, running on this machine.

Every model call in the system comes here: the note rewriter, the claim drafter,
the credential research and the syllabus expansion. A small instruct model, 4-bit,
on the same card Stage C and Stage E already share. It costs nothing per call,
answers under no daily quota, and a student's own words - often the most personal
text in a nomination - never leave the machine.

**Its answers are not trusted on its say-so.** A rewrite goes through the guard in
``polish`` - every web address and every guarded number must survive - and one
that drops any of them is discarded.

Model-agnostic for the same reason ``src.agent.planner`` is: the prompt is
rendered through the tokenizer's own chat template, and the answer is read by a
tolerant JSON parser. Nothing here is tuned to one model family.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections.abc import Mapping
from typing import Any

# The shared reply shape and its tolerant parser: small models often fence their JSON.
from ..extraction.providers import ProviderReply, _loads
from ..hardware import CPU_TIER, local_model_choice

logger = logging.getLogger(__name__)

# The same 3B instruct model Stage E defaults to, for the same reason: in 4-bit it
# sits at roughly 2.2 GB and leaves room for the Stage C encoder on a 4 GB card.
# It is the default for a machine with under 8 GB of GPU memory, or none; a larger
# card gets a larger model from the table in src/hardware.py, and POLISH_MODEL
# still overrides both.
DEFAULT_LOCAL_MODEL = CPU_TIER.model

# Qwen3 and later think out loud before answering unless told not to, and the
# thinking arrives wrapped in these tags ahead of the object the caller asked for.
# The chat template is asked to switch it off; whatever still arrives is removed
# before the reply is parsed, because a brace inside a model's reasoning would
# otherwise close the "one JSON object" check early.
_THINKING = re.compile(r"<think>.*?(?:</think>|\Z)", re.DOTALL)

TORCH_DTYPES = ("float32", "float16", "bfloat16")

# A note is capped at MAX_NOTE_CHARS (2000). The English of one is about the same
# length, the claims list adds a few hundred characters, and JSON punctuation the
# rest. Truncation here does not produce a short rewrite - it produces an
# unparseable object, which reads as "the model refused" when it is only "the
# model ran out of room".
MAX_POLISH_TOKENS = 1200

# What one note can actually need, as a multiple of the note's own length: the
# English runs about as long as the original, and the claims list about half as
# long again. Doubling covers both with room to spare, and the constant covers the
# JSON scaffolding, which does not grow with the note.
#
# This is a ceiling, not a target. It matters because greedy decoding on a 4 GB
# card costs real seconds per token, so a budget of 1200 on a fifty-word note is
# not a safety margin - it is a model free to spend a minute of a student's time
# writing past the object it already closed.
_BUDGET_MULTIPLE = 2
_BUDGET_OVERHEAD = 256

# How many tokens to propose from an n-gram already seen in the sequence.
#
# This is prompt-lookup decoding: before each step the generator takes the last
# few tokens, looks for the same run earlier in the sequence, and proposes what
# followed it last time. The model then checks the whole proposal in one forward
# pass, keeping the tokens that match what it would have produced anyway.
#
# Two things make it the right lever here rather than a gamble:
#
# **It is lossless.** Under greedy decoding a proposed token survives only where
# it equals the argmax, so the output is what plain greedy would have produced -
# identical, not merely comparable. `scripts/benchmark_polish.py` asserts that
# rather than trusting it, and measured identical text in every arm.
#
# **A miss is nearly free on this card.** The 1.5B experiment established from
# the other side that decode here is bound by per-layer dequantisation, not by
# arithmetic: a smaller model ran *slower*. So a forward pass over ten proposed
# tokens costs close to what one costs, which is what makes a 30% hit rate worth
# having.
#
# Measured at 12.2 -> 15.7 tok/s on a 895-character note, 25.0s -> 19.4s. Modest
# rather than dramatic, and the reason is honest: the note is translated, not
# copied, so only the numbers, addresses and the "claims" array - which restates
# the English by rule 9 - are actually present earlier to be found. Widths 5, 10
# and 15 measured within 0.2s of each other on a long note; 10 is the middle of
# a flat region, not a tuned value.
_LOOKUP_TOKENS = 10

# How often the stopping check decodes what has been produced so far. Every token
# would cost more than it saves; every sixteen is a fraction of one token's
# generation time and overshoots the closing brace by well under a second.
_STOP_CHECK_EVERY = 16

# One generation on the card at a time. The note rewriter and the claim drafter
# share the loaded weights, and two requests generating at once on a 4 GB card is
# how a second one runs out of memory rather than simply waiting its turn.
_GENERATE = threading.Lock()

# Appended to the shared system prompt. A local model gets the shape as an
# instruction, because there is no server here to enforce a schema. The fields are
# written out as a sentence rather than dumped as JSON Schema: small models follow
# prose more reliably than a spec.
SCHEMA_INSTRUCTION = """

Reply with one JSON object and nothing else. No explanation before or after it, no
markdown fence. The object has exactly these three keys:

  "english"    - a string: the note in clear English.
  "uncertain"  - an array of strings, possibly empty.
  "claims"     - an array of strings, one claim each.

Every key must be present."""


def configured_model() -> str:
    """The model name to load, read from the environment and the hardware at call time.

    Read here rather than into a module constant for the reason ``planner.py``
    documents: ``src/env.py`` loads the .env file at the entry point, which runs
    after this module is imported. A constant would fix the value before .env was
    ever read, so POLISH_MODEL would be documented, set, and silently ignored.
    """
    return local_model_choice().model


def without_thinking(text: str) -> str:
    """The reply with any <think> block removed, including one still being written."""
    return _THINKING.sub("", text).strip()


def warm_at_startup() -> bool:
    """Whether to load the weights when the server starts rather than on first use.

    Off by default, and the default is the right one for a server: pulling 2 GB
    into VRAM for a request that may never come is a cost with no matching
    benefit, which is why ``LocalPolisher`` loads lazily at all.

    It is worth turning on for exactly one situation, which is why it exists.
    Loading the 3B in 4-bit measures at about 20 seconds on a 4 GB card, and left
    lazy that lands on whoever writes the first note - during a demonstration,
    that is the person being demonstrated to. Set POLISH_WARM=1 before a demo.
    """
    return os.environ.get("POLISH_WARM", "").strip().lower() in {
        "1",
        "on",
        "true",
        "yes",
    }


def warm() -> bool:
    """Load the weights now. True when they are resident afterwards.

    Never raises: a warm-up that fails has cost the server nothing it did not
    already risk, because ``respond`` loads lazily anyway and reports its own
    failure to its caller.
    """
    polisher = local_polisher()
    if polisher is None:
        return False
    try:
        polisher._load()
    except Exception as error:  # missing weights, no memory, no network
        logger.warning("Could not warm the local rewriter: %s", error)
        return False
    return True


def enabled() -> bool:
    """False when POLISH_LOCAL is set to an off value.

    On by default. The local route costs nothing and answers under no quota, so
    the case for making it opt-in is weak; the case for being able to turn it off -
    a machine with no GPU, a demo where the first-call download is unwelcome - is
    real, and that is what this is for.
    """
    return os.environ.get("POLISH_LOCAL", "").strip().lower() not in {
        "0",
        "off",
        "false",
        "no",
    }


def _object_closed(text: str) -> bool:
    """Whether ``text`` contains a complete JSON object.

    Depth counting rather than a parse attempt: this runs every few tokens during
    generation, and json.loads on a growing string is both slower and wrong here -
    the object is complete the moment its brace balances, whether or not the model
    has stopped typing.
    """
    start = text.find("{")
    if start < 0:
        return False

    depth = 0
    in_string = False
    escaped = False
    for character in text[start:]:
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == '"':
            in_string = not in_string
        elif in_string:
            continue
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return True
    return False


class LocalPolisher:
    """A small instruct model rewriting one note, running on this machine.

    Presents three members - ``name``, ``fast_model()`` and ``respond()`` - which
    is all ``polish`` and the other callers use, so a test can stand in for it
    without loading any weights.

    The model is loaded on first use, never at import. The API imports this
    module; a server that starts should not pull 2 GB into VRAM for a request that
    may never come.
    """

    # Prompt lookup until the model shows it cannot take it (see ``_generate``).
    _lookup = True

    def __init__(self, model_name: str | None = None, four_bit: bool | None = None) -> None:
        choice = local_model_choice()
        self.model_name = model_name or choice.model
        # 4-bit where the hardware table says so: on the 4 GB card that is the only
        # way a 3B fits, and on a lab card with room for full precision it is the
        # dequantisation cost the table exists to avoid.
        self.four_bit = choice.four_bit if four_bit is None else four_bit
        self.dtype = choice.dtype
        self.device_map = choice.device_map
        self.name = f"local[{self.model_name.split('/')[-1]}]"
        self._model = None
        self._tokenizer = None

    @staticmethod
    def available() -> bool:
        """True when transformers is installed. The weights load on first use."""
        try:
            import transformers  # noqa: F401
        except ImportError:
            return False
        return True

    def fast_model(self) -> str:
        """The name of what actually answers, for ``Polished.provider``."""
        return self.model_name

    def _load(self) -> None:
        """Load the model and tokenizer once."""
        if self._model is not None:
            return

        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        quantisation = None
        # 4-bit needs a CUDA device; on CPU it is neither available nor useful.
        if not torch.cuda.is_available():
            if self.four_bit:
                logger.info("No CUDA device, so loading in float32 on CPU instead of 4-bit.")
            self.four_bit = False
            self.dtype = "float32"
            self.device_map = "cpu"
        compute_dtype = getattr(torch, self.dtype if self.dtype in TORCH_DTYPES else "float16")
        if self.four_bit:
            try:
                from transformers import BitsAndBytesConfig

                quantisation = BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_compute_dtype=compute_dtype,
                    bnb_4bit_quant_type="nf4",
                    bnb_4bit_use_double_quant=True,
                )
            except ImportError:
                logger.warning("bitsandbytes is unavailable; loading in %s instead.", self.dtype)

        logger.info("Loading %s", local_model_choice().describe())
        self._tokenizer = AutoTokenizer.from_pretrained(self.model_name)
        settings = {
            "quantization_config": quantisation,
            "dtype": compute_dtype,
            "device_map": self.device_map,
        }
        try:
            # Scaled dot-product attention is in torch itself and is faster than
            # the eager path at no cost in output. Not every model class accepts
            # the argument, so a refusal falls back rather than failing the load.
            self._model = AutoModelForCausalLM.from_pretrained(
                self.model_name, attn_implementation="sdpa", **settings
            )
        except (ValueError, TypeError) as error:
            logger.info("%s does not take an SDPA attention: %s", self.model_name, error)
            self._model = AutoModelForCausalLM.from_pretrained(self.model_name, **settings)

        # Some tokenizers ship no pad token, which generate() needs.
        if self._tokenizer.pad_token_id is None:
            self._tokenizer.pad_token = self._tokenizer.eos_token

        self._model.eval()
        if getattr(self._model, "_is_stateful", False):
            logger.info(
                "%s keeps a state between steps, so it decodes without prompt lookup.",
                self.model_name,
            )
            self._lookup = False

    def respond(
        self,
        system: str,
        prompt: str,
        schema: dict,
        model: str,
        instruction: str | None = None,
    ) -> ProviderReply:
        """Rewrite the note and return the answer as a ``ProviderReply``.

        ``schema`` is accepted and unused: the shape is carried to the model as
        SCHEMA_INSTRUCTION instead, because there is no server here to enforce one.
        The parameter documents the shape at the call site. ``instruction``
        replaces that sentence for a caller asking for a different object.
        """
        with _GENERATE:
            return self._respond(system, prompt, instruction or SCHEMA_INSTRUCTION)

    def _respond(self, system: str, prompt: str, instruction: str) -> ProviderReply:
        """The generation itself, called with the card to itself."""
        try:
            self._load()
        except Exception as error:  # missing weights, no memory, no network
            # Fatal in the sense the loop means it: this route will not start
            # working on a retry, so move on rather than spend a second attempt.
            logger.warning("Local rewriter unavailable: %s", error)
            return ProviderReply(
                error=f"the local model could not be loaded: {error}", fatal=True
            )

        import torch

        rendered = self._render(system + instruction, prompt)
        inputs = self._tokenizer(rendered, return_tensors="pt").to(self._model.device)
        prompt_length = int(inputs["input_ids"].shape[-1])

        started = time.perf_counter()
        with torch.no_grad():
            generated = self._generate(inputs, prompt, prompt_length)

        completion = generated[0][prompt_length:]
        logger.info(
            "Local model answered: %d tokens produced in %.1fs.",
            int(completion.shape[-1]),
            time.perf_counter() - started,
        )
        reply = without_thinking(self._tokenizer.decode(completion, skip_special_tokens=True))
        # Prompt and completion both, so the figure means what it means everywhere
        # else: what this rewrite cost. It is not billed, but it is measured.
        tokens = int(inputs["input_ids"].shape[-1]) + int(completion.shape[-1])

        parsed = _loads(reply)
        if parsed is None:
            # Transient by the loop's definition, and genuinely so: a small model
            # that ran past its budget, or opened with a sentence before the object,
            # produces this - and the same request often parses on a second attempt.
            return ProviderReply(tokens=tokens, error="the reply did not match the schema")
        return ProviderReply(payload=parsed, tokens=tokens)

    def _generate(self, inputs: Mapping[str, Any], prompt: str, prompt_length: int) -> Any:
        """Greedy decoding, with prompt lookup wherever the model accepts it.

        Prompt lookup is assisted generation, and transformers refuses assisted
        generation for a stateful model - one whose layers carry a recurrent state,
        such as the gated-delta layers of Qwen3.5. Asked anyway, ``generate`` raises
        before producing a token: Qwen3.5-9B did on every rewrite on the college
        JupyterHub (19 November 2026). So the refusal is remembered and the request
        is decoded plainly, which under greedy decoding gives the same text.
        """

        def settings() -> dict[str, Any]:
            # Built for each attempt, so a refused attempt leaves nothing behind
            # in the stopping check.
            return {
                "max_new_tokens": self._budget_for(prompt),
                "do_sample": False,  # the same note should rewrite the same way twice
                "pad_token_id": self._tokenizer.eos_token_id,
                "stopping_criteria": self._stop_at_one_object(prompt_length),
            }

        if self._lookup:
            try:
                return self._model.generate(
                    **inputs, prompt_lookup_num_tokens=_LOOKUP_TOKENS, **settings()
                )
            except ValueError as error:
                if "assisted generation" not in str(error):
                    raise
                logger.info(
                    "%s refuses prompt lookup (%s); decoding without it from now on.",
                    self.model_name,
                    error,
                )
                self._lookup = False
        return self._model.generate(**inputs, **settings())

    def _budget_for(self, prompt: str) -> int:
        """How many tokens this particular note could need, never more than the cap.

        Measured on the user message rather than the whole rendered prompt: the
        system prompt is a fixed cost that says nothing about how long the answer
        has to be, and including it would hand a long-instruction model a budget
        it never needs.
        """
        note_tokens = len(self._tokenizer(prompt).input_ids)
        return min(MAX_POLISH_TOKENS, note_tokens * _BUDGET_MULTIPLE + _BUDGET_OVERHEAD)

    def _stop_at_one_object(self, prompt_length: int):
        """Halt once the single JSON object the schema asks for has closed.

        The schema asks for one object and nothing else, so everything after its
        closing brace is discarded by the parser anyway - generating it only costs
        the student time. Brace depth is tracked outside string literals, because a
        rewritten note containing a brace would otherwise close the object early.
        """
        import torch
        from transformers import StoppingCriteria, StoppingCriteriaList

        tokenizer = self._tokenizer

        class _Complete(StoppingCriteria):
            """True once produced text holds one balanced, closed object."""

            def __init__(self) -> None:
                self._checked = 0

            def __call__(self, input_ids, scores, **kwargs):
                produced = int(input_ids.shape[-1]) - prompt_length
                done = False
                if produced - self._checked >= _STOP_CHECK_EVERY:
                    self._checked = produced
                    text = tokenizer.decode(
                        input_ids[0][prompt_length:], skip_special_tokens=True
                    )
                    done = _object_closed(without_thinking(text))
                return torch.full(
                    (input_ids.shape[0],), done, dtype=torch.bool, device=input_ids.device
                )

        return StoppingCriteriaList([_Complete()])

    def _render(self, system: str, prompt: str) -> str:
        """Format the prompt the way this particular model expects."""
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        try:
            # enable_thinking is read by Qwen3 and later templates and ignored by
            # every template that does not mention it, Qwen2.5's included.
            return self._tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
        except (ValueError, AttributeError, TypeError):
            logger.info("%s ships no chat template; using a plain prompt.", self.model_name)
            return f"{system}\n\n{prompt}\n"

    def unload(self) -> None:
        """Release the model. Worth calling on a 4 GB card before Stage C runs."""
        self._model = None
        self._tokenizer = None
        try:
            import torch

            torch.cuda.empty_cache()
        except ImportError:  # pragma: no cover - torch is a declared dependency
            pass


# How long a request a person is waiting on - the analytics assistant, a
# reviewer's note, a summary - waits for the card before it is answered without the
# model. The card generates one answer at a time; a hundred reviewers pressing the
# same button together would otherwise queue for minutes behind each other.
INTERACTIVE_WAIT_SECONDS = 15.0
BUSY = "the local model is busy with other requests"


def respond_within(model, seconds: float, system: str, prompt: str, schema: dict, name: str,
                   instruction: str | None = None) -> ProviderReply:
    """Ask the model, waiting at most ``seconds`` for the card; a busy card is an answer.

    A stand-in that is not this module's model, or a subclass answering in a way of
    its own (a test's), is simply asked - with ``instruction`` only when there is one,
    as a caller asking it directly would.
    """
    if not isinstance(model, LocalPolisher) or type(model).respond is not LocalPolisher.respond:
        if instruction is None:
            return model.respond(system, prompt, schema, name)
        return model.respond(system, prompt, schema, name, instruction=instruction)
    if not _GENERATE.acquire(timeout=max(0.0, seconds)):
        logger.info("An interactive request found the model busy for %.0fs.", seconds)
        return ProviderReply(error=BUSY)
    try:
        return model._respond(system, prompt, instruction or SCHEMA_INSTRUCTION)
    finally:
        _GENERATE.release()


# One instance, so loaded weights survive across notes rather than being paged in
# per request.
_POLISHER: LocalPolisher | None = None


def local_polisher() -> LocalPolisher | None:
    """The local rewriter, or None when it is switched off or unavailable."""
    global _POLISHER
    if not enabled() or not LocalPolisher.available():
        return None
    if _POLISHER is None or _POLISHER.model_name != configured_model():
        _POLISHER = LocalPolisher()
    return _POLISHER


def reset() -> None:
    """Drop the loaded model. For tests, and after a changed environment."""
    global _POLISHER
    if _POLISHER is not None:
        _POLISHER.unload()
    _POLISHER = None


__all__ = [
    "BUSY",
    "DEFAULT_LOCAL_MODEL",
    "INTERACTIVE_WAIT_SECONDS",
    "LocalPolisher",
    "MAX_POLISH_TOKENS",
    "SCHEMA_INSTRUCTION",
    "configured_model",
    "enabled",
    "local_polisher",
    "reset",
    "respond_within",
    "warm",
    "warm_at_startup",
]
