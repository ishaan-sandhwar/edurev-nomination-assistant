"""A document the issuer's site could check is checked, or explained, before it is sent.

On 6 October 2026 he asked for a Verify button on each document's own card. Some
documents carry a badge link, some an ID the issuer's site looks up without a login,
some a QR code - and students never opened the "All details" box where the link field
sat. So a nomination is now not sent while such a document is neither checked nor
explained, and picking a reason is always enough (design rules §2, rule 7).

What "could check" means is the server's own call, made when the page was read and
sealed with the reading (``accepts_link``); nothing here takes the browser's word.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from src.api.main import app
from src.api.portal import NOT_CHECKED_YET
from src.verification import not_checked
from tests.ready import readable_page, ready_to_send
from tests.sealing import sealed_body
from tests.test_portal import MOOC, sign_in
from tests.test_send_ready import VERDICTS

CHECKABLE = "a1b2c3d4e5f6"
SETTLED = "f6e5d4c3b2a1"


def reading(document_id: str, *, accepts_link: bool) -> dict[str, Any]:
    """A page's reading as /api/extract makes it, cut down to what the send reads."""
    return {
        "document_id": document_id,
        "source_label": "certificate.pdf",
        "document_type": "mooc_certificate",
        "attached_for": "ACHIEVEMENT_CERTIFICATE",
        "fields": [],
        "verification": {
            "document_id": document_id,
            "tier": "issuer_checkable",
            "badge": "Can be checked with the issuer",
            "issuer": "Coursera",
            "identifier": "ABC123XYZ",
            "outcome": "not_attempted",
            "link": None,
            "printed_link": "",
            "printed_link_origin": "absent",
            "identifier_confirmed": False,
            "needs_attention": False,
            "lines": [],
            "capture": None,
            "accepts_link": accepts_link,
        },
    }


def draft(client: TestClient, headers: dict[str, str], *pages: dict[str, Any], **extra) -> str:
    """A draft carrying ``pages`` as its readings, sealed as the server would have."""
    body = sealed_body(
        client,
        headers,
        {**MOOC, "payload": {"eligibility": [], "packet": {}, "evidence": list(pages)}, **extra},
    )
    response = client.post("/api/nominations", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def send(
    client: TestClient,
    headers: dict[str, str],
    nomination: str,
    reasons: list[dict[str, str]] | None = None,
):
    """Send a draft that is otherwise ready, with any reasons given in the box."""
    ready_to_send(client, headers, nomination)
    return client.post(
        f"/api/nominations/{nomination}/actions",
        json={"action": "submit", "confirm": True, "not_checked": reasons or []},
        headers=headers,
    )


def stored_payload(client: TestClient, headers: dict[str, str], nomination: str) -> dict:
    """The payload as the server holds it."""
    response = client.get(f"/api/nominations/{nomination}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["payload"]


class TestTheSendAsks:
    def test_a_document_the_issuer_could_check_stops_the_send(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-1")
        nomination = draft(client, student, reading(CHECKABLE, accepts_link=True))

        refused = send(client, student, nomination)

        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["needs"] == "verification"
        assert [item["document_id"] for item in detail["documents"]] == [CHECKABLE]
        assert detail["documents"][0]["issuer"] == "Coursera"
        assert {item["code"] for item in detail["reasons"]} == set(not_checked.REASONS)

    def test_a_reason_given_in_the_box_lets_it_through_and_is_kept(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-2")
        nomination = draft(client, student, reading(CHECKABLE, accepts_link=True))

        sent = send(
            client, student, nomination, [{"document_id": CHECKABLE, "reason": "needs_login"}]
        )

        assert sent.status_code == 200, sent.text
        assert sent.json()["stage"] == "committee_review"
        kept = stored_payload(client, student, nomination)["not_checked"]
        assert kept == {CHECKABLE: {"reason": "needs_login", "detail": ""}}

    def test_a_reason_saved_with_the_draft_is_enough(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-3")
        nomination = draft(
            client,
            student,
            reading(CHECKABLE, accepts_link=True),
            not_checked=[{"document_id": CHECKABLE, "reason": "no_link"}],
        )

        assert send(client, student, nomination).status_code == 200

    def test_a_document_already_checked_or_never_checkable_needs_nothing(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-4")
        nomination = draft(client, student, reading(SETTLED, accepts_link=False))

        assert send(client, student, nomination).status_code == 200

    def test_only_the_documents_still_waiting_are_listed(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-5")
        nomination = draft(
            client,
            student,
            reading(CHECKABLE, accepts_link=True),
            reading(SETTLED, accepts_link=False),
        )

        detail = send(client, student, nomination).json()["detail"]
        assert [item["document_id"] for item in detail["documents"]] == [CHECKABLE]


class TestWhatAReasonMayBe:
    def test_something_else_needs_a_few_words(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-6")
        nomination = draft(client, student, reading(CHECKABLE, accepts_link=True))

        bare = send(client, student, nomination, [{"document_id": CHECKABLE, "reason": "other"}])
        assert bare.status_code == 422
        assert "few words" in bare.json()["detail"]

        said = send(
            client,
            student,
            nomination,
            [
                {
                    "document_id": CHECKABLE,
                    "reason": "other",
                    "detail": "The college gave it on paper only\n\x00at the fest.",
                }
            ],
        )
        assert said.status_code == 200, said.text
        kept = stored_payload(client, student, nomination)["not_checked"][CHECKABLE]
        # One line, control characters out: it is shown to a reviewer as text.
        assert kept["detail"] == "The college gave it on paper only at the fest."

    def test_a_reason_not_on_the_list_is_refused(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-7")
        body = sealed_body(
            client,
            student,
            {
                **MOOC,
                "payload": {
                    "eligibility": [],
                    "packet": {},
                    "evidence": [reading(CHECKABLE, accepts_link=True)],
                },
                "not_checked": [{"document_id": CHECKABLE, "reason": "it_is_real"}],
            },
        )
        assert client.post("/api/nominations", json=body, headers=student).status_code == 422

    def test_a_reason_for_a_document_that_needs_no_check_is_not_kept(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-8")
        nomination = draft(
            client,
            student,
            reading(SETTLED, accepts_link=False),
            not_checked=[{"document_id": SETTLED, "reason": "site_down"}],
        )

        assert "not_checked" not in stored_payload(client, student, nomination)

    def test_reasons_written_inside_the_payload_are_not_taken(self) -> None:
        """Only the checked field writes them; the payload passes through the browser."""
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-9")
        body = sealed_body(
            client,
            student,
            {
                **MOOC,
                "payload": {
                    "eligibility": [],
                    "packet": {},
                    "evidence": [reading(CHECKABLE, accepts_link=True)],
                    "not_checked": {CHECKABLE: {"reason": "no_link", "detail": ""}},
                },
            },
        )
        created = client.post("/api/nominations", json=body, headers=student)
        assert created.status_code == 201, created.text
        nomination = created.json()["id"]

        assert "not_checked" not in stored_payload(client, student, nomination)
        assert send(client, student, nomination).status_code == 409

    def test_the_words_carry_no_verdict(self) -> None:
        texts = [NOT_CHECKED_YET, *not_checked.REASONS.values()]
        for text in texts:
            for word in VERDICTS:
                assert word not in text.lower(), (word, text)


class TestALinkForAHeldPage:
    def attached(self, client: TestClient, headers: dict[str, str], nomination: str) -> str:
        response = client.post(
            f"/api/nominations/{nomination}/evidence",
            files={"file": ("page.pdf", readable_page(), "application/pdf")},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        return response.json()["document_id"]

    def test_the_page_is_read_again_and_its_reading_replaced(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-10")
        nomination = draft(client, student)
        document = self.attached(client, student, nomination)

        checked = client.post(
            f"/api/nominations/{nomination}/evidence/{document}/check",
            json={"link": "https://www.credly.com/badges/0d7a8f6e-0000-4000-8000-000000000000"},
            headers=student,
        )

        assert checked.status_code == 200, checked.text
        assert checked.json()["document_id"] == document
        held = stored_payload(client, student, nomination)["evidence"]
        assert document in [page["document_id"] for page in held]

    def test_with_no_link_the_page_is_checked_again(self) -> None:
        """What the Verify button sends first: every automatic layer, run again."""
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-16")
        nomination = draft(client, student)
        document = self.attached(client, student, nomination)

        checked = client.post(
            f"/api/nominations/{nomination}/evidence/{document}/check", json={}, headers=student
        )

        assert checked.status_code == 200, checked.text
        assert checked.json()["document_id"] == document

    def test_another_students_draft_is_not_found(self) -> None:
        client = TestClient(app)
        owner = sign_in(client, "student", "anon-verify-11")
        other = sign_in(client, "student", "anon-verify-12")
        nomination = draft(client, owner)
        document = self.attached(client, owner, nomination)

        response = client.post(
            f"/api/nominations/{nomination}/evidence/{document}/check",
            json={"link": "https://www.credly.com/badges/x"},
            headers=other,
        )
        assert response.status_code == 404

    def test_a_page_the_draft_does_not_hold_is_not_found(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-13")
        nomination = draft(client, student)

        response = client.post(
            f"/api/nominations/{nomination}/evidence/{CHECKABLE}/check",
            json={"link": "https://www.credly.com/badges/x"},
            headers=student,
        )
        assert response.status_code == 404

    def test_a_sent_nomination_does_not_change(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-14")
        nomination = draft(client, student)
        document = self.attached(client, student, nomination)
        assert send(client, student, nomination).status_code == 200

        response = client.post(
            f"/api/nominations/{nomination}/evidence/{document}/check",
            json={"link": "https://www.credly.com/badges/x"},
            headers=student,
        )
        assert response.status_code == 409

    def test_the_reasons_are_offered_to_a_student(self) -> None:
        client = TestClient(app)
        student = sign_in(client, "student", "anon-verify-15")

        offered = client.get("/api/verification/reasons", headers=student)

        assert offered.status_code == 200
        body = offered.json()
        assert [item["code"] for item in body["reasons"]] == list(not_checked.REASONS)
        assert body["other"] == not_checked.OTHER
