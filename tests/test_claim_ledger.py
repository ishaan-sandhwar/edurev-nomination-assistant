"""The record of what a document has already been claimed for.

``docs/data_gaps.md`` §7 is the whole of the case for this. The published criteria
do not say whether one achievement may support more than one benefit, and the
account that prompted it is first-hand: the same certificate went into two
nominations and both were approved. Two different questions were tangled together
there, and only one of them is a software question.

*May an achievement back two benefits?* Policy. Unanswered. Not settled here.

*Was the committee told there was a first?* Record. Answerable. Answered here.

So every test in this file checks that an earlier claim is **reported**, and
``TestItNeverIssuesAVerdict`` checks that it is never **ruled on** - the guide is
silent, and the project notes §4 forbids inventing the rule that would fill the silence.

The property that makes the whole thing work is in ``TestTheRecordSurvivesTheDecision``.
Evidence is purged the moment a nomination settles (design rules §5), which is
correct and is also what leaves an *approved* prior claim with nothing to match
against - and the approved one is the only case that matters. The ledger holds a
hash and never a page, so retention is untouched and the record still exists.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.workflow.ledger import MIN_CREDENTIAL_LENGTH, normalise_credential
from src.workflow.store import get_store
from tests.pdf_builder import make_pdf
from tests.test_portal import create, sign_in

# Words that would turn a record into a judgement. None of them may appear in
# anything this feature sends to a screen (design rules §2, rules 2 and 7).
FORBIDDEN = (
    "duplicate",
    "fraud",
    "fraudulent",
    "fake",
    "forged",
    "misuse",
    "abuse",
    "cheat",
    "disallowed",
    "not permitted",
    "violation",
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def certificate(tag: str, extra: str = "") -> bytes:
    """An NPTEL certificate unique to one test.

    The ledger is global on purpose, so two tests sharing a fixture would see each
    other's rows. ``tag`` goes into the roll number, which is what Stage A lifts as
    the credential identifier; ``extra`` changes the bytes without changing it,
    which is how a re-exported file is simulated.
    """
    lines = [
        "NPTEL Online Certification",
        "Indian Institute of Technology Madras",
        "This certificate is awarded to",
        "Student Name",
        "for successfully completing the course",
        "Introduction to Machine Learning",
        "with a consolidated score of 78 %",
        "12 week course  Jan-Apr 2026",
        f"Roll No: NPTEL26CS41S{tag}",
    ]
    if extra:
        lines.append(extra)
    return make_pdf(lines)


def attach(client: TestClient, headers: dict[str, str], nomination_id: str, body: bytes):
    """Attach one document to a nomination."""
    return client.post(
        f"/api/nominations/{nomination_id}/evidence",
        files={"file": ("nptel.pdf", body, "application/pdf")},
        headers=headers,
    )


def act(
    client: TestClient,
    headers: dict[str, str],
    nomination_id: str,
    action: str,
    reason: str = "",
    reuse_note: str = "",
):
    """Move a nomination one stage."""
    return client.post(
        f"/api/nominations/{nomination_id}/actions",
        json={
            "action": action,
            "confirm": True,
            "reason": reason,
            "reuse_note": reuse_note,
        },
        headers=headers,
    )


def prior_claims(client: TestClient, headers: dict[str, str], nomination_id: str) -> dict:
    """The prior-use report a reviewer of this nomination is shown."""
    response = client.get(f"/api/nominations/{nomination_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["prior_claims"]


def submitted_with(
    client: TestClient,
    headers: dict[str, str],
    body: bytes,
    reuse_note: str = "",
    **overrides,
) -> str:
    """A nomination carrying one document, already with the Committee.

    ``reuse_note`` is needed when the document already backed an accepted
    nomination - the portal refuses that submission until the student says why
    (``REUSE_MUST_BE_DECLARED``).
    """
    nomination_id = create(client, headers, **overrides)
    assert attach(client, headers, nomination_id, body).status_code == 201
    moved = act(client, headers, nomination_id, "submit", reuse_note=reuse_note)
    assert moved.status_code == 200, moved.text
    return nomination_id


class TestADraftIsNotAClaim:
    """Nothing is recorded until a person submits (design rules §2, rule 3)."""

    def test_a_document_on_an_unsubmitted_draft_is_not_in_the_ledger(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-cl-draft")
        pages = certificate("110000001")

        held_back = create(client, student)
        assert attach(client, student, held_back, pages).status_code == 201

        later = submitted_with(client, student, pages)
        report = prior_claims(client, student, later)
        assert report["documents"][0]["has_prior_use"] is False
        assert report["documents"][0]["uses"] == []

    def test_submitting_the_draft_then_records_it(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-draft2")
        pages = certificate("110000002")

        first = create(client, student)
        attach(client, student, first, pages)
        second = submitted_with(client, student, pages)

        assert prior_claims(client, student, second)["documents"][0]["uses"] == []
        act(client, student, first, "submit")
        assert len(prior_claims(client, student, second)["documents"][0]["uses"]) == 1


class TestAnEarlierClaimIsReported:
    """The second nomination is told there was a first."""

    def test_the_same_file_in_two_nominations_is_found(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-1")
        pages = certificate("120000001")

        first = submitted_with(client, student, pages)
        second = submitted_with(client, student, pages)

        document = prior_claims(client, student, second)["documents"][0]
        assert document["has_prior_use"] is True
        assert len(document["uses"]) == 1
        use = document["uses"][0]
        assert use["nomination_id"] == first
        assert use["matched_on"] == "content_hash"
        assert use["same_student"] is True

    def test_a_nomination_is_never_a_prior_use_of_itself(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-2")
        only = submitted_with(client, student, certificate("120000002"))

        document = prior_claims(client, student, only)["documents"][0]
        assert document["has_prior_use"] is False
        assert "No earlier nomination" in document["headline"]

    def test_the_student_is_told_at_the_moment_they_attach(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-3")
        pages = certificate("120000003")
        submitted_with(client, student, pages)

        second = create(client, student)
        body = attach(client, student, second, pages).json()
        assert body["prior_claims"]["count"] == 1
        assert body["prior_claims"]["uses"]["has_prior_use"] is True

    def test_documents_with_a_prior_use_are_listed_first(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-4")
        reused = certificate("120000004")
        fresh = certificate("120000005")
        submitted_with(client, student, reused)

        second = create(client, student)
        attach(client, student, second, fresh)
        attach(client, student, second, reused)
        act(client, student, second, "submit")

        listed = prior_claims(client, student, second)["documents"]
        assert [item["has_prior_use"] for item in listed] == [True, False]


class TestTheRecordSurvivesTheDecision:
    """The approved prior claim is the only one that matters, and it is the one
    that used to leave no trace."""

    def test_an_accepted_nomination_still_reports_as_a_prior_use(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-cl-5")
        pages = certificate("130000001")

        first = submitted_with(client, student, pages)
        committee = sign_in(client, "committee", "anon-cl-rev")
        assert act(client, committee, first, "approve").status_code == 200
        incharge = sign_in(client, "incharge", "anon-cl-inc")
        assert act(client, incharge, first, "approve").status_code == 200

        # Retention still holds: the pages are gone.
        held = client.get(f"/api/nominations/{first}/evidence", headers=student).json()
        assert held["documents"] == []

        # The record does not go with them.
        second = submitted_with(
            client, student, pages, reuse_note="A different course, same provider."
        )
        use = prior_claims(client, student, second)["documents"][0]["uses"][0]
        assert use["nomination_id"] == first
        assert use["outcome"] == "accepted"
        assert use["settled_at"] != ""
        assert "accepted" in use["detail"].lower()

    def test_a_rejected_nomination_is_reported_as_rejected(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-6")
        pages = certificate("130000002")

        first = submitted_with(client, student, pages)
        committee = sign_in(client, "committee", "anon-cl-rev2")
        act(client, committee, first, "reject", reason="Outside the published window.")

        second = submitted_with(client, student, pages)
        use = prior_claims(client, student, second)["documents"][0]["uses"][0]
        assert use["outcome"] == "rejected"
        assert use["settled_at"] != ""

    def test_a_settled_nomination_can_still_show_its_own_report(
        self, client: TestClient
    ) -> None:
        """Read from the ledger once the evidence rows are gone."""
        student = sign_in(client, "student", "anon-cl-7")
        pages = certificate("130000003")

        first = submitted_with(client, student, pages)
        second = submitted_with(client, student, pages)

        committee = sign_in(client, "committee", "anon-cl-rev3")
        act(client, committee, second, "reject", reason="Withdrawn by the student.")

        document = prior_claims(client, student, second)["documents"][0]
        assert document["has_prior_use"] is True
        assert document["uses"][0]["nomination_id"] == first


class TestTheSameCredentialOnDifferentBytes:
    """A re-exported PDF is a different file and the same claim."""

    def test_a_re_export_matches_on_the_credential_identifier(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-cl-8")
        original = certificate("140000001")
        re_exported = certificate("140000001", extra="Downloaded 03 September 2026")
        assert original != re_exported

        first = submitted_with(client, student, original)
        second = submitted_with(client, student, re_exported)

        document = prior_claims(client, student, second)["documents"][0]
        assert document["uses"][0]["nomination_id"] == first
        assert document["uses"][0]["matched_on"] == "credential_id"
        assert "different file" in document["uses"][0]["matched_on_label"]

    def test_a_different_credential_is_not_a_match(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-9")
        submitted_with(client, student, certificate("140000002"))
        second = submitted_with(client, student, certificate("140000003"))

        assert prior_claims(client, student, second)["documents"][0]["uses"] == []

    def test_folding_ignores_case_and_separators(self) -> None:
        assert normalise_credential("abc-123/xyz") == normalise_credential("ABC123XYZ")

    def test_an_identifier_too_short_to_mean_anything_is_dropped(self) -> None:
        short = "A" * (MIN_CREDENTIAL_LENGTH - 1)
        assert normalise_credential(short) == ""
        assert normalise_credential(short + "B") != ""

    def test_a_document_with_no_credential_matches_nothing_by_credential(
        self, client: TestClient
    ) -> None:
        """Two blank identifiers are not each other."""
        student = sign_in(client, "student", "anon-cl-10")
        first = make_pdf(["Certificate of Participation", "Community Outreach Drive"])
        second = make_pdf(["Certificate of Participation", "Coastal Clean-Up Drive"])

        submitted_with(client, student, first)
        later = submitted_with(client, student, second)
        assert prior_claims(client, student, later)["documents"][0]["uses"] == []


class TestItNamesADocumentNotAPerson:
    """design rules §2, rule 8. The report says whose without saying who."""

    def test_another_student_s_claim_is_reported_without_identifying_them(
        self, client: TestClient
    ) -> None:
        first_student = sign_in(client, "student", "anon-cl-owner")
        second_student = sign_in(client, "student", "anon-cl-other")
        pages = certificate("150000001")

        submitted_with(client, first_student, pages)
        second = submitted_with(client, second_student, pages)

        committee = sign_in(client, "committee", "anon-cl-rev4")
        report = prior_claims(client, committee, second)
        use = report["documents"][0]["uses"][0]

        assert use["same_student"] is False
        assert "another student" in use["detail"]
        assert "anon-cl-owner" not in str(report)

    def test_the_students_own_earlier_claim_is_marked_as_theirs(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-cl-11")
        pages = certificate("150000002")
        submitted_with(client, student, pages)
        second = submitted_with(client, student, pages)

        use = prior_claims(client, student, second)["documents"][0]["uses"][0]
        assert use["same_student"] is True
        assert "own" in use["detail"]

    def test_the_ledger_holds_no_document_bytes(self) -> None:
        """A hash is not the document, which is what keeps §5 intact."""
        columns = {
            row["name"]: row["type"]
            for row in get_store()
            .connection()
            .execute("PRAGMA table_info(claim_ledger)")
        }
        assert "body" not in columns
        assert "BLOB" not in {value.upper() for value in columns.values()}
        assert "content_hash" in columns


class TestResubmissionDoesNotDuplicate:
    """A returned nomination that comes back is the same claim, not a second one."""

    def test_reopening_and_resubmitting_leaves_one_row(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-12")
        pages = certificate("160000001")
        first = submitted_with(client, student, pages)

        committee = sign_in(client, "committee", "anon-cl-rev5")
        act(client, committee, first, "return", reason="Attach the score card as well.")
        act(client, student, first, "reopen")
        act(client, student, first, "submit")

        second = submitted_with(client, student, pages)
        uses = prior_claims(client, student, second)["documents"][0]["uses"]
        assert len(uses) == 1
        assert uses[0]["nomination_id"] == first

    def test_a_returned_claim_is_reported_as_still_open(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-13")
        pages = certificate("160000002")
        first = submitted_with(client, student, pages)

        committee = sign_in(client, "committee", "anon-cl-rev6")
        act(client, committee, first, "return", reason="The score card is missing.")

        second = submitted_with(client, student, pages)
        use = prior_claims(client, student, second)["documents"][0]["uses"][0]
        assert use["outcome"] == "returned"
        assert use["settled_at"] == ""


class TestItNeverIssuesAVerdict:
    """The guide is silent on reuse, so this feature reports and stops."""

    def test_no_wording_anywhere_decides_the_question(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-14")
        pages = certificate("170000001")
        first = submitted_with(client, student, pages)
        committee = sign_in(client, "committee", "anon-cl-rev7")
        act(client, committee, first, "approve")

        second = create(client, student)
        attached = attach(client, student, second, pages).json()
        act(client, student, second, "submit", reuse_note="Different benefit.")
        report = prior_claims(client, student, second)

        for surface in (str(attached["prior_claims"]), str(report)):
            lowered = surface.lower()
            for word in FORBIDDEN:
                assert word not in lowered, f"{word!r} appears in {surface[:200]}"

    def test_the_report_says_a_reviewer_decides(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-15")
        pages = certificate("170000002")
        submitted_with(client, student, pages)
        second = submitted_with(client, student, pages)

        report = prior_claims(client, student, second)
        # It names the practice and still refuses to encode it as a rule.
        assert "No published criterion" in report["note"]
        assert "rejected a repeat use" in report["note"]
        assert "not a rule" in report["note"]
        assert "reviewer decides" in report["documents"][0]["headline"]

    def test_a_prior_use_does_not_change_the_stage(self, client: TestClient) -> None:
        """Reporting is all it does - no transition, no block, no refusal."""
        student = sign_in(client, "student", "anon-cl-16")
        pages = certificate("170000003")
        submitted_with(client, student, pages)

        second = create(client, student)
        attach(client, student, second, pages)
        moved = act(client, student, second, "submit")
        assert moved.status_code == 200
        assert moved.json()["stage"] == "committee_review"


class TestAReusedDocumentStopsTheSubmission:
    """The stop the Division's own practice earned, and its limit.

    ``docs/data_gaps.md`` §7 now records two first-hand accounts pointing opposite
    ways: one repeated certificate approved twice, and one nomination rejected on
    its second submission with the reason "already one time used". No published
    criterion settles it, so the system refuses to settle it either - what it does
    is make the reuse impossible to submit unnoticed.

    The shape that follows: **stopped, not decided.** A submission carrying a
    document from an accepted nomination is refused until the student says why.
    Saying why is enough - the sentence goes into the append-only history and the
    Committee rules, as it always did (design rules §2, rules 1 and 6).
    """

    def test_resubmitting_an_accepted_document_is_refused(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-block-1")
        pages = certificate("180000001")
        first = submitted_with(client, student, pages)
        committee = sign_in(client, "committee", "anon-cl-block-rev")
        act(client, committee, first, "approve")
        incharge = sign_in(client, "incharge", "anon-cl-block-inc")
        act(client, incharge, first, "approve")

        second = create(client, student)
        attach(client, student, second, pages)
        refused = act(client, student, second, "submit")

        assert refused.status_code == 409
        detail = refused.json()["detail"]
        assert detail["needs"] == "reuse_note"
        assert "already one time used" in detail["message"]
        assert detail["documents"]

    def test_the_refusal_says_no_criterion_states_the_rule(self, client: TestClient) -> None:
        """Honest about what is practice and what is published."""
        student = sign_in(client, "student", "anon-cl-block-2")
        pages = certificate("180000002")
        first = submitted_with(client, student, pages)
        committee = sign_in(client, "committee", "anon-cl-block-rev2")
        act(client, committee, first, "approve")
        act(client, sign_in(client, "incharge", "anon-cl-block-inc2"), first, "approve")

        second = create(client, student)
        attach(client, student, second, pages)
        message = act(client, student, second, "submit").json()["detail"]["message"]
        assert "no published criterion" in message.lower()
        assert "what has happened rather than what must happen" in message

    def test_declaring_it_lets_the_submission_through(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-block-3")
        pages = certificate("180000003")
        first = submitted_with(client, student, pages)
        committee = sign_in(client, "committee", "anon-cl-block-rev3")
        act(client, committee, first, "approve")
        act(client, sign_in(client, "incharge", "anon-cl-block-inc3"), first, "approve")

        second = create(client, student)
        attach(client, student, second, pages)
        moved = act(
            client,
            student,
            second,
            "submit",
            reuse_note="The first was a Duty Leave; this is course equivalence.",
        )
        assert moved.status_code == 200
        assert moved.json()["stage"] == "committee_review"

    def test_what_the_student_declared_reaches_the_committee(self, client: TestClient) -> None:
        """In the append-only history, not in a field an edit could change."""
        student = sign_in(client, "student", "anon-cl-block-4")
        pages = certificate("180000004")
        first = submitted_with(client, student, pages)
        act(client, sign_in(client, "committee", "anon-cl-block-rev4"), first, "approve")
        act(client, sign_in(client, "incharge", "anon-cl-block-inc4"), first, "approve")

        second = create(client, student)
        attach(client, student, second, pages)
        act(client, student, second, "submit", reuse_note="Different benefit entirely.")

        committee = sign_in(client, "committee", "anon-cl-block-rev5")
        detail = client.get(f"/api/nominations/{second}", headers=committee).json()
        recorded = " ".join(entry["reason"] for entry in detail["history"])
        assert "Different benefit entirely." in recorded
        assert "Declared reuse" in recorded

    def test_a_returned_prior_nomination_does_not_stop_anything(
        self, client: TestClient
    ) -> None:
        """A return granted nothing, so coming back is an ordinary resubmission."""
        student = sign_in(client, "student", "anon-cl-block-5")
        pages = certificate("180000005")
        first = submitted_with(client, student, pages)
        act(
            client,
            sign_in(client, "committee", "anon-cl-block-rev6"),
            first,
            "return",
            reason="Attach the score card too.",
        )

        second = create(client, student)
        attach(client, student, second, pages)
        assert act(client, student, second, "submit").status_code == 200

    def test_a_reviewer_is_never_blocked_by_it(self, client: TestClient) -> None:
        """The desk that decides this must not be stopped from deciding it."""
        student = sign_in(client, "student", "anon-cl-block-6")
        pages = certificate("180000006")
        first = submitted_with(client, student, pages)
        act(client, sign_in(client, "committee", "anon-cl-block-rev7"), first, "approve")
        act(client, sign_in(client, "incharge", "anon-cl-block-inc7"), first, "approve")

        second = create(client, student)
        attach(client, student, second, pages)
        act(client, student, second, "submit", reuse_note="Stated.")

        committee = sign_in(client, "committee", "anon-cl-block-rev8")
        assert act(client, committee, second, "approve").status_code == 200

    def test_the_refusal_never_calls_it_a_violation(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-cl-block-7")
        pages = certificate("180000007")
        first = submitted_with(client, student, pages)
        act(client, sign_in(client, "committee", "anon-cl-block-rev9"), first, "approve")
        act(client, sign_in(client, "incharge", "anon-cl-block-inc9"), first, "approve")

        second = create(client, student)
        attach(client, student, second, pages)
        lowered = str(act(client, student, second, "submit").json()["detail"]).lower()
        for word in FORBIDDEN:
            assert word not in lowered, f"{word!r} in the refusal"
