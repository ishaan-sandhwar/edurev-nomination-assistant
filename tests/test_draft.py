"""Drafting a claim's title and description from what its documents say.

The tests that matter feed the drafter a plausible-looking bad answer - a number
the documents never printed - and assert it falls back to the plain template,
because the description feeds course suggestion and a reviewer reads it.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.committee import local_polish
from src.committee.draft import (
    INSTRUCTION,
    ClaimDraft,
    Reading,
    SignedFacts,
    draft_claim,
    facts,
    template,
)
from src.extraction import providers
from src.schemas import Category

ORACLE = Reading(
    document_type="mooc_certificate",
    fields={
        "holder_name": "Aarav Mehta",
        "role": "Oracle Data Platform 2025 Certified Foundations Associate",
        "issuing_authority": "Oracle",
        "end_date": "2025-08-14",
        "verification_id": "323475231OCI25DCFA",
    },
)


class FakeLocal(local_polish.LocalPolisher):
    """The on-machine model with one canned answer and no weights behind it."""

    def __init__(self, payload: dict | None) -> None:
        super().__init__(model_name="fake/Local-Test")
        self.payload = payload
        self.calls: list[tuple[str, str, str | None]] = []

    def respond(self, system, prompt, schema, model, instruction=None):
        self.calls.append((system, prompt, instruction))
        if self.payload is None:
            return providers.ProviderReply(error="the reply did not match the schema")
        return providers.ProviderReply(payload=self.payload, tokens=7)


@pytest.fixture
def local(monkeypatch):
    """Install a fake local model, or none, in place of whatever the machine has."""

    def install(fake: FakeLocal | None) -> FakeLocal | None:
        monkeypatch.setattr(local_polish, "local_polisher", lambda: fake)
        return fake

    return install


# The certificate that started this: Infosys Springboard prints the holder, the
# course and the date, and no issuer name anywhere - only a logo and a bare
# verify.onwingspan.com. Stage A reads a name off it and nothing else, so the
# drafter had no subject and no issuer and returned an empty draft. The QR code
# carries the rest, under the issuer's signature.
SPRINGBOARD = Reading(
    document_type="mooc_certificate",
    fields={"holder_name": "Aarav Mehta"},
    signed=SignedFacts(
        issuer="Infosys Springboard",
        course="Database Management System Part - 1",
        issued_on="2026-08-02T17:21:49.833Z",
    ),
)


class TestSignedRecord:
    def test_a_certificate_that_prints_no_issuer_still_drafts_from_its_signed_record(
        self,
    ) -> None:
        draft = template(Category.NPTEL_MOOC, [SPRINGBOARD])
        assert draft.title == "Database Management System Part - 1"
        assert "issued by Infosys Springboard" in draft.description
        assert draft.source == "template"

    def test_without_the_signed_record_that_page_fills_nothing(self) -> None:
        """What the student actually hit: a confirmed certificate and an empty title."""
        printed_only = Reading(
            document_type=SPRINGBOARD.document_type, fields=dict(SPRINGBOARD.fields)
        )
        assert template(Category.NPTEL_MOOC, [printed_only]) == ClaimDraft()

    def test_the_day_is_taken_from_the_signed_instant_and_not_the_clock_time(self) -> None:
        assert SPRINGBOARD.stated()["end_date"] == "2026-08-02"

    def test_a_printed_value_is_never_replaced_by_a_signed_one(self) -> None:
        """Gaps only. A difference between the two is for a person, not for this."""
        both = Reading(
            document_type="mooc_certificate",
            fields={"role": "Printed Course Name", "organization": "Printed Issuer"},
            signed=SPRINGBOARD.signed,
        )
        stated = both.stated()
        assert stated["role"] == "Printed Course Name"
        assert stated["organization"] == "Printed Issuer"

    def test_the_holders_name_still_never_reaches_the_prompt(self) -> None:
        assert "Aarav" not in facts([SPRINGBOARD])

    def test_a_signed_course_is_called_a_course_in_the_prompt(self) -> None:
        """Fed "role: <course name>" the local model wrote "earned the role of ... certificate"."""
        text = facts([SPRINGBOARD])
        assert "course: Database Management System Part - 1" in text
        assert "role:" not in text


class TestFacts:
    def test_the_holders_name_and_credential_number_never_reach_the_prompt(self) -> None:
        text = facts([ORACLE])
        assert "Aarav" not in text
        assert "323475231OCI25DCFA" not in text
        assert "Oracle Data Platform 2025 Certified Foundations Associate" in text

    def test_a_document_that_named_nothing_adds_no_line(self) -> None:
        assert facts([Reading(document_type="bank_statement", fields={})]) == ""


class TestTemplate:
    def test_the_title_names_the_achievement_and_the_description_its_issuer(self) -> None:
        draft = template(Category.GRADE_UPGRADATION, [ORACLE])
        assert draft.title == "Oracle Data Platform 2025 Certified Foundations Associate"
        assert "issued by Oracle" in draft.description
        assert draft.source == "template"

    def test_documents_that_name_nothing_fill_nothing(self) -> None:
        draft = template(Category.NPTEL_MOOC, [Reading(document_type="bank_statement", fields={})])
        assert draft == ClaimDraft()


class TestLocalModel:
    def test_a_grounded_draft_is_used_and_asked_for_in_its_own_shape(self, local) -> None:
        fake = local(
            FakeLocal(
                {
                    "title": "Oracle Data Platform 2025 Foundations Associate",
                    "description": (
                        "The Oracle Data Platform 2025 Certified Foundations Associate "
                        "certification, issued by Oracle."
                    ),
                }
            )
        )
        draft = draft_claim(Category.GRADE_UPGRADATION, [ORACLE])
        assert draft.source == "local_model"
        assert draft.title == "Oracle Data Platform 2025 Foundations Associate"
        assert fake.calls[0][2] == INSTRUCTION

    def test_the_prompt_carries_the_facts_and_not_the_category(self, local) -> None:
        """Given "Grade Upgradation", the 3B wrote "an upgrade to the Oracle certification"."""
        fake = local(FakeLocal({"title": "x", "description": "y"}))
        draft_claim(Category.GRADE_UPGRADATION, [ORACLE])
        assert "Grade Upgradation" not in fake.calls[0][1]
        assert "Oracle Data Platform 2025 Certified Foundations Associate" in fake.calls[0][1]

    @pytest.mark.parametrize(
        ("title", "description"),
        [
            # Measured on the RTX 3050, 8 October 2026: facts named only an issuer
            # and a date, and the 3B supplied the rest.
            (
                "Graduate Certificate in Data Science",
                "Oracle awarded the Graduate Certificate in Data Science.",
            ),
            (
                "Oracle Data Platform 2025 Certified Foundations Associate",
                "Awarded an upgrade to the Oracle Data Platform 2025 Certified Foundations "
                "Associate certification by Oracle.",
            ),
        ],
    )
    def test_a_word_no_document_gave_sends_it_back_to_the_template(
        self, local, title: str, description: str
    ) -> None:
        local(FakeLocal({"title": title, "description": description}))
        draft = draft_claim(Category.GRADE_UPGRADATION, [ORACLE])
        assert draft.source == "template"
        assert draft.title == "Oracle Data Platform 2025 Certified Foundations Associate"

    def test_a_description_that_leaves_out_the_achievement_is_not_used(self, local) -> None:
        """"Awarded by Oracle on May 27, 2026." - every word grounded, the certification gone."""
        local(
            FakeLocal(
                {
                    "title": "Oracle Data Platform 2025 Certified Foundations Associate",
                    "description": "Awarded by Oracle.",
                }
            )
        )
        assert draft_claim(Category.GRADE_UPGRADATION, [ORACLE]).source == "template"

    def test_a_number_the_documents_never_printed_sends_it_back_to_the_template(
        self, local
    ) -> None:
        local(
            FakeLocal(
                {
                    "title": "Oracle Data Platform Foundations Associate",
                    "description": "A 12-week Oracle course completed in 2025.",
                }
            )
        )
        draft = draft_claim(Category.GRADE_UPGRADATION, [ORACLE])
        assert draft.source == "template"
        assert "12" not in draft.description

    def test_a_placeholder_for_a_missing_fact_sends_it_back_to_the_template(
        self, local
    ) -> None:
        """Measured on the RTX 3050: the 3B wrote \"from [Company Name]\" for an offer
        letter whose organisation had not been read."""
        local(
            FakeLocal(
                {
                    "title": "Oracle Data Platform 2025 Foundations Associate",
                    "description": "An Oracle certification from [Institute Name] in 2025.",
                }
            )
        )
        assert draft_claim(Category.GRADE_UPGRADATION, [ORACLE]).source == "template"

    def test_a_reply_missing_a_field_is_discarded(self, local) -> None:
        local(FakeLocal({"title": "Oracle certification"}))
        assert draft_claim(Category.GRADE_UPGRADATION, [ORACLE]).source == "template"

    def test_no_local_model_means_the_template(self, local) -> None:
        local(None)
        assert draft_claim(Category.GRADE_UPGRADATION, [ORACLE]).source == "template"

    def test_nothing_to_go_on_never_asks_the_model(self, local) -> None:
        fake = local(FakeLocal({"title": "x", "description": "y"}))
        draft = draft_claim(Category.NPTEL_MOOC, [Reading(document_type="admit_card", fields={})])
        assert draft.source == "none"
        assert fake.calls == []


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


class TestRoute:
    @staticmethod
    def headers(client: TestClient) -> dict[str, str]:
        token = client.post(
            "/api/session", json={"role": "student", "subject_id": "anon-draft"}
        ).json()["token"]
        return {"X-Session-Token": token}

    BODY = {
        "category": "grade_upgradation",
        "readings": [
            {
                "document_type": "mooc_certificate",
                "fields": [
                    {
                        "name": "role",
                        "value": "Oracle Data Platform 2025 Certified Foundations Associate",
                    },
                    {"name": "issuing_authority", "value": "Oracle"},
                ],
            }
        ],
    }

    def test_it_needs_a_student_session(self, client: TestClient) -> None:
        assert client.post("/api/claim/draft", json=self.BODY).status_code in (401, 403)

    def test_it_returns_a_draft_the_student_can_edit(self, client: TestClient, local) -> None:
        local(None)
        response = client.post("/api/claim/draft", json=self.BODY, headers=self.headers(client))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["title"] == "Oracle Data Platform 2025 Certified Foundations Associate"
        assert body["source"] == "template"
        assert "change anything" in body["note"]
