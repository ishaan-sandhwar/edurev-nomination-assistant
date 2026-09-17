"""The Category Incharge desk: one category per session, and what it hands on.

Two claims are defended here.

**A session is scoped at the door.** There is one Incharge per category, so an
Incharge session names the category it holds and the server refuses it otherwise.
Everything that session can see and every action it can take follows from that one
field - which means the scope cannot be widened by a later request, only by
signing in again.

**The decision sheet is a record, not a decision.** It reports what people already
decided so the Incharge can hand it to the departments that act on it. Building it
moves nothing (design rules §2, rule 1) and it carries no document flag beside a
named student (rule 8).
"""

from __future__ import annotations

import io
import warnings

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from src.api.main import app
from src.workflow.export import COLUMNS
from tests.test_portal import act, create, sign_in

warnings.filterwarnings("ignore", category=DeprecationWarning)

MOOC = "nptel_mooc"
OTHER = "revenue_generation"


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def carry_to_incharge(client: TestClient, student, committee, **overrides) -> str:
    """Create a nomination and walk it as far as the Incharge desk."""
    nomination = create(client, student, **overrides)
    act(client, student, nomination, "submit")
    act(client, committee, nomination, "approve")
    return nomination


class TestTheSessionIsScopedAtTheDoor:
    """An Incharge holds exactly one category, established when the token is issued."""

    def test_an_incharge_session_without_a_category_is_refused(
        self, client: TestClient
    ) -> None:
        response = client.post(
            "/api/session", json={"role": "incharge", "subject_id": "incharge-nocat"}
        )
        assert response.status_code == 422
        assert "category" in response.text.lower()

    def test_another_role_may_not_carry_a_category(self, client: TestClient) -> None:
        """Silently ignoring it would let a caller think the Committee was narrowed."""
        response = client.post(
            "/api/session",
            json={"role": "committee", "subject_id": "sc-cat", "category": MOOC},
        )
        assert response.status_code == 422

    def test_an_unknown_category_is_refused(self, client: TestClient) -> None:
        response = client.post(
            "/api/session",
            json={"role": "incharge", "subject_id": "incharge-bad", "category": "moon"},
        )
        assert response.status_code == 422

    def test_the_session_reports_what_it_holds(self, client: TestClient) -> None:
        opened = client.post(
            "/api/session",
            json={"role": "incharge", "subject_id": "incharge-says", "category": MOOC},
        ).json()
        assert opened["category"] == MOOC
        assert opened["category_label"] == "NPTEL / Proctored MOOC"

        headers = {"X-Session-Token": opened["token"]}
        assert client.get("/api/session", headers=headers).json()["category"] == MOOC


class TestOneInchargeCannotSeeAnother:
    """The scope is a SQL query, not a screen declining to draw something."""

    def test_the_queue_holds_only_the_held_category(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-inch-1")
        committee = sign_in(client, "committee", "sc-inch-1")
        mine = carry_to_incharge(client, student, committee)
        theirs = carry_to_incharge(client, student, committee, category=OTHER)

        incharge = sign_in(client, "incharge", "incharge-mooc", MOOC)
        queue = client.get("/api/nominations", headers=incharge).json()["nominations"]
        ids = {item["id"] for item in queue}
        assert mine in ids
        assert theirs not in ids

    def test_another_category_is_a_404_not_a_403(self, client: TestClient) -> None:
        """A 403 would confirm the nomination exists. It is not this desk's to know."""
        student = sign_in(client, "student", "anon-inch-2")
        committee = sign_in(client, "committee", "sc-inch-2")
        theirs = carry_to_incharge(client, student, committee, category=OTHER)

        incharge = sign_in(client, "incharge", "incharge-mooc-2", MOOC)
        assert client.get(f"/api/nominations/{theirs}", headers=incharge).status_code == 404
        assert act(client, incharge, theirs, "approve").status_code == 404

    def test_the_queue_note_names_the_category_held(self, client: TestClient) -> None:
        incharge = sign_in(client, "incharge", "incharge-note", MOOC)
        note = client.get("/api/nominations", headers=incharge).json()["queue_note"]
        assert "NPTEL / Proctored MOOC" in note


class TestTheDecisionSheet:
    """What the last desk hands to the departments that act on it."""

    def test_only_an_incharge_may_take_it(self, client: TestClient) -> None:
        for role, subject in (("student", "anon-sheet"), ("committee", "sc-sheet")):
            headers = sign_in(client, role, subject)
            assert client.get("/api/decisions.xlsx", headers=headers).status_code == 403

    def test_it_carries_settled_work_in_this_category_only(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-sheet-1")
        committee = sign_in(client, "committee", "sc-sheet-1")
        incharge = sign_in(client, "incharge", "incharge-sheet-1", MOOC)

        accepted = carry_to_incharge(client, student, committee)
        act(client, incharge, accepted, "approve")

        rejected = carry_to_incharge(client, student, committee)
        act(client, incharge, rejected, "reject", "The certificate has no score on it.")

        # Settled in another category, and settled by another desk: neither is this
        # Incharge's to hand on.
        elsewhere = carry_to_incharge(client, student, committee, category=OTHER)
        other_incharge = sign_in(client, "incharge", "incharge-rev", OTHER)
        act(client, other_incharge, elsewhere, "approve")

        # Returned by the Committee, so never a decision anyone downstream can act on.
        returned = create(client, student)
        act(client, student, returned, "submit")
        act(client, committee, returned, "return", "Attach the score sheet as well.")

        response = client.get("/api/decisions.xlsx", headers=incharge)
        assert response.status_code == 200

        sheet = load_workbook(io.BytesIO(response.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        assert list(rows[0]) == list(COLUMNS)

        # Membership rather than an exact set: every test in this suite shares one
        # store, so other files leave their own settled work in this category. What
        # is being asserted is which nominations belong in the sheet and which
        # cannot appear in it, not how many other tests ran first.
        body = rows[1:]
        ids = {row[0] for row in body}
        assert {accepted, rejected} <= ids
        assert elsewhere not in ids
        assert returned not in ids
        # The header counts what the file actually holds, so a screen can report it
        # without opening the workbook.
        assert response.headers["X-Decision-Count"] == str(len(body))

    def test_a_rejection_carries_the_reason_a_person_wrote(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-sheet-2")
        committee = sign_in(client, "committee", "sc-sheet-2")
        incharge = sign_in(client, "incharge", "incharge-sheet-2", MOOC)

        nomination = carry_to_incharge(client, student, committee)
        act(client, incharge, nomination, "reject", "The course is already in the programme.")

        response = client.get("/api/decisions.xlsx", headers=incharge)
        sheet = load_workbook(io.BytesIO(response.content)).active
        row = next(
            item for item in sheet.iter_rows(values_only=True) if item[0] == nomination
        )
        cells = dict(zip(COLUMNS, row, strict=True))
        assert cells["Decision"] == "Rejected"
        assert cells["Decided by"] == "Category Incharge"
        assert cells["Stated reason"] == "The course is already in the programme."

    def test_building_it_moves_nothing(self, client: TestClient) -> None:
        """design rules §2, rule 1: reading a record cannot become a decision."""
        student = sign_in(client, "student", "anon-sheet-3")
        committee = sign_in(client, "committee", "sc-sheet-3")
        incharge = sign_in(client, "incharge", "incharge-sheet-3", MOOC)

        waiting = carry_to_incharge(client, student, committee)
        before = client.get(f"/api/nominations/{waiting}", headers=incharge).json()["stage"]

        assert client.get("/api/decisions.xlsx", headers=incharge).status_code == 200

        after = client.get(f"/api/nominations/{waiting}", headers=incharge).json()["stage"]
        assert before == after == "incharge_review"

    def test_the_browser_can_read_the_headers_the_screen_needs(
        self, client: TestClient
    ) -> None:
        """A browser hides every response header but the safelisted six.

        The filename and the row count are both carried in headers the page reads
        back, and the portal is served cross-origin in development, so without
        Access-Control-Expose-Headers the download arrives with a generic name and
        the screen reports an empty sheet for a file that is not empty. Caught in
        Chrome, not by a client that ignores CORS - hence this test.
        """
        incharge = sign_in(client, "incharge", "incharge-cors", MOOC)
        response = client.get(
            "/api/decisions.xlsx",
            headers={**incharge, "Origin": "http://localhost:5173"},
        )
        exposed = response.headers.get("access-control-expose-headers", "")
        assert "Content-Disposition" in exposed
        assert "X-Decision-Count" in exposed

    def test_it_is_named_for_the_category_it_holds(self, client: TestClient) -> None:
        incharge = sign_in(client, "incharge", "incharge-name", OTHER)
        disposition = client.get("/api/decisions.xlsx", headers=incharge).headers[
            "Content-Disposition"
        ]
        assert 'filename="edurev-decisions-revenue-generation.xlsx"' in disposition
