"""The one shape a model's answer takes, and the parser that reads it.

Every model in this system runs on this machine. The note rewriter, the claim
drafter, the credential research and the syllabus expansion all ask the same
small instruct model on the laptop's GPU (``src.committee.local_polish``). No
hosted service is called and no API key is read, so a document costs nothing to
process and a student's documents and notes never leave the machine to be read.

What remains here is what those callers share. ``ProviderReply`` is an answer in
one shape, whichever local model gave it, so a caller handles a single kind of
result. ``_loads`` reads the JSON object out of it, tolerating the markdown fence
small models often wrap their answer in.
"""

from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderReply:
    """One model answer, in the same shape whichever model gave it."""

    payload: dict | None = None
    tokens: int = 0
    refused: bool = False
    error: str | None = None
    # True when the model cannot run at all - not installed, or it would not load -
    # so asking it again would only fail the same way.
    fatal: bool = False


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
