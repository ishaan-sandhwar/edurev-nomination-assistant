"""Deciding which tool to call next.

Two planners implement the same interface, and the difference between them is the
experiment Stage E is worth running.

``DeterministicPlanner`` walks the dependency order: read the evidence, check the
criteria, count the packet, rank the courses, build the worklist, assemble the
draft, hand over. It is not a placeholder for a model - design rules §6 asks
for exactly this ("deterministic happy path handles the common case; the agent
handles complex cases only"), and it is the baseline every other planner has to
beat before its complexity is justified.

``LocalLlmPlanner`` puts a small instruct model in the same seat: it sees the goal,
a compact rendering of the state, and the tool list, and returns one tool name. It
runs on the machine the documents were uploaded to - no API key, no network, no
per-nomination cost. On a 4 GB laptop GPU that means a 3B model in 4-bit; on a lab
GPU the same code loads something larger by changing one string.

Both are measured the same way, on task-level metrics (section 3): completion
rate, tool-call correctness, step count. Reporting that a 3B local model matches
or misses the deterministic baseline is a real result either way, and it is the
kind of comparison section 13 requires before any model claim is made.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Protocol, runtime_checkable

from src.agent.state import AgentState
from src.agent.tools import TOOLS, Tool, describe_tools

logger = logging.getLogger(__name__)

# A 3B instruct model in 4-bit sits at roughly 2.2 GB, which leaves room for the
# Stage C encoder on a 4 GB card. Override with AGENT_MODEL to load something
# larger where there is more memory.
DEFAULT_LOCAL_MODEL = "Qwen/Qwen2.5-3B-Instruct"


def configured_model() -> str:
    """The model name to load, read from the environment at call time.

    Read here rather than into a module constant, because ``src/env.py`` loads the
    .env file from the entry point - which runs after this module is imported. A
    constant evaluated at import time would be fixed before .env was ever read, so
    AGENT_MODEL would be documented, set, and silently ignored. An empty value
    falls back rather than trying to load a model named "".
    """
    return os.environ.get("AGENT_MODEL", "").strip() or DEFAULT_LOCAL_MODEL

# Models this planner has actually been measured on. The list exists so the claim
# "it runs on any local instruct model" is backed by a table rather than asserted -
# scripts/benchmark_planners.py scores every entry on the same scenarios.
#
# Nothing here is special-cased. A model is added by putting its name in this list;
# the planner reads its chat template from the tokenizer and its answer through the
# same parser as every other model.
KNOWN_MODELS: tuple[str, ...] = (
    "Qwen/Qwen2.5-1.5B-Instruct",
    "Qwen/Qwen2.5-3B-Instruct",
    "HuggingFaceTB/SmolLM2-1.7B-Instruct",
)

# The planner returns a tool name and nothing else. It has no reason to write more.
MAX_PLANNER_TOKENS = 24

PLANNER_SYSTEM = """You choose the next step in preparing a university benefit \
nomination. You are given the goal, what has been established so far, and the tools \
available.

Reply with exactly one tool name from the list. No explanation, no punctuation, no \
other words.

Work in dependency order: evidence and criteria before the packet, the packet before \
the worklist, the draft before handing over. Never repeat a step that is already \
established.

Every tool you are offered has work to do on this nomination. Call all of them \
before finishing. stop_and_confirm is the last step, not the first one that becomes \
possible - choosing it while any other tool is still offered will be refused."""


@runtime_checkable
class Planner(Protocol):
    """Anything that can choose the next tool for a run."""

    name: str

    def choose(self, state: AgentState, available: list[Tool]) -> str | None:
        """Return the name of the next tool, or None to stop."""
        ...


class DeterministicPlanner:
    """The dependency order, walked directly.

    This is the baseline and the demo path. It cannot hallucinate a tool, cannot
    loop, and costs nothing - which is why it is what the interface runs by
    default and what a model planner has to be measured against.
    """

    name = "deterministic"

    def choose(self, state: AgentState, available: list[Tool]) -> str | None:
        """Pick the first step whose result the run does not yet have."""
        ready = {tool.name for tool in available}

        if state.uploads and not state.has("extractions") and "read_evidence" in ready:
            return "read_evidence"
        # Provenance sits directly after reading: what a document can be checked
        # against is part of the packet, not an afterthought bolted on at the end.
        needs_provenance = state.has("extractions") and not state.has("verifications")
        if needs_provenance and "verify_evidence" in ready:
            return "verify_evidence"
        if not state.has("eligibility") and "check_eligibility" in ready:
            return "check_eligibility"
        if not state.has("packet") and "list_missing_documents" in ready:
            return "list_missing_documents"
        if not state.has("mapping") and "suggest_courses" in ready:
            return "suggest_courses"
        if not state.has("review") and "build_review_worklist" in ready:
            return "build_review_worklist"
        if not state.has("draft") and "assemble_draft" in ready:
            return "assemble_draft"
        if "stop_and_confirm" in ready:
            return "stop_and_confirm"
        return None


class ModelLoadError(RuntimeError):
    """The model could not be loaded. Carries what to try instead."""


class LocalLlmPlanner:
    """A small instruct model choosing the next tool, running on this machine.

    Deliberately model-agnostic. Nothing here is tuned to one model family:

    * The prompt is rendered through the tokenizer's own chat template, so each
      model sees the format it was trained on. A model shipping no template falls
      back to a plain instruction block rather than being refused.
    * The answer is read by ``match_tool_name``, which accepts a bare name, a name
      in a sentence, or a name behind a bullet, and returns None for anything that
      is not a real tool.
    * A model that answers badly costs one step. The loop refuses the call, tells
      the planner why, and the run continues - so a weaker model degrades into more
      steps rather than into a wrong action.

    The model is loaded once and reused. Loading is deferred to the first call so
    that importing this module - which the API does - never pulls a model into
    memory for a run that will use the deterministic planner.
    """

    def __init__(
        self,
        model_name: str | None = None,
        four_bit: bool = True,
        device: str | None = None,
    ) -> None:
        model_name = model_name or configured_model()
        self.model_name = model_name
        self.four_bit = four_bit
        self.device = device
        self.name = f"local[{model_name.split('/')[-1]}]"
        self._model = None
        self._tokenizer = None

    @staticmethod
    def available() -> bool:
        """True when transformers is installed. The model itself loads on first use."""
        try:
            import transformers  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self) -> None:
        """Load the model and tokenizer once."""
        if self._model is not None:
            return

        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        quantisation = None
        # 4-bit needs a CUDA device; on CPU it is neither available nor useful.
        if self.four_bit and not torch.cuda.is_available():
            logger.info("No CUDA device, so loading in float32 on CPU instead of 4-bit.")
            self.four_bit = False
        if self.four_bit:
            try:
                from transformers import BitsAndBytesConfig

                quantisation = BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_compute_dtype=torch.float16,
                    bnb_4bit_quant_type="nf4",
                    bnb_4bit_use_double_quant=True,
                )
            except ImportError:
                logger.warning("bitsandbytes is unavailable; loading in float16 instead.")

        logger.info("Loading %s (4-bit=%s)", self.model_name, quantisation is not None)
        try:
            self._tokenizer = AutoTokenizer.from_pretrained(self.model_name)
            self._model = AutoModelForCausalLM.from_pretrained(
                self.model_name,
                quantization_config=quantisation,
                dtype=torch.float16 if self.four_bit else torch.float32,
                device_map=self.device or ("cuda" if torch.cuda.is_available() else "cpu"),
            )
        except Exception as error:  # network, memory, missing weights, gated repo
            raise ModelLoadError(
                f"Could not load {self.model_name}: {error}. The deterministic planner "
                f"runs the same scenarios with no model at all."
            ) from error

        # Some tokenizers ship no pad token, which generate() needs.
        if self._tokenizer.pad_token_id is None:
            self._tokenizer.pad_token = self._tokenizer.eos_token

        self._model.eval()

    def choose(self, state: AgentState, available: list[Tool]) -> str | None:
        """Ask the model which tool to call next."""
        if not available:
            return None

        self._load()
        import torch

        prompt = (
            f"{state.render_for_planner()}\n\n"
            f"Tools you may call now:\n"
            + "\n".join(f"- {tool.name}: {tool.description}" for tool in available)
            + "\n\nNext tool name:"
        )

        rendered = self._render(prompt)
        inputs = self._tokenizer(rendered, return_tensors="pt").to(self._model.device)

        with torch.no_grad():
            generated = self._model.generate(
                **inputs,
                max_new_tokens=MAX_PLANNER_TOKENS,
                do_sample=False,  # a plan should not vary between identical runs
                pad_token_id=self._tokenizer.eos_token_id,
            )

        reply = self._tokenizer.decode(
            generated[0][inputs["input_ids"].shape[-1] :], skip_special_tokens=True
        )

        # Matched against every tool, not only the ready ones. A model naming a real
        # tool whose inputs do not exist yet is making a reasonable mistake, and the
        # loop can tell it exactly what is missing - but only if the name reaches the
        # loop. Matching against `available` alone made that case indistinguishable
        # from inventing a tool, and silently ended the run instead of teaching it.
        return match_tool_name(reply, [tool.name for tool in TOOLS])

    def _render(self, prompt: str) -> str:
        """Format the prompt the way this particular model expects.

        The tokenizer's own chat template is the right answer whenever a model has
        one. A base or older model without a template still gets a usable prompt,
        which is what keeps the planner from being tied to one model family.
        """
        messages = [
            {"role": "system", "content": PLANNER_SYSTEM},
            {"role": "user", "content": prompt},
        ]
        try:
            return self._tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
        except (ValueError, AttributeError, TypeError):
            logger.info("%s ships no chat template; using a plain prompt.", self.model_name)
            return f"{PLANNER_SYSTEM}\n\n{prompt}\n"

    def unload(self) -> None:
        """Release the model. Worth calling on a 4 GB card before Stage C runs."""
        self._model = None
        self._tokenizer = None
        try:
            import torch

            torch.cuda.empty_cache()
        except ImportError:  # pragma: no cover - torch is a declared dependency
            pass


def match_tool_name(reply: str, candidates: list[str]) -> str | None:
    """Pull a tool name out of a model's reply.

    Forgiving about how the name is wrapped - a model will add a full stop, a
    bullet, or a sentence - and strict about the result: only a name in
    ``candidates`` is returned, so a hallucinated tool becomes None rather than an
    action. The loop turns None into a refusal the planner can see and recover from.
    """
    cleaned = reply.strip().lower()
    if not cleaned:
        return None

    # An exact answer is the common case and should not be second-guessed.
    for name in candidates:
        if cleaned == name:
            return name

    # Otherwise take the first candidate that appears as a whole word.
    positions = [
        (match.start(), name)
        for name in candidates
        if (match := re.search(rf"\b{re.escape(name)}\b", cleaned))
    ]
    if positions:
        return min(positions)[1]
    return None


def describe_planners() -> str:
    """What is available to plan with, for the console and the report."""
    lines = [f"deterministic: {len(TOOLS)} tools, dependency order, no model"]
    if LocalLlmPlanner.available():
        lines.append(f"local: {configured_model()}, 4-bit, runs on this machine")
    else:
        lines.append("local: transformers is not installed")
    return "\n".join(lines)


def planner_from_env() -> tuple[Planner, str]:
    """The planner the operator asked for, and one line saying what was chosen.

    ``AGENT_PLANNER=local`` runs the model planner; anything else, or a model that
    will not load, runs the deterministic one. A load failure is a fallback with a
    printed reason rather than a crash: the deterministic planner completes every
    scenario, so a demonstration never depends on a download succeeding.
    """
    requested = os.environ.get("AGENT_PLANNER", "").strip().lower()
    if requested not in ("local", "llm", "model"):
        return DeterministicPlanner(), "deterministic planner (AGENT_PLANNER is not set to local)"

    planner = LocalLlmPlanner()
    try:
        planner._load()
    except Exception as error:  # noqa: BLE001 - any load failure falls back the same way
        return (
            DeterministicPlanner(),
            f"deterministic planner - {planner.model_name} would not load "
            f"({type(error).__name__})",
        )
    return planner, f"local model planner - {planner.model_name}, running on this machine"


__all__ = [
    "DeterministicPlanner",
    "LocalLlmPlanner",
    "Planner",
    "describe_planners",
    "describe_tools",
    "configured_model",
    "match_tool_name",
    "planner_from_env",
]
