"""The one row a student may add beyond the checklist, in their own words.

Asked for on 7 October 2026: a document that supports the claim and is on no list
needs somewhere to go. It travels like any page, with what the student says it is
beside it - words the server cleans, and accepts on that row only.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.portal import OTHER_DOCUMENT
from tests.test_hardening import prepared_and_read, save
from tests.test_portal import sign_in


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def stored_page(client: TestClient, headers: dict[str, str], nomination_id: str) -> dict:
    """The first page of a saved draft, as the server kept it."""
    body = client.get(f"/api/nominations/{nomination_id}", headers=headers).json()
    return body["payload"]["evidence"][0]


class TestTheStudentsOwnRow:
    def test_a_page_on_it_is_saved_with_what_the_student_says_it_is(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-other-1")
        prepared, reading = prepared_and_read(client, student)
        page = {
            **reading,
            "attached_for": OTHER_DOCUMENT,
            "student_label": "Letter from the organisers",
        }
        response = save(client, student, {**prepared, "evidence": [page]})
        assert response.status_code == 201
        kept = stored_page(client, student, response.json()["id"])
        assert kept["attached_for"] == OTHER_DOCUMENT
        assert kept["student_label"] == "Letter from the organisers"

    def test_the_words_are_cleaned_on_the_way_in(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-other-2")
        prepared, reading = prepared_and_read(client, student)
        page = {
            **reading,
            "attached_for": OTHER_DOCUMENT,
            "student_label": " Letter\u0000\tfrom  them ",
        }
        response = save(client, student, {**prepared, "evidence": [page]})
        assert response.status_code == 201
        kept = stored_page(client, student, response.json()["id"])
        assert kept["student_label"] == "Letter from them"

    def test_words_on_a_checklist_row_are_refused(self, client: TestClient) -> None:
        """A checklist row says what the page is; only the extra row takes words."""
        student = sign_in(client, "student", "anon-other-3")
        prepared, reading = prepared_and_read(client, student)
        page = {**reading, "attached_for": "ACHIEVEMENT_CERTIFICATE", "student_label": "Anything"}
        assert save(client, student, {**prepared, "evidence": [page]}).status_code == 422

    def test_a_paragraph_is_refused(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-other-4")
        prepared, reading = prepared_and_read(client, student)
        page = {**reading, "attached_for": OTHER_DOCUMENT, "student_label": "x" * 81}
        assert save(client, student, {**prepared, "evidence": [page]}).status_code == 422

    def test_words_that_are_not_text_are_refused(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-other-5")
        prepared, reading = prepared_and_read(client, student)
        page = {**reading, "attached_for": OTHER_DOCUMENT, "student_label": {"html": "<b>"}}
        assert save(client, student, {**prepared, "evidence": [page]}).status_code == 422

    def test_the_page_itself_is_still_sealed(self, client: TestClient) -> None:
        """The row and the words are the student's; what the page says is not."""
        student = sign_in(client, "student", "anon-other-6")
        prepared, reading = prepared_and_read(client, student)
        page = {
            **reading,
            "attached_for": OTHER_DOCUMENT,
            "student_label": "Letter",
            "document_type": "patent",
        }
        assert save(client, student, {**prepared, "evidence": [page]}).status_code == 422
