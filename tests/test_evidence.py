"""Serving a page a reviewer can read without downloading it.

The committee's stated complaint is that every nomination arrives as one merged
PDF which has to be saved and opened before anything can be judged. These routes
remove the saving.

What they must not remove is the retention limit. Design rules §5 says source
documents are deleted after processing, and a committee review **is** the
processing - a reviewer who cannot open the certificate cannot review it. So the
page is held exactly as long as a decision is outstanding, and acceptance purges
it. ``TestRetention`` is what makes that a property rather than a promise.

``TestServedSafely`` covers the sharpest surface in the codebase: bytes a student
uploaded, served back from the portal's own origin. The type comes from a
signature check and never from the upload, and ``nosniff`` stops a browser
deciding for itself that the bytes are something more interesting.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, make_pdf
from tests.ready import ready_to_send
from tests.test_portal import create, sign_in

# A PE header behind a .pdf name. The signature check must catch it before the
# bytes are ever stored, because this path stores what it accepts.
RENAMED_EXECUTABLE = b"MZ\x90\x00" + b"\x00" * 400


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def attach(
    client: TestClient,
    headers: dict[str, str],
    nomination_id: str,
    body: bytes | None = None,
):
    """Attach one certificate to a nomination."""
    return client.post(
        f"/api/nominations/{nomination_id}/evidence",
        files={"file": ("nptel.pdf", body or make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
        headers=headers,
    )


def act(
    client: TestClient,
    headers: dict[str, str],
    nomination_id: str,
    action: str,
    reason: str = "",
):
    """Move a nomination one stage. A send first gives the draft a readable page."""
    if action == "submit":
        ready_to_send(client, headers, nomination_id)
    return client.post(
        f"/api/nominations/{nomination_id}/actions",
        json={"action": action, "confirm": True, "reason": reason},
        headers=headers,
    )


class TestReadingInPlace:
    """A reviewer opens the page beside the checks it has to be read against."""

    def test_a_student_attaches_and_a_reviewer_opens_it(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-ev-1")
        nomination_id = create(client, student)

        attached = attach(client, student, nomination_id)
        assert attached.status_code == 201, attached.text
        document_id = attached.json()["document_id"]

        act(client, student, nomination_id, "submit")
        committee = sign_in(client, "committee", "anon-rev-1")

        listing = client.get(f"/api/nominations/{nomination_id}/evidence", headers=committee)
        assert listing.status_code == 200
        assert listing.json()["documents"][0]["document_id"] == document_id

        page = client.get(
            f"/api/nominations/{nomination_id}/evidence/{document_id}", headers=committee
        )
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("application/pdf")
        assert page.content.startswith(b"%PDF")

    def test_the_listing_carries_a_url_and_no_bytes(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-ev-2")
        nomination_id = create(client, student)
        attach(client, student, nomination_id)

        entry = client.get(
            f"/api/nominations/{nomination_id}/evidence", headers=student
        ).json()["documents"][0]
        assert entry["url"].endswith(entry["document_id"])
        assert entry["size"] > 0
        assert "body" not in entry

    def test_an_empty_listing_says_so_plainly(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-ev-3")
        nomination_id = create(client, student)
        body = client.get(f"/api/nominations/{nomination_id}/evidence", headers=student).json()
        assert body["documents"] == []
        assert "No pages are held" in body["note"]


class TestServedSafely:
    """Bytes a student uploaded, served from the portal's own origin."""

    def test_it_is_served_for_reading_not_for_saving(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-ev-4")
        nomination_id = create(client, student)
        document_id = attach(client, student, nomination_id).json()["document_id"]

        page = client.get(
            f"/api/nominations/{nomination_id}/evidence/{document_id}", headers=student
        )
        assert page.headers["content-disposition"] == "inline"

    def test_the_browser_may_not_sniff_the_type(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-ev-5")
        nomination_id = create(client, student)
        document_id = attach(client, student, nomination_id).json()["document_id"]

        page = client.get(
            f"/api/nominations/{nomination_id}/evidence/{document_id}", headers=student
        )
        assert page.headers["x-content-type-options"] == "nosniff"
        assert "no-store" in page.headers["cache-control"]

    def test_a_renamed_executable_never_reaches_the_store(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-ev-6")
        nomination_id = create(client, student)

        refused = attach(client, student, nomination_id, RENAMED_EXECUTABLE)
        assert refused.status_code in (400, 415)
        assert client.get(
            f"/api/nominations/{nomination_id}/evidence", headers=student
        ).json()["documents"] == []


class TestWhoMayOpenIt:
    """Access is decided in the store, not in a component."""

    def test_another_student_cannot_open_it(self, client: TestClient) -> None:
        owner = sign_in(client, "student", "anon-ev-7")
        nomination_id = create(client, owner)
        document_id = attach(client, owner, nomination_id).json()["document_id"]

        intruder = sign_in(client, "student", "anon-ev-8")
        # 404 rather than 403: whether a nomination exists is itself something a
        # caller with no standing should not learn from the answer.
        for path in (
            f"/api/nominations/{nomination_id}/evidence",
            f"/api/nominations/{nomination_id}/evidence/{document_id}",
        ):
            assert client.get(path, headers=intruder).status_code == 404

    def test_a_student_cannot_attach_to_someone_elses_nomination(
        self, client: TestClient
    ) -> None:
        owner = sign_in(client, "student", "anon-ev-9")
        nomination_id = create(client, owner)
        intruder = sign_in(client, "student", "anon-ev-10")
        assert attach(client, intruder, nomination_id).status_code == 404

    def test_an_unsigned_caller_gets_nothing(self, client: TestClient) -> None:
        owner = sign_in(client, "student", "anon-ev-11")
        nomination_id = create(client, owner)
        document_id = attach(client, owner, nomination_id).json()["document_id"]
        assert (
            client.get(
                f"/api/nominations/{nomination_id}/evidence/{document_id}"
            ).status_code
            == 401
        )


def unique_certificate(tag: str) -> bytes:
    """A certificate no other test in the suite holds.

    Every test here used one shared fixture until the reuse check landed. A
    document that already backed an *accepted* nomination now stops the next
    submission until the student declares it (``REUSE_MUST_BE_DECLARED``), which is
    the intended behaviour and which made the second accepting test in this file
    fail on a nomination that had quietly stayed in draft.

    ``tag`` goes into the roll number, not into an extra line. Changing the bytes
    is not enough: the reuse check also matches on the credential identifier Stage
    A lifts, precisely so a re-exported certificate is still recognised - so two
    pages carrying one roll number are one claim however differently they were
    saved. Tests that accept a nomination take their own credential.
    """
    lines = [
        line if not line.startswith("Roll No:") else f"Roll No: NPTEL26CS41S{tag}"
        for line in NPTEL_CERTIFICATE_TEXT
    ]
    return make_pdf(lines)


class TestRetention:
    """design rules §5. The page lives as long as a decision is outstanding."""

    def test_acceptance_purges_the_held_pages(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-ev-12")
        nomination_id = create(client, student)
        document_id = attach(
            client, student, nomination_id, unique_certificate("900000012")
        ).json()["document_id"]

        act(client, student, nomination_id, "submit")
        act(client, sign_in(client, "committee", "anon-rev-2"), nomination_id, "approve")
        incharge = sign_in(client, "incharge", "anon-incharge-1")
        act(client, incharge, nomination_id, "approve")

        assert (
            client.get(
                f"/api/nominations/{nomination_id}/evidence/{document_id}", headers=incharge
            ).status_code
            == 404
        )
        assert client.get(
            f"/api/nominations/{nomination_id}/evidence", headers=incharge
        ).json()["documents"] == []

    def test_the_decision_survives_the_purge(self, client: TestClient) -> None:
        """What was decided remains readable after the pages themselves are gone."""
        student = sign_in(client, "student", "anon-ev-13")
        nomination_id = create(client, student)
        attach(client, student, nomination_id, unique_certificate("900000013"))

        assert act(client, student, nomination_id, "submit").status_code == 200
        act(client, sign_in(client, "committee", "anon-rev-3"), nomination_id, "approve")
        incharge = sign_in(client, "incharge", "anon-incharge-2")
        act(client, incharge, nomination_id, "approve")

        history = client.get(f"/api/nominations/{nomination_id}/history", headers=incharge)
        assert history.status_code == 200
        assert len(history.json()["entries"]) >= 3

    def test_a_returned_nomination_keeps_its_pages(self, client: TestClient) -> None:
        """A student sent back should not have to re-upload everything.

        Returning is not a decision that ends the matter - the guide expects a
        resubmission - so purging here would impose a penalty nothing published does.
        """
        student = sign_in(client, "student", "anon-ev-14")
        nomination_id = create(client, student)
        document_id = attach(client, student, nomination_id).json()["document_id"]

        act(client, student, nomination_id, "submit")
        act(
            client,
            sign_in(client, "committee", "anon-rev-4"),
            nomination_id,
            "return",
            "Add the score card.",
        )

        assert (
            client.get(
                f"/api/nominations/{nomination_id}/evidence/{document_id}", headers=student
            ).status_code
            == 200
        )
