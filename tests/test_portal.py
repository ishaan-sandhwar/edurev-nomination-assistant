"""Tests for the two portals and the chain between them.

The claim this file exists to defend is the one the Division's process actually
turns on: **a nomination the Standing Committee returns never reaches the Head of
School.** It is asserted three ways, because one way is not enough for a rule that
would be embarrassing to get wrong - the transition table forbids it, the store's
query does not select it, and the HTTP route answers 404 for it.

``TestVisibility`` covers the rest of §5's access control: a student sees only
their own work, and a reviewer's queue is decided by a SQL query rather than by a
screen choosing not to draw something.

``TestNoAutomaticDecision`` covers §2. Nothing advances on its own, nothing
advances without an explicit confirmation, and no role can grant a benefit that
is not theirs to grant.
"""

from __future__ import annotations

import warnings
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.workflow import identity
from src.workflow.models import (
    ALLOWED,
    Action,
    Role,
    Stage,
    TransitionError,
    available_actions,
    next_stage,
)
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, make_pdf, make_scan
from tests.ready import READY_IDENTITY, ready_to_send
from tests.sealing import sealed_body, student_headers

warnings.filterwarnings("ignore", category=DeprecationWarning)

# What a point settled on the fixture says it was checked against, until the seam
# reads UMS (src/workflow/identity.py, RECORD_SOURCE).
DEMO_RECORD = "a sample record (UMS not connected yet)"

MOOC = {
    "category": "nptel_mooc",
    "title": "Introduction to Machine Learning",
    "payload": {"eligibility": [], "packet": {}},
    "student_note": "I finished the course in the January 2026 session and scored 78 percent.",
    "student_note_english": (
        "I finished the course in the January 2026 session and scored 78 percent."
    ),
    "note_confirmed": True,
    "identity": READY_IDENTITY,
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def sign_in(
    client: TestClient, role: str, subject_id: str, category: str | None = None
) -> dict[str, str]:
    """Open a session and return the header every later call needs.

    A Category Incharge holds one category and the server refuses a session that
    does not name one, so the default is the category this suite nominates under.
    A test that needs a different one says so.
    """
    body: dict[str, str] = {"role": role, "subject_id": subject_id}
    if role == "incharge":
        body["category"] = category or MOOC["category"]
    response = client.post("/api/session", json=body)
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def create(client: TestClient, headers: dict[str, str], **overrides) -> str:
    """Create a draft and return its id."""
    body = sealed_body(client, headers, {**MOOC, **overrides})
    response = client.post("/api/nominations", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def act(
    client: TestClient,
    headers: dict[str, str],
    nomination_id: str,
    action: str,
    reason: str = "",
):
    """Perform one confirmed action. A send first gives the draft a readable page."""
    if action == "submit":
        ready_to_send(client, headers, nomination_id)
    return client.post(
        f"/api/nominations/{nomination_id}/actions",
        json={"action": action, "reason": reason, "confirm": True},
        headers=headers,
    )


class TestTheChain:
    """student -> Standing Committee -> Category Incharge, and the branch that stops."""

    def test_the_happy_path_reaches_the_category_incharge(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-chain-1")
        committee = sign_in(client, "committee", "sc-1")
        incharge = sign_in(client, "incharge", "incharge-1")

        nomination = create(client, student)
        assert act(client, student, nomination, "submit").json()["stage"] == "committee_review"
        assert act(client, committee, nomination, "approve").json()["stage"] == "incharge_review"
        assert act(client, incharge, nomination, "approve").json()["stage"] == "accepted"

    def test_a_returned_nomination_never_enters_an_incharge_queue(
        self, client: TestClient
    ) -> None:
        """The property the whole review chain turns on."""
        student = sign_in(client, "student", "anon-chain-2")
        committee = sign_in(client, "committee", "sc-2")
        incharge = sign_in(client, "incharge", "incharge-2")

        nomination = create(client, student, title="Returned by the committee")
        act(client, student, nomination, "submit")
        returned = act(client, committee, nomination, "return", reason="Stipend proof is missing.")
        assert returned.json()["stage"] == "returned"

        queue = client.get("/api/nominations", headers=incharge).json()["nominations"]
        assert nomination not in [item["id"] for item in queue]

        # Not merely hidden from the list - unreachable by id as well.
        assert client.get(f"/api/nominations/{nomination}", headers=incharge).status_code == 404
        assert act(client, incharge, nomination, "approve").status_code == 404

    def test_no_transition_reaches_the_hod_except_through_the_committee(self) -> None:
        """Asserted on the table itself, so a new route cannot open a side door."""
        into_incharge = [item for item in ALLOWED if item.destination is Stage.INCHARGE_REVIEW]
        assert all(item.source is Stage.COMMITTEE_REVIEW for item in into_incharge)
        assert all(item.role is Role.COMMITTEE for item in into_incharge)

    def test_a_returned_nomination_can_be_reopened_and_resubmitted(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-chain-3")
        committee = sign_in(client, "committee", "sc-3")

        nomination = create(client, student)
        act(client, student, nomination, "submit")
        act(client, committee, nomination, "return", reason="Add the syllabus.")

        assert act(client, student, nomination, "reopen").json()["stage"] == "draft"
        assert act(client, student, nomination, "submit").json()["stage"] == "committee_review"

    def test_returning_without_a_reason_is_refused(self, client: TestClient) -> None:
        """An empty reason leaves the student with nothing to act on."""
        student = sign_in(client, "student", "anon-chain-4")
        committee = sign_in(client, "committee", "sc-4")

        nomination = create(client, student)
        act(client, student, nomination, "submit")

        refused = act(client, committee, nomination, "return", reason="   ")
        assert refused.status_code == 409
        assert "reason" in refused.text.lower()

    def test_the_history_records_who_moved_it(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-chain-5")
        committee = sign_in(client, "committee", "sc-5")

        nomination = create(client, student)
        act(client, student, nomination, "submit")
        act(client, committee, nomination, "return", reason="Bank statement is unreadable.")

        entries = client.get(f"/api/nominations/{nomination}/history", headers=student).json()
        actions = [item["action"] for item in entries["entries"]]
        assert actions == ["submit", "return"]
        assert "Standing Committee" in entries["entries"][1]["actor_label"]


class TestVisibility:
    """Who can see what, decided by the query rather than by the screen."""

    def test_a_student_sees_only_their_own_nominations(self, client: TestClient) -> None:
        mine = sign_in(client, "student", "anon-vis-1")
        theirs = sign_in(client, "student", "anon-vis-2")

        nomination = create(client, mine, title="Mine")
        visible = client.get("/api/nominations", headers=theirs).json()["nominations"]
        assert nomination not in [item["id"] for item in visible]
        assert client.get(f"/api/nominations/{nomination}", headers=theirs).status_code == 404

    def test_a_draft_is_not_in_the_committee_queue(self, client: TestClient) -> None:
        """A draft has not been submitted, so nobody is waiting on it."""
        student = sign_in(client, "student", "anon-vis-3")
        committee = sign_in(client, "committee", "sc-vis")

        nomination = create(client, student, title="Still a draft")
        queue = client.get("/api/nominations", headers=committee).json()["nominations"]
        assert nomination not in [item["id"] for item in queue]

    def test_a_student_cannot_act_on_another_student_s_nomination(
        self, client: TestClient
    ) -> None:
        mine = sign_in(client, "student", "anon-vis-4")
        theirs = sign_in(client, "student", "anon-vis-5")
        nomination = create(client, mine)
        assert act(client, theirs, nomination, "submit").status_code == 404

    def test_a_student_cannot_approve(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-vis-6")
        nomination = create(client, student)
        act(client, student, nomination, "submit")
        refused = act(client, student, nomination, "approve")
        assert refused.status_code == 409

    def test_the_workflow_description_is_not_open_to_students(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-vis-7")
        assert client.get("/api/workflow", headers=student).status_code == 403


class TestNoAutomaticDecision:
    """design rules §2: the system records decisions and never makes one."""

    def test_a_draft_does_not_advance_on_its_own(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-auto-1")
        nomination = create(client, student)
        body = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert body["stage"] == "draft"
        assert body["available_actions"] == ["submit"]

    def test_no_role_can_grant_a_benefit_that_is_not_theirs(self) -> None:
        granting = [item for item in ALLOWED if item.destination is Stage.ACCEPTED]
        assert [item.role for item in granting] == [Role.INCHARGE]

    def test_an_illegal_move_changes_nothing(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-auto-2")
        incharge = sign_in(client, "incharge", "incharge-auto")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        assert act(client, incharge, nomination, "approve").status_code == 404
        after = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert after["stage"] == "committee_review"
        assert len(after["history"]) == 1

    def test_a_settled_nomination_cannot_be_moved_again(self, client: TestClient) -> None:
        with pytest.raises(TransitionError):
            next_stage(Role.INCHARGE, Action.APPROVE, Stage.ACCEPTED)

    def test_available_actions_drive_the_buttons(self) -> None:
        assert available_actions(Role.COMMITTEE, Stage.COMMITTEE_REVIEW) == [
            Action.APPROVE,
            Action.RETURN,
            Action.REJECT,
            Action.HOLD,
        ]
        # A held nomination: the Committee can move the deadline, return or reject
        # it, and the student can send it back - never the Incharge.
        assert available_actions(Role.COMMITTEE, Stage.ON_HOLD) == [
            Action.EXTEND,
            Action.RETURN,
            Action.REJECT,
        ]
        assert available_actions(Role.STUDENT, Stage.ON_HOLD) == [Action.SUBMIT]
        assert available_actions(Role.INCHARGE, Stage.ON_HOLD) == []
        assert Action.HOLD not in available_actions(Role.INCHARGE, Stage.INCHARGE_REVIEW)
        assert available_actions(Role.INCHARGE, Stage.COMMITTEE_REVIEW) == []
        assert available_actions(Role.STUDENT, Stage.INCHARGE_REVIEW) == []

    def test_a_rejected_nomination_has_nowhere_left_to_go(self) -> None:
        """The whole difference from a return: no route back into DRAFT."""
        for role in Role:
            assert available_actions(role, Stage.REJECTED) == []


class TestSessions:
    """The session carries a role and nothing that could be a credential."""

    def test_opening_a_session_takes_no_password(self, client: TestClient) -> None:
        """The exact field list, so a credential cannot be added without this failing.

        Pinned rather than merely scanned for the word "password": the guarantee
        in design rules §2, rule 5 is that there is nowhere to type a University
        credential, and a field named anything at all could become that. Adding a
        field to the session is allowed - ``category`` is one - but it has to be
        done deliberately, with this line changed to say so.
        """
        schema = app.openapi()
        body = schema["components"]["schemas"]["SessionRequest"]["properties"]
        assert set(body) == {"role", "subject_id", "category"}

    def test_the_session_note_disclaims_being_a_university_login(
        self, client: TestClient
    ) -> None:
        note = client.post(
            "/api/session", json={"role": "student", "subject_id": "anon-sess"}
        ).json()["note"]
        assert "not a University login" in note

    def test_a_closed_session_stops_working(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-sess-2")
        assert client.delete("/api/session", headers=headers).status_code == 204
        assert client.get("/api/nominations", headers=headers).status_code == 401

    def test_an_unknown_token_is_refused(self, client: TestClient) -> None:
        headers = {"X-Session-Token": "not-a-real-token"}
        assert client.get("/api/nominations", headers=headers).status_code == 401


class TestEditingRules:
    """A nomination under review is not editable, which is why reopen exists."""

    def test_a_draft_can_be_edited(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-edit-1")
        nomination = create(client, student)
        updated = client.put(
            f"/api/nominations/{nomination}",
            json=sealed_body(client, student, {**MOOC, "title": "Edited"}),
            headers=student,
        )
        assert updated.status_code == 200
        assert updated.json()["title"] == "Edited"

    def test_a_submitted_nomination_cannot_be_edited(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-edit-2")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        refused = client.put(
            f"/api/nominations/{nomination}",
            json=sealed_body(client, student, {**MOOC, "title": "Sneaky edit"}),
            headers=student,
        )
        assert refused.status_code == 409
        assert "reviewer" in refused.text.lower()


class TestEvidenceUpload:
    """Uploading a document, and every key the browser reads off the reply.

    The route once referenced an attribute the Extraction dataclass does not have
    and the suite did not notice, because nothing posted a file. Asserting the
    shape - not just the status - is what makes a rename fail here instead.
    """

    CONTRACT = {
        "document_id",
        "source_label",
        "route",
        "document_type",
        # Which checklist requirements this file answers. Decided by the server
        # because the browser's guess - uppercase the document type - matched
        # three of ten and left the packet meter dead for the rest.
        "checklist_codes",
        "fields",
        "flags",
        "tokens_used",
        "usable",
        "needs_review",
        "verification",
        "suggested_categories",
        # Deep Document Intelligence: what the document is, what the credential on
        # it is worth, and the category the form opens in (src/research).
        "research",
        # The course, issuer and date an issuer signed into the page's QR code,
        # where the signature checked. Null for every document without one, which
        # is nearly all of them - it is served so the claim drafter can be handed
        # it, because a certificate that prints no issuer name gives the drafter
        # nothing to work with otherwise.
        "signed_record",
        "dossier",
        "visual_assets",
        "note",
        # This server's seal on the reading, checked when the draft carrying it is
        # saved, so a reviewer reads what was read here (src/api/integrity.py).
        "seal",
    }

    def test_a_digital_pdf_is_read_and_costs_nothing(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-upload-1")
        response = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body = response.json()

        assert set(body) == self.CONTRACT
        assert body["tokens_used"] == 0, "a PDF with a text layer must not reach a model"
        assert body["route"] in {"cache", "registry", "text_layer"}
        assert body["fields"], "nothing was read from a clean certificate"

        # Provenance travels with the upload rather than being fetched separately:
        # the reviewer's first question about a certificate is where to check it.
        provenance = body["verification"]
        assert provenance["document_id"] == body["document_id"]
        assert provenance["badge"]
        assert provenance["issuer"] == "NPTEL"
        assert provenance["link"]["url"].startswith("https://")

        # The scan answers the student's first question before they ask it. The
        # ranking comes from the research layer now, which knows NPTEL from the
        # researched catalogue - still NPTEL/MOOC first, with its reason cited.
        suggested = body["suggested_categories"]
        assert suggested["method"] == "research"
        assert suggested["is_confident"], "a recognised certificate should lead firmly"
        assert suggested["suggestions"][0]["category"] == "nptel_mooc"
        assert suggested["suggestions"][0]["label"] == "NPTEL / Proctored MOOC"
        why = suggested["suggestions"][0]["why"]
        assert "NPTEL" in why and "criteria.md" not in why

        # And the finding preselects the same category, with the fee NPTEL itself
        # publishes and the page it was read from.
        research = body["research"]
        assert research["pick"]["category"] == "nptel_mooc"
        assert research["kind"] == "university_mooc"
        fee = next(fact for fact in research["facts"] if fact["label"] == "Exam fee")
        assert fee["source"] == "catalogue"
        assert fee["link"] == "https://nptel.ac.in/aboutus"

    def test_research_is_asked_again_only_by_the_student_who_uploaded(
        self, client: TestClient
    ) -> None:
        """The portal polls /api/research while a lookup runs; another student finds nothing."""
        headers = sign_in(client, "student", "anon-upload-9")
        body = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        ).json()
        again = client.get(f"/api/research/{body['document_id']}", headers=headers)
        assert again.status_code == 200, again.text
        assert again.json()["research"]["pick"]["category"] == "nptel_mooc"

        stranger = sign_in(client, "student", "anon-upload-10")
        refused = client.get(f"/api/research/{body['document_id']}", headers=stranger)
        assert refused.status_code == 404

    def test_a_suggestion_never_closes_a_category(self, client: TestClient) -> None:
        """design rules section 2, rule 7, asserted where the browser reads it."""
        headers = sign_in(client, "student", "anon-upload-4")
        response = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        )
        suggested = response.json()["suggested_categories"]
        assert "excluded" not in suggested
        spoken = " ".join(
            [*(suggested["notes"]), *(item["why"] for item in suggested["suggestions"])]
        ).lower()
        for phrase in ("not eligible", "cannot apply", "ineligible", "not available"):
            assert phrase not in spoken

    def test_provenance_never_claims_a_document_is_genuine(self, client: TestClient) -> None:
        """design rules section 2, rule 2, asserted at the boundary the browser reads."""
        headers = sign_in(client, "student", "anon-upload-3")
        response = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        )
        provenance = response.json()["verification"]
        spoken = " ".join([provenance["badge"], *provenance["lines"]]).lower()
        for word in ("fake", "forged", "fraudulent", "genuine", "authentic"):
            assert word not in spoken, f"verdict language reached the browser: {word}"

    def test_an_unreadable_scan_is_an_outcome_not_an_error(self, client: TestClient) -> None:
        """"This one needs a person" is something the interface has to render."""
        headers = sign_in(client, "student", "anon-upload-2")
        response = client.post(
            "/api/extract",
            files={"file": ("scan.pdf", make_scan(), "application/pdf")},
            headers=headers,
        )
        assert response.status_code == 200
        assert set(response.json()) == self.CONTRACT

    def test_a_file_that_is_not_what_it_claims_is_refused(self, client: TestClient) -> None:
        """Signature, not extension (design rules §5)."""
        headers = sign_in(client, "student", "anon-upload-3")
        body = client.post(
            "/api/extract",
            files={"file": ("evil.pdf", b"MZ\x90 this is not a PDF", "application/pdf")},
            headers=headers,
        ).json()
        assert body["route"] == "failed"
        assert any(flag["code"] == "UPLOAD_REJECTED" for flag in body["flags"])

    def test_uploading_needs_a_student_session(self, client: TestClient) -> None:
        anonymous = client.post(
            "/api/extract", files={"file": ("a.pdf", make_pdf(["x"]), "application/pdf")}
        )
        assert anonymous.status_code == 401

        reviewer = sign_in(client, "committee", "sc-upload")
        refused = client.post(
            "/api/extract",
            files={"file": ("a.pdf", make_pdf(["x"]), "application/pdf")},
            headers=reviewer,
        )
        assert refused.status_code == 403

    def test_no_extracted_value_or_flag_reaches_a_verdict(self, client: TestClient) -> None:
        """design rules §2, rule 2: report what is printed, never a verdict.

        Scoped to the values and the flags. The note is excluded deliberately - it
        contains "genuine" because it is the sentence saying nothing here judges
        whether a document is, and that sentence is asserted below for its
        presence rather than searched for forbidden words.
        """
        headers = sign_in(client, "student", "anon-upload-4")
        body = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        ).json()

        spoken = " ".join(
            [
                *(str(field["value"]) for field in body["fields"]),
                *(flag["message"] for flag in body["flags"]),
                body["document_type"],
                body["route"],
            ]
        ).lower()

        for word in ("fake", "fraudulent", "forged", "authentic", "genuine", "verified"):
            assert word not in spoken, f"{word!r} in: {spoken}"

    def test_the_reply_says_plainly_that_it_judges_nothing(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-upload-5")
        note = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        ).json()["note"]
        assert "nothing here judges" in note.lower()
        assert "decides anything" in note.lower()


class TestVerificationChecks:
    """A reviewer's ticks: what they record, and what they must never do.

    The risk this class exists to pin down is that a checklist starts looking like
    an approval. It is not one. Ticking every point on a nomination leaves it
    exactly where it was, and the only thing that moves it is an action with an
    explicit confirmation (design rules §2, rules 1 and 6).
    """

    def points_for(self, client: TestClient, headers: dict[str, str], nomination: str):
        return client.get(f"/api/nominations/{nomination}", headers=headers).json()[
            "verification_points"
        ]

    def test_the_points_are_the_figures_the_claim_rests_on(self, client: TestClient) -> None:
        """RPL turns on the academic record, so the CGPA is what a reviewer confirms."""
        prepared = client.post(
            "/api/prepare",
            headers=student_headers(client),
            json={
                "profile": {"cgpa": 8.42, "year_of_study": 3, "current_term_number": 6},
                "achievement": {
                    "category": "recognition_of_prior_learning",
                    "title": "Oracle Certified Foundations Associate",
                    "rests_on_academic_record": True,
                },
            },
        ).json()
        labels = [point["label"] for point in prepared["verification_points"]]
        assert any("CGPA" in label for label in labels), labels
        # Short enough to work down at a desk. The long-form list is still
        # available as `review`; this one is the tickable column.
        assert len(labels) <= 6, labels

    def test_a_document_the_student_has_not_attached_is_not_a_check_point(
        self, client: TestClient
    ) -> None:
        """Whether a certificate is attached is completeness, not verification.

        The packet meter answers it, and putting it here would fill a reviewer's
        column with rows that are the student's to act on rather than theirs.
        """
        prepared = client.post(
            "/api/prepare",
            headers=student_headers(client),
            json={"achievement": {"category": "nptel_mooc", "title": "ML"}},
        ).json()
        labels = " ".join(p["label"] for p in prepared["verification_points"]).lower()
        assert "is not in the packet" not in labels

    def test_ticking_every_point_moves_nothing(self, client: TestClient) -> None:
        """The claim this whole class exists to defend."""
        student = sign_in(client, "student", "check-student")
        committee = sign_in(client, "committee", "check-sc")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        before = client.get(f"/api/nominations/{nomination}", headers=committee).json()
        for point in before["verification_points"]:
            response = client.put(
                f"/api/nominations/{nomination}/checks/{point['code']}",
                headers=committee,
                json={"checked": True},
            )
            assert response.status_code == 200, response.text

        after = client.get(f"/api/nominations/{nomination}", headers=committee).json()
        assert after["stage"] == before["stage"] == "committee_review"
        assert after["available_actions"] == before["available_actions"]

    def test_a_student_cannot_tick_their_own_claim(self, client: TestClient) -> None:
        student = sign_in(client, "student", "check-student-2")
        nomination = create(client, student)
        act(client, student, nomination, "submit")
        response = client.put(
            f"/api/nominations/{nomination}/checks/identity:full_name",
            headers=student,
            json={"checked": True},
        )
        assert response.status_code == 403, response.text

    def test_the_category_incharge_reads_what_the_committee_confirmed(
        self, client: TestClient
    ) -> None:
        """The reason these are stored at all: the second reviewer does not repeat the first."""
        student = sign_in(client, "student", "check-student-3")
        committee = sign_in(client, "committee", "check-sc")
        incharge = sign_in(client, "incharge", "check-incharge")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        client.put(
            f"/api/nominations/{nomination}/checks/identity:full_name",
            headers=committee,
            json={"checked": True},
        )
        act(client, committee, nomination, "approve")

        checks = client.get(f"/api/nominations/{nomination}", headers=incharge).json()["checks"]
        assert checks["identity:full_name"]["role"] == "committee"
        assert checks["identity:full_name"]["role_label"] == "Standing Committee"

    def test_ticking_twice_records_one_confirmation(self, client: TestClient) -> None:
        """"Has this been looked at" is the question, not "how many times"."""
        student = sign_in(client, "student", "check-student-4")
        committee = sign_in(client, "committee", "check-sc")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        code = "identity:full_name"
        first = client.put(
            f"/api/nominations/{nomination}/checks/{code}",
            headers=committee,
            json={"checked": True},
        ).json()["checks"][code]["at"]
        second = client.put(
            f"/api/nominations/{nomination}/checks/{code}",
            headers=committee,
            json={"checked": True},
        ).json()["checks"][code]["at"]
        assert first == second

    def test_a_tick_can_be_cleared(self, client: TestClient) -> None:
        student = sign_in(client, "student", "check-student-5")
        committee = sign_in(client, "committee", "check-sc")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        code = "identity:full_name"
        client.put(
            f"/api/nominations/{nomination}/checks/{code}",
            headers=committee,
            json={"checked": True},
        )
        cleared = client.put(
            f"/api/nominations/{nomination}/checks/{code}",
            headers=committee,
            json={"checked": False},
        ).json()["checks"]
        assert code not in cleared

    def test_a_settled_nomination_cannot_be_ticked(self, client: TestClient) -> None:
        """Once accepted, the checks are part of the record rather than a worksheet."""
        student = sign_in(client, "student", "check-student-6")
        committee = sign_in(client, "committee", "check-sc")
        incharge = sign_in(client, "incharge", "check-incharge")
        nomination = create(client, student)
        act(client, student, nomination, "submit")
        act(client, committee, nomination, "approve")
        act(client, incharge, nomination, "approve")

        response = client.put(
            f"/api/nominations/{nomination}/checks/identity:full_name",
            headers=incharge,
            json={"checked": True},
        )
        assert response.status_code == 409, response.text


class TestReadDocumentsMoveTheMeter:
    """A certificate that was read must answer a requirement, end to end.

    This is the seam the packet meter depends on and the one that was broken: the
    browser derived requirement codes by uppercasing the document type, so a read
    NPTEL certificate answered nothing and the meter sat at zero however many
    files were attached.
    """

    def test_a_read_certificate_names_the_requirement_it_answers(
        self, client: TestClient
    ) -> None:
        headers = sign_in(client, "student", "anon-meter-1")
        body = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        ).json()
        assert body["document_type"] == "mooc_certificate"
        assert "ACHIEVEMENT_CERTIFICATE" in body["checklist_codes"]

    def test_those_codes_move_the_packet(self, client: TestClient) -> None:
        headers = sign_in(client, "student", "anon-meter-2")
        read = client.post(
            "/api/extract",
            files={"file": ("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=headers,
        ).json()

        prepared = client.post(
            "/api/prepare",
            headers=student_headers(client),
            json={
                "profile": {"cgpa": 8.4},
                "achievement": {"category": "nptel_mooc"},
                "supplied_document_codes": read["checklist_codes"],
            },
        ).json()
        assert prepared["packet"]["completeness_count"] >= 1
        assert prepared["packet"]["completeness_ratio"] > 0

    def test_an_unreadable_file_answers_nothing(self, client: TestClient) -> None:
        """No type, no requirement. Silence rather than a guess."""
        headers = sign_in(client, "student", "anon-meter-3")
        body = client.post(
            "/api/extract",
            files={"file": ("scan.pdf", make_scan(), "application/pdf")},
            headers=headers,
        ).json()
        if body["document_type"] == "unrecognised":
            assert body["checklist_codes"] == []


class TestRejection:
    """A rejection is a person's decision that this system records.

    design rules section 2, rule 1 forbids the *system* deciding, not the
    committee. What the system owes is that the decision is a human's, that it
    carries a reason, and that nothing about it is reversible by accident.

    The difference from a return is the only thing that justifies both existing:
    a return leaves the way back into DRAFT open, and a rejection does not.
    """

    def test_the_committee_can_reject_with_a_reason(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-reject-1")
        committee = sign_in(client, "committee", "sc-reject-1")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        response = act(client, committee, nomination, "reject", reason="No proof of payment.")
        assert response.status_code == 200
        after = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert after["stage"] == "rejected"

    def test_a_rejection_without_a_reason_is_refused(self, client: TestClient) -> None:
        """A student told only the outcome has been told nothing they can act on."""
        student = sign_in(client, "student", "anon-reject-2")
        committee = sign_in(client, "committee", "sc-reject-2")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        refused = act(client, committee, nomination, "reject", reason="   ")
        assert refused.status_code == 409
        after = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert after["stage"] == "committee_review", "a refused move must not have moved it"

    def test_a_student_cannot_reopen_a_rejection(self, client: TestClient) -> None:
        """This is the whole difference from a return."""
        student = sign_in(client, "student", "anon-reject-3")
        committee = sign_in(client, "committee", "sc-reject-3")
        nomination = create(client, student)
        act(client, student, nomination, "submit")
        act(client, committee, nomination, "reject", reason="Not a qualifying activity.")

        assert act(client, student, nomination, "reopen").status_code == 409
        after = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert after["stage"] == "rejected"
        assert after["available_actions"] == []

    def test_a_student_cannot_reject_their_own_nomination(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-reject-4")
        nomination = create(client, student)
        act(client, student, nomination, "submit")

        assert act(client, student, nomination, "reject", reason="x").status_code == 409

    def test_the_reason_is_kept_in_the_history(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-reject-5")
        committee = sign_in(client, "committee", "sc-reject-5")
        nomination = create(client, student)
        act(client, student, nomination, "submit")
        act(client, committee, nomination, "reject", reason="The stipend is not evidenced.")

        history = client.get(f"/api/nominations/{nomination}", headers=student).json()["history"]
        assert any("stipend is not evidenced" in str(entry) for entry in history)


class TestAutomaticVerificationAgainstRecord:
    """Institutional standing points are settled automatically when on record."""

    def test_all_standing_criteria_settled_for_student_on_record(
        self, client: TestClient
    ) -> None:
        """Identity, CGPA, attendance, senior year, and conduct are auto-settled for Ishaan."""
        student = sign_in(client, "student", "anon-0417")
        committee = sign_in(client, "committee", "sc-auto-1")
        body = {
            "category": "attendance_benefit_10_percent",
            "title": "10% Attendance Benefit Application",
            "identity": {
                "full_name": "Ishaan Sandhwar",
                "registration_number": "12416912",
                "programme": "B.Tech CSE (AI & ML)",
            },
            "payload": {
                "claimed_category": "attendance_benefit_10_percent",
                "standing": {
                    "cgpa": 7.6,
                    "year_of_study": 3,
                    "attendance_excluding_bonus": 78.0,
                    "attendance_excluding_bonus_and_duty_leave": 72.0,
                    "programme_duration_years": 4,
                    "has_indiscipline_record": False,
                },
                "verification_points": [
                    {
                        "code": "record:CGPA_MIN",
                        "label": "CGPA of at least 7.5",
                        "against": "UMS",
                        "value": "7.6",
                    },
                    {
                        "code": "record:ATTENDANCE_FLOOR",
                        "label": "Attendance of at least 65% (excluding bonus)",
                        "against": "UMS",
                        "value": "78.0%",
                    },
                    {
                        "code": "record:SENIOR_YEAR_ONLY",
                        "label": "Pre-final or final year of study",
                        "against": "UMS",
                        "value": "yr 3",
                    },
                    {
                        "code": "record:NO_INDISCIPLINE",
                        "label": "No indiscipline record",
                        "against": "UMS",
                        "value": "none",
                    },
                ],
            },
            "student_note": "Requesting attendance benefit based on GATE.",
            "student_note_english": "Requesting attendance benefit based on GATE.",
            "note_confirmed": True,
        }
        nom_id = create(client, student, **body)
        act(client, student, nom_id, "submit")

        nom = client.get(f"/api/nominations/{nom_id}", headers=committee).json()
        points = nom["verification_points"]
        by_code = {p["code"]: p for p in points}

        # Identity points
        assert by_code["identity:registration_number"]["settled_by"] == DEMO_RECORD
        assert by_code["identity:registration_number"]["settled_value"] == "12416912"
        assert by_code["identity:full_name"]["settled_by"] == DEMO_RECORD
        assert by_code["identity:full_name"]["settled_value"] == "Ishaan Sandhwar"

        # Academic standing checks
        assert by_code["record:CGPA_MIN"]["settled_by"] == DEMO_RECORD
        assert by_code["record:CGPA_MIN"]["settled_value"] == "7.6"

        assert by_code["record:ATTENDANCE_FLOOR"]["settled_by"] == DEMO_RECORD
        assert by_code["record:ATTENDANCE_FLOOR"]["settled_value"] == "78.0%"

        assert by_code["record:SENIOR_YEAR_ONLY"]["settled_by"] == DEMO_RECORD
        assert by_code["record:SENIOR_YEAR_ONLY"]["settled_value"] == "yr 3"

        assert by_code["record:NO_INDISCIPLINE"]["settled_by"] == DEMO_RECORD
        assert by_code["record:NO_INDISCIPLINE"]["settled_value"] == "none"

        # All 6 points are automatically settled with no checkboxes needed
        assert all(p.get("settled_by") == DEMO_RECORD for p in points)
        assert nom["record_match"]["record_source"] == "demo"

    def test_the_labels_follow_the_record_source(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Flip the one constant at the seam and every label names UMS - no screen edited."""
        monkeypatch.setattr(identity, "RECORD_SOURCE", identity.RECORD_SOURCE_UMS)
        student = sign_in(client, "student", "anon-0417")
        committee = sign_in(client, "committee", "sc-auto-3")
        nom_id = create(
            client,
            student,
            identity={
                "full_name": "Ishaan Sandhwar",
                "registration_number": "12416912",
                "programme": "B.Tech CSE (AI & ML)",
            },
        )
        act(client, student, nom_id, "submit")

        nom = client.get(f"/api/nominations/{nom_id}", headers=committee).json()
        assert nom["record_match"]["record_source"] == "ums"
        by_code = {p["code"]: p for p in nom["verification_points"]}
        assert by_code["identity:full_name"]["settled_by"] == "the UMS record"

    def test_the_record_photo_comes_through_the_seam(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The record's photograph reaches the reviewer by the seam, and only from it.

        Empty for every fixture - no file in the repository carries a face - and
        whatever the seam returns once it reads UMS (his ask, 6 October 2026).
        """
        student = sign_in(client, "student", "anon-0417")
        committee = sign_in(client, "committee", "sc-auto-4")
        nom_id = create(
            client,
            student,
            identity={"full_name": "Ishaan Sandhwar", "registration_number": "12416912"},
        )
        act(client, student, nom_id, "submit")
        served = f"/api/nominations/{nom_id}"

        assert client.get(served, headers=committee).json()["record_match"]["photo"] == ""

        on_record = identity.example_for("anon-0417")
        face = "data:image/jpeg;base64,/9j/4AAQSkZJRg=="
        monkeypatch.setattr(identity, "example_for", lambda subject: replace(on_record, photo=face))
        assert client.get(served, headers=committee).json()["record_match"]["photo"] == face

    def test_unregistered_student_leaves_manual_checkboxes(
        self, client: TestClient
    ) -> None:
        """When no UMS record exists, checkpoints remain unsettled for reviewer manual lookup."""
        student = sign_in(client, "student", "anon-unrecorded-999")
        committee = sign_in(client, "committee", "sc-auto-2")
        body = {
            "category": "attendance_benefit_10_percent",
            "title": "10% Attendance Benefit Application",
            "payload": {
                "claimed_category": "attendance_benefit_10_percent",
                "standing": {
                    "cgpa": 8.0,
                    "year_of_study": 3,
                    "attendance_excluding_bonus": 80.0,
                    "programme_duration_years": 4,
                    "has_indiscipline_record": False,
                },
                "verification_points": [
                    {
                        "code": "record:ATTENDANCE_FLOOR",
                        "label": "Attendance of at least 65% (excluding bonus)",
                        "against": "UMS",
                        "value": "80.0%",
                    },
                ],
            },
            "student_note": "Requesting benefit.",
            "student_note_english": "Requesting benefit.",
            "note_confirmed": True,
        }
        nom_id = create(client, student, **body)
        act(client, student, nom_id, "submit")

        nom = client.get(f"/api/nominations/{nom_id}", headers=committee).json()
        points = nom["verification_points"]
        att_point = next(p for p in points if p["code"] == "record:ATTENDANCE_FLOOR")
        assert "settled_by" not in att_point or att_point["settled_by"] is None

