"""Which vision provider reads a scan, and how that choice gets made.

design rules §6 names the vision route as the only paid step in Stage A. Nothing
downstream cares which company answers it, so the provider is picked at this edge
and every reply is normalised into one shape before it goes any further.

The pick is made from environment variables alone. No provider is contacted to
find out whether it works, because a pre-flight probe would put a network round
trip in front of the run to learn something the first real call reports anyway.
A provider is demoted only when a call fails in a way that says the key or the
configuration is wrong - 401, 403, 404, or an SDK that is not installed. A rate
limit or a timeout is not that, and moving to another company's model because the
first one is busy would be both slower and wrong.

So the cost of holding several keys at once is one failed call, once per process,
and only when the first-choice key is broken. When it is not, it is zero.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# The reply is a fixed object of ten fields. It does not need room to ramble.
# The cap covers a reasoning model's thinking as well as its answer, and the two
# are billed against one budget. Measured on 2026-08-30: gemini-3.5-flash spent
# 665-1626 tokens thinking on a 270-character rewrite whose actual output was
# ~185, so a 2048 ceiling truncated roughly one reply in three - and a truncated
# JSON object fails to parse, which reads as "the model refused" when it is only
# "the model ran out of room". Headroom here is cheap; the failure was not.
MAX_OUTPUT_TOKENS = 8192

MEDIA_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}

# Rendering resolution and page cap for providers that take images but not PDFs.
# Both match the OCR route: 200 dpi reads a printed certificate, and the fields
# Stage A wants sit near the front of a packet.
RENDER_SCALE = 200 / 72
MAX_PDF_PAGES = 6

# Order used when several keys are present at once. Anthropic first because the
# system prompt was written and tested against it; OpenAI second because it
# enforces the closed schema server-side under "strict"; Gemini last because its
# schema dialect drops additionalProperties and the closure has to be re-imposed
# on this side. Override with VISION_PROVIDER_ORDER when a different one is wanted.
DEFAULT_ORDER = ("anthropic", "openai", "gemini")

# Statuses that mean "this configuration is wrong", not "this service is busy".
FATAL_STATUS = frozenset({401, 403, 404})
FATAL_TOKENS = (
    "api key",
    "api_key",
    "unauthorized",
    "permission denied",
    "invalid_api_key",
    "model not found",
    "does not exist",
)


@dataclass(frozen=True)
class ProviderReply:
    """One vision read, in the same shape whoever answered it."""

    payload: dict | None = None
    tokens: int = 0
    refused: bool = False
    error: str | None = None
    # True when the failure says the key or the model name is wrong. Only a fatal
    # failure demotes a provider; a busy one is retried where it is.
    fatal: bool = False


def _is_fatal(error: Exception) -> bool:
    """True when an exception says this provider is misconfigured, not merely busy."""
    status = getattr(error, "status_code", None)
    if status is None:
        status = getattr(getattr(error, "response", None), "status_code", None)
    if status in FATAL_STATUS:
        return True
    text = str(error).lower()
    return any(token in text for token in FATAL_TOKENS)


def render_pdf_pages(data: bytes, max_pages: int = MAX_PDF_PAGES) -> list[bytes]:
    """Rasterise the front pages of a PDF to PNG bytes.

    For providers that accept images but not PDFs. pypdfium2 is already a
    dependency of the OCR route, so this adds nothing to the install.
    """
    import pypdfium2

    document = pypdfium2.PdfDocument(data)
    pages: list[bytes] = []
    try:
        for index in range(min(len(document), max_pages)):
            bitmap = document[index].render(scale=RENDER_SCALE)
            buffer = io.BytesIO()
            bitmap.to_pil().convert("RGB").save(buffer, format="PNG")
            pages.append(buffer.getvalue())
    finally:
        document.close()
    return pages


def _encode(data: bytes) -> str:
    """Base64 for an inline document block."""
    return base64.standard_b64encode(data).decode("utf-8")


def _loads(text: str) -> dict | None:
    """Parse a JSON object, tolerating a fenced reply."""
    candidate = text.strip()
    if candidate.startswith("```"):
        parts = candidate.split("```")
        candidate = parts[1] if len(parts) > 1 else candidate.lstrip("`")
        candidate = candidate.removeprefix("json").strip()
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def relax_schema(schema: dict) -> dict:
    """Rewrite the schema into the dialect Gemini accepts.

    Two incompatibilities, both syntax rather than meaning:

    * ``additionalProperties`` is rejected outright. The closure it expresses is
      not lost. ``merge_fields`` and ``_build`` read only the names in
      SCHEMA_FIELDS and discard everything else, so a document still cannot cause
      a field to exist that the rest of the system does not expect (design rules
      §5). The keyword is a server-side shortcut to a property this side already
      enforces, not the only thing enforcing it.
    * ``"type": ["string", "null"]`` is how JSON Schema, Anthropic and OpenAI all
      spell an optional field. Gemini's ``type`` is a single enum value and a list
      fails validation before the request leaves the machine, which is what made
      every nullable field - that is, every field - reject the whole schema. The
      same meaning is spelled ``"type": "string"`` with ``"nullable": true``.

    Nothing here loosens what the model may return. A field that could be null
    stays a field that could be null; only the spelling changes.
    """
    if not isinstance(schema, dict):
        return schema
    cleaned: dict = {}
    for key, value in schema.items():
        if key == "additionalProperties":
            continue
        if key == "type" and isinstance(value, list):
            concrete = [name for name in value if name != "null"]
            cleaned["type"] = concrete[0] if concrete else "string"
            if len(value) != len(concrete):
                cleaned["nullable"] = True
        elif key == "properties" and isinstance(value, dict):
            cleaned[key] = {name: relax_schema(sub) for name, sub in value.items()}
        elif isinstance(value, dict):
            cleaned[key] = relax_schema(value)
        else:
            cleaned[key] = value
    return cleaned


class VisionProvider:
    """One company's vision endpoint, reduced to a single method.

    Subclasses hold no state beyond a cached client, which is built once and
    reused for every document in the run.
    """

    name: str = ""
    label: str = ""
    env_keys: tuple[str, ...] = ()
    model_env: str = ""
    default_fast: str = ""
    default_careful: str = ""

    def __init__(self) -> None:
        self._client: Any = None

    def key(self) -> str | None:
        """The first of this provider's accepted variables that is set."""
        for name in self.env_keys:
            value = os.environ.get(name)
            if value:
                return value
        return None

    def configured(self) -> bool:
        """True when a key is present. Reads the environment only - never the network."""
        return self.key() is not None

    def fast_model(self) -> str:
        """Small model for a clean extraction (design rules §6)."""
        return os.environ.get(f"{self.model_env}_FAST") or self.default_fast

    def careful_model(self) -> str:
        """Large model for an ambiguous one."""
        return os.environ.get(f"{self.model_env}_CAREFUL") or self.default_careful

    def read(
        self, data: bytes, kind: str, system: str, prompt: str, schema: dict, model: str
    ) -> ProviderReply:
        """Send one document and return the parsed object."""
        raise NotImplementedError

    def respond(self, system: str, prompt: str, schema: dict, model: str) -> ProviderReply:
        """Send one text prompt and return the parsed object.

        The text-only twin of ``read``. Same key, same cached client, same
        demotion rules: a project that refused vendor lock-in for reading
        documents does not get to grow a second, quietly hardcoded path the
        first time it needs language work (see src/committee/polish.py).
        """
        raise NotImplementedError


class AnthropicProvider(VisionProvider):
    """Anthropic's vision model. Takes a PDF natively and constrains output to the closed schema."""

    name = "anthropic"
    label = "Anthropic"
    env_keys = ("ANTHROPIC_API_KEY",)
    model_env = "ANTHROPIC_MODEL"
    default_fast = "anthropic-fast-model"
    default_careful = "anthropic-careful-model"

    def _get_client(self) -> Any:
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic(api_key=self.key())
        return self._client

    def read(
        self, data: bytes, kind: str, system: str, prompt: str, schema: dict, model: str
    ) -> ProviderReply:
        """Read via the Messages API with a json_schema output format."""
        try:
            client = self._get_client()
        except ImportError:
            return ProviderReply(error="the anthropic SDK is not installed", fatal=True)

        encoded = _encode(data)
        if kind == "pdf":
            block = {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": encoded,
                },
            }
        else:
            block = {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": MEDIA_TYPES.get(kind, "image/jpeg"),
                    "data": encoded,
                },
            }

        try:
            response = client.messages.create(
                model=model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                output_config={"format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": [block, {"type": "text", "text": prompt}]}],
            )
        except Exception as error:
            return ProviderReply(error=str(error), fatal=_is_fatal(error))

        usage = response.usage
        tokens = usage.input_tokens + usage.output_tokens
        if response.stop_reason == "refusal":
            return ProviderReply(tokens=tokens, refused=True)

        for item in response.content:
            if item.type == "text":
                parsed = _loads(item.text)
                if parsed is not None:
                    return ProviderReply(payload=parsed, tokens=tokens)
        return ProviderReply(tokens=tokens, error="the reply did not match the schema")

    def respond(self, system: str, prompt: str, schema: dict, model: str) -> ProviderReply:
        """Answer via the Messages API with a json_schema output format."""
        try:
            client = self._get_client()
        except ImportError:
            return ProviderReply(error="the anthropic SDK is not installed", fatal=True)

        try:
            response = client.messages.create(
                model=model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                output_config={"format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": [{"type": "text", "text": prompt}]}],
            )
        except Exception as error:
            return ProviderReply(error=str(error), fatal=_is_fatal(error))

        usage = response.usage
        tokens = usage.input_tokens + usage.output_tokens
        if response.stop_reason == "refusal":
            return ProviderReply(tokens=tokens, refused=True)

        for item in response.content:
            if item.type == "text":
                parsed = _loads(item.text)
                if parsed is not None:
                    return ProviderReply(payload=parsed, tokens=tokens)
        return ProviderReply(tokens=tokens, error="the reply did not match the schema")


class OpenAIProvider(VisionProvider):
    """GPT. Enforces the closed schema server-side; PDFs are rasterised first."""

    name = "openai"
    label = "OpenAI"
    env_keys = ("OPENAI_API_KEY",)
    model_env = "OPENAI_MODEL"
    default_fast = "gpt-4o-mini"
    default_careful = "gpt-4o"

    def _get_client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(api_key=self.key())
        return self._client

    def read(
        self, data: bytes, kind: str, system: str, prompt: str, schema: dict, model: str
    ) -> ProviderReply:
        """Read via Chat Completions with a strict json_schema response format."""
        try:
            client = self._get_client()
        except ImportError:
            return ProviderReply(error="the openai SDK is not installed", fatal=True)

        try:
            images = self._image_parts(data, kind)
        except Exception as error:
            return ProviderReply(error=f"the PDF could not be rendered: {error}")

        request: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": [{"type": "text", "text": prompt}, *images]},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "extraction", "strict": True, "schema": schema},
            },
        }

        # Newer models take max_completion_tokens and reject max_tokens. Try the
        # current spelling and fall back once, rather than pinning a generation.
        response = None
        try:
            response = client.chat.completions.create(
                **request, max_completion_tokens=MAX_OUTPUT_TOKENS
            )
        except TypeError:
            pass
        except Exception as error:
            if "max_completion_tokens" not in str(error).lower():
                return ProviderReply(error=str(error), fatal=_is_fatal(error))

        if response is None:
            try:
                response = client.chat.completions.create(**request, max_tokens=MAX_OUTPUT_TOKENS)
            except Exception as error:
                return ProviderReply(error=str(error), fatal=_is_fatal(error))

        usage = response.usage
        tokens = (usage.prompt_tokens + usage.completion_tokens) if usage else 0
        choice = response.choices[0]
        if getattr(choice.message, "refusal", None) or choice.finish_reason == "content_filter":
            return ProviderReply(tokens=tokens, refused=True)

        parsed = _loads(choice.message.content or "")
        if parsed is None:
            return ProviderReply(tokens=tokens, error="the reply did not match the schema")
        return ProviderReply(payload=parsed, tokens=tokens)

    def _image_parts(self, data: bytes, kind: str) -> list[dict]:
        """Data-URL image blocks. A PDF becomes one block per rendered page."""
        if kind == "pdf":
            return [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{_encode(page)}"},
                }
                for page in render_pdf_pages(data)
            ]
        media = MEDIA_TYPES.get(kind, "image/jpeg")
        return [
            {
                "type": "image_url",
                "image_url": {"url": f"data:{media};base64,{_encode(data)}"},
            }
        ]

    def respond(self, system: str, prompt: str, schema: dict, model: str) -> ProviderReply:
        """Answer via Chat Completions with a strict json_schema response format."""
        try:
            client = self._get_client()
        except ImportError:
            return ProviderReply(error="the openai SDK is not installed", fatal=True)

        request: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "rewrite", "strict": True, "schema": schema},
            },
        }

        # Same two-spelling dance as `read`: newer models reject max_tokens.
        response = None
        try:
            response = client.chat.completions.create(
                **request, max_completion_tokens=MAX_OUTPUT_TOKENS
            )
        except TypeError:
            pass
        except Exception as error:
            if "max_completion_tokens" not in str(error).lower():
                return ProviderReply(error=str(error), fatal=_is_fatal(error))

        if response is None:
            try:
                response = client.chat.completions.create(**request, max_tokens=MAX_OUTPUT_TOKENS)
            except Exception as error:
                return ProviderReply(error=str(error), fatal=_is_fatal(error))

        usage = response.usage
        tokens = (usage.prompt_tokens + usage.completion_tokens) if usage else 0
        choice = response.choices[0]
        if getattr(choice.message, "refusal", None) or choice.finish_reason == "content_filter":
            return ProviderReply(tokens=tokens, refused=True)

        parsed = _loads(choice.message.content or "")
        if parsed is None:
            return ProviderReply(tokens=tokens, error="the reply did not match the schema")
        return ProviderReply(payload=parsed, tokens=tokens)


class GeminiProvider(VisionProvider):
    """Gemini. Takes a PDF natively; its schema dialect needs the closure stripped."""

    name = "gemini"
    label = "Google Gemini"
    env_keys = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
    model_env = "GEMINI_MODEL"
    # Google retires a model and answers 404 with the name of its replacement, so
    # a default here rots on a schedule nobody in this project controls - this one
    # was `gemini-2.0-flash` until that happened. `GEMINI_MODEL_FAST` overrides it
    # without a code change; `client.models.list()` says what the key can reach.
    default_fast = "gemini-3.5-flash"
    default_careful = "gemini-2.5-pro"

    # Finish reasons meaning the model would not answer, rather than could not.
    BLOCKED = frozenset({"SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"})

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=self.key())
        return self._client

    def read(
        self, data: bytes, kind: str, system: str, prompt: str, schema: dict, model: str
    ) -> ProviderReply:
        """Read via generate_content with a JSON response schema."""
        try:
            from google.genai import types

            client = self._get_client()
        except ImportError:
            return ProviderReply(error="the google-genai SDK is not installed", fatal=True)

        media = "application/pdf" if kind == "pdf" else MEDIA_TYPES.get(kind, "image/jpeg")
        try:
            response = client.models.generate_content(
                model=model,
                contents=[types.Part.from_bytes(data=data, mime_type=media), prompt],
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    response_schema=relax_schema(schema),
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    # Said explicitly because the SDK otherwise logs a warning
                    # advising against automatic function calling on every single
                    # read. No tool is passed here and none should be: this call
                    # reads a document and returns fields, and a model that could
                    # call a function is a model a document could try to steer
                    # (design rules §5). Off is both the truth and the warning's
                    # own advice.
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(
                        disable=True
                    ),
                ),
            )
        except Exception as error:
            return ProviderReply(error=str(error), fatal=_is_fatal(error))

        usage = getattr(response, "usage_metadata", None)
        tokens = 0
        if usage is not None:
            tokens = (usage.prompt_token_count or 0) + (usage.candidates_token_count or 0)

        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            return ProviderReply(tokens=tokens, refused=True)

        candidates = getattr(response, "candidates", None) or []
        if candidates:
            reason = getattr(candidates[0], "finish_reason", None)
            if str(getattr(reason, "name", reason) or "").upper() in self.BLOCKED:
                return ProviderReply(tokens=tokens, refused=True)

        parsed = _loads(getattr(response, "text", "") or "")
        if parsed is None:
            return ProviderReply(tokens=tokens, error="the reply did not match the schema")
        return ProviderReply(payload=parsed, tokens=tokens)

    def respond(self, system: str, prompt: str, schema: dict, model: str) -> ProviderReply:
        """Answer via generate_content with a JSON response schema."""
        try:
            from google.genai import types

            client = self._get_client()
        except ImportError:
            return ProviderReply(error="the google-genai SDK is not installed", fatal=True)

        try:
            response = client.models.generate_content(
                model=model,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    response_schema=relax_schema(schema),
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    # Off for the same reason as in `read`: no tool is passed and
                    # none should be, and text written by somebody outside this
                    # system is exactly what must not be able to call one
                    # (design rules §5).
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(
                        disable=True
                    ),
                ),
            )
        except Exception as error:
            return ProviderReply(error=str(error), fatal=_is_fatal(error))

        usage = getattr(response, "usage_metadata", None)
        tokens = 0
        if usage is not None:
            tokens = (usage.prompt_token_count or 0) + (usage.candidates_token_count or 0)

        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            return ProviderReply(tokens=tokens, refused=True)

        candidates = getattr(response, "candidates", None) or []
        if candidates:
            reason = getattr(candidates[0], "finish_reason", None)
            if str(getattr(reason, "name", reason) or "").upper() in self.BLOCKED:
                return ProviderReply(tokens=tokens, refused=True)

        parsed = _loads(getattr(response, "text", "") or "")
        if parsed is None:
            return ProviderReply(tokens=tokens, error="the reply did not match the schema")
        return ProviderReply(payload=parsed, tokens=tokens)


# One instance each, so the cached client survives across documents.
REGISTRY: dict[str, VisionProvider] = {
    provider.name: provider
    for provider in (AnthropicProvider(), OpenAIProvider(), GeminiProvider())
}

ACCEPTED_KEYS: tuple[str, ...] = tuple(
    name for provider in REGISTRY.values() for name in provider.env_keys
)

_demoted: set[str] = set()


def preference_order() -> tuple[str, ...]:
    """The order to try providers in, from the environment or the default."""
    raw = os.environ.get("VISION_PROVIDER_ORDER", "")
    if not raw.strip():
        return DEFAULT_ORDER
    chosen = tuple(
        name.strip().lower() for name in raw.split(",") if name.strip().lower() in REGISTRY
    )
    return chosen or DEFAULT_ORDER


def forced_name() -> str | None:
    """The provider named by VISION_PROVIDER, if any."""
    return os.environ.get("VISION_PROVIDER", "").strip().lower() or None


def configured_providers() -> list[VisionProvider]:
    """Every provider holding a key, in preference order, minus any demoted one.

    Environment reads only. This is the whole of the "which one works" decision
    that happens before a document is sent.
    """
    forced = forced_name()
    if forced:
        provider = REGISTRY.get(forced)
        # An explicit choice is honoured even once demoted: being told which
        # provider to use should produce that provider's error, not a silent swap.
        return [provider] if provider is not None and provider.configured() else []

    return [
        REGISTRY[name]
        for name in preference_order()
        if name not in _demoted and REGISTRY[name].configured()
    ]


def demote(name: str, reason: str) -> None:
    """Take a provider out of the running for the rest of the process."""
    if name not in _demoted:
        _demoted.add(name)
        logger.warning("Vision provider %s set aside for this run: %s", name, reason)


def reset() -> None:
    """Clear the demotion set. For tests, and after a changed environment."""
    _demoted.clear()


def any_key_present() -> bool:
    """True when at least one accepted key is set, demoted or not."""
    return any(os.environ.get(name) for name in ACCEPTED_KEYS)


def describe() -> str:
    """What is configured, for the console and the report."""
    forced = forced_name()
    if forced and forced not in REGISTRY:
        known = ", ".join(REGISTRY)
        return f"VISION_PROVIDER is set to '{forced}', which is not one of: {known}."

    ready = configured_providers()
    if not ready:
        if any_key_present():
            return "every configured vision provider was set aside this run"
        return "no vision provider is configured; the free local routes still run"

    head = ready[0]
    line = f"vision: {head.label} ({head.fast_model()})"
    if len(ready) > 1:
        line += ", falling back to " + ", ".join(item.label for item in ready[1:])
    return line
