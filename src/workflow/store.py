"""Where nominations, sessions and history live.

SQLite, from the standard library. A prototype that has to survive a demo needs
durability and ordering more than it needs a server, and the file is small enough
to inspect by hand when something looks wrong.

Two properties this module is responsible for:

* **Visibility is enforced here, not in the interface.** ``visible_to`` is the
  only way to list nominations, and it takes the role and, for a Category
  Incharge, the category they hold. An Incharge cannot see a nomination the
  Standing Committee returned, nor one in another Incharge category, because the
  query never selects it - not because a screen declines to draw it (design
  rules §5).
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
import secrets
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.schemas import Category
from src.verification.schema import PageCapture
from src.workflow.grant import Grant
from src.workflow.identity import StudentIdentity, from_json
from src.workflow.ledger import ClaimHistory, MatchKind, PriorUse, normalise_credential
from src.workflow.models import (
    ROLE_LABELS,
    STAGE_LABELS,
    Action,
    Event,
    Role,
    Stage,
    TransitionError,
    next_stage,
)
from src.workflow.server_key import token_digest

# Stages with no further review outstanding. Reaching one purges the evidence and
# stamps the ledger, and those two happen in the same transaction as the move
# itself so a settled nomination can never be missing one of them.
SETTLED_STAGES = frozenset({Stage.ACCEPTED, Stage.REJECTED})

logger = logging.getLogger(__name__)

DEFAULT_DB = Path("outputs") / "nominations.sqlite"

# What a stored media type means to a decoder. The evidence table holds the media
# type it serves with; the feature extractor wants the file kind.
MEDIA_TYPE_KINDS: dict[str, str] = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
}

# Why an edit is refused. Lives here because the stage rule lives here, and the
# API needs the same sentence: it checks the stage before it checks the draft's
# contents, so that a student editing something already with a reviewer is told
# that, rather than being asked to fix a note that was never the problem.
NOT_A_DRAFT = (
    "This nomination is with a reviewer, so its contents cannot change. "
    "A returned nomination can be reopened and edited."
)

# How long a hold may give a student, and what they are told once it has ended.
# The deadline is the reviewer's; the store only keeps to it.
MAX_HOLD_DAYS = 30
HOLD_ENDED = (
    "The time to add to this nomination ended on {until}. Your Head of Department "
    "will decide what happens next."
)
NO_DEADLINE = "A hold needs a deadline: the date the student has to add what was asked by."
DEADLINE_PASSED = "The deadline has to be later than now."
DEADLINE_TOO_FAR = f"A hold lasts at most {MAX_HOLD_DAYS} days."
# Giving more time never takes time away. Found 26 September 2026: the decision
# panel's default date was a week from today, earlier than a deadline already moved
# once, and confirming it would have cut the student's time without anyone meaning to.
EXTEND_NOT_LATER = "More time means a later deadline: the current one is {until}."

# India Standard Time, for the deadline as a person reads it. India keeps no
# daylight saving, so a fixed offset is exact.
_IST = timezone(timedelta(hours=5, minutes=30))


def deadline_label(stamp: str) -> str:
    """A stored deadline as a person reads it: "2 Oct 2026, 11:59 pm"."""
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return stamp
    local = moment.astimezone(_IST)
    clock = local.strftime("%I:%M").lstrip("0")
    return f"{local.day} {local.strftime('%b %Y')}, {clock} {'am' if local.hour < 12 else 'pm'}"


def hold_ended_message(record: Nomination) -> str:
    """What a student is told when the time a hold gave them is over."""
    return HOLD_ENDED.format(until=deadline_label(record.hold_until))


def _checked_deadline(until: datetime | None, now: datetime) -> str:
    """A hold's deadline as stored, or a TransitionError saying what is wrong with it."""
    if until is None:
        raise TransitionError(NO_DEADLINE)
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    if until <= now:
        raise TransitionError(DEADLINE_PASSED)
    # A day's slack, so "30 days from today" chosen late in the evening still fits.
    if until > now + timedelta(days=MAX_HOLD_DAYS + 1):
        raise TransitionError(DEADLINE_TOO_FAR)
    return until.astimezone(UTC).isoformat(timespec="seconds")


def check_editable(record: Nomination, now: datetime | None = None) -> None:
    """Refuse, with the sentence the student needs, a change this nomination cannot take.

    A draft takes changes. So does a nomination on hold, until its deadline: the
    student is adding what the reviewer asked for. Anything else is with a
    reviewer, or settled.
    """
    if record.stage is Stage.DRAFT:
        return
    if record.stage is Stage.ON_HOLD:
        if record.hold_has_ended(now):
            raise TransitionError(hold_ended_message(record))
        return
    raise TransitionError(NOT_A_DRAFT)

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
    updated_at  TEXT NOT NULL,
    -- Which Head of Department has it (src/routing). route_state is one of:
    --   pool     no one in particular: every Committee member sees it
    --   routing  just submitted, being routed: nobody sees it for that moment
    --   assigned one Head of Department (assigned_to) has it
    --   waiting  every Head of Department in its domain is full: it moves on its own
    assigned_to TEXT NOT NULL DEFAULT '',
    route_state TEXT NOT NULL DEFAULT 'pool',
    routing     TEXT NOT NULL DEFAULT '{}',
    -- While on hold: the moment the student's time to add what was asked ends,
    -- UTC. Empty at every other stage.
    hold_until  TEXT NOT NULL DEFAULT '',
    -- The deadline whose passing the student has been told about. Their portal
    -- says it once, and again only for a later deadline. Kept here, not in the
    -- browser, which forgets it on a new link to the portal or another device.
    hold_told   TEXT NOT NULL DEFAULT '',
    -- What the Standing Committee granted when it passed this on: the course and
    -- how much of it (src/workflow/grant.py). Cleared when the student sends it
    -- again, because a new round is decided afresh.
    granted     TEXT NOT NULL DEFAULT '{}',
    -- What a queue row shows of the payload, kept beside it so a list reads no
    -- payload: today the CGPA the student stated (see ``_glance``). Rewritten
    -- whenever the payload is.
    glance      TEXT NOT NULL DEFAULT '{}'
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
    -- The credential identifier Stage A read off the page, folded to its
    -- comparable form. Held here so the claim ledger can be written from rows
    -- that already exist, without re-reading a file at submission time.
    credential_id TEXT NOT NULL DEFAULT '',
    -- What Stage A made of the page. Held here so a decision can write the
    -- learning corpus (src/learning/) from rows that already exist, in the one
    -- moment the page and the decision are both in hand.
    document_type TEXT NOT NULL DEFAULT '',
    issuer        TEXT NOT NULL DEFAULT '',
    -- A reviewer's reading of the page (src/api/portal.py, _held_view), kept so the
    -- page is read once instead of on the first open after every server start - a
    -- scan's OCR alone measured 25 s. Made on this server from the page's own bytes,
    -- never taken from a browser, and deleted with the row. ``reading_version`` names
    -- the reading rules it was made under; under any other rules it is read again.
    reading         TEXT NOT NULL DEFAULT '',
    reading_version TEXT NOT NULL DEFAULT '',
    added_at      TEXT NOT NULL,
    PRIMARY KEY (nomination_id, document_id)
);

-- Pictures of issuers' own pages, taken when this system opened them
-- (src/verification/capture.py).
--
-- A picture is taken when a student uploads a file, before any nomination exists,
-- so it is first held against the student and the document with an empty
-- ``nomination_id``. Attaching that document to a nomination copies the row to the
-- nomination, which is the copy a reviewer sees. Stored here rather than carried in
-- the draft's payload because the payload passes through the student's browser, and
-- a picture meant to show the committee what the issuer said must not be one the
-- student could have swapped.
--
-- Retention follows the documents (design rules §5): a nomination's copies are
-- deleted in the same transaction as its evidence, and a copy never attached is
-- deleted once it is older than ``STAGED_CAPTURE_HOURS``.
CREATE TABLE IF NOT EXISTS issuer_captures (
    student_id    TEXT NOT NULL,
    document_id   TEXT NOT NULL,
    nomination_id TEXT NOT NULL DEFAULT '',
    issuer        TEXT NOT NULL,
    url           TEXT NOT NULL,
    final_url     TEXT NOT NULL,
    captured_at   TEXT NOT NULL,
    name_sought   INTEGER NOT NULL DEFAULT 0,
    names_holder  INTEGER NOT NULL DEFAULT 0,
    marked        INTEGER NOT NULL DEFAULT 0,
    media_type    TEXT NOT NULL,
    image         BLOB NOT NULL,
    -- The page's visible words, for comparing the name a nomination gives.
    page_text     TEXT NOT NULL DEFAULT '',
    -- Where the opened address came from: qr_code, printed, given or built.
    address_source TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (student_id, document_id, nomination_id)
);

-- Which document has already backed which nomination.
--
-- The one table here that outlives a decision. ``evidence`` is purged the moment
-- a nomination settles, which is correct retention (design rules §5) and is also
-- what leaves an approved prior claim with no row to match against - the only
-- case docs/data_gaps.md §7 is really about. This table closes that without
-- weakening the retention property, because it holds a hash and an identifier
-- and never a page.
--
-- It records; it does not rule. The guide does not say whether one achievement
-- may support more than one benefit, so nothing reads this table and decides a
-- second claim is disallowed (design rules §13).
--
-- ``student_id`` is here only so a report can say whether the earlier nomination
-- was the same student's. It is already the pseudonymous handle every other
-- table carries, and no output built from it names a person
-- (design rules §2, rule 8).
CREATE TABLE IF NOT EXISTS claim_ledger (
    entry_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash  TEXT NOT NULL,
    credential_id TEXT NOT NULL DEFAULT '',
    label         TEXT NOT NULL DEFAULT '',
    nomination_id TEXT NOT NULL,
    student_id    TEXT NOT NULL,
    category      TEXT NOT NULL,
    -- The stage that nomination stands at now. Not a claim that this particular
    -- page carried the decision: a nomination is settled as a whole.
    outcome       TEXT NOT NULL,
    recorded_at   TEXT NOT NULL,
    settled_at    TEXT NOT NULL DEFAULT '',
    UNIQUE (nomination_id, content_hash)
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

-- One row per signed-in tab. `token` holds the SHA-256 of the token the browser
-- carries, never the token: a copy of this file is not a way to sign in as
-- anyone (server_key.token_digest). A session ends when it is closed, when it has
-- been idle too long, or when it reaches its absolute lifetime, whichever is first.
CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    role       TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    -- Which nomination category a Category Incharge signed in to hold. Empty for
    -- every other role. An Incharge holds one category per session, so this is
    -- the scope of everything they can see and every action they can take.
    category   TEXT NOT NULL DEFAULT '',
    opened_at  TEXT NOT NULL,
    last_seen  TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL DEFAULT '',
    -- Empty while the session is open. Set when a newer sign-in to the same account
    -- ended it: the token no longer works, and the reason is what its tab is told.
    ended_reason TEXT NOT NULL DEFAULT ''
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
CREATE INDEX IF NOT EXISTS idx_ledger_hash ON claim_ledger(content_hash);
CREATE INDEX IF NOT EXISTS idx_ledger_credential ON claim_ledger(credential_id);
CREATE INDEX IF NOT EXISTS idx_ledger_nomination ON claim_ledger(nomination_id);
CREATE INDEX IF NOT EXISTS idx_captures_nomination ON issuer_captures(nomination_id);
"""

# How long a picture taken at upload waits to be attached to a nomination before it
# is deleted. A draft is prepared in one sitting - upload, read, save - so a day is
# generous, and a picture nobody attached shows a name for no reason.
STAGED_CAPTURE_HOURS = 24

# How long a session lives. Idle: no request at all for this long ends it - an open
# tab polls its queue every few seconds, so only a closed or abandoned tab gets
# there. Absolute: however busy, a token stops working this long after sign-in, so
# a token copied off a shared machine is worth hours, not weeks.
SESSION_IDLE_MINUTES = 60
SESSION_MAX_HOURS = 12
# last_seen is written at most this often, so a tab polling every four seconds
# costs one write a minute rather than fifteen.
SESSION_TOUCH_SECONDS = 60
# Sessions one handle may hold open at once through the developer door, which the
# test suite uses. A real sign-in is exclusive: it ends the account's other sessions.
MAX_SESSIONS_PER_ACCOUNT = 20
# Why a session that still has a row stopped working. The row is kept until it would
# have expired anyway, so the window left behind can be told what happened.
SIGNED_IN_ELSEWHERE = "signed_in_elsewhere"

IDLE_ENV = "PORTAL_SESSION_IDLE_MINUTES"
LIFETIME_ENV = "PORTAL_SESSION_MAX_HOURS"


def _minutes_from_env(name: str, default: int, floor: int, ceiling: int) -> int:
    """A whole-number setting from the environment, clamped to a sane range."""
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        return default
    return max(floor, min(ceiling, value))


def session_idle() -> timedelta:
    """How long a session may go without a request."""
    return timedelta(minutes=_minutes_from_env(IDLE_ENV, SESSION_IDLE_MINUTES, 5, 24 * 60))


def session_lifetime() -> timedelta:
    """How long a session may live from sign-in, however busy."""
    return timedelta(hours=_minutes_from_env(LIFETIME_ENV, SESSION_MAX_HOURS, 1, 72))


# A file this big is not a certificate, and a packet this big is not a nomination.
# Checked when a page is attached, because that is where the bytes are stored.
MAX_EVIDENCE_FILES = 20
MAX_EVIDENCE_BYTES_PER_STUDENT = 200 * 1024 * 1024
# Drafts one student may hold at once. A draft costs a row and its pages; a student
# preparing honestly has a handful, and a loop creating them has thousands.
MAX_OPEN_DRAFTS = 40
# Nominations one student may have with reviewers at once. Each one holds a place
# on a Head of Department's desk (src/routing), and a student submitting dozens at
# once would fill a whole domain's desks while everyone else waited.
MAX_UNDER_REVIEW = 10


class LimitReached(ValueError):
    """A write that would take a student past one of the limits above."""


ROUTE_STATES = frozenset({"pool", "routing", "assigned", "waiting"})

# Every column of a nomination but its prepared payload, which reads back as empty.
# For lists that show no part of it: the payload is the eligibility, the packet and
# every page's reading, tens of kilobytes a row, and a queue poll has no use for it.
# The one figure a row does show is in ``glance``, written beside the payload:
# reading it out of five hundred payloads took 19 ms a list against under 1 ms
# (10 November 2026).
LIST_COLUMNS = (
    "n.id, n.student_id, n.stage, n.category, n.title, '{}' AS payload, n.identity,"
    " n.reason, n.created_at, n.updated_at, n.assigned_to, n.route_state, n.routing,"
    " n.hold_until, n.hold_told, n.granted, n.glance"
)

# The answer when two people move the same nomination at the same moment, and the
# second one's view of it is already out of date.
CHANGED_UNDERNEATH = (
    "This nomination changed while you had it open. Reload it to see where it is "
    "now, then decide again."
)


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
    # Which Head of Department has it, and why (src/routing).
    assigned_to: str = ""
    route_state: str = "pool"
    routing: dict[str, Any] = field(default_factory=dict)
    # While on hold, when the student's time ends (UTC, ISO). Empty otherwise.
    hold_until: str = ""
    # The deadline whose passing the student has been told about (``tell_hold_ended``).
    hold_told: str = ""
    # What the Committee granted when it passed this on (src/workflow/grant.py),
    # as Grant.to_json() keeps it. Empty until then.
    granted: dict[str, Any] = field(default_factory=dict)
    # What a queue row shows of the payload (``_glance``): present on a row read
    # for a list, where the payload itself is left out.
    glance: dict[str, Any] = field(default_factory=dict)

    def hold_has_ended(self, now: datetime | None = None) -> bool:
        """Whether this nomination is on hold and its deadline has passed."""
        if self.stage is not Stage.ON_HOLD or not self.hold_until:
            return False
        return (now or datetime.now(UTC)).isoformat(timespec="seconds") > self.hold_until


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
    # Folded credential identifier, empty when the document printed none.
    credential_id: str = ""


@dataclass(frozen=True)
class Session:
    """Who is acting, for as long as this token lives."""

    token: str
    role: Role
    subject_id: str
    # The category a Category Incharge is holding, or None for anyone else. Set
    # when the session opens and never changed: to act for another category, an
    # Incharge signs in again. That keeps the scope of a session a fixed fact
    # rather than something a request can widen.
    category: Category | None = None


def _now() -> str:
    """UTC, second precision, sortable as text."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _hours_ago(hours: int) -> str:
    """The moment ``hours`` before now, in the same sortable form as ``_now``."""
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")


def _to_capture(row: sqlite3.Row) -> PageCapture:
    """One stored picture of an issuer's page, as the verification layer holds it."""
    return PageCapture(
        url=row["url"],
        final_url=row["final_url"],
        issuer_name=row["issuer"],
        captured_at=row["captured_at"],
        image=bytes(row["image"] or b""),
        name_sought=bool(row["name_sought"]),
        names_holder=bool(row["names_holder"]),
        marked=bool(row["marked"]),
        media_type=row["media_type"],
        page_text=row["page_text"] or "",
        address_source=row["address_source"] or "",
    )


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
        # A server that was down past a picture's expiry sweeps it on the way up,
        # rather than holding it until the next upload happens to.
        self._sweep_staged_captures(bootstrap)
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
        for column, default in (
            ("assigned_to", "''"),
            ("route_state", "'pool'"),
            ("routing", "'{}'"),
            ("hold_until", "''"),
            ("granted", "'{}'"),
            ("glance", "'{}'"),
            ("hold_told", "''"),
        ):
            if column not in present:
                logger.info("Adding the %s column to an existing nominations table.", column)
                connection.execute(
                    f"ALTER TABLE nominations ADD COLUMN {column} TEXT NOT NULL DEFAULT {default}"
                )
        if "glance" not in present:
            # Once, for the nominations saved before the column existed: each row's
            # figure is taken from its own payload, by the rule ``_glance`` keeps.
            filled = 0
            for row in connection.execute("SELECT id, payload FROM nominations").fetchall():
                try:
                    shown = _glance(json.loads(row["payload"] or "{}"))
                except ValueError:
                    continue
                if shown:
                    connection.execute(
                        "UPDATE nominations SET glance = ? WHERE id = ?",
                        (json.dumps(shown), row["id"]),
                    )
                    filled += 1
            if filled:
                logger.info("Kept the queue row's figure for %d existing nomination(s).", filled)

        in_evidence = {
            row["name"] for row in connection.execute("PRAGMA table_info(evidence)")
        }
        if "credential_id" not in in_evidence:
            logger.info("Adding the credential_id column to an existing evidence table.")
            connection.execute(
                "ALTER TABLE evidence ADD COLUMN credential_id TEXT NOT NULL DEFAULT ''"
            )
        for column in ("document_type", "issuer", "reading", "reading_version"):
            if column not in in_evidence:
                logger.info("Adding the %s column to an existing evidence table.", column)
                connection.execute(
                    f"ALTER TABLE evidence ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                )

        in_captures = {
            row["name"] for row in connection.execute("PRAGMA table_info(issuer_captures)")
        }
        for column in ("page_text", "address_source"):
            if column not in in_captures:
                logger.info("Adding the %s column to an existing issuer_captures table.", column)
                connection.execute(
                    f"ALTER TABLE issuer_captures ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                )

        in_sessions = {
            row["name"] for row in connection.execute("PRAGMA table_info(sessions)")
        }
        if "category" not in in_sessions:
            logger.info("Adding the category column to an existing sessions table.")
            connection.execute(
                "ALTER TABLE sessions ADD COLUMN category TEXT NOT NULL DEFAULT ''"
            )
        for column in ("last_seen", "expires_at", "ended_reason"):
            if column not in in_sessions:
                logger.info("Adding the %s column to an existing sessions table.", column)
                connection.execute(
                    f"ALTER TABLE sessions ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                )
        # Sessions written before tokens were stored hashed hold the token itself,
        # 32 hex characters. They are dropped rather than hashed in place: a token
        # that sat in this file in the clear may have been copied, and signing in
        # again costs nothing. Rows without an expiry predate expiry and go too.
        dropped = connection.execute(
            "DELETE FROM sessions WHERE length(token) != 64 OR expires_at = ''"
        ).rowcount
        if dropped:
            logger.info("Closed %d session(s) stored before tokens were hashed.", dropped)

        # A database written before the chain was corrected holds "hod" roles and
        # "hod_review" stages. Those strings are not members of the enums any
        # more, so Role(row["role"]) would raise on the first read of an old demo
        # database. Rewriting them is safe because the desk did not change hands:
        # what this software called the Head of School is the desk the Division
        # runs as the Category Incharge, and a nomination category - fixed when it
        # is created - already says which Incharge that is.
        connection.execute(
            "UPDATE nominations SET stage = ? WHERE stage = ?",
            (Stage.INCHARGE_REVIEW.value, "hod_review"),
        )
        for column in ("source", "destination"):
            connection.execute(
                f"UPDATE events SET {column} = ? WHERE {column} = ?",  # noqa: S608
                (Stage.INCHARGE_REVIEW.value, "hod_review"),
            )
        connection.execute(
            "UPDATE events SET actor_role = ? WHERE actor_role = ?",
            (Role.INCHARGE.value, "hod"),
        )
        # Old sessions are dropped rather than rewritten: an Incharge session
        # needs a category, and there is no honest way to guess which one a
        # Head of School token had been holding. Signing in again costs nothing.
        connection.execute("DELETE FROM sessions WHERE role = ?", ("hod",))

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

    def open_session(
        self,
        role: Role,
        subject_id: str,
        category: Category | None = None,
        *,
        exclusive: bool = False,
    ) -> Session:
        """Issue a token for a role. No password or code reaches this method.

        Who is acting is settled before this is called: POST /api/login checks a
        password against src/workflow/accounts.py first, and the developer door
        (PORTAL_OPEN_SIGN_IN) takes the caller's word. Nothing here authenticates
        into UMS (design rules §2, rules 4 and 5).

        ``exclusive`` is how a real sign-in opens: every other open session of the
        same account ends in the same write, marked so its window can be told it was
        signed in somewhere else. One account, one live session.

        A Category Incharge must name the category they are holding, because
        there is one Incharge per category and a session that does not say which
        one cannot be scoped. Every other role must not name one: silently
        ignoring a category on a Committee session would let a caller believe
        the Committee had been narrowed when it had not.
        """
        if role is Role.INCHARGE and category is None:
            raise ValueError(
                "A Category Incharge session must name the category being held. "
                "There is one Incharge per category, so a session without one "
                "has no queue to show."
            )
        if role is not Role.INCHARGE and category is not None:
            raise ValueError(
                f"Only a Category Incharge session carries a category; "
                f"{ROLE_LABELS[role]} does not."
            )

        # 256 random bits. Handed to the browser once, here; the table keeps only
        # its hash, so nothing read back out of the database is a way in.
        token = secrets.token_urlsafe(32)
        opened = datetime.now(UTC)
        stamp = opened.isoformat(timespec="seconds")
        expires = (opened + session_lifetime()).isoformat(timespec="seconds")
        with self._connection as connection:
            if exclusive:
                connection.execute(
                    "UPDATE sessions SET ended_reason = ?"
                    " WHERE role = ? AND subject_id = ? AND ended_reason = ''",
                    (SIGNED_IN_ELSEWHERE, role.value, subject_id),
                )
            connection.execute(
                "INSERT INTO sessions (token, role, subject_id, category, opened_at,"
                " last_seen, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    token_digest(token),
                    role.value,
                    subject_id,
                    category.value if category else "",
                    stamp,
                    stamp,
                    expires,
                ),
            )
            # The oldest sign-ins beyond the cap are closed, newest kept.
            connection.execute(
                "DELETE FROM sessions WHERE role = ? AND subject_id = ? AND token NOT IN ("
                " SELECT token FROM sessions WHERE role = ? AND subject_id = ?"
                " ORDER BY opened_at DESC, rowid DESC LIMIT ?)",
                (role.value, subject_id, role.value, subject_id, MAX_SESSIONS_PER_ACCOUNT),
            )
            self._sweep_sessions(connection, opened)
        return Session(token=token, role=role, subject_id=subject_id, category=category)

    @staticmethod
    def _sweep_sessions(connection: sqlite3.Connection, now: datetime) -> None:
        """Delete every session that has expired or gone idle, whoever held it."""
        connection.execute(
            "DELETE FROM sessions WHERE expires_at <= ? OR last_seen <= ?",
            (
                now.isoformat(timespec="seconds"),
                (now - session_idle()).isoformat(timespec="seconds"),
            ),
        )

    def resolve_session(self, token: str) -> Session | None:
        """The session behind a token, or None when there is none, or it has ended.

        An expired or idle session is deleted as it is found, so a token that
        stopped working stays stopped even if the clock is later wound back.
        """
        if not token or len(token) > 256:
            return None
        digest = token_digest(token)
        row = self._connection.execute(
            "SELECT role, subject_id, category, last_seen, expires_at, ended_reason"
            " FROM sessions WHERE token = ?",
            (digest,),
        ).fetchone()
        if row is None or row["ended_reason"]:
            return None

        now = datetime.now(UTC)
        stamp = now.isoformat(timespec="seconds")
        idle_since = (now - session_idle()).isoformat(timespec="seconds")
        if row["expires_at"] <= stamp or row["last_seen"] <= idle_since:
            with self._connection as connection:
                connection.execute("DELETE FROM sessions WHERE token = ?", (digest,))
            return None

        touched = (now - timedelta(seconds=SESSION_TOUCH_SECONDS)).isoformat(timespec="seconds")
        if row["last_seen"] <= touched:
            with self._connection as connection:
                connection.execute(
                    "UPDATE sessions SET last_seen = ? WHERE token = ?", (stamp, digest)
                )

        held = row["category"]
        return Session(
            token=token,
            role=Role(row["role"]),
            subject_id=row["subject_id"],
            category=Category(held) if held else None,
        )

    def session_end_reason(self, token: str) -> str | None:
        """Why a token that no longer works stopped, when that is still known.

        ``SIGNED_IN_ELSEWHERE`` for a session a newer sign-in ended; None when the
        token was never issued, was signed out, or has aged out of the table.
        """
        if not token or len(token) > 256:
            return None
        row = self._connection.execute(
            "SELECT ended_reason FROM sessions WHERE token = ?", (token_digest(token),)
        ).fetchone()
        return (row["ended_reason"] or None) if row is not None else None

    def close_session(self, token: str) -> None:
        """Forget a token."""
        with self._connection as connection:
            connection.execute("DELETE FROM sessions WHERE token = ?", (token_digest(token),))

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
        drafts = self._connection.execute(
            "SELECT count(*) FROM nominations WHERE student_id = ? AND stage = ?",
            (student_id, Stage.DRAFT.value),
        ).fetchone()[0]
        if drafts >= MAX_OPEN_DRAFTS:
            raise LimitReached(
                f"You already have {drafts} drafts open. Submit or finish one of them "
                "before starting another."
            )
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
            glance=_glance(payload),
        )
        self._connection.execute(
            "INSERT INTO nominations (id, student_id, stage, category, title, payload,"
            " identity, reason, created_at, updated_at, glance)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                json.dumps(record.glance),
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
        """Replace a draft's prepared content: a draft, or one on hold before its deadline."""
        record = self.get(nomination_id)
        if record is None:
            raise KeyError(nomination_id)
        check_editable(record)
        with self._connection as connection:
            # Still at that stage at the moment of writing, not only when it was
            # read: a submission landing between the two must not be followed by an
            # edit. A hold's deadline is checked in the same statement for the same
            # reason.
            changed = connection.execute(
                "UPDATE nominations SET payload = ?, glance = ?, title = ?, identity = ?,"
                " updated_at = ?"
                " WHERE id = ? AND stage = ? AND (stage != ? OR hold_until >= ?)",
                (
                    json.dumps(payload),
                    json.dumps(_glance(payload)),
                    title,
                    json.dumps(asdict(identity if identity is not None else record.identity)),
                    _now(),
                    nomination_id,
                    record.stage.value,
                    Stage.ON_HOLD.value,
                    _now(),
                ),
            )
            if changed.rowcount != 1:
                current = self.get(nomination_id)
                if current is not None and current.hold_has_ended():
                    raise TransitionError(hold_ended_message(current))
                raise TransitionError(NOT_A_DRAFT)
        return self.get(nomination_id)  # type: ignore[return-value]

    def tell_hold_ended(self, nomination_id: str, student_id: str) -> bool:
        """Record that a student has been told their hold's time is up.

        The student's portal says so once, in a box at the first sign-in that finds
        it, and asks the server whether it has said so already: the browser cannot
        know on a new link to the portal, in a second browser or on a phone.

        True when the hold is this student's and its deadline has passed, so the
        deadline is now marked as told; False otherwise. Marking it again changes
        nothing and is still True.

        Neither the stage nor ``updated_at`` changes. Nothing a reviewer reads has
        moved, so a reviewer's open view is not made out of date by it. A later
        deadline is a different value and is told again when it passes: an
        extension must be later than this one, and a new hold must end after now,
        which is after any deadline already told.
        """
        with self._connection as connection:
            marked = connection.execute(
                "UPDATE nominations SET hold_told = hold_until"
                " WHERE id = ? AND student_id = ? AND stage = ? AND hold_until != ''"
                " AND hold_until < ?",
                (nomination_id, student_id, Stage.ON_HOLD.value, _now()),
            )
        return marked.rowcount == 1

    def visible_to(
        self,
        role: Role,
        subject_id: str,
        category: Category | None = None,
        *,
        with_payload: bool = True,
    ) -> list[Nomination]:
        """Everything this role is allowed to see, newest first.

        The rule itself is ``_visibility``. ``with_payload=False`` leaves each
        nomination's prepared payload out - a queue row shows none of it, and on a
        busy desk the payloads were most of what every poll read and parsed.
        """
        rule = self._visibility(role, subject_id, category)
        if rule is None:
            return []
        condition, parameters = rule
        columns = "n.*" if with_payload else LIST_COLUMNS
        rows = self._connection.execute(
            f"SELECT {columns} FROM nominations n WHERE {condition}"  # noqa: S608
            " ORDER BY n.updated_at DESC",
            parameters,
        ).fetchall()
        return [_to_nomination(row) for row in rows]

    def can_see(
        self,
        role: Role,
        subject_id: str,
        nomination_id: str,
        category: Category | None = None,
    ) -> bool:
        """Whether this role may open this specific nomination.

        The same rule as the queue the screen draws (``_visibility``), asked of one
        row. Until 25 October 2026 this read the caller's whole queue, payloads and
        all, on every page a reviewer opened.
        """
        rule = self._visibility(role, subject_id, category)
        if rule is None:
            return False
        condition, parameters = rule
        found = self._connection.execute(
            f"SELECT 1 FROM nominations n WHERE n.id = ? AND ({condition})",  # noqa: S608
            (nomination_id, *parameters),
        ).fetchone()
        return found is not None

    def _visibility(
        self, role: Role, subject_id: str, category: Category | None
    ) -> tuple[str, tuple[str, ...]] | None:
        """What this role may see, as a condition on ``nominations n`` and its values.

        One rule for the queue a screen draws and for whether one nomination may be
        opened, so the two cannot drift apart. None means nothing at all.

        A student sees their own work at any stage. The Standing Committee sees
        what is waiting for it and what it has already handled. A Category
        Incharge sees only what the Committee passed on **in the one category
        they are holding** - a returned nomination is absent from this query, so
        it cannot reach that screen by any route, and neither can the work that
        belongs to a different Incharge.

        **Every role is matched explicitly and anything else sees nothing.** This
        used to end in a bare fallback that returned the second reviewer queue,
        which meant adding a role to the enum silently granted it that queue -
        exactly what happened when Role.ADMIN was added for the benefit catalogue.
        A visibility rule that widens by default is wrong however carefully the
        enum is maintained.
        """
        if role is Role.STUDENT:
            return "n.student_id = ?", (subject_id,)

        if role is Role.COMMITTEE:
            # A nomination routed to one Head of Department is theirs alone: the
            # member it went to sees it, and so does anyone on the Committee who
            # has already acted on it. One in the pool - nobody's in particular,
            # which is everything when no profiles are set up - is everyone's, as
            # the Committee always was. One being routed, or waiting for a Head of
            # Department in its domain to have room, is nobody's until it lands.
            # A nomination on hold stays where it was: with the Head of Department
            # who held it, or in the pool - it waits for the student on the same
            # desk, and the student sending it back returns it there.
            settled = (
                Stage.INCHARGE_REVIEW.value,
                Stage.ACCEPTED.value,
                Stage.RETURNED.value,
                Stage.REJECTED.value,
                Stage.ON_HOLD.value,
            )
            return (
                "(n.stage IN (?, ?, ?, ?, ?, ?) AND n.route_state = 'pool')"
                " OR (n.stage IN (?, ?, ?, ?, ?, ?) AND n.route_state = 'assigned'"
                "     AND n.assigned_to = ?)"
                " OR (n.stage IN (?, ?, ?, ?, ?) AND EXISTS (SELECT 1 FROM events e"
                "     WHERE e.nomination_id = n.id AND e.actor_role = ? AND e.actor_id = ?))",
                (
                    Stage.COMMITTEE_REVIEW.value, *settled,
                    Stage.COMMITTEE_REVIEW.value, *settled, subject_id,
                    *settled, Role.COMMITTEE.value, subject_id,
                ),
            )

        if role is Role.INCHARGE:
            # An Incharge holding no category holds nothing. open_session refuses
            # to create such a session, so reaching here means one was built by
            # another path; an empty queue is the safe reading of that, not the
            # whole stage.
            if category is None:
                logger.warning(
                    "A Category Incharge session with no category asked for a "
                    "queue; returning nothing."
                )
                return None
            # Only what reached this stage or passed through it, and only in the
            # held category. A nomination the Committee returned never entered
            # INCHARGE_REVIEW, so it has no event with that destination and is not
            # selected. One belonging to another category fails the first test.
            return (
                "n.category = ?"
                " AND (n.stage IN (?, ?)"
                "      OR EXISTS (SELECT 1 FROM events e WHERE e.nomination_id = n.id"
                "                 AND e.destination = ?))",
                (
                    category.value,
                    Stage.INCHARGE_REVIEW.value,
                    Stage.ACCEPTED.value,
                    Stage.INCHARGE_REVIEW.value,
                ),
            )

        # Any other role - the internal team maintaining the benefit catalogue, or
        # a role added later - takes no part in the nomination workflow and sees
        # nothing. Logged rather than silent: reaching here means a route admitted
        # a role it should have refused first.
        logger.warning(
            "%s has no nomination visibility; returning an empty queue.", role.value
        )
        return None

    # -- transitions -------------------------------------------------------

    def apply(
        self,
        nomination_id: str,
        role: Role,
        actor_id: str,
        action: Action,
        reason: str = "",
        hold_until: datetime | None = None,
        grant: Grant | None = None,
    ) -> Nomination:
        """Move a nomination, recording who moved it in the same transaction.

        The legality check happens in ``models.next_stage`` before anything is
        written, so an illegal move leaves no trace and changes nothing.

        ``hold_until`` is the deadline a hold gives the student, and the new one an
        extension sets. Nothing else takes one. A held nomination the student sends
        back after its deadline is refused here: the reviewer set the time, and the
        reviewer decides what happens after it (design rules §2, rule 1).

        ``grant`` is what the Committee granted on passing it on, kept on the row and
        said in the history line of the same move. A send clears it: a new round is
        decided afresh.
        """
        record = self.get(nomination_id)
        if record is None:
            raise KeyError(nomination_id)

        if role is Role.STUDENT and record.student_id != actor_id:
            raise PermissionError("A student may only act on their own nomination.")
        destination = next_stage(role, action, record.stage, reason)
        now = datetime.now(UTC)
        stamp = now.isoformat(timespec="seconds")
        deadline = ""
        if action in (Action.HOLD, Action.EXTEND):
            deadline = _checked_deadline(hold_until, now)
            if action is Action.EXTEND and record.hold_until and deadline <= record.hold_until:
                raise TransitionError(
                    EXTEND_NOT_LATER.format(until=deadline_label(record.hold_until))
                )
        elif hold_until is not None:
            raise TransitionError(
                "Only putting a nomination on hold, or extending a hold, sets a deadline."
            )
        if role is Role.STUDENT and record.hold_has_ended(now):
            raise TransitionError(hold_ended_message(record))
        from_hold = record.stage is Stage.ON_HOLD

        # Read before the transaction below deletes them. This is the only moment
        # the page and the decision about it exist together: a minute later the
        # retention rule has run and the bytes are gone (design rules §5).
        settling = destination in SETTLED_STAGES
        held = self._held_for_learning(nomination_id) if settling else []

        with self._connection:
            # The write lock is taken now, not at the first write, so what is read
            # inside this block cannot change before the move lands. Without it,
            # twenty submissions sent in parallel all counted the same nine under
            # review and all went through a limit of ten.
            if self._connection.in_transaction:  # pragma: no cover - nothing leaves one open
                self._connection.commit()
            self._connection.execute("BEGIN IMMEDIATE")
            # A held nomination already holds its place with the reviewer, so
            # sending it back is not a new claim on the limit.
            if action is Action.SUBMIT and not from_hold:
                under_review = self._connection.execute(
                    "SELECT count(*) FROM nominations WHERE student_id = ? AND stage IN (?, ?, ?)",
                    (
                        record.student_id,
                        Stage.COMMITTEE_REVIEW.value,
                        Stage.INCHARGE_REVIEW.value,
                        Stage.ON_HOLD.value,
                    ),
                ).fetchone()[0]
                if under_review >= MAX_UNDER_REVIEW:
                    raise LimitReached(
                        f"You already have {under_review} nominations with reviewers. Wait for "
                        "one of them to be decided before submitting another."
                    )
            event_reason = reason.strip()
            # Compare-and-set on the stage this move was checked against. Two
            # reviewers pressing different buttons on one nomination at the same
            # moment would otherwise both pass the check above, both write, and
            # leave a history holding two decisions of which only the last stuck.
            # The second one now changes nothing and is told why.
            if action is Action.EXTEND:
                # The stage and the list of what to add stay as they are; only the
                # deadline moves, and the history says to when.
                moved = self._connection.execute(
                    "UPDATE nominations SET hold_until = ?, updated_at = ?"
                    " WHERE id = ? AND stage = ?",
                    (deadline, stamp, nomination_id, record.stage.value),
                )
                event_reason = f"Deadline moved to {deadline_label(deadline)}." + (
                    f" {event_reason}" if event_reason else ""
                )
            else:
                # A student's send-back must still be inside the deadline at the
                # moment it is written, not only when it was read.
                moved = self._connection.execute(
                    "UPDATE nominations SET stage = ?, reason = ?, updated_at = ?, hold_until = ?"
                    " WHERE id = ? AND stage = ? AND (stage != ? OR ? != ? OR hold_until >= ?)",
                    (
                        destination.value,
                        reason.strip(),
                        stamp,
                        deadline,
                        nomination_id,
                        record.stage.value,
                        Stage.ON_HOLD.value,
                        role.value,
                        Role.STUDENT.value,
                        stamp,
                    ),
                )
                if action is Action.HOLD:
                    event_reason = f"{event_reason}\n\nTo be added by {deadline_label(deadline)}."
            if action is Action.SUBMIT and moved.rowcount == 1 and not from_hold:
                # Out of sight until routing has decided whose it is, so nobody on
                # the Committee sees - or takes - a nomination on its way to someone.
                self._connection.execute(
                    "UPDATE nominations SET route_state = 'routing', assigned_to = ''"
                    " WHERE id = ?",
                    (nomination_id,),
                )
            if moved.rowcount != 1:
                # The deadline passing between the read above and this write is the
                # one change a student can meet here that is not somebody else's move.
                if from_hold and role is Role.STUDENT and record.hold_until < stamp:
                    raise TransitionError(hold_ended_message(record))
                raise TransitionError(CHANGED_UNDERNEATH)
            if grant is not None:
                self._connection.execute(
                    "UPDATE nominations SET granted = ? WHERE id = ?",
                    (json.dumps(grant.to_json()), nomination_id),
                )
                event_reason = (f"{event_reason}\n\n" if event_reason else "") + (
                    f"Granted: {grant.describe()}."
                )
            elif action is Action.SUBMIT:
                self._connection.execute(
                    "UPDATE nominations SET granted = '{}' WHERE id = ?", (nomination_id,)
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
                    event_reason,
                    stamp,
                ),
            )
            # A submission is the moment a document becomes a claim, so it is
            # the moment the ledger records one. A draft is not a submission
            # (design rules §2, rule 3), so nothing is written before this.
            if action is Action.SUBMIT:
                self._record_claims(self._connection, record, destination, stamp)

            # The ledger tracks where the nomination it belongs to has got to,
            # which is the whole of what a later reviewer needs from it.
            self._connection.execute(
                "UPDATE claim_ledger SET outcome = ?, settled_at = ? WHERE nomination_id = ?",
                (
                    destination.value,
                    stamp if destination in SETTLED_STAGES else "",
                    nomination_id,
                ),
            )

            # Retention, enforced at the moment it becomes due. ACCEPTED and
            # REJECTED are the stages with no further review outstanding, so they
            # are the ones that purge - a RETURNED nomination keeps its evidence
            # because the student is expected to resubmit it, and making them
            # re-upload everything would be a penalty the guide does not impose.
            #
            # The ledger row survives this deliberately: it holds a hash, not a
            # page, and the approved prior claim is precisely the case a later
            # reviewer has no other way to learn about (docs/data_gaps.md §7).
            if destination in SETTLED_STAGES:
                # The pictures of issuers' pages go with the pages: each shows the
                # student's name, and the decision they were kept for is made. That
                # includes the copy held from the upload, which would otherwise wait
                # out its day for an attachment that has already happened.
                self._delete_captures(self._connection, record.student_id, nomination_id)
                self._connection.execute(
                    "DELETE FROM evidence WHERE nomination_id = ?", (nomination_id,)
                )

        # After the commit, and never inside it. Measuring a page renders it, which
        # is far too slow to hold a write transaction open for, and a measurement
        # that fails must lose one training sample rather than a person's decision.
        if settling and held:
            self._record_for_learning(record, destination, held)
        if settling:
            self._learn_typed_level(record, destination)

        return self.get(nomination_id)  # type: ignore[return-value]

    # ----------------------------------------------------------------------
    # Routing (src/routing): whose desk a submitted nomination is on
    # ----------------------------------------------------------------------

    def set_route(
        self, nomination_id: str, state: str, assigned_to: str, routing: dict[str, Any]
    ) -> None:
        """Record where routing put a nomination."""
        if state not in ROUTE_STATES:
            raise ValueError(f"not a route state: {state}")
        with self._connection as connection:
            connection.execute(
                "UPDATE nominations SET route_state = ?, assigned_to = ?, routing = ?"
                " WHERE id = ?",
                (state, assigned_to, json.dumps(routing), nomination_id),
            )

    def open_by_student(self) -> dict[str, int]:
        """How many of each student's nominations are on a Head of Department's desk now."""
        rows = self._connection.execute(
            "SELECT student_id, count(*) AS open FROM nominations"
            " WHERE stage = ? AND route_state = 'assigned' GROUP BY student_id",
            (Stage.COMMITTEE_REVIEW.value,),
        ).fetchall()
        return {row["student_id"]: int(row["open"]) for row in rows}

    def open_assignments(self) -> dict[str, int]:
        """How many nominations each Head of Department has open right now."""
        rows = self._connection.execute(
            "SELECT assigned_to, count(*) AS open FROM nominations"
            " WHERE stage = ? AND route_state = 'assigned' GROUP BY assigned_to",
            (Stage.COMMITTEE_REVIEW.value,),
        ).fetchall()
        return {row["assigned_to"]: int(row["open"]) for row in rows}

    def in_route_state(self, *states: str, with_payload: bool = True) -> list[Nomination]:
        """Nominations with the Committee in these route states, oldest first.

        ``with_payload=False`` for a caller that reads only the routing columns -
        placing a waiting form uses what its routing recorded, never its pages.
        """
        marks = ",".join("?" * len(states))
        columns = "n.*" if with_payload else LIST_COLUMNS
        rows = self._connection.execute(
            f"SELECT {columns} FROM nominations n"  # noqa: S608
            f" WHERE n.stage = ? AND n.route_state IN ({marks}) ORDER BY n.updated_at ASC",
            (Stage.COMMITTEE_REVIEW.value, *states),
        ).fetchall()
        return [_to_nomination(row) for row in rows]

    def count_in_route_state(self, state: str) -> int:
        """How many nominations with the Committee are in this route state."""
        return int(
            self._connection.execute(
                "SELECT count(*) FROM nominations WHERE stage = ? AND route_state = ?",
                (Stage.COMMITTEE_REVIEW.value, state),
            ).fetchone()[0]
        )

    def orphaned_assignments(self, active: set[str]) -> list[Nomination]:
        """Nominations on the desk of somebody who is no longer an active Head of Department.

        Asked of the database rather than by reading every assigned nomination and
        checking each, which every submission used to do (25 October 2026).
        """
        holders = sorted(active)
        marks = ",".join("?" * len(holders))
        keep = f" AND assigned_to NOT IN ({marks})" if holders else ""
        rows = self._connection.execute(
            "SELECT * FROM nominations WHERE stage = ? AND route_state = 'assigned'"  # noqa: S608
            f"{keep} ORDER BY updated_at ASC",
            (Stage.COMMITTEE_REVIEW.value, *holders),
        ).fetchall()
        return [_to_nomination(row) for row in rows]

    def previous_assignee(self, nomination_id: str) -> str:
        """The Committee member who last acted on this nomination, if anyone did."""
        row = self._connection.execute(
            "SELECT actor_id FROM events WHERE nomination_id = ? AND actor_role = ?"
            " ORDER BY rowid DESC LIMIT 1",
            (nomination_id, Role.COMMITTEE.value),
        ).fetchone()
        return row["actor_id"] if row else ""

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
        credential_id: str = "",
        document_type: str = "",
        issuer: str = "",
    ) -> None:
        """Hold one document against a live nomination, replacing any earlier copy.

        ``credential_id`` is whatever identifier Stage A read off the page; it is
        folded here so every row stores the comparable form and no caller has to
        remember to.

        Only a draft takes a page, and a nomination on hold until its deadline. Once
        a nomination is submitted its packet is what the Standing Committee
        reviewed, and a page that arrived after the Committee passed it would reach
        the Category Incharge looking as though the Committee had seen it. A
        returned nomination is reopened into a draft first, which is where a missing
        page is added; a held one takes the page where it is, and goes back to the
        Committee - never past it - when the student sends it.
        """
        record = self.get(nomination_id)
        if record is None:
            raise KeyError(nomination_id)
        with self._connection as connection:
            check_editable(record)
            held = connection.execute(
                "SELECT count(*) FROM evidence WHERE nomination_id = ? AND document_id != ?",
                (nomination_id, document_id),
            ).fetchone()[0]
            if held >= MAX_EVIDENCE_FILES:
                raise LimitReached(
                    f"A nomination holds at most {MAX_EVIDENCE_FILES} pages. Remove one "
                    "before adding another."
                )
            stored = connection.execute(
                "SELECT coalesce(sum(length(e.body)), 0) FROM evidence e"
                " JOIN nominations n ON n.id = e.nomination_id"
                " WHERE n.student_id = ? AND NOT (e.nomination_id = ? AND e.document_id = ?)",
                (record.student_id, nomination_id, document_id),
            ).fetchone()[0]
            if stored + len(body) > MAX_EVIDENCE_BYTES_PER_STUDENT:
                raise LimitReached(
                    "Your drafts already hold as many pages as one student can keep here. "
                    "Submit a draft before attaching more."
                )
            connection.execute(
                """
                INSERT INTO evidence (nomination_id, document_id, media_type, label,
                                      body, credential_id, document_type, issuer,
                                      added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (nomination_id, document_id) DO UPDATE SET
                    media_type    = excluded.media_type,
                    label         = excluded.label,
                    body          = excluded.body,
                    credential_id = excluded.credential_id,
                    document_type = excluded.document_type,
                    issuer        = excluded.issuer,
                    added_at      = excluded.added_at,
                    reading         = '',
                    reading_version = ''
                """,
                (
                    nomination_id,
                    document_id,
                    media_type,
                    label,
                    body,
                    normalise_credential(credential_id),
                    document_type,
                    issuer,
                    _now(),
                ),
            )

    def read_evidence(self, nomination_id: str, document_id: str) -> EvidenceFile | None:
        """One held document, or None once it has been purged."""
        # Named columns, not *: a kept reading is tens of kilobytes the page never needs.
        row = self._connection.execute(
            "SELECT document_id, media_type, label, body, added_at, credential_id"
            " FROM evidence WHERE nomination_id = ? AND document_id = ?",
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
            credential_id=row["credential_id"],
        )

    def list_evidence(self, nomination_id: str) -> list[EvidenceFile]:
        """What is held against one nomination, without the bytes."""
        rows = self._connection.execute(
            """
            SELECT document_id, media_type, label, credential_id, added_at,
                   length(body) AS size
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
                credential_id=row["credential_id"],
            )
            for row in rows
        ]

    def kept_reading(self, nomination_id: str, document_id: str, version: str) -> str:
        """The reading kept with one held page if it was made under ``version``, else ""."""
        row = self._connection.execute(
            "SELECT reading FROM evidence"
            " WHERE nomination_id = ? AND document_id = ? AND reading_version = ?",
            (nomination_id, document_id, version),
        ).fetchone()
        return row["reading"] if row else ""

    def keep_reading(
        self, nomination_id: str, document_id: str, version: str, reading: str
    ) -> None:
        """Keep a reading with its page. A page purged in the meantime stays purged."""
        with self._connection as connection:
            connection.execute(
                "UPDATE evidence SET reading = ?, reading_version = ?"
                " WHERE nomination_id = ? AND document_id = ?",
                (reading, version, nomination_id, document_id),
            )

    def nominations_needing_readings(self, version: str) -> list[str]:
        """Nominations holding a page with no reading kept under ``version``."""
        rows = self._connection.execute(
            "SELECT DISTINCT nomination_id FROM evidence WHERE reading_version != ?",
            (version,),
        ).fetchall()
        return [row["nomination_id"] for row in rows]

    def purge_evidence(self, nomination_id: str) -> int:
        """Delete every document held against one nomination. Returns how many.

        Called automatically when a nomination reaches a stage where no further
        review is outstanding. The pages and their issuer-page pictures go. What
        was read off them stays in the nomination's payload - the fields, and with
        them the form details (date of birth, category, parent, address, payment)
        and the photo and signature crops - so the audit trail of what was decided
        remains. Keeping those was decided on 2026-09-22 (design rules §5) and is
        pinned by tests/test_retention.py.
        """
        record = self.get(nomination_id)
        with self._connection as connection:
            if record is not None:
                self._delete_captures(connection, record.student_id, nomination_id)
            cursor = connection.execute(
                "DELETE FROM evidence WHERE nomination_id = ?", (nomination_id,)
            )
            return cursor.rowcount

    def release_evidence(self, nomination_id: str, document_ids: set[str]) -> int:
        """Delete pages the student took off their own draft. Returns how many went.

        Only while the nomination is a draft or on hold before its deadline, checked
        in the same statement as the delete: a page cannot leave a claim a reviewer
        is already deciding.
        """
        if not document_ids:
            return 0
        record = self.get(nomination_id)
        if record is None:
            return 0
        try:
            check_editable(record)
        except TransitionError:
            return 0
        marks = ", ".join("?" for _ in document_ids)
        chosen = sorted(document_ids)
        with self._connection as connection:
            connection.execute(
                f"""
                DELETE FROM issuer_captures
                WHERE document_id IN ({marks})
                  AND (nomination_id = ? OR (nomination_id = '' AND student_id = ?))
                """,
                (*chosen, nomination_id, record.student_id),
            )
            cursor = connection.execute(
                f"""
                DELETE FROM evidence
                WHERE nomination_id = ? AND document_id IN ({marks})
                  AND EXISTS (SELECT 1 FROM nominations WHERE id = ?
                              AND (stage = ? OR (stage = ? AND hold_until >= ?)))
                """,
                (
                    nomination_id,
                    *chosen,
                    nomination_id,
                    Stage.DRAFT.value,
                    Stage.ON_HOLD.value,
                    _now(),
                ),
            )
            return cursor.rowcount

    @staticmethod
    def _delete_captures(
        connection: sqlite3.Connection, student_id: str, nomination_id: str
    ) -> None:
        """Delete a nomination's pictures, and the student's upload copies of its pages.

        Run before the evidence rows go, because the upload copies are found through
        them.
        """
        connection.execute(
            """
            DELETE FROM issuer_captures
            WHERE nomination_id = ''
              AND student_id = ?
              AND document_id IN (SELECT document_id FROM evidence WHERE nomination_id = ?)
            """,
            (student_id, nomination_id),
        )
        connection.execute(
            "DELETE FROM issuer_captures WHERE nomination_id = ?", (nomination_id,)
        )

    @staticmethod
    def _sweep_staged_captures(connection: sqlite3.Connection) -> None:
        """Delete upload copies of pictures that were never attached and have expired."""
        connection.execute(
            "DELETE FROM issuer_captures WHERE nomination_id = '' AND captured_at < ?",
            (_hours_ago(STAGED_CAPTURE_HOURS),),
        )

    # ----------------------------------------------------------------------
    # Pictures of issuers' pages (src/verification/capture.py)
    # ----------------------------------------------------------------------

    def stage_capture(self, student_id: str, document_id: str, capture: PageCapture) -> None:
        """Hold a picture taken at upload until the document joins a nomination.

        Also deletes every held picture older than ``STAGED_CAPTURE_HOURS`` that was
        never attached, so retention is enforced by the writes that create the need
        for it - and by start-up, and by a decision on the nomination the file joined -
        rather than by a job someone has to remember to run.
        """
        with self._connection as connection:
            self._sweep_staged_captures(connection)
            connection.execute(
                """
                INSERT INTO issuer_captures (student_id, document_id, nomination_id, issuer,
                                             url, final_url, captured_at, name_sought,
                                             names_holder, marked, media_type, image,
                                             page_text, address_source)
                VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (student_id, document_id, nomination_id) DO UPDATE SET
                    issuer       = excluded.issuer,
                    url          = excluded.url,
                    final_url    = excluded.final_url,
                    captured_at  = excluded.captured_at,
                    name_sought  = excluded.name_sought,
                    names_holder = excluded.names_holder,
                    marked       = excluded.marked,
                    media_type   = excluded.media_type,
                    image        = excluded.image,
                    page_text    = excluded.page_text,
                    address_source = excluded.address_source
                """,
                (
                    student_id,
                    document_id,
                    capture.issuer_name,
                    capture.url,
                    capture.final_url,
                    capture.captured_at,
                    int(capture.name_sought),
                    int(capture.names_holder),
                    int(capture.marked),
                    capture.media_type,
                    capture.image,
                    capture.page_text,
                    capture.address_source,
                ),
            )
            # A newer picture also refreshes the copy on the student's drafts that
            # hold this file. Drafts only: once a nomination is submitted its picture
            # is part of what a reviewer is looking at, and it is not changed under
            # them without a word in the history.
            connection.execute(
                """
                UPDATE issuer_captures SET
                    issuer = ?, url = ?, final_url = ?, captured_at = ?,
                    name_sought = ?, names_holder = ?, marked = ?,
                    media_type = ?, image = ?, page_text = ?, address_source = ?
                WHERE student_id = ? AND document_id = ? AND nomination_id IN (
                    SELECT id FROM nominations WHERE student_id = ? AND stage = ?
                )
                """,
                (
                    capture.issuer_name,
                    capture.url,
                    capture.final_url,
                    capture.captured_at,
                    int(capture.name_sought),
                    int(capture.names_holder),
                    int(capture.marked),
                    capture.media_type,
                    capture.image,
                    capture.page_text,
                    capture.address_source,
                    student_id,
                    document_id,
                    student_id,
                    Stage.DRAFT.value,
                ),
            )

    def staged_capture(self, student_id: str, document_id: str) -> PageCapture | None:
        """The picture this student's upload of this document produced, while it is held."""
        row = self._connection.execute(
            "SELECT * FROM issuer_captures WHERE student_id = ? AND document_id = ?"
            " AND nomination_id = '' AND captured_at >= ?",
            (student_id, document_id, _hours_ago(STAGED_CAPTURE_HOURS)),
        ).fetchone()
        return _to_capture(row) if row is not None else None

    def adopt_capture(self, nomination_id: str, student_id: str, document_id: str) -> bool:
        """Copy a held picture to the nomination its document was attached to.

        Copied rather than moved, so the same file attached to a second draft
        carries its picture there too. Returns whether there was one to copy.
        """
        with self._connection as connection:
            cursor = connection.execute(
                """
                INSERT INTO issuer_captures (student_id, document_id, nomination_id, issuer,
                                             url, final_url, captured_at, name_sought,
                                             names_holder, marked, media_type, image,
                                             page_text, address_source)
                SELECT student_id, document_id, ?, issuer, url, final_url, captured_at,
                       name_sought, names_holder, marked, media_type, image, page_text,
                       address_source
                FROM issuer_captures
                WHERE student_id = ? AND document_id = ? AND nomination_id = ''
                  AND captured_at >= ?
                ON CONFLICT (student_id, document_id, nomination_id) DO UPDATE SET
                    issuer       = excluded.issuer,
                    url          = excluded.url,
                    final_url    = excluded.final_url,
                    captured_at  = excluded.captured_at,
                    name_sought  = excluded.name_sought,
                    names_holder = excluded.names_holder,
                    marked       = excluded.marked,
                    media_type   = excluded.media_type,
                    image        = excluded.image,
                    page_text    = excluded.page_text,
                    address_source = excluded.address_source
                """,
                (nomination_id, student_id, document_id, _hours_ago(STAGED_CAPTURE_HOURS)),
            )
            return cursor.rowcount > 0

    def captures_for(self, nomination_id: str) -> list[tuple[str, PageCapture]]:
        """Every picture held for one nomination, by document id, without the image.

        Only for documents still held as evidence: a picture is shown beside a page,
        and a picture of an issuer's answer about a page nobody can open is not.
        """
        rows = self._connection.execute(
            """
            SELECT captures.student_id, captures.document_id, captures.nomination_id,
                   captures.issuer, captures.url, captures.final_url,
                   captures.captured_at, captures.name_sought, captures.names_holder,
                   captures.marked, captures.media_type, x'' AS image,
                   captures.page_text, captures.address_source
            FROM issuer_captures AS captures
            JOIN evidence ON evidence.nomination_id = captures.nomination_id
                         AND evidence.document_id = captures.document_id
            WHERE captures.nomination_id = ?
            ORDER BY evidence.added_at
            """,
            (nomination_id,),
        ).fetchall()
        return [(row["document_id"], _to_capture(row)) for row in rows]

    def read_capture(self, nomination_id: str, document_id: str) -> PageCapture | None:
        """One nomination's picture of one document's issuer page, image included."""
        row = self._connection.execute(
            """
            SELECT captures.* FROM issuer_captures AS captures
            JOIN evidence ON evidence.nomination_id = captures.nomination_id
                         AND evidence.document_id = captures.document_id
            WHERE captures.nomination_id = ? AND captures.document_id = ?
            """,
            (nomination_id, document_id),
        ).fetchone()
        return _to_capture(row) if row is not None else None

    # ----------------------------------------------------------------------
    # The claim ledger (docs/data_gaps.md §7)
    # ----------------------------------------------------------------------

    @staticmethod
    def _record_claims(
        connection: sqlite3.Connection,
        record: Nomination,
        stage: Stage,
        stamp: str,
    ) -> None:
        """Copy this nomination's held documents into the ledger.

        Idempotent: a nomination that is returned, reopened and submitted again
        writes the same rows a second time, and the conflict clause reopens them
        rather than duplicating them.
        """
        connection.execute(
            """
            INSERT INTO claim_ledger (content_hash, credential_id, label,
                                      nomination_id, student_id, category,
                                      outcome, recorded_at, settled_at)
            SELECT document_id, credential_id, label, ?, ?, ?, ?, ?, ''
            FROM evidence WHERE nomination_id = ?
            ON CONFLICT (nomination_id, content_hash) DO UPDATE SET
                credential_id = excluded.credential_id,
                label         = excluded.label,
                outcome       = excluded.outcome,
                settled_at    = ''
            """,
            (
                record.id,
                record.student_id,
                record.category,
                stage.value,
                stamp,
                record.id,
            ),
        )

    def record_claims(self, nomination_id: str) -> int:
        """Record a submitted nomination's documents. Returns how many are held.

        Called on submission, and again when a document is attached to a
        nomination that is already with a reviewer - which is the only other way
        a page can join a live claim.
        """
        record = self.get(nomination_id)
        if record is None:
            raise KeyError(nomination_id)
        if record.stage is Stage.DRAFT:
            return 0
        with self._connection as connection:
            self._record_claims(connection, record, record.stage, _now())
        return len(self.list_evidence(nomination_id))

    def _held_for_learning(self, nomination_id: str) -> list[tuple[str, str, str, str, bytes]]:
        """Every held page with what Stage A made of it, bytes included."""
        rows = self._connection.execute(
            "SELECT document_id, media_type, document_type, issuer, body FROM evidence"
            " WHERE nomination_id = ? ORDER BY added_at",
            (nomination_id,),
        ).fetchall()
        return [
            (
                row["document_id"],
                row["media_type"],
                row["document_type"],
                row["issuer"],
                row["body"],
            )
            for row in rows
        ]

    @staticmethod
    def _record_for_learning(
        record: Nomination,
        stage: Stage,
        held: list[tuple[str, str, str, str, bytes]],
    ) -> None:
        """Measure each settled page and add it to the learning corpus.

        Every failure here is swallowed and logged. This is a background
        improvement to a future suggestion, and nothing about it is worth failing
        a decision a person just made - so an unrenderable page, a missing
        optional dependency and a locked database all end the same way: no row,
        and a line in the log.
        """
        try:
            from src.learning.features import profile_document
            from src.learning.store import get_learning_store

            corpus = get_learning_store()
            for document_id, media_type, document_type, issuer, body in held:
                kind = MEDIA_TYPE_KINDS.get(media_type, "")
                if not kind:
                    continue
                corpus.record(
                    profile=profile_document(body, document_id, kind),
                    nomination_id=record.id,
                    student_id=record.student_id,
                    category=record.category,
                    outcome=stage.value,
                    document_type=document_type,
                    issuer=issuer,
                )
        except Exception as error:  # noqa: BLE001 - a decision never fails for this
            logger.warning(
                "The learning corpus was not written for %s: %s",
                record.id,
                type(error).__name__,
            )

    @staticmethod
    def _learn_typed_level(record: Nomination, stage: Stage) -> None:
        """Keep the level the student typed beside the decision, for the next student.

        Read from the sealed draft, so it is the level the claim was checked with.
        Swallowed and logged like the corpus above: a decision never fails for this.
        """
        typed = record.payload.get("typed_grade_up")
        if not isinstance(typed, dict):
            return
        try:
            from src.learning.typed_levels import get_typed_levels

            get_typed_levels().record(
                nomination_id=record.id,
                student_id=record.student_id,
                route=str(typed.get("route", "")),
                level=str(typed.get("level", "")),
                outcome=stage.value,
            )
        except Exception as error:  # noqa: BLE001 - a decision never fails for this
            logger.warning(
                "The typed level was not kept for %s: %s", record.id, type(error).__name__
            )

    def prior_uses(
        self,
        content_hash: str,
        credential_id: str = "",
        exclude_nomination_id: str = "",
        student_id: str = "",
    ) -> list[PriorUse]:
        """Earlier nominations holding this document, oldest first.

        Two equalities, never a similarity: the same bytes, or the same credential
        identifier printed on a differently-encoded file. Nothing is scored and
        nothing is inferred, which is why this check carries no false-positive
        cost (contrast design rules §8).
        """
        folded = normalise_credential(credential_id)
        rows = self._connection.execute(
            """
            SELECT * FROM claim_ledger
            WHERE (content_hash = ? OR (credential_id <> '' AND credential_id = ?))
              AND nomination_id <> ?
            ORDER BY recorded_at, entry_id
            """,
            (content_hash, folded, exclude_nomination_id),
        ).fetchall()

        found: list[PriorUse] = []
        for row in rows:
            matched = (
                MatchKind.CONTENT_HASH
                if row["content_hash"] == content_hash
                else MatchKind.CREDENTIAL_ID
            )
            stage = Stage(row["outcome"])
            found.append(
                PriorUse(
                    nomination_id=row["nomination_id"],
                    category=row["category"],
                    outcome=stage.value,
                    outcome_label=STAGE_LABELS[stage],
                    recorded_at=row["recorded_at"],
                    settled_at=row["settled_at"],
                    matched_on=matched,
                    same_student=bool(student_id) and row["student_id"] == student_id,
                )
            )
        return found

    def claim_history(self, nomination_id: str) -> list[ClaimHistory]:
        """What every document in one packet has already been claimed for.

        Documents are read from the evidence held against the nomination, and -
        once that has been purged - from the nomination's own ledger rows, so the
        report survives the decision that deletes the pages.
        """
        record = self.get(nomination_id)
        if record is None:
            raise KeyError(nomination_id)

        held = [
            (item.document_id, item.label, item.credential_id)
            for item in self.list_evidence(nomination_id)
        ]
        if not held:
            held = [
                (row["content_hash"], row["label"], row["credential_id"])
                for row in self._connection.execute(
                    "SELECT content_hash, label, credential_id FROM claim_ledger"
                    " WHERE nomination_id = ? ORDER BY entry_id",
                    (nomination_id,),
                )
            ]

        return [
            ClaimHistory(
                document_id=document_id,
                label=label,
                uses=tuple(
                    self.prior_uses(
                        content_hash=document_id,
                        credential_id=credential_id,
                        exclude_nomination_id=nomination_id,
                        student_id=record.student_id,
                    )
                ),
            )
            for document_id, label, credential_id in held
        ]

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
        return [_to_event(row) for row in rows]

    def committee_passes(self, nomination_ids: list[str]) -> dict[str, Event]:
        """The latest Standing Committee approval on each of these nominations.

        One query for a whole queue, so a list of forty rows does not cost forty
        history reads. A nomination the Committee has not passed has no entry.
        """
        if not nomination_ids:
            return {}
        marks = ",".join("?" * len(nomination_ids))
        rows = self._connection.execute(
            f"SELECT * FROM events WHERE nomination_id IN ({marks})"  # noqa: S608
            " AND actor_role = ? AND action = ? ORDER BY id ASC",
            [*nomination_ids, Role.COMMITTEE.value, Action.APPROVE.value],
        ).fetchall()
        return {row["nomination_id"]: _to_event(row) for row in rows}

    # ----------------------------------------------------------------------
    # The analytics read (src/analytics/)
    # ----------------------------------------------------------------------

    def analytics_read(self) -> tuple[list[Nomination], list[Event], list[dict[str, str]]]:
        """Every nomination, every event and the claim ledger, read together.

        For counting, never for opening. What a desk may *open* is still decided by
        ``visible_to``, and nothing here changes that: the analytics routes serve
        totals and, to the Head of School and the Coordinator of School, lists -
        never a nomination's pages or the readings of them. ``src/analytics/scope.py``
        narrows this read to what each desk may count.

        One read transaction, so the three agree: a decision landing between two
        separate reads would count a nomination settled in one and open in another.
        """
        connection = self._connection
        if connection.in_transaction:  # pragma: no cover - nothing leaves one open
            connection.commit()
        connection.execute("BEGIN")
        try:
            nominations = [
                _to_nomination(row)
                for row in connection.execute(
                    "SELECT * FROM nominations ORDER BY created_at, id"
                ).fetchall()
            ]
            events = [
                _to_event(row)
                for row in connection.execute("SELECT * FROM events ORDER BY id").fetchall()
            ]
            ledger = [
                {
                    "content_hash": row["content_hash"],
                    "credential_id": row["credential_id"],
                    "nomination_id": row["nomination_id"],
                    "student_id": row["student_id"],
                }
                for row in connection.execute(
                    "SELECT content_hash, credential_id, nomination_id, student_id"
                    " FROM claim_ledger ORDER BY entry_id"
                ).fetchall()
            ]
        finally:
            connection.commit()
        return nominations, events, ledger


def _to_event(row: sqlite3.Row) -> Event:
    """One events row as an Event."""
    return Event(
        nomination_id=row["nomination_id"],
        actor_role=Role(row["actor_role"]),
        actor_id=row["actor_id"],
        action=Action(row["action"]),
        source=Stage(row["source"]),
        destination=Stage(row["destination"]),
        reason=row["reason"],
        at=datetime.fromisoformat(row["at"]),
    )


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
        assigned_to=row["assigned_to"],
        route_state=row["route_state"],
        routing=json.loads(row["routing"] or "{}"),
        hold_until=row["hold_until"] or "",
        hold_told=row["hold_told"] or "",
        granted=json.loads(row["granted"] or "{}"),
        glance=json.loads(row["glance"] or "{}"),
    )


# The highest a CGPA goes at this University; a figure outside 0 to this is not one.
CGPA_SCALE = 10.0


def _glance(payload: dict[str, Any]) -> dict[str, Any]:
    """What a queue row shows of a prepared payload, small enough to keep beside it.

    Today one figure: the CGPA the student stated, which the Committee's own list
    in UMS shows beside each name. It is the payload's figure and nothing new - a
    reviewer who can see the row can open the nomination and read the same number.
    """
    standing = payload.get("standing") if isinstance(payload, dict) else None
    cgpa = standing.get("cgpa") if isinstance(standing, dict) else None
    if isinstance(cgpa, bool) or not isinstance(cgpa, int | float):
        return {}
    if not 0 <= cgpa <= CGPA_SCALE:
        return {}
    return {"cgpa": round(float(cgpa), 2)}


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
