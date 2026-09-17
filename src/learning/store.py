"""The corpus this system learns from: one row per document, per decision.

Written at the moment a nomination settles, which is the only moment both facts
exist together - the page is still held, and a person has just said what they
decided about the claim it backed. A minute later the page is gone
(design rules §5), and that deletion is not deferred or weakened for this: what is
kept is a vector of geometry statistics and a category, and neither is the
document.

Read `src/learning/features.py` for why the vector carries nothing legible. The
short version is that this table outlives the page, so anything readable in it
would be retained content.

Two consumers, one table:

* ``category_counts`` - what got approved under which category, per document type
  and issuer. Real labels, useful after a dozen rows.
* ``vectors_for`` - the accepted shape of one issuer's documents. Only positives
  exist, so whatever is fitted on it is one-class by necessity.

**A row is not a judgement about a person.** ``outcome`` is the stage a nomination
reached; the student is present only as the pseudonymous handle every other table
carries, and nothing built on this may name them (design rules §2, rule 8).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from src.learning.features import FEATURE_VERSION, DocumentProfile

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_outcomes (
    row_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    -- The content hash, so a row can be tied back to the claim ledger without
    -- either table holding the document.
    content_hash   TEXT NOT NULL,
    nomination_id  TEXT NOT NULL,
    student_id     TEXT NOT NULL,
    document_type  TEXT NOT NULL DEFAULT '',
    issuer         TEXT NOT NULL DEFAULT '',
    category       TEXT NOT NULL,
    -- The stage the nomination reached. Not a statement about this page: a
    -- nomination is accepted as a whole, and which document carried the decision
    -- is not something this row can know. Everything trained on it inherits that
    -- caveat and has to say so.
    outcome        TEXT NOT NULL,
    feature_version INTEGER NOT NULL DEFAULT 0,
    -- A JSON array of numbers, and a JSON array naming them. Stored per row
    -- rather than per version so a change to the extractor cannot silently
    -- re-label old rows: a row carries the names its numbers were measured under.
    feature_names  TEXT NOT NULL DEFAULT '[]',
    feature_vector TEXT NOT NULL DEFAULT '[]',
    recorded_at    TEXT NOT NULL,
    UNIQUE (nomination_id, content_hash)
);

CREATE INDEX IF NOT EXISTS idx_outcomes_issuer ON document_outcomes(issuer);
CREATE INDEX IF NOT EXISTS idx_outcomes_type ON document_outcomes(document_type);
CREATE INDEX IF NOT EXISTS idx_outcomes_category ON document_outcomes(category);
"""

# Below this many accepted examples nothing is reported from a fitted model. A
# distance from four documents is not a distance from a template, it is a distance
# from four documents, and presenting it as the first would be the overclaim this
# whole area has to avoid.
MIN_SAMPLES_FOR_NORMALITY = 30

# The category prior needs far less, because its labels are real: after a dozen
# accepted nominations "most Oracle certificates were accepted under Grade
# Upgradation" is a true and useful sentence.
MIN_SAMPLES_FOR_PRECEDENT = 12


def _now() -> str:
    """UTC, second precision, sortable as text."""
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class OutcomeRow:
    """One decided document, as the corpus holds it."""

    content_hash: str
    nomination_id: str
    document_type: str
    issuer: str
    category: str
    outcome: str
    feature_version: int
    names: tuple[str, ...]
    vector: tuple[float, ...]
    recorded_at: str

    @property
    def was_accepted(self) -> bool:
        """True when the nomination this document backed was accepted."""
        return self.outcome == "accepted"


class LearningStore:
    """Reads and writes the outcome corpus on the workflow database.

    Layered on that database rather than opening one of its own, so a decision and
    the row it produces commit against the same file, and a test that swaps the
    store swaps the corpus with it.

    It holds a *provider* rather than a connection. SQLite objects cannot cross
    threads, the workflow store hands out one connection per thread, and FastAPI
    runs handlers on a threadpool - so a corpus that captured the connection of
    whichever thread happened to build it raised ProgrammingError on every
    decision taken from another one. Asking for the connection at each call is the
    fix, and it is the same shape ``Store._connection`` already uses.
    """

    def __init__(self, provider: Callable[[], sqlite3.Connection] | sqlite3.Connection) -> None:
        # isinstance, not callable(): a sqlite3.Connection is itself callable, so
        # a callable() test takes the wrong branch on the one type it has to catch.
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
        self,
        *,
        profile: DocumentProfile,
        nomination_id: str,
        student_id: str,
        category: str,
        outcome: str,
        document_type: str = "",
        issuer: str = "",
    ) -> None:
        """Add or refresh one document's row. Never raises on a duplicate."""
        self._connection.execute(
            """
            INSERT INTO document_outcomes (content_hash, nomination_id, student_id,
                                           document_type, issuer, category, outcome,
                                           feature_version, feature_names,
                                           feature_vector, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (nomination_id, content_hash) DO UPDATE SET
                outcome         = excluded.outcome,
                category        = excluded.category,
                document_type   = excluded.document_type,
                issuer          = excluded.issuer,
                feature_version = excluded.feature_version,
                feature_names   = excluded.feature_names,
                feature_vector  = excluded.feature_vector,
                recorded_at     = excluded.recorded_at
            """,
            (
                profile.document_id,
                nomination_id,
                student_id,
                document_type,
                issuer,
                category,
                outcome,
                profile.feature_version if profile.is_usable else 0,
                json.dumps(list(profile.names)),
                json.dumps([round(value, 6) for value in profile.vector]),
                _now(),
            ),
        )
        self._connection.commit()

    def rows(
        self,
        issuer: str = "",
        document_type: str = "",
        accepted_only: bool = False,
    ) -> list[OutcomeRow]:
        """The corpus, filtered. Oldest first."""
        clauses: list[str] = []
        values: list[str] = []
        if issuer:
            clauses.append("issuer = ?")
            values.append(issuer)
        if document_type:
            clauses.append("document_type = ?")
            values.append(document_type)
        if accepted_only:
            clauses.append("outcome = 'accepted'")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""

        found = self._connection.execute(
            f"SELECT * FROM document_outcomes{where} ORDER BY row_id",  # noqa: S608
            values,
        ).fetchall()
        return [
            OutcomeRow(
                content_hash=row["content_hash"],
                nomination_id=row["nomination_id"],
                document_type=row["document_type"],
                issuer=row["issuer"],
                category=row["category"],
                outcome=row["outcome"],
                feature_version=row["feature_version"],
                names=tuple(json.loads(row["feature_names"])),
                vector=tuple(json.loads(row["feature_vector"])),
                recorded_at=row["recorded_at"],
            )
            for row in found
        ]

    def category_counts(self, document_type: str = "", issuer: str = "") -> dict[str, int]:
        """How many accepted nominations each category holds, for this kind of document.

        The whole of the category prior. Accepted only: a returned or rejected
        nomination says nothing reliable about where the document belonged, and
        counting it as evidence against a category would turn one committee's
        reasons into a rule nobody published (the project notes §4).
        """
        clauses = ["outcome = 'accepted'"]
        values: list[str] = []
        if document_type:
            clauses.append("document_type = ?")
            values.append(document_type)
        if issuer:
            clauses.append("issuer = ?")
            values.append(issuer)

        rows = self._connection.execute(
            "SELECT category, COUNT(*) AS n FROM document_outcomes"  # noqa: S608
            f" WHERE {' AND '.join(clauses)} GROUP BY category ORDER BY n DESC",
            values,
        ).fetchall()
        return {row["category"]: row["n"] for row in rows}

    def vectors_for(self, issuer: str, version: int = FEATURE_VERSION) -> list[tuple[float, ...]]:
        """Accepted documents from one issuer, as vectors measured under one version.

        Mixing versions would compare a number against a differently-defined
        number, so a version change starts the corpus for that issuer again rather
        than quietly polluting it.
        """
        rows = self._connection.execute(
            "SELECT feature_vector FROM document_outcomes"
            " WHERE issuer = ? AND outcome = 'accepted' AND feature_version = ?"
            " ORDER BY row_id",
            (issuer, version),
        ).fetchall()
        vectors = [tuple(json.loads(row["feature_vector"])) for row in rows]
        return [vector for vector in vectors if vector]

    def issuers(self, version: int = FEATURE_VERSION) -> dict[str, int]:
        """Every issuer with accepted rows, and how many. What training iterates."""
        rows = self._connection.execute(
            "SELECT issuer, COUNT(*) AS n FROM document_outcomes"
            " WHERE outcome = 'accepted' AND feature_version = ? AND issuer <> ''"
            " GROUP BY issuer ORDER BY n DESC",
            (version,),
        ).fetchall()
        return {row["issuer"]: row["n"] for row in rows}

    def size(self) -> int:
        """How many documents the corpus holds."""
        return int(
            self._connection.execute("SELECT COUNT(*) AS n FROM document_outcomes").fetchone()["n"]
        )


_store: LearningStore | None = None


def get_learning_store() -> LearningStore:
    """The corpus on the workflow database's connection, built on first use."""
    global _store
    if _store is None:
        from src.workflow.store import get_store

        # The provider, not the connection: see LearningStore for why.
        _store = LearningStore(lambda: get_store().connection())
    return _store


def set_learning_store(store: LearningStore | None) -> None:
    """Swap the corpus. For tests, and for a process that opened its own database."""
    global _store
    _store = store
