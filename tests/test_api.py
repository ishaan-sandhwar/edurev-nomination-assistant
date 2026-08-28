"""Tests for the HTTP layer.

Two groups matter beyond ordinary routing. ``TestFourStatesSurviveTheBoundary``
checks that a partial request still returns INDETERMINATE rather than a 422 - if
validation rejected a blank CGPA, the four-state model would be defeated before
the engine ran. ``TestHardRules`` reads the generated OpenAPI schema and fails if
a write, submit, approve or reject route ever appears.
"""

from __future__ import annotations

import warnings

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.eligibility.constants import DOCUMENTED_CATEGORIES

warnings.filterwarnings("ignore", category=DeprecationWarning)

COMPLETE_PROFILE = {
    "student_id": "anon-0417",
    "cgpa": 8.42,
    "attendance_excluding_bonus": 88.0,
    "attendance_excluding_bonus_and_duty_leave": 84.0,
    "year_of_study": 3,
    "current_term_number": 6,
    "active_backlogs": 0,
    "has_indiscipline_record": False,
}

MOOC_ACHIEVEMENT = {
    "category": "nptel_mooc",
    "title": "Introduction to Machine Learning",
    "description": "12 week course on supervised learning, model evaluation and clustering",
    "seeks_full_course_equivalence": True,
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def prepare(client: TestClient, **overrides) -> dict:
    """POST /api/prepare with sensible defaults, returning the decoded body."""
    body = {
        "profile": COMPLETE_PROFILE,
        "achievement": MOOC_ACHIEVEMENT,
        "supplied_document_codes": [],
    }
    body.update(overrides)
    response = client.post("/api/prepare", json=body)
    assert response.status_code == 200, response.text
    return response.json()


class TestRoutes:
    def test_health_reports_whether_the_catalogue_is_loaded(self, client: TestClient) -> None:
        body = client.get("/api/health").json()
        assert body["status"] == "ok"
        assert "corpus_is_catalogue" in body
        assert body["course_count"] > 0

    def test_categories_splits_documented_from_pending(self, client: TestClient) -> None:
        body = client.get("/api/categories").json()
        # Derived, not written as a number: Semester Abroad left this set on
        # 26 August when its rules turned out to have no published source, and
        # a hardcoded count would have failed for the wrong reason.
        assert len(body["documented"]) == len(DOCUMENTED_CATEGORIES)
        assert len(body["criteria_pending"]) == 3
        assert "13 categories" in body["note"]

    def test_checklist_returns_documents_for_a_category(self, client: TestClient) -> None:
        body = client.get("/api/checklist/duty_leave").json()
        assert body["label"] == "Duty Leave"
        assert body["documents"]
        assert {"code", "label", "necessity", "provenance"} <= set(body["documents"][0])

    def test_unknown_category_is_a_422_not_a_500(self, client: TestClient) -> None:
        assert client.get("/api/checklist/not_a_category").status_code == 422

    def test_prepare_returns_every_panel_in_one_response(self, client: TestClient) -> None:
        body = prepare(client)
        assert set(body) >= {"eligibility", "packet", "review", "mapping", "disclaimer"}
        assert len(body["eligibility"]) == len(DOCUMENTED_CATEGORIES)


class TestFourStatesSurviveTheBoundary:
    """A blank input must reach the engine, not be rejected at the door."""

    def test_an_empty_profile_is_accepted(self, client: TestClient) -> None:
        body = prepare(client, profile={})
        statuses = {row["status"] for row in body["eligibility"]}
        assert "indeterminate" in statuses
        assert "not_yet_eligible" not in statuses or "eligible" in statuses

    def test_a_blank_cgpa_produces_indeterminate_not_a_refusal(self, client: TestClient) -> None:
        body = prepare(client, profile={k: v for k, v in COMPLETE_PROFILE.items() if k != "cgpa"})
        mooc = next(row for row in body["eligibility"] if row["category"] == "nptel_mooc")
        assert mooc["status"] == "indeterminate"

    def test_out_of_range_values_are_still_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/prepare",
            json={"profile": {"cgpa": 44.0}, "achievement": MOOC_ACHIEVEMENT},
        )
        assert response.status_code == 422

    def test_unknown_field_is_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/prepare",
            json={"profile": {"gpa": 8.0}, "achievement": MOOC_ACHIEVEMENT},
        )
        assert response.status_code == 422


class TestPayloadShape:
    def test_every_category_carries_its_label(self, client: TestClient) -> None:
        body = prepare(client)
        assert all(row["label"] for row in body["eligibility"])

    def test_requirements_carry_their_gating_judgement(self, client: TestClient) -> None:
        body = prepare(client)
        requirements = body["eligibility"][0]["requirements"]
        assert all("gates_eligibility" in requirement for requirement in requirements)

    def test_packet_carries_the_counts_the_meters_read(self, client: TestClient) -> None:
        body = prepare(client)
        packet = body["packet"]
        assert packet["completeness_count"] == len(packet["supplied"])
        assert 0.0 <= packet["completeness_ratio"] <= 1.0

    def test_supplying_documents_moves_them_out_of_missing(self, client: TestClient) -> None:
        documents = client.get("/api/checklist/nptel_mooc").json()["documents"]
        codes = [item["code"] for item in documents]
        body = prepare(client, supplied_document_codes=codes[:2])
        assert body["packet"]["completeness_count"] == 2

    def test_review_worklist_traces_every_item_to_an_origin(self, client: TestClient) -> None:
        body = prepare(client)
        assert all(item["origin"] for item in body["review"]["items"])
        assert body["review"]["needs_a_person"] == len(body["review"]["items"])


class TestMappingGate:
    def test_synthetic_corpus_reports_itself_as_not_reportable(self, client: TestClient) -> None:
        mapping = prepare(client)["mapping"]
        assert mapping["reportable"] is False
        assert any("synthetic" in reason for reason in mapping["blocking_reasons"])

    def test_matches_are_ranked_and_named(self, client: TestClient) -> None:
        matches = prepare(client)["mapping"]["matches"]
        assert [match["rank"] for match in matches] == [1, 2, 3]
        assert all(match["title"] for match in matches)

    def test_an_empty_query_returns_no_matches_rather_than_noise(self, client: TestClient) -> None:
        mapping = prepare(client, achievement={"category": "nptel_mooc"})["mapping"]
        assert mapping["matches"] == []
        assert any("no achievement title" in reason for reason in mapping["blocking_reasons"])

    def test_mapping_can_be_skipped(self, client: TestClient) -> None:
        assert prepare(client, include_mapping=False)["mapping"] is None


class TestHardRules:
    """design rules §2, enforced against the generated API surface."""

    # The portal writes, so "no write verbs" is no longer the right question. What
    # rule 4 forbids is writing to an institutional system, and what rules 1, 3 and
    # 6 require is that a person makes and confirms every move. Those are asserted
    # directly below, and the allowlist keeps a new write route from appearing
    # without someone noticing.

    WRITE_ROUTES = {
        ("post", "/api/session"),
        ("delete", "/api/session"),
        ("post", "/api/extract"),
        # Accepts a photograph and returns a thumbnail data URI. It writes
        # nothing: the image comes back to the browser and is stored only when
        # the student saves the draft it belongs to.
        ("post", "/api/photo"),
        ("post", "/api/nominations"),
        # Holds one already-read page against the student's own nomination so a
        # reviewer can open it in place. It writes to this system's own store and
        # nowhere else, and acceptance purges it (design rules section 5).
        ("post", "/api/nominations/{nomination_id}/evidence"),
        ("put", "/api/nominations/{nomination_id}"),
        ("post", "/api/nominations/{nomination_id}/actions"),
        # Records that a reviewer looked at one check point. It moves nothing and
        # grants nothing - the stage still changes only through /actions, with an
        # explicit confirmation. It is here so the Head of School can read what
        # the Standing Committee already verified rather than verify it again.
        ("put", "/api/nominations/{nomination_id}/checks/{item_code}"),
        ("post", "/api/prepare"),
        # The internal team's benefit catalogue (src/admin/). These write this
        # system's own description of the scheme - what each category offers, and
        # on what criteria - and nothing else. They reach no institutional system
        # (rule 4), they grant no benefit to any student (rule 1), and every one of
        # them requires Role.ADMIN on the route.
        #
        # DELETE retires rather than drops: the row stays readable and restorable,
        # because a nomination submitted against a benefit has to keep resolving
        # after that benefit stops being offered.
        ("post", "/api/admin/benefits"),
        ("put", "/api/admin/benefits/{benefit_id}"),
        ("delete", "/api/admin/benefits/{benefit_id}"),
        ("post", "/api/admin/benefits/{benefit_id}/restore"),
        # Fills empty categories from the criteria this project already
        # transcribes. Idempotent, and it invents nothing: the three categories
        # with no published criteria stay empty.
        ("post", "/api/admin/seed"),
    }

    def test_every_write_route_is_on_this_system_s_own_resources(
        self, client: TestClient
    ) -> None:
        """A new write route has to be added here deliberately, and justified."""
        schema = client.get("/openapi.json").json()
        found = {
            (verb.lower(), path)
            for path, verbs in schema["paths"].items()
            for verb in verbs
            if verb.lower() in {"post", "put", "patch", "delete"}
        }
        assert found == self.WRITE_ROUTES

    def test_no_route_touches_an_institutional_system(self, client: TestClient) -> None:
        """design rules §2, rule 4. Nothing addresses UMS, by name or by shape."""
        schema = client.get("/openapi.json").json()
        blob = " ".join(schema["paths"]).lower()
        assert not any(word in blob for word in ("ums", "erp", "marksheet", "gradebook"))

    def test_no_state_change_happens_without_a_session(self, client: TestClient) -> None:
        """Authorization at the API layer, not only in the UI (design rules §5)."""
        unauthenticated = [
            client.post("/api/nominations", json={"category": "nptel_mooc"}),
            client.put("/api/nominations/whatever", json={"category": "nptel_mooc"}),
            client.post(
                "/api/nominations/whatever/actions",
                json={"action": "approve", "confirm": True},
            ),
            client.get("/api/nominations"),
        ]
        assert [response.status_code for response in unauthenticated] == [401] * 4

    def test_no_move_happens_without_an_explicit_confirmation(
        self, client: TestClient
    ) -> None:
        """design rules §2, rule 6. confirm defaults to false and the route enforces it."""
        token = client.post(
            "/api/session", json={"role": "student", "subject_id": "anon-hardrule"}
        ).json()["token"]
        headers = {"X-Session-Token": token}
        created = client.post(
            "/api/nominations",
            json={"category": "nptel_mooc", "title": "t", "payload": {}},
            headers=headers,
        ).json()

        refused = client.post(
            f"/api/nominations/{created['id']}/actions",
            json={"action": "submit"},
            headers=headers,
        )
        assert refused.status_code == 400
        assert "confirm" in refused.text.lower()

    def test_the_committee_cannot_accept_a_nomination_on_its_own(
        self, client: TestClient
    ) -> None:
        """No transition grants a benefit: acceptance belongs to the Head of School."""
        from src.workflow.models import ALLOWED, Role, Stage

        granting = [
            item
            for item in ALLOWED
            if item.destination is Stage.ACCEPTED and item.role is not Role.HOD
        ]
        assert granting == []

    def test_the_review_payload_carries_no_decision_field(self, client: TestClient) -> None:
        review = prepare(client)["review"]
        keys = set(review) | {key for item in review["items"] for key in item}
        assert not keys & {"decision", "approved", "rejected", "verdict", "outcome"}

    def test_every_response_carries_the_disclaimer(self, client: TestClient) -> None:
        assert "never approves" in prepare(client)["disclaimer"]
        assert "never approves" in client.get("/api/health").json()["disclaimer"]
