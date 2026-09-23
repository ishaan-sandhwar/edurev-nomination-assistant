"""The store under several people at once.

This file exists because the first version of the store held one sqlite3
connection and shared it across FastAPI's threadpool. Eight students and three
reviewers hitting it together produced four successes out of eleven - and the
failures were not only 500s. Sessions came back 401 and a student got 403 on
their own nomination, which is a thread being handed another thread's row. A
portal that hands one person another person's session is worse than a slow one.

So these tests assert isolation under concurrency, not just throughput: what each
thread reads must be its own. They run against the store directly rather than
through HTTP, because the store is where the defect was and where a regression
would reappear.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from src.workflow.models import Action, Role, Stage
from src.workflow.store import Store


@pytest.fixture
def store(tmp_path) -> Store:
    """A store of its own, so a thread test cannot disturb the session fixture."""
    instance = Store(tmp_path / "concurrent.sqlite")
    yield instance
    instance.close()


class TestConcurrentAccess:
    """Many threads, one database file."""

    def test_every_thread_gets_its_own_connection(self, store: Store) -> None:
        """A shared connection is the defect; per-thread is the fix."""
        seen: list[int] = []

        def touch() -> None:
            store.open_session(Role.STUDENT, "anon-conn")
            seen.append(id(store._connection))

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: touch(), range(8)))

        assert len(set(seen)) > 1, "all threads shared one connection"

    def test_the_database_is_in_wal_mode(self, store: Store) -> None:
        """WAL is what lets a reviewer read while a student writes."""
        mode = store._connection.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"

    def test_concurrent_sessions_never_cross(self, store: Store) -> None:
        """The failure that mattered: one caller resolving to another's session."""

        def round_trip(index: int) -> tuple[str, str]:
            subject = f"anon-cross-{index:02d}"
            token = store.open_session(Role.STUDENT, subject).token
            resolved = store.resolve_session(token)
            assert resolved is not None, f"{subject} lost its own session"
            return subject, resolved.subject_id

        with ThreadPoolExecutor(max_workers=16) as pool:
            pairs = list(pool.map(round_trip, range(40)))

        crossed = [pair for pair in pairs if pair[0] != pair[1]]
        assert crossed == [], f"sessions crossed between threads: {crossed[:3]}"

    def test_concurrent_writers_all_land(self, store: Store) -> None:
        """Nothing is silently dropped when several people save at once."""

        def create(index: int) -> str:
            return store.create(
                student_id=f"anon-write-{index % 5}",
                category="nptel_mooc",
                title=f"nomination {index}",
                payload={"n": index},
            ).id

        with ThreadPoolExecutor(max_workers=16) as pool:
            ids = list(pool.map(create, range(60)))

        assert len(set(ids)) == 60, "ids collided"
        assert all(store.get(identifier) is not None for identifier in ids)

    def test_a_student_only_ever_sees_their_own_under_load(self, store: Store) -> None:
        """Visibility must hold while other threads are writing."""
        for index in range(30):
            store.create(f"anon-vis-{index % 6}", "nptel_mooc", f"n{index}", {})

        def mine(index: int) -> bool:
            subject = f"anon-vis-{index % 6}"
            rows = store.visible_to(Role.STUDENT, subject)
            return all(row.student_id == subject for row in rows)

        with ThreadPoolExecutor(max_workers=12) as pool:
            assert all(pool.map(mine, range(36)))

    def test_concurrent_transitions_keep_the_history_straight(self, store: Store) -> None:
        """One event per move, whoever else is writing at the time."""
        # Four students, five each: under the limit on how many one student may have
        # with reviewers (store.MAX_UNDER_REVIEW), which has its own test below.
        owners = {
            store.create(f"anon-move-{index % 4}", "nptel_mooc", f"n{index}", {}).id: (
                f"anon-move-{index % 4}"
            )
            for index in range(20)
        }
        ids = list(owners)

        def submit(identifier: str) -> None:
            store.apply(identifier, Role.STUDENT, owners[identifier], Action.SUBMIT)

        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(submit, ids))

        for identifier in ids:
            record = store.get(identifier)
            assert record is not None
            assert record.stage is Stage.COMMITTEE_REVIEW
            assert len(store.history(identifier)) == 1

    def test_parallel_submissions_cannot_pass_the_limit_together(self, store: Store) -> None:
        """The limit is read inside the write lock, so a burst cannot all count nine."""
        from src.workflow.store import MAX_UNDER_REVIEW, LimitReached

        ids = [store.create("anon-burst", "nptel_mooc", f"b{index}", {}).id for index in range(25)]
        refused: list[str] = []

        def submit(identifier: str) -> None:
            try:
                store.apply(identifier, Role.STUDENT, "anon-burst", Action.SUBMIT)
            except LimitReached:
                refused.append(identifier)

        with ThreadPoolExecutor(max_workers=16) as pool:
            list(pool.map(submit, ids))

        submitted = [n for n in ids if store.get(n).stage is Stage.COMMITTEE_REVIEW]
        assert len(submitted) == MAX_UNDER_REVIEW
        assert len(refused) == len(ids) - MAX_UNDER_REVIEW
