"""Levels students typed because the University's table had none that fits.

Asked for on 7 October 2026: a datathon certificate for "Best Pipeline Position" is
no row of the Grade Upgradation table, and many such achievements will come. The
student types the level (or describes the achievement, when none of the nine
routes fits), the Committee decides what it earns, and the decision teaches the
portal two things, each behind its own guard:

* ``level_printed_on`` - the next document that prints words the Committee has
  accepted gets its level filled in from the page. The words are matched against
  that page's own text, so nothing one student typed is shown to another: what
  appears is what the new page itself prints.
* ``offered`` - words put in the list for every student. Offered only once the
  Committee has accepted them and at least two different students typed them, so
  one student's slip - a name, a phone number - never becomes everyone's option.

Neither is a benefit. A learned level is still not a row of the published table,
and the rules still say the Committee decides (design rules §2, rules 1 and 7).
Only words and a decision are kept: no document, nothing about the person beyond
the pseudonymous handle every table carries, and nothing here names them (rule 8).
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from src.eligibility.matrices import OTHER_ROUTE, GradeUpCategory, clean_typed

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS typed_levels (
    -- One row per decided nomination: a nomination settles once.
    nomination_id TEXT PRIMARY KEY,
    student_id    TEXT NOT NULL,
    -- A Grade Upgradation route value, or 'other' for an achievement described in
    -- the student's own words.
    route         TEXT NOT NULL,
    -- The words as compared: lower case, letters and digits, single spaces.
    level_key     TEXT NOT NULL,
    -- The words as the student typed them, cleaned and capped.
    level         TEXT NOT NULL,
    -- The stage the nomination settled at: 'accepted' or 'rejected'.
    outcome       TEXT NOT NULL,
    recorded_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_typed_levels_route ON typed_levels(route, level_key);
"""

ACCEPTED: Final[str] = "accepted"

# Different students who must have typed the same words before they are offered to
# everyone - so what is offered is a phrase people use, not one person's entry.
MIN_STUDENTS_TO_OFFER: Final[int] = 2

# How many learned levels a list may carry, so it stays a list a student can read.
MAX_OFFERED: Final[int] = 8

# Words read off a new page must be a phrase, not a word: "winner" is on half the
# certificates there are, "best pipeline position" is on the ones that mean it.
MIN_PHRASE_WORDS: Final[int] = 2
MIN_PHRASE_CHARS: Final[int] = 8


def level_key(text: str) -> str:
    """The words as compared: lower case, letters and digits only, single spaces."""
    return " ".join(re.findall(r"\w+", text.casefold()))


def _now() -> str:
    """UTC, second precision, sortable as text."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _known_route(route: str) -> str:
    """The route as stored, or "" for anything that is not one this portal offers."""
    stated = route.strip().lower()
    if stated == OTHER_ROUTE:
        return OTHER_ROUTE
    try:
        return GradeUpCategory(stated).value
    except ValueError:
        return ""


@dataclass(frozen=True)
class LearnedLevel:
    """Words the Committee has accepted for one route, with how often."""

    level: str
    accepted: int
    students: int

    def to_json(self) -> dict[str, object]:
        """The shape the student portal reads."""
        return {"level": self.level, "accepted": self.accepted}


class TypedLevels:
    """Reads and writes the typed-level table on the workflow database.

    Holds a provider rather than a connection for the reason LearningStore gives:
    SQLite connections do not cross threads, and decisions arrive on any thread.
    """

    def __init__(self, provider: Callable[[], sqlite3.Connection] | sqlite3.Connection) -> None:
        self._provider: Callable[[], sqlite3.Connection] = (
            (lambda: provider) if isinstance(provider, sqlite3.Connection) else provider
        )
        connection = self._provider()
        connection.executescript(SCHEMA)
        connection.commit()

    @property
    def _connection(self) -> sqlite3.Connection:
        """This thread's connection to the workflow database."""
        return self._provider()

    def record(
        self, *, nomination_id: str, student_id: str, route: str, level: str, outcome: str
    ) -> bool:
        """Keep the words beside the decision. False when there was nothing to keep."""
        stored_route = _known_route(route)
        words = clean_typed(level)
        key = level_key(words)
        if not (nomination_id and stored_route and key):
            return False
        with self._connection as connection:
            connection.execute(
                "INSERT OR REPLACE INTO typed_levels"
                " (nomination_id, student_id, route, level_key, level, outcome, recorded_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (nomination_id, student_id, stored_route, key, words, outcome, _now()),
            )
        return True

    def _accepted(self, route: str) -> list[LearnedLevel]:
        """Every set of words the Committee accepted at least once for this route."""
        rows = self._connection.execute(
            """
            SELECT level_key,
                   COUNT(DISTINCT student_id) AS students,
                   SUM(outcome = ?) AS accepted,
                   (SELECT level FROM typed_levels AS spelt
                     WHERE spelt.route = typed.route AND spelt.level_key = typed.level_key
                       AND spelt.outcome = ?
                     ORDER BY spelt.recorded_at DESC LIMIT 1) AS level
            FROM typed_levels AS typed
            WHERE route = ?
            GROUP BY level_key
            HAVING accepted >= 1
            ORDER BY accepted DESC, students DESC, level_key
            """,
            (ACCEPTED, ACCEPTED, _known_route(route)),
        ).fetchall()
        return [
            LearnedLevel(level=row[3], accepted=int(row[2]), students=int(row[1]))
            for row in rows
            if row[3]
        ]

    def offered(self, route: str) -> list[LearnedLevel]:
        """Words to put in every student's list for this route."""
        learned = [item for item in self._accepted(route) if item.students >= MIN_STUDENTS_TO_OFFER]
        return learned[:MAX_OFFERED]

    def level_printed_on(self, route: str, page: str) -> str:
        """Accepted words this page itself prints, longest first, or ""."""
        if not page:
            return ""
        printed = f" {level_key(page)} "
        phrases = [
            item
            for item in self._accepted(route)
            if len(level_key(item.level).split()) >= MIN_PHRASE_WORDS
            and len(level_key(item.level)) >= MIN_PHRASE_CHARS
        ]
        for item in sorted(phrases, key=lambda entry: len(entry.level), reverse=True):
            if f" {level_key(item.level)} " in printed:
                return item.level
        return ""


_store: TypedLevels | None = None
_built_for: object | None = None


def get_typed_levels() -> TypedLevels:
    """The typed-level table on the workflow database, built again if that database changes.

    Following the workflow store rather than capturing it once means a test that
    swaps the store gets the table created in its own database, not a table that
    exists only in the first one.
    """
    global _store, _built_for
    from src.workflow.store import get_store

    workflow = get_store()
    if _store is None or _built_for is not workflow:
        _store = TypedLevels(workflow.connection)
        _built_for = workflow
    return _store


def learned_level_on(route: str, page: str) -> str:
    """Accepted words this page prints, for the research layer. Never raises."""
    if not route:
        return ""
    try:
        return get_typed_levels().level_printed_on(route, page)
    except Exception as error:  # noqa: BLE001 - a reading never fails for this
        logger.warning("Learned levels were not read: %s", type(error).__name__)
        return ""


__all__ = [
    "MIN_STUDENTS_TO_OFFER",
    "LearnedLevel",
    "TypedLevels",
    "get_typed_levels",
    "learned_level_on",
    "level_key",
]
