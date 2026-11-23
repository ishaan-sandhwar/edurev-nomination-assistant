"""Putting an incomplete nomination on hold, with a deadline, and the student's nudge.

Asked for on 25 September 2026 and decided with the author:

* only the Committee holds - the Category Incharge keeps Return;
* a hold needs what to add and a deadline, at most thirty days out;
* the nomination stays on the same desk throughout, and the student sending it back
  returns it there without routing it again;
* before the deadline the student can change it and send it; after, neither - the
  reviewer decides: give more time, return or reject. Nothing moves on its own.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.workflow.accounts import get_accounts
from src.workflow.models import Role, Stage
from src.workflow.store import MAX_HOLD_DAYS, Store, get_store, set_store
from tests.ready import READY_IDENTITY, ready_to_send
from tests.sealing import sealed_body

NOTE = "I finished the course in the January 2026 session and scored 78 percent."
MOOC = {
    "category": "nptel_mooc",
    "title": "Introduction to Machine Learning",
    "payload": {"eligibility": [], "packet": {}},
    "student_note": NOTE,
    "student_note_english": NOTE,
    "note_confirmed": True,
    "identity": READY_IDENTITY,
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def own_database(tmp_path):
    """A database per test, so a desk's queue holds only what the test put there."""
    previous = get_store()
    store = Store(tmp_path / "hold.sqlite")
    set_store(store)
    yield store
    store.close()
    set_store(previous)


def sign_in(
    client: TestClient, role: str, subject: str, category: str | None = None
) -> dict[str, str]:
    body = {"role": role, "subject_id": subject}
    if category:
        body["category"] = category
    response = client.post("/api/session", json=body)
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def act(client, headers, nomination_id, action, reason="", hold_until=""):
    if action == "submit":
        ready_to_send(client, headers, nomination_id)
    return client.post(
        f"/api/nominations/{nomination_id}/actions",
        json={"action": action, "reason": reason, "confirm": True, "hold_until": hold_until},
        headers=headers,
    )


def in_days(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).date().isoformat()


def head_of_department() -> str:
    """A real Head of Department's handle: routing sends work held by anyone else back."""
    account = get_accounts().get("hod.hold")
    if account is None:
        account, _ = get_accounts().create(
            role=Role.COMMITTEE, login_id="hod.hold", display_name="Dr. Hold",
            designation="Head of Department", actor_id="team-01",
        )
    return account.subject_id


def submitted(client: TestClient, store: Store) -> tuple[str, dict, dict]:
    """A nomination submitted and on one Head of Department's desk."""
    hod = head_of_department()
    student = sign_in(client, "student", "anon-hold")
    body = sealed_body(client, student, dict(MOOC))
    created = client.post("/api/nominations", json=body, headers=student)
    assert created.status_code == 201, created.text
    nomination = created.json()["id"]
    assert act(client, student, nomination, "submit").status_code == 200
    store.set_route(nomination, "assigned", hod, {})
    return nomination, student, sign_in(client, "committee", hod)


class TestPuttingOnHold:
    def test_the_committee_holds_and_it_stays_in_its_queue(self, client, own_database) -> None:
        nomination, student, hod = submitted(client, own_database)
        held = act(client, hod, nomination, "hold", "Add the undertaking form.", in_days(5))
        assert held.status_code == 200, held.text
        body = held.json()
        assert body["stage"] == "on_hold"
        assert body["hold"]["asked"] == "Add the undertaking form."
        assert not body["hold"]["ended"]
        assert "stays in your queue" in body["outcome"]
        queue = client.get("/api/nominations", headers=hod).json()["nominations"]
        assert nomination in {row["id"] for row in queue}
        mine = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert mine["available_actions"] == ["submit"]
        assert mine["hold"]["until_label"]

    def test_a_hold_needs_what_to_add_and_a_sane_deadline(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        assert act(client, hod, nomination, "hold", "", in_days(5)).status_code == 409
        assert act(client, hod, nomination, "hold", "Add X").status_code == 409
        assert act(client, hod, nomination, "hold", "Add X", in_days(-1)).status_code == 409
        too_far = act(client, hod, nomination, "hold", "Add X", in_days(MAX_HOLD_DAYS + 5))
        assert too_far.status_code == 409 and "at most" in too_far.json()["detail"]
        assert act(client, hod, nomination, "hold", "Add X", "next week").status_code == 422
        assert own_database.get(nomination).stage is Stage.COMMITTEE_REVIEW

    def test_a_date_means_the_end_of_that_day_in_india(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        held = act(client, hod, nomination, "hold", "Add X", in_days(3)).json()
        until = datetime.fromisoformat(held["hold"]["until"])
        assert (until.hour, until.minute) == (18, 29)  # 23:59:59 IST is 18:29:59 UTC

    def test_the_incharge_cannot_hold(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        assert act(client, hod, nomination, "approve").status_code == 200
        incharge = sign_in(client, "incharge", "incharge-hold", "nptel_mooc")
        refused = act(client, incharge, nomination, "hold", "Add X", in_days(3))
        assert refused.status_code == 409

    def test_only_a_hold_takes_a_deadline(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        refused = act(client, hod, nomination, "return", "Fix it", in_days(3))
        assert refused.status_code == 409


class TestTheStudentAnswersIt:
    def test_the_student_changes_it_and_it_returns_to_the_same_desk(
        self, client, own_database
    ) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add the undertaking form.", in_days(5))
        body = sealed_body(client, student, {**MOOC, "title": "Machine Learning with undertaking"})
        edited = client.put(f"/api/nominations/{nomination}", json=body, headers=student)
        assert edited.status_code == 200, edited.text
        back = act(client, student, nomination, "submit")
        assert back.status_code == 200
        assert back.json()["stage"] == "committee_review"
        assert "Sent back" in back.json()["outcome"]
        record = own_database.get(nomination)
        assert (record.route_state, record.assigned_to) == ("assigned", head_of_department())
        assert record.hold_until == "" and record.title == "Machine Learning with undertaking"

    def test_a_hold_holds_its_place_in_the_students_limit(self, client, own_database) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(5))
        counted = own_database.connection().execute(
            "SELECT count(*) FROM nominations WHERE student_id = 'anon-hold' AND stage = 'on_hold'"
        ).fetchone()[0]
        assert counted == 1
        # Sending it back is not a new claim on the limit.
        assert act(client, student, nomination, "submit").status_code == 200


def told(client: TestClient, headers: dict[str, str], nomination: str) -> dict:
    """The hold as this desk's own list shows it."""
    rows = client.get("/api/nominations", headers=headers).json()["nominations"]
    return next(row for row in rows if row["id"] == nomination)["hold"]


def tell(client: TestClient, headers: dict[str, str], nomination: str) -> int:
    """What the server answers when a portal says it showed the ended-hold box."""
    return client.post(f"/api/nominations/{nomination}/hold-told", headers=headers).status_code


class TestAfterTheDeadline:
    def _expire(
        self, store: Store, nomination: str, ago: timedelta = timedelta(hours=1)
    ) -> None:
        past = (datetime.now(UTC) - ago).isoformat(timespec="seconds")
        store.connection().execute(
            "UPDATE nominations SET hold_until = ? WHERE id = ?", (past, nomination)
        )
        store.connection().commit()

    def test_the_student_can_no_longer_change_or_send_it(self, client, own_database) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        self._expire(own_database, nomination)
        mine = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert mine["available_actions"] == [] and mine["hold"]["ended"]
        sent = act(client, student, nomination, "submit")
        assert sent.status_code == 409 and "ended" in sent.json()["detail"]
        body = sealed_body(client, student, dict(MOOC))
        changed = client.put(f"/api/nominations/{nomination}", json=body, headers=student)
        assert changed.status_code == 409

    def test_nothing_moves_on_its_own(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        self._expire(own_database, nomination)
        client.get("/api/nominations", headers=hod)
        assert own_database.get(nomination).stage is Stage.ON_HOLD

    def test_the_reviewer_gives_more_time_and_the_ask_stays(self, client, own_database) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add the fee receipt.", in_days(2))
        self._expire(own_database, nomination)
        extended = act(client, hod, nomination, "extend", "", in_days(4))
        assert extended.status_code == 200
        assert extended.json()["hold"]["asked"] == "Add the fee receipt."
        assert not extended.json()["hold"]["ended"]
        history = client.get(f"/api/nominations/{nomination}/history", headers=hod).json()
        assert "Deadline moved to" in history["entries"][-1]["line"]
        assert act(client, student, nomination, "submit").status_code == 200

    def test_more_time_never_takes_time_away(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add the fee receipt.", in_days(10))
        shorter = act(client, hod, nomination, "extend", "", in_days(7))
        assert shorter.status_code == 409 and "later deadline" in shorter.json()["detail"]
        same = act(client, hod, nomination, "extend", "", in_days(10))
        assert same.status_code == 409
        assert act(client, hod, nomination, "extend", "", in_days(12)).status_code == 200

    def test_the_reviewer_can_reject_or_return_it(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        self._expire(own_database, nomination)
        rejected = act(client, hod, nomination, "reject", "Nothing was added in time.")
        assert rejected.status_code == 200 and rejected.json()["stage"] == "rejected"
        assert own_database.get(nomination).hold_until == ""


class TestToldOnce:
    """The box saying a hold's time is up opens once per deadline, wherever the student is.

    Until 23 November 2026 the browser remembered it had been shown, and a browser
    keeps such things per web address: every new link to the portal on the college
    server showed it again, and so did a second browser, a private window or a phone.
    """

    _expire = TestAfterTheDeadline._expire

    def test_told_once_and_every_later_sign_in_knows(self, client, own_database) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        self._expire(own_database, nomination)
        before = own_database.get(nomination)
        history = len(own_database.history(nomination))

        assert told(client, student, nomination)["told"] is False
        assert tell(client, student, nomination) == 204
        # Another sign-in - a new link, a second browser, a phone - asks the same server.
        again = sign_in(client, "student", "anon-hold")
        assert told(client, again, nomination)["told"] is True
        # Saying so twice changes nothing.
        assert tell(client, again, nomination) == 204

        # A note that a box was shown moves nothing, dates nothing and writes no history.
        after = own_database.get(nomination)
        assert (after.stage, after.updated_at, after.hold_until) == (
            before.stage, before.updated_at, before.hold_until,
        )
        assert len(own_database.history(nomination)) == history

    def test_a_reviewer_is_not_shown_whether_the_student_was_told(
        self, client, own_database
    ) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        self._expire(own_database, nomination)
        tell(client, student, nomination)
        assert "told" not in told(client, hod, nomination)
        opened = client.get(f"/api/nominations/{nomination}", headers=hod).json()
        assert "told" not in opened["hold"]

    def test_a_hold_still_running_is_not_told_as_ended(self, client, own_database) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        assert tell(client, student, nomination) == 409
        assert own_database.get(nomination).hold_told == ""

    def test_only_the_student_whose_hold_it_is(self, client, own_database) -> None:
        nomination, _, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        self._expire(own_database, nomination)
        stranger = sign_in(client, "student", "anon-stranger")
        assert tell(client, stranger, nomination) == 404
        assert tell(client, stranger, "no-such-nomination") == 404
        assert tell(client, hod, nomination) == 403
        assert own_database.get(nomination).hold_told == ""

    def test_more_time_that_runs_out_is_told_again(self, client, own_database) -> None:
        nomination, student, hod = submitted(client, own_database)
        act(client, hod, nomination, "hold", "Add X", in_days(2))
        self._expire(own_database, nomination)
        assert tell(client, student, nomination) == 204
        assert act(client, hod, nomination, "extend", "", in_days(4)).status_code == 200
        assert told(client, student, nomination)["told"] is False
        # The extended deadline passes too. It is later than the first, as every
        # extension is, so it is a deadline the student has not been told about.
        self._expire(own_database, nomination, ago=timedelta(minutes=30))
        hold = told(client, student, nomination)
        assert hold["ended"] and hold["told"] is False
        assert tell(client, student, nomination) == 204
        assert told(client, student, nomination)["told"] is True


def test_an_older_database_gains_the_column(tmp_path) -> None:
    """A database from before 23 November 2026 is given the column on opening."""
    path = tmp_path / "older.sqlite"
    Store(path).close()
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE nominations DROP COLUMN hold_told")
    connection.close()
    store = Store(path)
    try:
        columns = {
            row["name"] for row in store.connection().execute("PRAGMA table_info(nominations)")
        }
        assert "hold_told" in columns
    finally:
        store.close()
