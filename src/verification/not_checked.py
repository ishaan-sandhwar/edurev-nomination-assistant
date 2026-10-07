"""Why a document the issuer's site could check was not checked, in the student's words.

Documents prove themselves in different ways. Some carry a QR code, some an ID the
issuer's site looks up without a login - and the system reads the QR code and looks
the ID up by itself (src/verification/); a student is never asked to scan or search.
What no system can fetch is a badge or share link the issuer sent to the student
alone (Credly, Oracle, Microsoft Learn, Accredible). That, or why there is none, is
the one thing asked of the student.

Students did not find the box for that link: it sat inside "All details and how it
was checked", which most of them never opened. So since 6 October 2026 (his
direction, design rules §3 Stage B) each such document has a Verify button on its
own card, and a nomination is not sent while one is neither checked nor explained.

The reason is the student's statement about the document and is attached to that
document (design rules §2, rule 8). It is not a finding and it decides nothing: a
reviewer reads it beside the page, and checks the issuer's site themselves where
they want to. A student who cannot check a document is never stopped - picking a
reason is always enough (design rules §2, rule 7).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# Where the reasons live in a draft's payload: {document_id: {"reason", "detail"}}.
PAYLOAD_KEY = "not_checked"

# What a student picks from. About the issuer's site, never about the student or
# the document's standing (design rules §2, rule 2).
REASONS: dict[str, str] = {
    "no_link": "The issuer gave me no badge or share link",
    "needs_login": "My badge page needs a login to open",
    "site_down": "The issuer's site is not working right now",
    "other": "Something else",
}
OTHER = "other"
MAX_DETAIL_CHARS = 300
# "Something else" tells a reviewer nothing without the something.
MIN_OTHER_CHARS = 10

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def needs_a_check(reading: Any) -> bool:
    """Whether the issuer's site could still check this page and has not.

    Decided by the server when the page was read and sealed with the reading
    (``accepts_link`` in src/api/portal.py): true only where the browser route is
    on, the page is one a badge or link can be given for, and no issuer page was
    opened for it. A reading from before the flag existed needs nothing.
    """
    if not isinstance(reading, dict):
        return False
    verification = reading.get("verification")
    return isinstance(verification, dict) and verification.get("accepts_link") is True


def clean_detail(text: str) -> str:
    """The student's words on one line, with control characters taken out."""
    return " ".join(_CONTROL.sub(" ", text).split())[:MAX_DETAIL_CHARS]


def _pages(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The page readings a payload carries."""
    evidence = payload.get("evidence")
    if not isinstance(evidence, list):
        return []
    return [item for item in evidence if isinstance(item, dict)]


def reasons_for(
    payload: dict[str, Any],
    given: Iterable[tuple[str, str, str]],
    kept: Any = None,
) -> dict[str, dict[str, str]]:
    """The reasons to store with this payload: ``kept`` first, then ``given`` over it.

    Only for pages that still need a check. A reason for any other page is dropped
    rather than refused: a page checked since the reason was written needs none.
    ``given`` is (document_id, reason, detail). Raises ValueError, in words a student
    can act on, for an unknown reason or a "Something else" with nothing said.
    """
    waiting = {
        str(page.get("document_id")) for page in _pages(payload) if needs_a_check(page)
    }
    stored: dict[str, dict[str, str]] = {}
    if isinstance(kept, dict):
        for document_id, entry in kept.items():
            if (
                document_id in waiting
                and isinstance(entry, dict)
                and entry.get("reason") in REASONS
            ):
                stored[document_id] = {
                    "reason": str(entry["reason"]),
                    "detail": clean_detail(str(entry.get("detail") or "")),
                }
    for document_id, reason, detail in given:
        if reason not in REASONS:
            raise ValueError("Pick one of the listed reasons.")
        words = clean_detail(detail)
        if reason == OTHER and len(words) < MIN_OTHER_CHARS:
            raise ValueError(
                f"Say in a few words why it could not be checked - at least {MIN_OTHER_CHARS} "
                "letters."
            )
        if document_id in waiting:
            stored[document_id] = {"reason": reason, "detail": words}
    return stored


def missing(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The pages that need a check and carry neither a check nor a reason."""
    reasons = payload.get(PAYLOAD_KEY)
    given = reasons if isinstance(reasons, dict) else {}
    waiting: list[dict[str, Any]] = []
    for page in _pages(payload):
        document_id = str(page.get("document_id") or "")
        if not needs_a_check(page) or document_id in given:
            continue
        verification = page["verification"]
        waiting.append(
            {
                "document_id": document_id,
                "document_type": str(page.get("document_type") or ""),
                "attached_for": page.get("attached_for"),
                "issuer": str(verification.get("issuer") or ""),
                "identifier": str(verification.get("identifier") or ""),
            }
        )
    return waiting


def reasons_json() -> dict[str, Any]:
    """The reasons as the portal offers them."""
    return {
        "reasons": [{"code": code, "text": text} for code, text in REASONS.items()],
        "other": OTHER,
        "min_other_chars": MIN_OTHER_CHARS,
        "max_detail_chars": MAX_DETAIL_CHARS,
    }


__all__ = [
    "MAX_DETAIL_CHARS",
    "MIN_OTHER_CHARS",
    "OTHER",
    "PAYLOAD_KEY",
    "REASONS",
    "clean_detail",
    "missing",
    "needs_a_check",
    "reasons_for",
    "reasons_json",
]
