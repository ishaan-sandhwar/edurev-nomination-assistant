"""A nomination a reviewer cannot act on is not sent to one.

On 5 October 2026 two Heads of Department received a nomination with no name, no
registration number and one photo of a dark table. There was nothing to decide and
no one to ask. The send route now asks the student for what is missing first.

It is a form that is not filled in, said to the one person who can fill it - not a
judgement on the claim (design rules §2, rule 7 governs those), so the wording is
checked for verdicts like every other refusal.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.main import app
from src.workflow.models import Role
from tests.ready import READY_IDENTITY, readable_page
from tests.signing import new_account, open_account
from tests.test_ai_marks import dark_photo
from tests.test_portal import MOOC, create, sign_in

VERDICTS = ("fake", "fraud", "forged", "ineligible", "rejected", "not allowed", "do not apply")


def attach(
    client: TestClient, headers: dict[str, str], nomination: str, name: str, body: bytes, kind: str
):
    """Attach one file to a draft."""
    attached = client.post(
        f"/api/nominations/{nomination}/evidence",
        files={"file": (name, body, kind)},
        headers=headers,
    )
    assert attached.status_code == 201, attached.text


def send(client: TestClient, headers: dict[str, str], nomination: str):
    """Send without any of the helpers that make a draft ready."""
    return client.post(
        f"/api/nominations/{nomination}/actions",
        json={"action": "submit", "confirm": True},
        headers=headers,
    )


def missing_fields(response) -> list[str]:
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["needs"] == "completeness"
    return [item["field"] for item in detail["missing"]]


class TestWhatIsAskedFor:
    def test_an_empty_nomination_is_asked_for_everything(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-ready-1")
        nomination = create(client, student, identity={})
        assert missing_fields(send(client, student, nomination)) == [
            "full_name",
            "registration_number",
            "documents",
        ]

    def test_a_blank_photo_is_not_a_document(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-ready-2")
        nomination = create(client, student)
        attach(client, student, nomination, "photo.jpg", dark_photo(), "image/jpeg")
        assert missing_fields(send(client, student, nomination)) == ["documents"]

    def test_a_readable_page_and_a_name_are_enough(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-ready-3")
        nomination = create(client, student)
        attach(client, student, nomination, "page.pdf", readable_page(), "application/pdf")
        sent = send(client, student, nomination)
        assert sent.status_code == 200, sent.text
        assert sent.json()["stage"] == "committee_review"

    def test_a_blank_photo_beside_a_readable_page_does_not_stop_it(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-ready-4")
        nomination = create(client, student)
        attach(client, student, nomination, "photo.jpg", dark_photo(), "image/jpeg")
        attach(client, student, nomination, "page.pdf", readable_page(), "application/pdf")
        assert send(client, student, nomination).status_code == 200

    def test_the_refusal_names_no_verdict(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-ready-5")
        nomination = create(client, student, identity={})
        detail = send(client, student, nomination).json()["detail"]
        words = " ".join(
            [detail["message"], *(item["label"] for item in detail["missing"])]
        ).lower()
        for verdict in VERDICTS:
            assert verdict not in words, verdict

    def test_nothing_moved_while_it_was_asking(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-ready-6")
        nomination = create(client, student, identity={})
        send(client, student, nomination)
        detail = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert detail["stage"] == "draft"


class TestTheRegistrationNumberIsTheirs:
    def test_a_student_accounts_form_opens_with_the_number_they_signed_up_with(self) -> None:
        client = TestClient(app)
        student = open_account(client, "91000777", new_account(Role.STUDENT, "91000777"))
        session = client.get("/api/session", headers=student).json()
        assert session["example_identity"]["registration_number"] == "91000777"
        # The name the account was made with fills the form too.
        assert session["example_identity"]["full_name"] == "Test 91000777"


def test_the_shared_body_carries_an_identity() -> None:
    """The suite's default draft is a filled-in one, so tests about other things send."""
    assert MOOC["identity"] == READY_IDENTITY
