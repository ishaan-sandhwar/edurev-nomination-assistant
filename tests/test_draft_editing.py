"""Editing a draft that came back from the Committee.

A returned nomination is reopened as a draft so the student can change it. The
browser edits it from what GET returned, and GET reads every held page afresh, so
those readings no longer carry the seals they were saved with. These pin how the
server takes that edit: its own stored reading stands for every page it holds, a
page the student removed goes with it, and only a page new to the draft has to
bring a seal of its own.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api import integrity
from src.api.main import app
from src.extraction.cache import document_id
from src.workflow.store import get_store
from tests.sealing import subject_of
from tests.test_evidence import attach, unique_certificate
from tests.test_portal import MOOC, act, create, sign_in

ROW = "ACHIEVEMENT_CERTIFICATE"


def returned_draft(client: TestClient, tag: str) -> tuple[dict[str, str], str, str]:
    """A nomination with one page, submitted, returned and reopened as a draft."""
    student = sign_in(client, "student", f"anon-reedit-{tag}")
    committee = sign_in(client, "committee", f"sc-reedit-{tag}")
    page = unique_certificate(f"77{tag}")
    held = document_id(page)
    nomination = create(
        client,
        student,
        payload={
            "eligibility": [],
            "packet": {},
            "evidence": [
                {
                    "document_id": held,
                    "source_label": "nptel.pdf",
                    "fields": [{"name": "organization", "value": "NPTEL"}],
                    "attached_for": ROW,
                }
            ],
        },
    )
    assert attach(client, student, nomination, page).status_code == 201
    assert act(client, student, nomination, "submit").status_code == 200
    assert act(client, committee, nomination, "return", "Add the fee receipt.").status_code == 200
    assert act(client, student, nomination, "reopen").status_code == 200
    return student, nomination, held


def edit_body(client: TestClient, student: dict[str, str], evidence: list, **fields) -> dict:
    """A PUT body whose prepared part is sealed and whose readings are as given."""
    prepared = integrity.seal_prepared(
        {"eligibility": [], "packet": {}}, subject_of(client, student), MOOC["category"]
    )
    return {**MOOC, **fields, "payload": {**prepared, "evidence": evidence}}


class TestEditingAReopenedDraft:
    def test_the_readings_get_returned_can_be_saved_back(self) -> None:
        client = TestClient(app)
        student, nomination, _ = returned_draft(client, "01")
        detail = client.get(f"/api/nominations/{nomination}", headers=student).json()
        reading = detail["payload"]["evidence"][0]
        # What makes this worth a test: the page was read afresh on the way out.
        assert not integrity.reading_is_sealed(reading, subject_of(client, student))

        response = client.put(
            f"/api/nominations/{nomination}",
            json=edit_body(
                client, student, detail["payload"]["evidence"], title="Fee receipt added"
            ),
            headers=student,
        )

        assert response.status_code == 200, response.text
        assert response.json()["title"] == "Fee receipt added"

    def test_a_changed_reading_for_a_held_page_is_not_kept(self) -> None:
        client = TestClient(app)
        student, nomination, held = returned_draft(client, "02")
        forged = {
            "document_id": held,
            "fields": [{"name": "organization", "value": "Forged Corp"}],
            "attached_for": ROW,
        }

        response = client.put(
            f"/api/nominations/{nomination}",
            json=edit_body(client, student, [forged]),
            headers=student,
        )

        assert response.status_code == 200, response.text
        kept = get_store().get(nomination).payload["evidence"]
        assert "Forged Corp" not in str(kept)
        assert kept[0]["attached_for"] == ROW

    def test_a_page_taken_off_the_draft_goes_with_it(self) -> None:
        client = TestClient(app)
        student, nomination, _ = returned_draft(client, "03")

        response = client.put(
            f"/api/nominations/{nomination}",
            json=edit_body(client, student, []),
            headers=student,
        )

        assert response.status_code == 200, response.text
        assert get_store().list_evidence(nomination) == []

    def test_a_new_page_must_still_bring_its_seal(self) -> None:
        client = TestClient(app)
        student, nomination, _ = returned_draft(client, "04")
        unsealed = {"document_id": "not-held-here", "fields": [], "attached_for": ROW}

        response = client.put(
            f"/api/nominations/{nomination}",
            json=edit_body(client, student, [unsealed]),
            headers=student,
        )

        assert response.status_code == 422
        # Refused before anything changed: the held page is still there.
        assert len(get_store().list_evidence(nomination)) == 1

    def test_a_page_never_leaves_a_claim_under_review(self) -> None:
        client = TestClient(app)
        student, nomination, held = returned_draft(client, "05")
        assert act(client, student, nomination, "submit").status_code == 200

        assert get_store().release_evidence(nomination, {held}) == 0
        assert len(get_store().list_evidence(nomination)) == 1
