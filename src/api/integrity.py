"""Seals: how the server tells what it prepared from an edited copy of it.

The portal is built so the browser carries a prepared draft back to the server:
``/api/prepare`` returns the eligibility, packet and review points, ``/api/extract``
returns what was read off each page and what the issuer said, and the student's
browser sends all of it back inside ``payload`` when the draft is saved. That keeps
the server stateless between the steps, and it would make ``payload`` the easiest
thing in the system to lie with: a request edited in the browser's developer tools
could say the issuer confirmed a certificate nobody checked, or that a criterion
the student does not meet is met.

So every object the server prepares for the browser to carry back is sealed with an
HMAC under the server's own key (``src/workflow/server_key.py``), bound to the
student it was prepared for, and checked when it comes back. A seal that does not
match is refused, not repaired: the draft is not saved, the student is told to
prepare it again, and the refusal is written to the security log.

What a seal proves, precisely: this server produced these exact values for this
student, within the last fortnight. It does not prove the values are true - an
eligibility result is still computed from what the student stated, and says so -
and it says nothing about the documents themselves (design rules §2, rule 2).

The parts the browser is allowed to change are named here and left out of the
seal: which checklist row a page was attached to, and the research finding the
portal polls for after the upload. Neither is something a reviewer relies on.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from src.workflow.server_key import derived_key

SEAL_VERSION = "v1"
SEAL_KEY = "seal"
# A draft is prepared in one sitting. Two weeks leaves room for one saved late,
# and bounds how long a copied seal is worth anything.
SEAL_MAX_AGE_SECONDS = 14 * 24 * 3600
# A clock that runs a little fast on the machine that sealed is not a forgery.
SEAL_CLOCK_SKEW_SECONDS = 300

PREPARED = "prepare"
READING = "extract"

# Keys of the saved payload that are not part of the prepared result: the pages'
# readings (each sealed on its own), the seal itself, the note, which the save
# route rewrites from its own three checked fields (portal._note_into), the
# reasons a page was not checked, rewritten the same way (portal._reasons_into),
# and the claim's description, written from the save's own field
# (portal._description_into).
PREPARED_UNSEALED = frozenset({"evidence", SEAL_KEY, "note", "not_checked", "description"})
# Keys of a page's reading the browser sets or refreshes after the upload.
READING_UNSEALED = frozenset(
    {SEAL_KEY, "attached_for", "student_label", "research", "suggested_categories"}
)


def _normalise(value: Any) -> Any:
    """The same value whichever side of a JSON round trip through a browser it is on.

    JavaScript has one number type, so a Python ``2.0`` comes back as ``2``. Every
    integral float is compared as an integer; nothing else changes.
    """
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else value
    if isinstance(value, dict):
        return {str(key): _normalise(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalise(item) for item in value]
    return str(value)


def canonical(value: Any) -> bytes:
    """One byte string per value: sorted keys, no spaces, ASCII escapes."""
    return json.dumps(
        _normalise(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _mac(kind: str, subject: str, scope: str, issued: int, body: Any) -> bytes:
    """The HMAC over one sealed object and everything it is bound to."""
    header = f"{SEAL_VERSION}|{kind}|{subject}|{scope}|{issued}|".encode()
    return hmac.new(derived_key("seal"), header + canonical(body), hashlib.sha256).digest()


def seal(kind: str, subject: str, scope: str, body: Any, *, now: float | None = None) -> str:
    """A seal for ``body``, prepared for ``subject`` within ``scope``."""
    issued = int(now if now is not None else time.time())
    mac = base64.urlsafe_b64encode(_mac(kind, subject, scope, issued, body)).decode().rstrip("=")
    return f"{SEAL_VERSION}.{issued}.{mac}"


def verify(
    kind: str, subject: str, scope: str, body: Any, token: object, *, now: float | None = None
) -> bool:
    """True when ``token`` is this server's seal on exactly ``body`` for ``subject``."""
    if not isinstance(token, str) or len(token) > 128:
        return False
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != SEAL_VERSION or not parts[1].isdigit():
        return False
    issued = int(parts[1])
    moment = now if now is not None else time.time()
    if issued > moment + SEAL_CLOCK_SKEW_SECONDS or moment - issued > SEAL_MAX_AGE_SECONDS:
        return False
    try:
        expected = base64.urlsafe_b64encode(_mac(kind, subject, scope, issued, body))
    except (TypeError, ValueError):  # a value JSON cannot hold was never sealed
        return False
    return hmac.compare_digest(expected.decode().rstrip("="), parts[2])


def sealed_part(document: dict[str, Any], unsealed: frozenset[str]) -> dict[str, Any]:
    """The keys of ``document`` a seal covers."""
    return {key: value for key, value in document.items() if key not in unsealed}


def seal_prepared(result: dict[str, Any], subject: str, category: str) -> dict[str, Any]:
    """``result`` with its seal attached. ``result`` must already be JSON-shaped."""
    sealed = dict(result)
    sealed[SEAL_KEY] = seal(PREPARED, subject, category, sealed_part(sealed, PREPARED_UNSEALED))
    return sealed


def seal_reading(result: dict[str, Any], subject: str) -> dict[str, Any]:
    """One page's reading with its seal attached. ``result`` must already be JSON-shaped."""
    sealed = dict(result)
    sealed[SEAL_KEY] = seal(READING, subject, "", sealed_part(sealed, READING_UNSEALED))
    return sealed


def prepared_is_sealed(payload: dict[str, Any], subject: str, category: str) -> bool:
    """Whether the prepared part of a saved payload is this server's, unchanged."""
    return verify(
        PREPARED, subject, category, sealed_part(payload, PREPARED_UNSEALED), payload.get(SEAL_KEY)
    )


def reading_is_sealed(reading: dict[str, Any], subject: str) -> bool:
    """Whether one page's reading is this server's, unchanged."""
    return verify(
        READING, subject, "", sealed_part(reading, READING_UNSEALED), reading.get(SEAL_KEY)
    )


__all__ = [
    "PREPARED_UNSEALED",
    "READING_UNSEALED",
    "SEAL_KEY",
    "canonical",
    "prepared_is_sealed",
    "reading_is_sealed",
    "seal",
    "seal_prepared",
    "seal_reading",
    "sealed_part",
    "verify",
]
