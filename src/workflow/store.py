"""Where nominations, sessions and history live.

SQLite, from the standard library. A prototype that has to survive a demo needs
durability and ordering more than it needs a server, and the file is small enough
to inspect by hand when something looks wrong.

Two properties this module is responsible for:

* **Visibility is enforced here, not in the interface.** ``visible_to`` is the
  only way to list nominations, and it takes the role. A Head of School cannot
  see a nomination the Standing Committee returned, because the query never
  selects it - not because a screen declines to draw it (design rules §5).
* **History is append-only.** ``events`` is written on every transition and never
  updated or deleted. A stage change without a recorded actor is not possible:
  they are written in the same transaction.

Nothing here writes to any institutional system. This database holds drafts the
system itself prepared, and nothing else (design rules §2, rule 4).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.workflow.identity import StudentIdentity, from_json
from src.workflow.models import (
    ROLE_LABELS,
    Action,
    Event,
    Role,
    Stage,
    TransitionError,
    next_stage,
)

logger = logging.getLogger(__name__)

DEFAULT_DB = Path("outputs") / "nominations.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS nominations (
    id          TEXT PRIMARY KEY,
    student_id  TEXT NOT NULL,
    stage       TEXT NOT NULL,
    category    TEXT NOT NULL,
    title       TEXT NOT NULL,
    payload     TEXT NOT NULL,
    -- What the student states about themselves. Supplied by them, never read
    -- from any institutional system, and never presented as verified.
    identity    TEXT NOT NULL DEFAULT '{}',
    reason      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Evidence held only while a nomination is live.
--
-- design rules §5 says source documents are deleted after processing. A committee
-- review IS the processing: a reviewer who cannot open the certificate cannot
-- review it, and asking them to download a merged PDF is the workload this
-- project exists to remove. So the document is held for exactly as long as a
-- decision is outstanding, and ``purge_evidence`` runs the moment one is reached.
-- Retention is a tested property here rather than an operational promise.
CREATE TABLE IF NOT EXISTS evidence (
    nomination_id TEXT NOT NULL,
    document_id   TEXT NOT NULL,
    media_type    TEXT NOT NULL,
    label         TEXT NOT NULL,
    body          BLOB NOT NULL,
    added_at      TEXT NOT NULL,
    PRIMARY KEY (nomination_id, document_id)
);

CREATE TABLE IF NOT EXISTS events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    nomination_id  TEXT NOT NULL,
    actor_role     TEXT NOT NULL,
    actor_id       TEXT NOT NULL,
    action         TEXT NOT NULL,
    source         TEXT NOT NULL,
    destination    TEXT NOT NULL,
    reason         TEXT NOT NULL DEFAULT '',
    at             TEXT NOT NULL
);

-- What a reviewer has confirmed on one packet.
--
-- These are not decisions and they grant nothing. Each row says a named role
-- looked at one check point and marked it seen, which is the record the Head of
-- School reads instead of repeating the Committee's work: the process is
-- sequential, and a second full verification of the same certificate is the
-- duplicated effort design rules §1 describes.
--
-- Recorded against the role and the pseudonymous handle, like every event, so
-- "who confirmed this" has an answer without the row naming a person
-- (design rules §2, rule 8).
CREATE TABLE IF NOT EXISTS checks (
    nomination_id TEXT NOT NULL,
    item_code     TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    actor_id      TEXT NOT NULL,
    at            TEXT NOT NULL,
    PRIMARY KEY (nomination_id, item_code)
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    role       TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    opened_at  TEXT NOT NULL
);

-- The benefit catalogue the internal team maintains (src/admin/).
--
-- In this file rather than a database of its own so that one path, one WAL and
-- one busy timeout serve the whole application, and so a test that swaps the
-- store swaps the catalogue with it.
--
-- Rows are retired, never deleted. A nomination submitted last term was submitted
-- against the catalogue as it stood then; dropping the row would leave that
-- nomination pointing at nothing and erase what the University offered at the
-- time. is_active = 0 is what the panel's Delete does.
CREATE TABLE IF NOT EXISTS benefits (
    benefit_id       TEXT PRIMARY KEY,
    category         TEXT NOT NULL,
    title            TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    criteria_summary TEXT NOT NULL DEFAULT '',
    provenance       TEXT NOT NULL DEFAULT 'admin_entered',
    source_reference TEXT NOT NULL DEFAULT '',
    is_active        INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- Every change to a benefit, attributed to a role and a pseudonymous handle and
-- never to a named person (design rules §2, rule 8).
CREATE TABLE IF NOT EXISTS benefit_audit (
    audit_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    benefit_id    TEXT NOT NULL,
    action        TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    actor_id      TEXT NOT NULL,
    field_changed TEXT NOT NULL DEFAULT '',
    before        TEXT NOT NULL DEFAULT '',
    after         TEXT NOT NULL DEFAULT '',
    reason        TEXT NOT NULL DEFAULT '',
    at            TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_nominations_stage ON nominations(stage);
CREATE INDEX IF NOT EXISTS idx_nominations_student ON nominations(student_id);
CREATE INDEX IF NOT EXISTS idx_events_nomination ON events(nomination_id);
CREATE INDEX IF NOT EXISTS idx_checks_nomination ON checks(nomination_id);
CREATE INDEX IF NOT EXISTS idx_benefits_category ON benefits(category);
CREATE INDEX IF NOT EXISTS idx_benefit_audit_benefit ON benefit_audit(benefit_id);
"""


@dataclass(frozen=True)
class Nomination:
    """One nomination as it stands, with the prepared draft attached."""

    id: str
    student_id: str
    stage: Stage
    category: str
    title: str
    payload: dict[str, Any]
    identity: StudentIdentity
    reason: str
    created_at: str
    updated_at: str



@dataclass(frozen=True)
class EvidenceFile:
    """One document held against a live nomination.

    ``body`` is empty in a listing: a reviewer's list of five certificates should
    not carry five certificates' worth of bytes into a JSON response.
    """

    document_id: str
    media_type: str
    label: str
    body: bytes
    added_at: str
    size: int = 0


@dataclass(frozen=True)
class Session:
    """Who is acting, for as long as this token lives."""

    token: str
    role: Role
    subject_id: str


def _now() -> str:
    """UTC, second precision, sortable as text."""
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    """Every read and write of nomination state goes through one of these.

    One connection per thread, handed out by the ``_connection`` property. A
    single shared connection cannot serve FastAPI's threadpool: cursors interleave
    and a request can be handed another request's row.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        raw = path or os.environ.get("NOMINATION_DB") or DEFAULT_DB
        self.path = Path(raw)
        if self.path.parent != Path("") and str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)

        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        self._lock = threading.Lock()

        bootstrap = self._open()
        bootstrap.executescript(SCHEMA)
        self._migrate(bootstrap)
        bootstrap.commit()

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        """Add columns a database created by an earlier version does not have.

        CREATE TABLE IF NOT EXISTS does nothing to a table that already exists,
        so a demo database from yesterday would otherwise fail on first read.
        """
        present = {
            row["name"] for row in connection.execute("PRAGMA table_info(nominations)")
        }
        if "identity" not in present:
            logger.info("Adding the identity column to an existing nominations table.")
            connection.execute(
                "ALTER TABLE nominations ADD COLUMN identity TEXT NOT NULL DEFAULT '{}'"
            )

    def _open(self) -> sqlite3.Connection:
        """A fresh connection for the calling thread, configured for sharing."""
        connection = sqlite3.connect(str(self.path), timeout=30.0)
        connection.row_factory = sqlite3.Row
        # WAL lets readers run while a write is in progress, which is the whole
        # shape of this workload: several people looking, one occasionally acting.
        # It is a no-op on an in-memory database, hence the guard.
        if str(self.path) != ":memory:":
            connection.execute("PRAGMA journal_mode=WAL")
        # Two writers at the same instant is the one case WAL does not cover.
        # Wait for the other one rather than failing the request.
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA foreign_keys=ON")

        self._local.connection = connection
        with self._lock:
            self._all.append(connection)
        return connection

    @property
    def _connection(self) -> sqlite3.Connection:
        """This thread's connection, opened on first use."""
        existing = getattr(self._local, "connection", None)
        return existing if existing is not None else self._open()

    def connection(self) -> sqlite3.Connection:
        """This thread's connection, for stores layered on the same database.

        `src/admin/store.py` keeps the benefit catalogue in this same file. Handing
        it the connection rather than letting it open its own means one path, one
        WAL journal and one busy timeout serve the whole application - and a test
        that swaps the store swaps the catalogue with it, with no second fixture to
        remember.
        """
        return self._connection

    def close(self) -> None:
        """Release every connection this store opened, from whichever thread."""
        with self._lock:
            for connection in self._all:
                with contextlib.suppress(sqlite3.Error):  # already closed is fine
                    connection.close()
            self._all.clear()
        self._local = threading.local()

    # -- sessions ----------------------------------------------------------

    def open_session(self, role: Role, subject_id: str) -> Session:
        """Issue a token for a role. No password is taken and none is stored.

        design rules §2, rule 5: the system never collects UMS credentials and
        never authenticates into UMS. This identifies who is acting inside this
        portal, and claims nothing beyond that.
        """
        token = uuid.uuid4().hex
        self._connection.execute(
            "INSERT INTO sessions (token, role, subject_id, opened_at) VALUES (?, ?, ?, ?)",
            (token, role.value, subject_id, _now()),
        )
        self._connection.commit()
        return Session(token=token, role=role, subject_id=subject_id)

    def resolve_session(self, token: str) -> Session | None:
        """The session behind a token, or None when there is not one."""
        row = self._connection.execute(
            "SELECT token, role, subject_id FROM sessions WHERE token = ?", (token,)
        ).fetchone()
        if row is None:
            return None
        return Session(token=row["token"], role=Role(row["role"]), subject_id=row["subject_id"])

    def close_session(self, token: str) -> None:
        """Forget a token."""
        self._connection.execute("DELETE FROM sessions WHERE token = ?", (token,))
        self._connection.commit()

    # -- nominations -------------------------------------------------------

    def create(
        self,
        student_id: str,
        category: str,
        title: str,
        payload: dict[str, Any],
        identity: StudentIdentity | None = None,
    ) -> Nomination:
        """Start a draft. A draft is not a submission (design rules §2, rule 3)."""
        stamp = _now()
        record = Nomination(
            id=uuid.uuid4().hex[:12],
            student_id=student_id,
            stage=Stage.DRAFT,
            category=category,
            title=title,
            payload=payload,
            identity=identity or StudentIdentity(),
            reason="",
            created_at=stamp,
            updated_at=stamp,
        )
        self._connection.execute(
            "INSERT INTO nominations (id, student_id, stage, category, title, payload,"
            " identity, reason, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.id,
                record.student_id,
                record.stage.value,
                record.category,
                record.title,
                json.dumps(record.payload),
                json.dumps(asdict(record.identity)),
                "",
                stamp,
                stamp,
            ),
        )
        self._connection.commit()
        return record

    def get(self, nomination_id: str) -> Nomination | None:
        """One nomination by id, without any visibility check."""
        row = self._connection.execute(
            "SELECT * FROM nominations WHERE id = ?", (nomination_id,)
        ).fetchone()
        return _to_nomination(row) if row else None

    def update_draft(
        self,
        nomination_id: str,
        payload: dict[str, Any],
        title: str,
        identity: StudentIdentity | None = None,
    ) -> Nomination:
        """Replace a draft's prepared content. Only a draft may be edited."""
        record = self.get(nomination_id)
        if record is None:
            raise KeyError(nomination_id)
        if record.stage is not Stage.DRAFT:
            raise TransitionError(
                "This nomination is with a reviewer, so its contents cannot change. "
                "A returned nomination can be reopened and edited."
            )
        self._connection.execute(
            "UPDATE nominations SET payload = ?, title = ?, identity = ?, updated_at = ?"
            " WHERE id = ?",
            (
                json.dumps(payload),
                title,
                json.dumps(asdict(identity if identity is not None else record.identity)),
                _now(),
                nomination_id,
            ),
        )
        self._connection.commit()
        return self.get(nomination_id)  # type: ignore[return-value]

    def visible_to(self, role: Role, subject_id: str) -> list[Nomination]:
        """Everything this role is allowed to see, newest first.

        A student sees their own work at any stage. The Standing Committee sees
        what is waiting for it and what it has already handled. The Head of School
        sees only what the Committee passed on - a returned nomination is absent
        from this query, so it cannot reach that screen by any route.

        **Every role is matched explicitly and anything else sees nothing.** This
        used to end in a bare fallback that returned the Head of School's queue,
        which meant adding a role to the enum silently granted it that queue -
        exactly what happened when Role.ADMIN was added for the benefit catalogue.
        A visibility rule that widens by default is wrong however carefully the
        enum is maintained.
        """
        if role is Role.STUDENT:
            rows = self._connection.execute(
                "SELECT * FROM nominations WHERE student_id = ? ORDER BY updated_at DESC",
                (subject_id,),
            ).fetchall()
            return [_to_nomination(row) for row in rows]

        if role is Role.COMMITTEE:
            rows = self._connection.execute(
                "SELECT * FROM nominations WHERE stage IN (?, ?, ?, ?)"
                " ORDER BY updated_at DESC",
                (
                    Stage.COMMITTEE_REVIEW.value,
                    Stage.HOD_REVIEW.value,
                    Stage.ACCEPTED.value,
                    Stage.RETURNED.value,
                ),
            ).fetchall()
            return [_to_nomination(row) for row in rows]

        if role is Role.HOD:
            # Only what reached this stage or passed through it. A nomination the
            # Committee returned never entered HOD_REVIEW, so it has no event with
            # that destination and is not selected.
            rows = self._connection.execute(
                "SELECT n.* FROM nominations n WHERE n.stage IN (?, ?)"
                " OR EXISTS (SELECT 1 FROM events e WHERE e.nomination_id = n.id"
                "            AND e.destination = ?)"
                " ORDER BY n.updated_at DESC",
                (Stage.HOD_REVIEW.value, Stage.ACCEPTED.value, Stage.HOD_REVIEW.value),
            ).fetchall()
            return [_to_nomination(row) for row in rows]

        # Any other role - the internal team maintaining the benefit catalogue, or
        # a role added later - takes no part in the nomination workflow and sees
        # nothing. Logged rather than silent: reaching here means a route admitted
        # a role it should have refused first.
        logger.warning(
            "%s has no nomination visibility; returning an empty queue.", role.value
        )
        return []

    def can_see(self, role: Role, subject_id: str, nomination_id: str) -> bool:
        """Whether this role may open this specific nomination."""
        return any(item.id == nomination_id for item in self.visible_to(role, subject_id))

    # -- transitions -------------------------------------------------------

    def apply(
        self,
        nomination_id: str,
        role: Role,
        actor_id: str,
        action: Action,
        reason: str = "",
    ) -> Nomination:
        """Move a nomination, recording who moved it in the same transaction.

        The legality check happens in ``models.next_stage`` before anything is
        written, so an illegal move leaves no trace and changes nothing.
        """
        record = self.get(nomination_id)
        if record is None:
            raise KeyError(nomination_id)

        if role is Role.STUDENT and record.student_id != actor_id:
            raise PermissionError("A student may only act on their own nomination.")

        destination = next_stage(role, action, record.stage, reason)
        stamp = _now()

        with self._connection:
            self._connection.execute(
                "UPDATE nominations SET stage = ?, reason = ?, updated_at = ? WHERE id = ?",
                (destination.value, reason.strip(), stamp, nomination_id),
            )
            self._connection.execute(
                "INSERT INTO events (nomination_id, actor_role, actor_id, action, source,"
                " destination, reason, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    nomination_id,
                    role.value,
                    actor_id,
                    action.value,
                    record.stage.value,
                    destination.value,
                    reason.strip(),
                    stamp,
                ),
            )
            # Retention, enforced at the moment it becomes due. ACCEPTED is the
            # only stage with no further review outstanding, so it is the only one
            # that purges - a RETURNED nomination keeps its evidence because the
            # student is expected to resubmit it, and making them re-upload
            # everything would be a penalty the guide does not impose.
            if destination is Stage.ACCEPTED:
                self._connection.execute(
                    "DELETE FROM evidence WHERE nomination_id = ?", (nomination_id,)
                )

        return self.get(nomination_id)  # type: ignore[return-value]

    # ----------------------------------------------------------------------
    # Evidence
    # ----------------------------------------------------------------------

    def attach_evidence(
        self,
        nomination_id: str,
        document_id: str,
        media_type: str,
        label: str,
        body: bytes,
    ) -> None:
        """Hold one document against a live nomination, replacing any earlier copy."""
        with self._connection as connection:
            connection.execute(
                """
                INSERT INTO evidence (nomination_id, document_id, media_type, label,
                                      body, added_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (nomination_id, document_id) DO UPDATE SET
                    media_type = excluded.media_type,
                    label      = excluded.label,
                    body       = excluded.body,
                    added_at   = excluded.added_at
                """,
                (nomination_id, document_id, media_type, label, body, _now()),
            )

    def read_evidence(self, nomination_id: str, document_id: str) -> EvidenceFile | None:
        """One held document, or None once it has been purged."""
        row = self._connection.execute(
            "SELECT * FROM evidence WHERE nomination_id = ? AND document_id = ?",
            (nomination_id, document_id),
        ).fetchone()
        if row is None:
            return None
        return EvidenceFile(
            document_id=row["document_id"],
            media_type=row["media_type"],
            label=row["label"],
            body=row["body"],
            added_at=row["added_at"],
        )

    def list_evidence(self, nomination_id: str) -> list[EvidenceFile]:
        """What is held against one nomination, without the bytes."""
        rows = self._connection.execute(
            """
            SELECT document_id, media_type, label, added_at, length(body) AS size
            FROM evidence WHERE nomination_id = ? ORDER BY added_at
            """,
            (nomination_id,),
        ).fetchall()
        return [
            EvidenceFile(
                document_id=row["document_id"],
                media_type=row["media_type"],
                label=row["label"],
                body=b"",
                added_at=row["added_at"],
                size=row["size"],
            )
            for row in rows
        ]

    def purge_evidence(self, nomination_id: str) -> int:
        """Delete every document held against one nomination. Returns how many.

        Called automatically when a nomination reaches a stage where no further
        review is outstanding. The extraction results survive - they carry no
        source pages, only the fields read from them - so the audit trail of what
        was decided remains after the pages themselves are gone.
        """
        with self._connection as connection:
            cursor = connection.execute(
                "DELETE FROM evidence WHERE nomination_id = ?", (nomination_id,)
            )
            return cursor.rowcount

    def set_check(
        self,
        nomination_id: str,
        item_code: str,
        role: Role,
        actor_id: str,
        checked: bool,
    ) -> None:
        """Mark one check point confirmed, or clear it.

        Idempotent in both directions: confirming twice leaves one row and the
        first confirmation's timestamp, because the question a reviewer is
        answering is "has this been looked at", not "how many times".
        """
        with self._connection as connection:
            if not checked:
                connection.execute(
                    "DELETE FROM checks WHERE nomination_id = ? AND item_code = ?",
                    (nomination_id, item_code),
                )
                return
            connection.execute(
                "INSERT OR IGNORE INTO checks "
                "(nomination_id, item_code, actor_role, actor_id, at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    nomination_id,
                    item_code,
                    role.value,
                    actor_id,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )

    def checks_for(self, nomination_id: str) -> dict[str, dict[str, str]]:
        """Every confirmed check point on one nomination, keyed by item code."""
        rows = self._connection.execute(
            "SELECT item_code, actor_role, actor_id, at FROM checks "
            "WHERE nomination_id = ? ORDER BY at ASC",
            (nomination_id,),
        ).fetchall()
        return {
            row["item_code"]: {
                "role": row["actor_role"],
                "role_label": ROLE_LABELS[Role(row["actor_role"])],
                "by": row["actor_id"],
                "at": row["at"],
            }
            for row in rows
        }

    def history(self, nomination_id: str) -> list[Event]:
        """Every recorded move, oldest first. Never edited, never removed."""
        rows = self._connection.execute(
            "SELECT * FROM events WHERE nomination_id = ? ORDER BY id ASC",
            (nomination_id,),
        ).fetchall()
        return [
            Event(
                nomination_id=row["nomination_id"],
                actor_role=Role(row["actor_role"]),
                actor_id=row["actor_id"],
                action=Action(row["action"]),
                source=Stage(row["source"]),
                destination=Stage(row["destination"]),
                reason=row["reason"],
                at=datetime.fromisoformat(row["at"]),
            )
            for row in rows
        ]


def _to_nomination(row: sqlite3.Row) -> Nomination:
    """One database row as a Nomination."""
    return Nomination(
        id=row["id"],
        student_id=row["student_id"],
        stage=Stage(row["stage"]),
        category=row["category"],
        title=row["title"],
        payload=json.loads(row["payload"]),
        identity=from_json(json.loads(row["identity"] or "{}")),
        reason=row["reason"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


_store: Store | None = None


def get_store() -> Store:
    """The process-wide store, opened on first use."""
    global _store
    if _store is None:
        _store = Store()
    return _store


def set_store(store: Store | None) -> None:
    """Point the process at a different store. Tests use this."""
    global _store
    _store = store
