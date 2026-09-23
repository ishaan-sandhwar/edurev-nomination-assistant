"""Heads of Department's routing profiles, and which Head of Department is each student's.

Kept beside the accounts, in the nomination store's database, and written by two
people: the Head of Department, from their own portal, and the Internal Team, from
its panel. Every change is written to the account's audit history with who made it.

A profile holds:

* **domains** - from the fixed list in ``domains.py``;
* **courses** - the course codes and names they teach;
* **statements** - their own sentences about what an achievement is worth, each
  kept with the system's reading of it (``statements.py``).

An **allocation** names a student's own Head of Department, set by the Internal
Team. It is what routes an admit card or a score card, and what makes "your own
Head of Department covers this domain" true.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.routing.domains import BY_KEY, label_for
from src.routing.statements import MAX_STATEMENT_CHARS, StatementReading, read_statement
from src.workflow.accounts import Account, get_accounts
from src.workflow.models import Role
from src.workflow.store import Store, get_store

SCHEMA = """
CREATE TABLE IF NOT EXISTS hod_profiles (
    subject_id TEXT PRIMARY KEY,
    domains    TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hod_courses (
    subject_id TEXT NOT NULL,
    code       TEXT NOT NULL,
    name       TEXT NOT NULL,
    added_at   TEXT NOT NULL,
    PRIMARY KEY (subject_id, code)
);

CREATE TABLE IF NOT EXISTS hod_statements (
    statement_id TEXT PRIMARY KEY,
    subject_id   TEXT NOT NULL,
    original     TEXT NOT NULL,
    reading      TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    added_by     TEXT NOT NULL
);

-- A student's own Head of Department. One row per student; set by the Internal Team.
CREATE TABLE IF NOT EXISTS student_allocations (
    student_id TEXT PRIMARY KEY,
    hod_id     TEXT NOT NULL,
    set_at     TEXT NOT NULL,
    set_by     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hod_statements_subject ON hod_statements(subject_id);
CREATE INDEX IF NOT EXISTS idx_allocations_hod ON student_allocations(hod_id);
"""

HOD_DESIGNATION = "Head of Department"
MAX_DOMAINS = 6
MAX_COURSES = 30
MAX_STATEMENTS = 20
MAX_COURSE_NAME = 120
COURSE_CODE_SHAPE = re.compile(r"[A-Z]{2,5}\d{3,4}[A-Z]?")


class ProfileError(ValueError):
    """A change the directory refuses, and which field it is about."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        super().__init__(message)


class NotAHeadOfDepartment(ProfileError):
    """The account exists but is not a Head of Department on the Committee."""


@dataclass(frozen=True)
class Statement:
    """One sentence and what was read from it."""

    statement_id: str
    original: str
    reading: StatementReading
    added_at: str
    added_by: str

    def to_json(self) -> dict[str, Any]:
        """For the profile screens."""
        return {
            "statement_id": self.statement_id,
            "original": self.original,
            "reading": self.reading.to_json(),
            "added_at": self.added_at,
            "added_by": self.added_by,
        }


@dataclass(frozen=True)
class HodCard:
    """Everything routing needs to know about one Head of Department."""

    subject_id: str
    login_id: str
    name: str
    department: str
    active: bool
    domains: tuple[str, ...]
    courses: tuple[tuple[str, str], ...]
    statements: tuple[Statement, ...]

    def to_json(self) -> dict[str, Any]:
        """For the profile screens and the Internal Team's routing panel."""
        return {
            "subject_id": self.subject_id,
            "login_id": self.login_id,
            "name": self.name,
            "department": self.department,
            "active": self.active,
            "domains": [{"key": key, "label": label_for(key)} for key in self.domains],
            "courses": [{"code": code, "name": name} for code, name in self.courses],
            "statements": [statement.to_json() for statement in self.statements],
        }


def _now() -> str:
    """UTC, second precision - the stamp every other table uses."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def is_head_of_department(account: Account | None) -> bool:
    """A Committee account whose designation is Head of Department."""
    return (
        account is not None
        and account.role is Role.COMMITTEE
        and account.designation == HOD_DESIGNATION
    )


class HodDirectory:
    """Every read and write of routing profiles and allocations."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self._connection.executescript(SCHEMA)

    @property
    def _connection(self) -> sqlite3.Connection:
        """This thread's connection to the shared database."""
        return self.store.connection()

    # -- who is a Head of Department ----------------------------------------

    def _hod(self, subject_id: str) -> Account:
        """The Head of Department's account behind a handle, or NotAHeadOfDepartment."""
        account = get_accounts().by_subject(subject_id, Role.COMMITTEE)
        if not is_head_of_department(account):
            raise NotAHeadOfDepartment(
                "account",
                "Only a Head of Department on the Standing Committee has a routing profile.",
            )
        assert account is not None
        return account

    def hod_by_login(self, login_id: str) -> Account:
        """The Head of Department with this login ID, or NotAHeadOfDepartment."""
        account = get_accounts().get(login_id)
        if not is_head_of_department(account):
            raise NotAHeadOfDepartment("login_id", f"{login_id} is not a Head of Department.")
        assert account is not None
        return account

    def _audit(self, account: Account, actor_role: str, actor_id: str, detail: str) -> None:
        """One line in the account's history, committed with the change."""
        self._connection.execute(
            "INSERT INTO account_audit (login_id, action, actor_role, actor_id, detail, at)"
            " VALUES (?, 'profile', ?, ?, ?, ?)",
            (account.login_id, actor_role, actor_id, detail[:300], _now()),
        )

    # -- reads -----------------------------------------------------------------

    def card(self, account: Account) -> HodCard:
        """One Head of Department's profile."""
        subject = account.subject_id
        row = self._connection.execute(
            "SELECT domains FROM hod_profiles WHERE subject_id = ?", (subject,)
        ).fetchone()
        domains = tuple(key for key in (json.loads(row["domains"]) if row else []) if key in BY_KEY)
        courses = tuple(
            (item["code"], item["name"])
            for item in self._connection.execute(
                "SELECT code, name FROM hod_courses WHERE subject_id = ? ORDER BY code",
                (subject,),
            ).fetchall()
        )
        statements = tuple(
            Statement(
                statement_id=item["statement_id"],
                original=item["original"],
                reading=StatementReading.from_json(json.loads(item["reading"])),
                added_at=item["added_at"],
                added_by=item["added_by"],
            )
            for item in self._connection.execute(
                "SELECT * FROM hod_statements WHERE subject_id = ? ORDER BY added_at",
                (subject,),
            ).fetchall()
        )
        return HodCard(
            subject_id=subject,
            login_id=account.login_id,
            name=account.display_name,
            department=account.department,
            active=account.is_active,
            domains=domains,
            courses=courses,
            statements=statements,
        )

    def card_for(self, subject_id: str) -> HodCard:
        """The profile behind a Head of Department's handle."""
        return self.card(self._hod(subject_id))

    def all_hods(self) -> list[HodCard]:
        """Every Head of Department account, active or not, with its profile."""
        return [
            self.card(account)
            for account in get_accounts().list_all()
            if is_head_of_department(account)
        ]

    # -- the Head of Department's own changes (or the Internal Team's for them) --

    def set_domains(
        self, subject_id: str, domains: list[str], actor_role: str, actor_id: str
    ) -> HodCard:
        """Replace the domains a Head of Department covers."""
        account = self._hod(subject_id)
        chosen = list(dict.fromkeys(domain.strip() for domain in domains if domain.strip()))
        unknown = [key for key in chosen if key not in BY_KEY]
        if unknown:
            raise ProfileError("domains", f"Not a domain this portal knows: {', '.join(unknown)}.")
        if len(chosen) > MAX_DOMAINS:
            raise ProfileError("domains", f"Choose at most {MAX_DOMAINS} domains.")
        with self._connection as connection:
            connection.execute(
                "INSERT INTO hod_profiles (subject_id, domains, updated_at, updated_by)"
                " VALUES (?, ?, ?, ?) ON CONFLICT (subject_id) DO UPDATE SET"
                " domains = excluded.domains, updated_at = excluded.updated_at,"
                " updated_by = excluded.updated_by",
                (account.subject_id, json.dumps(chosen), _now(), f"{actor_role}:{actor_id}"),
            )
            self._audit(
                account,
                actor_role,
                actor_id,
                "domains: " + (", ".join(label_for(key) for key in chosen) or "none"),
            )
        return self.card(account)

    def add_course(
        self, subject_id: str, code: str, name: str, actor_role: str, actor_id: str
    ) -> HodCard:
        """Add, or rename, one course a Head of Department teaches."""
        account = self._hod(subject_id)
        folded = re.sub(r"[\s-]", "", code or "").upper()
        if not COURSE_CODE_SHAPE.fullmatch(folded):
            raise ProfileError("code", "A course code is letters then digits, like INT395.")
        title = " ".join((name or "").split())
        if not 2 <= len(title) <= MAX_COURSE_NAME:
            raise ProfileError("name", f"A course name is 2 to {MAX_COURSE_NAME} characters.")
        held = self._connection.execute(
            "SELECT count(*) FROM hod_courses WHERE subject_id = ? AND code != ?",
            (account.subject_id, folded),
        ).fetchone()[0]
        if held >= MAX_COURSES:
            raise ProfileError("code", f"A profile holds at most {MAX_COURSES} courses.")
        with self._connection as connection:
            connection.execute(
                "INSERT INTO hod_courses (subject_id, code, name, added_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (subject_id, code) DO UPDATE SET name = excluded.name",
                (account.subject_id, folded, title, _now()),
            )
            self._audit(account, actor_role, actor_id, f"course added: {folded} {title}")
        return self.card(account)

    def remove_course(self, subject_id: str, code: str, actor_role: str, actor_id: str) -> HodCard:
        """Remove one course."""
        account = self._hod(subject_id)
        folded = re.sub(r"[\s-]", "", code or "").upper()
        with self._connection as connection:
            gone = connection.execute(
                "DELETE FROM hod_courses WHERE subject_id = ? AND code = ?",
                (account.subject_id, folded),
            ).rowcount
            if gone:
                self._audit(account, actor_role, actor_id, f"course removed: {folded}")
        return self.card(account)

    def preview_statement(self, subject_id: str, text: str) -> StatementReading:
        """What the system would read from a sentence, without keeping it."""
        account = self._hod(subject_id)
        return read_statement(self._clean_statement(text), self.card(account).courses)

    def add_statement(self, subject_id: str, text: str, actor_role: str, actor_id: str) -> HodCard:
        """Keep one sentence with the system's reading of it."""
        account = self._hod(subject_id)
        original = self._clean_statement(text)
        held = self._connection.execute(
            "SELECT count(*) FROM hod_statements WHERE subject_id = ?", (account.subject_id,)
        ).fetchone()[0]
        if held >= MAX_STATEMENTS:
            raise ProfileError("text", f"A profile holds at most {MAX_STATEMENTS} sentences.")
        reading = read_statement(original, self.card(account).courses)
        with self._connection as connection:
            connection.execute(
                "INSERT INTO hod_statements (statement_id, subject_id, original, reading,"
                " added_at, added_by) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    secrets.token_hex(6),
                    account.subject_id,
                    original,
                    json.dumps(reading.to_json()),
                    _now(),
                    f"{actor_role}:{actor_id}",
                ),
            )
            self._audit(account, actor_role, actor_id, f"statement added: {reading.summary}")
        return self.card(account)

    def remove_statement(
        self, subject_id: str, statement_id: str, actor_role: str, actor_id: str
    ) -> HodCard:
        """Remove one sentence."""
        account = self._hod(subject_id)
        with self._connection as connection:
            gone = connection.execute(
                "DELETE FROM hod_statements WHERE subject_id = ? AND statement_id = ?",
                (account.subject_id, statement_id),
            ).rowcount
            if gone:
                self._audit(account, actor_role, actor_id, "statement removed")
        return self.card(account)

    @staticmethod
    def _clean_statement(text: str) -> str:
        """One sentence, trimmed and bounded, or a ProfileError."""
        cleaned = " ".join((text or "").split())
        if len(cleaned) < 10:
            raise ProfileError("text", "Write the benefit in a sentence or two.")
        if len(cleaned) > MAX_STATEMENT_CHARS:
            raise ProfileError("text", f"Keep it under {MAX_STATEMENT_CHARS} characters.")
        return cleaned

    # -- allocations -----------------------------------------------------------

    def allocation(self, student_id: str) -> str | None:
        """The handle of a student's own Head of Department, if one is set."""
        row = self._connection.execute(
            "SELECT hod_id FROM student_allocations WHERE student_id = ?", (student_id,)
        ).fetchone()
        return row["hod_id"] if row else None

    def allocations(self) -> dict[str, str]:
        """Every student handle and their Head of Department's handle."""
        return {
            row["student_id"]: row["hod_id"]
            for row in self._connection.execute(
                "SELECT student_id, hod_id FROM student_allocations"
            ).fetchall()
        }

    def allocate(self, student_login: str, hod_login: str | None, actor_id: str) -> dict[str, Any]:
        """Set, or clear, a student's own Head of Department. The Internal Team only."""
        directory = get_accounts()
        student = directory.get(student_login)
        if student is None or student.role is not Role.STUDENT:
            raise ProfileError("login_id", f"{student_login} is not a student account.")
        with self._connection as connection:
            if not hod_login:
                connection.execute(
                    "DELETE FROM student_allocations WHERE student_id = ?", (student.subject_id,)
                )
                detail = "allocated Head of Department cleared"
                hod = None
            else:
                hod = self.hod_by_login(hod_login)
                connection.execute(
                    "INSERT INTO student_allocations (student_id, hod_id, set_at, set_by)"
                    " VALUES (?, ?, ?, ?) ON CONFLICT (student_id) DO UPDATE SET"
                    " hod_id = excluded.hod_id, set_at = excluded.set_at, set_by = excluded.set_by",
                    (student.subject_id, hod.subject_id, _now(), actor_id),
                )
                detail = f"allocated to {hod.display_name} ({hod.login_id})"
            connection.execute(
                "INSERT INTO account_audit (login_id, action, actor_role, actor_id, detail, at)"
                " VALUES (?, 'allocation', ?, ?, ?, ?)",
                (student.login_id, Role.ADMIN.value, actor_id, detail, _now()),
            )
        return {
            "student": student.login_id,
            "hod": {"login_id": hod.login_id, "name": hod.display_name} if hod else None,
        }


_directory: HodDirectory | None = None
_directory_lock = threading.Lock()


def get_hods() -> HodDirectory:
    """The process-wide directory, bound to the current store (rebuilt when a test swaps it)."""
    global _directory
    store = get_store()
    with _directory_lock:
        if _directory is None or _directory.store is not store:
            _directory = HodDirectory(store)
        return _directory


__all__ = [
    "HOD_DESIGNATION",
    "HodCard",
    "HodDirectory",
    "NotAHeadOfDepartment",
    "ProfileError",
    "Statement",
    "get_hods",
    "is_head_of_department",
]
