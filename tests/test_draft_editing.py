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
from src.api.models import MAX_CLAIM_DESCRIPTION_CHARS
from src.extraction.cache import document_id
from src.workflow.store import get_store
from tests.sealing import sealed_body, subject_of
from tests.test_evidence import attach, unique_certificate
from tests.test_portal import MOOC, act, create, sign_in

ROW = "ACHIEVEMENT_CERTIFICATE"
DESCRIPTION = "Course certificate for Introduction to Machine Learning, issued by NPTEL."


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


TYPED_CLAIM = {
    "category": "grade_upgradation",
    "title": "Best Pipeline Position in the AgentIQ DATATHON",
    "description": DESCRIPTION,
    "grade_up_route": "hackathon",
    "grade_up_level": "Best Pipeline Position",
}


def prepared(client: TestClient, student: dict[str, str], achievement: dict) -> dict:
    """A genuine /api/prepare result, sealed by the server for this student."""
    response = client.post(
        "/api/prepare",
        headers=student,
        json={"profile": {"cgpa": 8.4, "year_of_study": 3}, "achievement": achievement},
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestTheClaimTravelsWithTheDraft:
    """The claim a draft was prepared from comes back when the draft is opened again.

    A level typed in, a course chosen, an amount: none of it was kept, and a
    reopened draft went back to whatever the documents suggested (8 October 2026).
    """

    def test_the_prepared_result_carries_the_claim_it_was_computed_from(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-claim-01")
        claim = prepared(client, student, TYPED_CLAIM)["claim"]

        assert claim["grade_up_level"] == "Best Pipeline Position"
        assert claim["grade_up_route"] == "hackathon"
        for kept_elsewhere in ("title", "description", "student_note"):
            assert kept_elsewhere not in claim

    def test_a_saved_draft_gives_the_claim_back(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-claim-02")
        result = prepared(client, student, TYPED_CLAIM)

        response = client.post(
            "/api/nominations",
            headers=student,
            json={**MOOC, "category": "grade_upgradation", "payload": result},
        )
        assert response.status_code == 201, response.text
        detail = client.get(f"/api/nominations/{response.json()['id']}", headers=student).json()

        assert detail["payload"]["claim"]["grade_up_level"] == "Best Pipeline Position"

    def test_a_claim_changed_in_the_browser_is_refused(self) -> None:
        """Sealed with the eligibility it produced: a level is not swapped after the check."""
        client = TestClient(app)
        student = sign_in(client, "student", "anon-claim-03")
        result = prepared(client, student, TYPED_CLAIM)
        result["claim"]["grade_up_level"] = "1st Position"

        response = client.post(
            "/api/nominations",
            headers=student,
            json={**MOOC, "category": "grade_upgradation", "payload": result},
        )
        assert response.status_code == 422


class TestTheDescriptionTravelsWithTheDraft:
    """The claim's description is the student's own text, kept beside the title.

    It was not kept at all. A reopened draft drafted it again from the pages - or
    showed an empty box where nothing on them named the achievement - and no
    reviewer ever read it.
    """

    def test_a_saved_description_comes_back_with_the_draft(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-describe-01")
        nomination = create(client, student, description=f"  {DESCRIPTION}  ")

        detail = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert detail["payload"]["description"] == DESCRIPTION

    def test_an_edit_replaces_it_and_an_emptied_box_clears_it(self) -> None:
        client = TestClient(app)
        student, nomination, _ = returned_draft(client, "06")
        detail = client.get(f"/api/nominations/{nomination}", headers=student).json()
        evidence = detail["payload"]["evidence"]

        edited = client.put(
            f"/api/nominations/{nomination}",
            json=edit_body(client, student, evidence, description=DESCRIPTION),
            headers=student,
        )
        assert edited.status_code == 200, edited.text
        assert get_store().get(nomination).payload["description"] == DESCRIPTION

        emptied = client.put(
            f"/api/nominations/{nomination}",
            json=edit_body(client, student, evidence, description="   "),
            headers=student,
        )
        assert emptied.status_code == 200, emptied.text
        assert "description" not in get_store().get(nomination).payload

    def test_one_put_inside_the_payload_is_not_taken(self) -> None:
        """The payload passes through the browser; the description has its own field."""
        client = TestClient(app)
        student = sign_in(client, "student", "anon-describe-02")
        smuggled = {**MOOC["payload"], "description": "Written into the payload"}

        alongside = create(client, student, payload=smuggled, description=DESCRIPTION)
        alone = create(client, student, payload=smuggled)

        assert get_store().get(alongside).payload["description"] == DESCRIPTION
        assert "description" not in get_store().get(alone).payload

    def test_one_over_the_limit_is_refused(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-describe-03")
        body = sealed_body(
            client, student, {**MOOC, "description": "x" * (MAX_CLAIM_DESCRIPTION_CHARS + 1)}
        )

        response = client.post("/api/nominations", json=body, headers=student)

        assert response.status_code == 422
        assert client.get("/api/nominations", headers=student).json()["nominations"] == []

    def test_the_reviewer_reads_it(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-describe-04")
        committee = sign_in(client, "committee", "sc-describe-04")
        nomination = create(client, student, description=DESCRIPTION)
        assert act(client, student, nomination, "submit").status_code == 200

        detail = client.get(f"/api/nominations/{nomination}", headers=committee)

        assert detail.status_code == 200, detail.text
        assert detail.json()["payload"]["description"] == DESCRIPTION
