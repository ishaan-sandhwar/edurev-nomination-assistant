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
from tests.sealing import student_headers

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
    response = client.post("/api/prepare", headers=student_headers(client), json=body)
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
            headers=student_headers(client),
            json={"profile": {"cgpa": 44.0}, "achievement": MOOC_ACHIEVEMENT},
        )
        assert response.status_code == 422

    def test_unknown_field_is_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/prepare",
            headers=student_headers(client),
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

    def test_packet_carries_what_the_upload_bar_divides_by(self, client: TestClient) -> None:
        """The bar counts files, not every applicable requirement.

        Dividing by everything put a ceiling under 100 % on every category, which
        reads to a student as "you have done nothing" - the discouragement design
        rules §2 rule 7 forbids.
        """
        packet = prepare(client)["packet"]
        assert 0.0 <= packet["upload_ratio"] <= 1.0
        assert len(packet["upload_supplied"]) <= len(packet["upload_required"])
        assert all(item["is_upload"] for item in packet["upload_required"])
        assert all(item["is_supplyable_now"] for item in packet["upload_required"])

    def test_a_stated_requirement_counts_and_is_reported_apart(
        self, client: TestClient
    ) -> None:
        """A student's mark fills the bar; it is never presented as a reading."""
        body = prepare(
            client,
            supplied_document_codes=["ACHIEVEMENT_CERTIFICATE"],
            stated_document_codes=["COURSE_SYLLABUS"],
        )
        packet = body["packet"]
        assert [item["code"] for item in packet["read"]] == ["ACHIEVEMENT_CERTIFICATE"]
        assert [item["code"] for item in packet["stated"]] == ["COURSE_SYLLABUS"]
        assert {item["code"] for item in packet["read"] + packet["stated"]} == {
            item["code"] for item in packet["supplied"]
        }

    def test_the_bar_can_be_filled(self, client: TestClient) -> None:
        """Reachable only because the student can mark what no classifier types."""
        empty = prepare(client)["packet"]
        assert empty["upload_ratio"] == 0.0
        full = prepare(
            client,
            supplied_document_codes=[
                item["code"] for item in empty["upload_required"] if item["is_machine_readable"]
            ],
            stated_document_codes=[
                item["code"]
                for item in empty["upload_required"]
                if not item["is_machine_readable"]
            ],
        )["packet"]
        assert full["upload_ratio"] == 1.0

    def test_an_on_record_value_is_listed_and_stays_out_of_the_bar(
        self, client: TestClient
    ) -> None:
        rpl = {
            "profile": COMPLETE_PROFILE,
            "achievement": {
                "category": "recognition_of_prior_learning",
                "title": "Prior learning in databases",
            },
            "supplied_document_codes": [],
        }
        response = client.post("/api/prepare", headers=student_headers(client), json=rpl)
        assert response.status_code == 200, response.text
        packet = response.json()["packet"]
        outstanding = {item["code"] for item in packet["on_record_outstanding"]}
        assert "CGPA_RECORD" in outstanding
        assert "CGPA_RECORD" not in {item["code"] for item in packet["upload_required"]}

    def test_review_worklist_traces_every_item_to_an_origin(self, client: TestClient) -> None:
        body = prepare(client)
        assert all(item["origin"] for item in body["review"]["items"])
        assert body["review"]["needs_a_person"] == len(body["review"]["items"])


class TestMappingGate:
    def test_an_unreportable_corpus_carries_its_reason_through_the_api(
        self, client: TestClient
    ) -> None:
        """The gate must reach the client saying why, not only that.

        Which reason appears depends on what is on disk: with no catalogue the app
        falls back to the fixture and the reason names it synthetic, while a real
        but undescribed catalogue is blocked for carrying no syllabus text. This
        test used to assert the first of those, which made it pass or fail on the
        presence of a gitignored data file. Both wordings are pinned in
        tests/test_corpus.py, at the layer that produces them; what this test owns
        is the seam - that a closed gate arrives at the client with its reason.
        """
        mapping = prepare(client)["mapping"]
        assert mapping["reportable"] is False
        assert mapping["blocking_reasons"]
        assert all(reason.strip() for reason in mapping["blocking_reasons"])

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
        # The Verify button for a page a draft already holds (6 October 2026). It reads
        # that held page again through every automatic layer, with a badge link if one
        # is given, keeps the issuer page it opened with the draft and replaces the
        # draft's reading - this system's own store only, owner only, draft only. The
        # issuer's site is read, never written to.
        ("post", "/api/nominations/{nomination_id}/evidence/{document_id}/check"),
        ("put", "/api/nominations/{nomination_id}"),
        ("post", "/api/nominations/{nomination_id}/actions"),
        # Records that a reviewer looked at one check point. It moves nothing and
        # grants nothing - the stage still changes only through /actions, with an
        # explicit confirmation. It is here so the Category Incharge can read what
        # the Standing Committee already verified rather than verify it again.
        ("put", "/api/nominations/{nomination_id}/checks/{item_code}"),
        # Records that the student's portal told them a hold's time is up, so the box
        # saying so opens once for each deadline rather than once for each browser or
        # link (23 November 2026). It moves nothing, decides nothing and leaves the
        # nomination's date alone - this system's own store, the owner, an ended hold.
        ("post", "/api/nominations/{nomination_id}/hold-told"),
        ("post", "/api/prepare"),
        # Says which categories a stated standing can apply under, and why not for
        # the rest - the same published criteria /api/prepare reads, asked before a
        # category is chosen. It stores nothing and moves no nomination.
        ("post", "/api/categories/open"),
        # Rewrites one student note into English and hands it back for the
        # student to check. It stores nothing and decides nothing: the reply
        # is a draft the student accepts or edits, and it reaches a reviewer
        # only once it travels with a nomination they confirmed.
        ("post", "/api/note/polish"),
        # Suggests a title and description from what the uploaded files say. It
        # stores nothing and decides nothing: the answer fills two form fields the
        # student edits, and only what they submit reaches a reviewer.
        ("post", "/api/claim/draft"),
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
        # The discovery agent (src/discovery/). A run researches one unknown
        # issuer's verification portal and records what it found in this
        # system's own store as a candidate; it confirms no certificate and
        # touches no institutional system. A review records a person's approval
        # or rejection of that candidate, and refuses without an explicit
        # confirmation (rule 6). Both require Role.ADMIN on the route.
        ("post", "/api/admin/discovery/run"),
        ("post", "/api/admin/discovery/{recipe_id}/review"),
        # Signing in, a student creating their own account, and choosing a password
        # with a one-time setup code. Each checks a password or code against this
        # system's own accounts and opens a session in this system's own store; none
        # talks to UMS, and a password is stored only as a hash (rule 5, as changed
        # on 24 September 2026).
        ("post", "/api/login"),
        ("post", "/api/accounts/register"),
        ("post", "/api/accounts/activate"),
        # A student giving their full name on an account made before it was asked
        # for. Their own account only, in this system's own store; it grants
        # nothing and reaches no institutional system.
        ("post", "/api/account/name"),
        # Sending a nomination on to another Head of Department (5 October 2026): moves
        # who reads it within this system's own store, changes no stage and decides
        # nothing (rule 1); only the Head of Department holding it may, and only with
        # an explicit confirmation (rule 6).
        ("post", "/api/nominations/{nomination_id}/forward"),
        # People and access (src/workflow/accounts.py): the Internal Team adds a
        # person, renames them, resets an account, or disables them. Accounts live
        # in this system's own store, grant no benefit (rule 1), and every route
        # requires Role.ADMIN; the two that end someone's access demand an
        # explicit confirmation (rule 6).
        ("post", "/api/admin/accounts"),
        ("patch", "/api/admin/accounts/{login_id}"),
        ("post", "/api/admin/accounts/{login_id}/code"),
        ("post", "/api/admin/accounts/{login_id}/active"),
        # Routing profiles (src/routing/): a Head of Department's own domains,
        # courses and benefit sentences, or the Internal Team's for them. They
        # decide who reads a nomination first, never what happens to it (rule 1),
        # live in this system's own store, and are audited. The preview reads a
        # sentence and keeps nothing.
        ("put", "/api/hod/profile/domains"),
        ("post", "/api/hod/profile/courses"),
        ("delete", "/api/hod/profile/courses/{code}"),
        ("post", "/api/hod/profile/statements/preview"),
        ("post", "/api/hod/profile/statements"),
        ("delete", "/api/hod/profile/statements/{statement_id}"),
        ("put", "/api/admin/hods/{login_id}/domains"),
        ("post", "/api/admin/hods/{login_id}/courses"),
        ("delete", "/api/admin/hods/{login_id}/courses/{code}"),
        ("post", "/api/admin/hods/{login_id}/statements/preview"),
        ("post", "/api/admin/hods/{login_id}/statements"),
        ("delete", "/api/admin/hods/{login_id}/statements/{statement_id}"),
        # A student's own Head of Department, set by the Internal Team with an
        # explicit confirmation. It routes their administrative documents.
        ("put", "/api/admin/accounts/{login_id}/allocation"),
        # The analytics desks (src/analytics/). Both read and write nothing: the
        # assistant turns a question into a report from fixed lists and holds the
        # file in memory for the desk that asked; the summary writes the reasons
        # out. POST only because a question or a set of filters is a body.
        ("post", "/api/analytics/ask"),
        ("post", "/api/analytics/reasons/summary"),
        # A reviewer's few words written out for them to check. It returns text
        # and changes nothing; the decision is still the action route's, with its
        # confirmation (rule 6).
        ("post", "/api/review/note"),
        # A reviewer forgetting what the note writer kept of how they write - one
        # line, or all of them. Their own lines only, in this system's own database.
        ("delete", "/api/review/note-style/{line_id}"),
        ("delete", "/api/review/note-style"),
    }

    def test_every_write_route_is_on_this_system_s_own_resources(
        self, client: TestClient
    ) -> None:
        """A new write route has to be added here deliberately, and justified."""
        schema = app.openapi()
        found = {
            (verb.lower(), path)
            for path, verbs in schema["paths"].items()
            for verb in verbs
            if verb.lower() in {"post", "put", "patch", "delete"}
        }
        assert found == self.WRITE_ROUTES

    def test_no_route_touches_an_institutional_system(self, client: TestClient) -> None:
        """design rules §2, rule 4. Nothing addresses UMS, by name or by shape."""
        schema = app.openapi()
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
            json={
                "category": "nptel_mooc",
                "title": "t",
                "payload": {},
                "student_note": (
                    "I finished the course in the January 2026 session and scored 78 percent."
                ),
                "student_note_english": (
                    "I finished the course in the January 2026 session and scored 78 percent."
                ),
                "note_confirmed": True,
            },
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
        """No transition grants a benefit: acceptance belongs to the Category Incharge."""
        from src.workflow.models import ALLOWED, Role, Stage

        granting = [
            item
            for item in ALLOWED
            if item.destination is Stage.ACCEPTED and item.role is not Role.INCHARGE
        ]
        assert granting == []

    def test_the_review_payload_carries_no_decision_field(self, client: TestClient) -> None:
        review = prepare(client)["review"]
        keys = set(review) | {key for item in review["items"] for key in item}
        assert not keys & {"decision", "approved", "rejected", "verdict", "outcome"}

    def test_every_response_carries_the_disclaimer(self, client: TestClient) -> None:
        assert "never approves" in prepare(client)["disclaimer"]
        assert "never approves" in client.get("/api/health").json()["disclaimer"]


class TestGradeUpgradationRoutes:
    """The nine tabled achievements reach the browser from the transcription.

    The table lives in matrices.py. Serving it keeps the browser from holding a
    second copy that drifts the first time a row changes - a drift nobody would
    notice until a student was shown a benefit the University does not grant.
    """

    def test_every_tabled_route_is_served(self, client: TestClient) -> None:
        routes = client.get("/api/grade-upgradation/routes").json()["routes"]
        values = {route["value"] for route in routes}
        assert {"patent", "proctored_certification", "hackathon", "certification"} <= values
        assert len(routes) == 9

    def test_each_route_carries_the_levels_the_table_grades(self, client: TestClient) -> None:
        routes = client.get("/api/grade-upgradation/routes").json()["routes"]
        hackathon = next(route for route in routes if route["value"] == "hackathon")
        assert hackathon["levels"]
        assert not any("particip" in level.lower() for level in hackathon["levels"]), (
            "participation has no row; offering it as a level would invent one"
        )

    def test_a_stated_route_returns_the_printed_benefit(self, client: TestClient) -> None:
        body = prepare(
            client,
            achievement={
                "category": "grade_upgradation",
                "grade_up_route": "proctored_certification",
                "grade_up_level": "B+ or above in the mapped course",
                "final_marksheet_issued": False,
            },
        )
        result = next(
            item for item in body["eligibility"] if item["category"] == "grade_upgradation"
        )
        assert any("credits" in benefit for benefit in result["benefits"])

    def test_an_unstated_route_still_evaluates(self, client: TestClient) -> None:
        """The fields are optional. Omitting them returns the general answer."""
        body = prepare(client, achievement={"category": "grade_upgradation"})
        result = next(
            item for item in body["eligibility"] if item["category"] == "grade_upgradation"
        )
        assert result["benefits"]


class TestStudentNote:
    """The note reaches the reviewer through the prepared payload, unchanged."""

    def test_the_note_travels_with_the_evaluation(self, client: TestClient) -> None:
        text = "Ran it in Block 38. Recording https://youtu.be/x, my part at 12:34."
        body = prepare(
            client,
            achievement={"category": "revenue_generation", "student_note": text},
        )
        assert body["note"]["text"] == text
        assert body["note"]["links"][0]["host"] == "youtu.be"
        assert "12:34" in body["note"]["times"]

    def test_no_note_still_returns_the_key(self, client: TestClient) -> None:
        """One shape for the browser to render rather than a branch on presence."""
        body = prepare(client, achievement={"category": "revenue_generation"})
        assert body["note"]["text"] == ""
        assert body["note"]["has_pointers"] is False

    def test_an_over_long_note_is_refused_at_the_edge(self, client: TestClient) -> None:
        response = client.post(
            "/api/prepare",
            headers=student_headers(client),
            json={
                "profile": COMPLETE_PROFILE,
                "achievement": {"category": "revenue_generation", "student_note": "x" * 5000},
                "supplied_document_codes": [],
            },
        )
        assert response.status_code == 422


class TestExtractionCarriesItsChecklistCodes:
    """A read document must say which requirements it answers.

    The browser used to decide this by uppercasing the document type, which meant
    "mooc_certificate" was matched against a requirement called
    ACHIEVEMENT_CERTIFICATE and never met it. Three of ten types lined up by
    accident; the rest, including every MOOC certificate, moved the packet meter
    by nothing. The mapping has one home and it travels with the reading.
    """

    def test_the_map_covers_every_type_the_endpoint_can_return(self) -> None:
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES
        from src.extraction.schema import DocumentType

        for document_type, codes in DOCUMENT_TYPE_TO_CHECKLIST_CODES.items():
            assert isinstance(document_type, DocumentType)
            assert codes, f"{document_type} maps to nothing"

    def test_uppercasing_the_type_would_not_have_worked(self) -> None:
        """The bug, stated as a test so nobody reintroduces the shortcut."""
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES

        wrong = {
            document_type
            for document_type, codes in DOCUMENT_TYPE_TO_CHECKLIST_CODES.items()
            if document_type.value.upper() not in codes
        }
        assert wrong, "if every type now matches its own name, this guard is obsolete"

    def test_every_type_the_classifier_can_emit_has_a_mapping(self) -> None:
        """The reverse direction, which is the one that was missing.

        The test above checks that everything in the map points at a real
        requirement. Nothing checked that everything the classifier can *produce*
        is in the map, and two types were not: PUBLICATION and PATENT. Both are
        trained labels in ``src/models/doctype/dataset.py``, so a granted patent
        was typed correctly and then satisfied nothing - Grade Upgradation went on
        asking for patent proof while holding it. That category could reach 20% of
        its checklist before this, and 60% after.

        The exemptions are named in one place, ``ANSWERS_NO_REQUIREMENT``:
        UNRECOGNISED, where mapping to nothing is what it means, and a payment
        receipt, which no published list asks for.
        """
        from src.extraction.pipeline import (
            ANSWERS_NO_REQUIREMENT,
            DOCUMENT_TYPE_TO_CHECKLIST_CODES,
        )
        from src.extraction.schema import DocumentType

        unmapped = {
            document_type
            for document_type in DocumentType
            if document_type not in ANSWERS_NO_REQUIREMENT
            and document_type not in DOCUMENT_TYPE_TO_CHECKLIST_CODES
        }
        assert not unmapped, (
            f"{sorted(t.value for t in unmapped)} can be returned by the endpoint "
            "and satisfies no requirement, so uploading one moves the meter by nothing"
        )

    def test_an_exempt_type_is_not_also_mapped(self) -> None:
        """Exempt and mapped at once would leave the exemption stating something false."""
        from src.extraction.pipeline import (
            ANSWERS_NO_REQUIREMENT,
            DOCUMENT_TYPE_TO_CHECKLIST_CODES,
        )

        assert not ANSWERS_NO_REQUIREMENT & DOCUMENT_TYPE_TO_CHECKLIST_CODES.keys()

    def test_a_patent_answers_the_patent_requirement(self) -> None:
        """Named separately because this is the pairing Grade Upgradation runs on."""
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES
        from src.extraction.schema import DocumentType

        assert "PATENT_PROOF" in DOCUMENT_TYPE_TO_CHECKLIST_CODES[DocumentType.PATENT]
        assert (
            "PUBLICATION_PROOF"
            in DOCUMENT_TYPE_TO_CHECKLIST_CODES[DocumentType.PUBLICATION]
        )

    def test_every_mapped_code_is_a_real_checklist_entry(self) -> None:
        from src.documents.checklist import CHECKLISTS
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES

        known = {document.code for items in CHECKLISTS.values() for document in items}
        for document_type, codes in DOCUMENT_TYPE_TO_CHECKLIST_CODES.items():
            assert codes <= known, f"{document_type} names a requirement nothing asks for"

    def test_a_mooc_certificate_answers_the_certificate_requirement(
        self, client: TestClient
    ) -> None:
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES
        from src.extraction.schema import DocumentType

        codes = DOCUMENT_TYPE_TO_CHECKLIST_CODES[DocumentType.MOOC_CERTIFICATE]
        body = prepare(
            client,
            achievement={"category": "nptel_mooc"},
            supplied_document_codes=sorted(codes),
        )
        assert body["packet"]["completeness_count"] >= 1


class TestTheCourseList:
    """The corpus, offered to the student so a course is chosen rather than spelled.

    It is a convenience and never a constraint: the list holds whatever has been
    transcribed into `data/processed/courses.json`, and a student whose course is
    missing must still be able to name it. The interface keeps a typed fallback
    for exactly that, so nothing here should ever grow into a validation rule.
    """

    def test_the_list_is_readable(self, client: TestClient) -> None:
        body = client.get("/api/courses").json()
        assert body["courses"], "the corpus should not be empty"
        assert set(body["courses"][0]) == {"code", "title", "credits", "described"}

    def test_courses_come_back_in_code_order(self, client: TestClient) -> None:
        """A dropdown a student scans, so the order has to be predictable."""
        codes = [course["code"] for course in client.get("/api/courses").json()["courses"]]
        assert codes == sorted(codes)

    def test_it_says_whether_a_course_carries_a_syllabus(self, client: TestClient) -> None:
        """`described` is the difference between a real mapping and a title match.

        Every course in the catalogue is currently undescribed, which is why
        Stage C is gated as not reportable. The field exists so the interface can
        say so rather than implying a comparison that did not happen.
        """
        body = client.get("/api/courses").json()
        assert all(isinstance(course["described"], bool) for course in body["courses"])

    def test_reading_the_list_needs_no_session(self, client: TestClient) -> None:
        """It states what the scheme maps against - nothing about any student."""
        assert client.get("/api/courses").status_code == 200


class TestBadgeLinkRelevance:
    """Badge and share links are for digital credentials, never exam or administrative forms."""

    def test_gate_application_forms_and_admit_cards_reject_badge_links(self) -> None:
        from src.api.portal import _accepts_badge_link
        from src.extraction.schema import DocumentType, Extraction, ExtractionRoute
        from src.verification.schema import DocumentVerification, VerificationTier

        ext = Extraction(
            document_id="doc1",
            route=ExtractionRoute.TEXT_LAYER,
            document_type=DocumentType.ADMIT_CARD,
        )
        prov = DocumentVerification(document_id="doc1", tier=VerificationTier.ATTESTED_ONLY)
        assert not _accepts_badge_link(ext, prov)
        assert not _accepts_badge_link(
            ext, prov, text="GATE 2026 Confirmation Page Application Form"
        )

        unrecognised = Extraction(
            document_id="doc2",
            route=ExtractionRoute.TEXT_LAYER,
            document_type=DocumentType.UNRECOGNISED,
        )
        assert not _accepts_badge_link(
            unrecognised, prov, text="GATE 2026 Application Form Graduate Aptitude Test"
        )

    def test_admit_card_answers_the_attendance_benefits_exam_list(self) -> None:
        from src.documents.checklist import CHECKLISTS
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES
        from src.extraction.schema import DocumentType
        from src.schemas import Category

        codes = DOCUMENT_TYPE_TO_CHECKLIST_CODES[DocumentType.ADMIT_CARD]
        attendance = {
            item.code for item in CHECKLISTS[Category.ATTENDANCE_BENEFIT_10_PERCENT]
        }
        assert "ADMIT_CARD" in codes & attendance

    def test_gate_application_form_is_classified_as_an_application_form(self) -> None:
        """It was typed as an admit card until 2026-09-22; it is the registration."""
        from src.extraction.pipeline import classify
        from src.extraction.schema import DocumentType

        text = "GATE 2025 Application Form Confirmation Page Graduate Aptitude Test in Engineering"
        assert classify(text) is DocumentType.APPLICATION_FORM

    def test_an_application_form_rejects_badge_links_too(self) -> None:
        from src.api.portal import _accepts_badge_link
        from src.extraction.schema import DocumentType, Extraction, ExtractionRoute
        from src.verification.schema import DocumentVerification, VerificationTier

        ext = Extraction(
            document_id="doc3",
            route=ExtractionRoute.TEXT_LAYER,
            document_type=DocumentType.APPLICATION_FORM,
        )
        prov = DocumentVerification(document_id="doc3", tier=VerificationTier.ATTESTED_ONLY)
        assert not _accepts_badge_link(ext, prov)

    def test_an_application_form_is_not_the_admit_card_duty_leave_asks_for(self) -> None:
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES
        from src.extraction.schema import DocumentType

        codes = DOCUMENT_TYPE_TO_CHECKLIST_CODES[DocumentType.APPLICATION_FORM]
        # Proof of registering - NPTEL's row, and the Attendance benefit's row for an
        # exam (added 26 September 2026) - and never the admit card.
        assert codes == {"EXAM_REGISTRATION_PROOF", "REGISTRATION_PROOF"}
        assert "ADMIT_CARD" not in codes

    def test_should_discover_ignores_admit_cards_and_administrative_docs(self) -> None:
        from src.discovery.use import should_discover
        from src.extraction.schema import DocumentType, Extraction, ExtractionRoute
        from src.verification.schema import DocumentVerification, VerificationTier

        ext = Extraction(
            document_id="doc1",
            route=ExtractionRoute.TEXT_LAYER,
            document_type=DocumentType.ADMIT_CARD,
        )
        prov = DocumentVerification(document_id="doc1", tier=VerificationTier.ATTESTED_ONLY)
        assert not should_discover(prov, ext)
