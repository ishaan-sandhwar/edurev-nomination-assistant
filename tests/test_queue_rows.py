"""What a reviewer's list row carries, and what it costs to build (src/workflow/store.py).

The Committee's own list in UMS shows each student's CGPA beside the name. This
portal's list reads no payload - a payload is tens of kilobytes, and on a busy desk
the payloads were most of what every poll read (25 October 2026) - so the one figure
a row shows is kept beside the payload in ``glance`` and written whenever the
payload is.

``TestTheFigure`` - which CGPA is kept, and that a value that is not one is not.

``TestKeptWithThePayload`` - written on create, rewritten on edit, read back by a
list that still reads no payload.

``TestAnOlderDatabase`` - a database from before the column gains it on opening,
and its existing nominations get their figure from their own payloads.

``TestOverHttp`` - a reviewer's rows carry it; a student's rows do not; and it is
the same figure the opened nomination shows.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.workflow.models import Role
from src.workflow.store import Store, _glance
from tests.test_portal import MOOC, act, create, sign_in

STANDING = {"cgpa": 7.6, "year_of_study": 3, "active_backlogs": 0}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


class TestTheFigure:
    """One number, and only when it is one."""

    def test_the_stated_cgpa_is_kept(self) -> None:
        assert _glance({"standing": STANDING}) == {"cgpa": 7.6}

    def test_it_is_rounded_to_what_a_transcript_prints(self) -> None:
        assert _glance({"standing": {"cgpa": 8.456789}}) == {"cgpa": 8.46}

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"standing": None},
            {"standing": "7.6"},
            {"standing": {}},
            {"standing": {"cgpa": None}},
            {"standing": {"cgpa": "7.6"}},
            {"standing": {"cgpa": True}},
            {"standing": {"cgpa": -1}},
            {"standing": {"cgpa": 76}},
        ],
    )
    def test_anything_that_is_not_a_cgpa_keeps_nothing(self, payload: dict) -> None:
        """A row then shows no figure, rather than a wrong one."""
        assert _glance(payload) == {}


class TestKeptWithThePayload:
    """The figure travels with the payload it came from."""

    def test_a_new_draft_has_it_and_a_list_reads_it_without_the_payload(
        self, tmp_path: Path
    ) -> None:
        store = Store(tmp_path / "rows.sqlite")
        made = store.create("anon-1", "nptel_mooc", "A course", {"standing": STANDING})
        assert made.glance == {"cgpa": 7.6}

        (row,) = store.visible_to(Role.STUDENT, "anon-1", with_payload=False)
        assert row.payload == {}, "a list row must not carry the payload"
        assert row.glance == {"cgpa": 7.6}

    def test_editing_the_draft_rewrites_it(self, tmp_path: Path) -> None:
        store = Store(tmp_path / "rows.sqlite")
        made = store.create("anon-1", "nptel_mooc", "A course", {"standing": STANDING})
        store.update_draft(made.id, {"standing": {"cgpa": 8.1}}, "A course")
        assert store.get(made.id).glance == {"cgpa": 8.1}

        store.update_draft(made.id, {"eligibility": []}, "A course")
        assert store.get(made.id).glance == {}, "a figure the payload no longer has"

    def test_a_draft_that_states_none_shows_none(self, tmp_path: Path) -> None:
        store = Store(tmp_path / "rows.sqlite")
        made = store.create("anon-1", "nptel_mooc", "A course", {"eligibility": []})
        assert made.glance == {}
        assert store.get(made.id).glance == {}


class TestAnOlderDatabase:
    """A database written before the column existed still opens, with its rows filled."""

    def test_the_column_is_added_and_existing_rows_get_their_figure(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "older.sqlite"
        _write_the_older_table(
            path,
            [("aaa111", {"standing": STANDING}), ("bbb222", {"eligibility": []})],
        )

        reopened = Store(path)
        assert reopened.get("aaa111").glance == {"cgpa": 7.6}
        assert reopened.get("bbb222").glance == {}
        # And the payloads are untouched.
        assert reopened.get("aaa111").payload == {"standing": STANDING}

    def test_a_payload_that_cannot_be_read_does_not_stop_the_server_starting(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "damaged.sqlite"
        _write_the_older_table(path, [("ccc333", {"standing": STANDING})], damaged="ddd444")

        reopened = Store(path)
        assert reopened.get("ccc333").glance == {"cgpa": 7.6}

    def test_opening_it_twice_changes_nothing_more(self, tmp_path: Path) -> None:
        path = tmp_path / "twice.sqlite"
        store = Store(path)
        made = store.create("anon-1", "nptel_mooc", "First", {"standing": STANDING})
        store.close()
        again = Store(path)
        assert again.get(made.id).glance == {"cgpa": 7.6}


# The nominations table as it stood on 28 October 2026, before ``glance``.
OLDER_TABLE = """
CREATE TABLE nominations (
    id          TEXT PRIMARY KEY,
    student_id  TEXT NOT NULL,
    stage       TEXT NOT NULL,
    category    TEXT NOT NULL,
    title       TEXT NOT NULL,
    payload     TEXT NOT NULL,
    identity    TEXT NOT NULL DEFAULT '{}',
    reason      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    assigned_to TEXT NOT NULL DEFAULT '',
    route_state TEXT NOT NULL DEFAULT 'pool',
    routing     TEXT NOT NULL DEFAULT '{}',
    hold_until  TEXT NOT NULL DEFAULT '',
    granted     TEXT NOT NULL DEFAULT '{}'
)
"""


def _write_the_older_table(
    path: Path, rows: list[tuple[str, dict]], damaged: str = ""
) -> None:
    """A database holding only the older nominations table, with these drafts in it."""
    plain = sqlite3.connect(path)
    plain.execute(OLDER_TABLE)
    stamp = "2026-10-28T06:00:00+00:00"
    for nomination_id, payload in rows:
        plain.execute(
            "INSERT INTO nominations (id, student_id, stage, category, title, payload,"
            " created_at, updated_at) VALUES (?, 'anon-1', 'draft', 'nptel_mooc', 'A course',"
            " ?, ?, ?)",
            (nomination_id, json.dumps(payload), stamp, stamp),
        )
    if damaged:
        plain.execute(
            "INSERT INTO nominations (id, student_id, stage, category, title, payload,"
            " created_at, updated_at) VALUES (?, 'anon-1', 'draft', 'nptel_mooc', 'A course',"
            " '{not json', ?, ?)",
            (damaged, stamp, stamp),
        )
    plain.commit()
    plain.close()


class TestOverHttp:
    """Who is sent the figure."""

    def test_a_reviewers_row_carries_it_and_a_students_does_not(
        self, client: TestClient
    ) -> None:
        student = sign_in(client, "student", "anon-rows-1")
        nomination_id = create(
            client, student, payload={"eligibility": [], "packet": {}, "standing": STANDING}
        )
        assert act(client, student, nomination_id, "submit").status_code == 200

        mine = client.get("/api/nominations", headers=student).json()["nominations"]
        own = next(row for row in mine if row["id"] == nomination_id)
        assert "stated_cgpa" not in own

        committee = sign_in(client, "committee", "sc-rows")
        queue = client.get("/api/nominations", headers=committee).json()["nominations"]
        row = next(item for item in queue if item["id"] == nomination_id)
        assert row["stated_cgpa"] == 7.6

        opened = client.get(f"/api/nominations/{nomination_id}", headers=committee).json()
        assert opened["stated_cgpa"] == 7.6
        assert opened["payload"]["standing"]["cgpa"] == 7.6

    def test_a_row_with_no_stated_figure_says_so_with_nothing(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-rows-2")
        nomination_id = create(client, student)
        assert act(client, student, nomination_id, "submit").status_code == 200

        incharge = sign_in(client, "incharge", "ci-rows", MOOC["category"])
        committee = sign_in(client, "committee", "sc-rows")
        assert act(client, committee, nomination_id, "approve").status_code == 200

        queue = client.get("/api/nominations", headers=incharge).json()["nominations"]
        row = next(item for item in queue if item["id"] == nomination_id)
        assert row["stated_cgpa"] is None
