"""What every nomination needs before it may be sent, for tests that send one.

Since 5 October 2026 a nomination with no name, no registration number or no page a
person can read is not sent to a reviewer (``_missing_before_send`` in
src/api/portal.py). A test about routing, holds or decisions is not a test about
that, so it gives its nomination what any real one carries: a stated identity and
one readable page. The page is unique to each call - the claim ledger is global, and
two tests attaching the same bytes would see each other's claims.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from tests.pdf_builder import make_pdf

# A fictional student, as the identity panel would hold one.
READY_IDENTITY: dict[str, str] = {
    "full_name": "Asha Verma",
    "registration_number": "12300001",
}


def readable_page() -> bytes:
    """One short page, different bytes every call.

    It names no subject and no course code, because routing reads an attached page's
    text for its domain (src/routing/assign.py) and a test about routing must be
    routed by its own pages, not by this one. The reference is digits only for the
    same reason: "abc123" reads as a course code.
    """
    return make_pdf(
        [
            "Certificate",
            "This is to certify that Asha Verma",
            "took part in the programme.",
            f"Reference {str(uuid4().int)[:12]}",
        ]
    )


def ready_to_send(client: Any, headers: dict[str, str], nomination_id: str) -> None:
    """Attach one readable page to the draft if it holds none yet.

    A caller who cannot see the draft - another student, a reviewer trying a move
    that is not theirs - gets nothing attached, so the refusal a test is waiting
    for is still the one it sees.
    """
    held = client.get(f"/api/nominations/{nomination_id}/evidence", headers=headers)
    if held.status_code != 200 or held.json().get("documents"):
        return
    attached = client.post(
        f"/api/nominations/{nomination_id}/evidence",
        files={"file": ("page.pdf", readable_page(), "application/pdf")},
        headers=headers,
    )
    assert attached.status_code == 201, attached.text


__all__ = ["READY_IDENTITY", "readable_page", "ready_to_send"]
