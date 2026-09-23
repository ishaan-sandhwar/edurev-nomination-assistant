"""What the research engine has learned about credentials, kept so it is learned once.

A credential the catalogue does not know is researched on this laptop the first
time any student uploads it (``lookup.py``). The answer is about the credential -
what kind it is, whether its exam is proctored, what the exam costs and the page
that says so - and never about the student, so it serves every later upload of the
same credential at once, with no second lookup.

Kept in the workflow database beside the nominations, through the same
connection, like the discovery agent's recipes. A row holds the credential's
issuer and name, what was found, the pages it was found on, and what it cost to
find. No holder name, no certificate number, no file.

Rows are reused, not trusted blindly: a learned answer is refreshed after
``REFRESH_AFTER_DAYS`` because exam prices change, and a lookup that found nothing
is tried again after ``RETRY_AFTER_HOURS`` because a page that was down may not be.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from src.research.schema import CredentialKind, CredentialProfile, FactSource, Fee

TABLE = """
CREATE TABLE IF NOT EXISTS credential_research (
    credential_key TEXT PRIMARY KEY,
    issuer         TEXT NOT NULL DEFAULT '',
    credential     TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL,
    profile_json   TEXT NOT NULL DEFAULT '',
    sources_json   TEXT NOT NULL DEFAULT '[]',
    model          TEXT NOT NULL DEFAULT '',
    tokens         INTEGER NOT NULL DEFAULT 0,
    seconds        REAL NOT NULL DEFAULT 0,
    note           TEXT NOT NULL DEFAULT '',
    started_at     TEXT NOT NULL,
    finished_at    TEXT
);
"""

# A lookup still marked running after this long died with its process.
STALE_RUN_MINUTES = 10
RETRY_AFTER_HOURS = 24
REFRESH_AFTER_DAYS = 180

MAX_KEY_PART = 80


class LookupStatus(str, Enum):
    """Where one credential's research stands."""

    RESEARCHING = "researching"
    LEARNED = "learned"
    NOTHING_FOUND = "nothing_found"


def _slug(text: str) -> str:
    """Lowercase words joined by hyphens, capped."""
    return "-".join(re.findall(r"[a-z0-9+]+", (text or "").lower()))[:MAX_KEY_PART]


def credential_key(issuer: str, credential: str) -> str:
    """The lookup key for one credential: "comptia|comptia-security+"."""
    return f"{_slug(issuer)}|{_slug(credential)}"


def _now() -> datetime:
    """Now, in UTC, to the second."""
    return datetime.now(UTC).replace(microsecond=0)


def profile_to_dict(profile: CredentialProfile) -> dict[str, Any]:
    """A profile as a JSON-ready dict."""
    return {
        "issuer": profile.issuer,
        "credential": profile.credential,
        "kind": profile.kind.value,
        "origin": profile.origin,
        "proctored": profile.proctored,
        "fee": (
            {
                "amount": profile.fee.amount,
                "currency": profile.fee.currency,
                "inr": profile.fee.inr,
                "note": profile.fee.note,
                "source": profile.fee.source.value,
                "url": profile.fee.url,
                "source_kind": profile.fee.source_kind,
                "checked_on": profile.fee.checked_on,
            }
            if profile.fee is not None
            else None
        ),
        "source": profile.source.value,
        "source_url": profile.source_url,
        "source_kind": profile.source_kind,
        "checked_on": profile.checked_on,
        "catalogue_id": profile.catalogue_id,
    }


def profile_from_dict(raw: dict[str, Any]) -> CredentialProfile | None:
    """A profile back from its dict, or None when the row is not one."""
    try:
        fee_raw = raw.get("fee")
        fee = (
            Fee(
                amount=float(fee_raw["amount"]),
                currency=str(fee_raw["currency"]),
                inr=int(fee_raw["inr"]) if fee_raw.get("inr") is not None else None,
                note=str(fee_raw.get("note") or ""),
                source=FactSource(fee_raw.get("source") or FactSource.RESEARCHED.value),
                url=str(fee_raw.get("url") or ""),
                source_kind=str(fee_raw.get("source_kind") or ""),
                checked_on=str(fee_raw.get("checked_on") or ""),
            )
            if fee_raw
            else None
        )
        return CredentialProfile(
            issuer=str(raw.get("issuer") or ""),
            credential=str(raw.get("credential") or ""),
            kind=CredentialKind(raw.get("kind") or CredentialKind.UNKNOWN.value),
            origin=str(raw.get("origin") or ""),
            proctored=raw.get("proctored") if isinstance(raw.get("proctored"), bool) else None,
            fee=fee,
            source=FactSource(raw.get("source") or FactSource.RESEARCHED.value),
            source_url=str(raw.get("source_url") or ""),
            source_kind=str(raw.get("source_kind") or ""),
            checked_on=str(raw.get("checked_on") or ""),
            catalogue_id=str(raw.get("catalogue_id") or ""),
        )
    except (KeyError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class LearnedCredential:
    """One row, as the engine and the Internal Team read it."""

    key: str
    issuer: str
    credential: str
    status: LookupStatus
    profile: CredentialProfile | None
    sources: tuple[str, ...]
    model: str
    tokens: int
    seconds: float
    note: str
    started_at: str
    finished_at: str | None

    def to_json(self) -> dict[str, Any]:
        """The row for the Internal Team's screen."""
        return {
            "key": self.key,
            "issuer": self.issuer,
            "credential": self.credential,
            "status": self.status.value,
            "profile": profile_to_dict(self.profile) if self.profile else None,
            "sources": list(self.sources),
            "model": self.model,
            "tokens": self.tokens,
            "seconds": round(self.seconds, 1),
            "note": self.note,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


def _connection():
    """The shared workflow connection, with this table in place."""
    from src.workflow.store import get_store

    connection = get_store().connection()
    connection.executescript(TABLE)
    return connection


def _row(record: Any) -> LearnedCredential:
    """A database row as a LearnedCredential."""
    profile = None
    if record["profile_json"]:
        try:
            profile = profile_from_dict(json.loads(record["profile_json"]))
        except json.JSONDecodeError:
            profile = None
    try:
        sources = tuple(json.loads(record["sources_json"] or "[]"))
    except json.JSONDecodeError:
        sources = ()
    return LearnedCredential(
        key=record["credential_key"],
        issuer=record["issuer"],
        credential=record["credential"],
        status=LookupStatus(record["status"]),
        profile=profile,
        sources=sources,
        model=record["model"],
        tokens=int(record["tokens"]),
        seconds=float(record["seconds"]),
        note=record["note"],
        started_at=record["started_at"],
        finished_at=record["finished_at"],
    )


def get(key: str) -> LearnedCredential | None:
    """One credential's row, or None when it was never looked up."""
    connection = _connection()  # rows come back as sqlite3.Row, set by the workflow store
    record = connection.execute(
        "SELECT * FROM credential_research WHERE credential_key = ?", (key,)
    ).fetchone()
    return _row(record) if record else None


def _due(row: LearnedCredential, now: datetime) -> bool:
    """Whether a row should be looked up again."""
    started = datetime.fromisoformat(row.started_at)
    finished = datetime.fromisoformat(row.finished_at) if row.finished_at else None
    if row.status is LookupStatus.RESEARCHING:
        return now - started > timedelta(minutes=STALE_RUN_MINUTES)
    if row.status is LookupStatus.NOTHING_FOUND:
        return finished is None or now - finished > timedelta(hours=RETRY_AFTER_HOURS)
    return finished is None or now - finished > timedelta(days=REFRESH_AFTER_DAYS)


def claim(key: str, issuer: str, credential: str) -> bool:
    """Mark a lookup as started. True when the caller should run it, False when one is under way.

    A learned answer being refreshed keeps its profile while the refresh runs, so
    nobody sees "researching" in place of an answer this system already had.
    """
    now = _now()
    existing = get(key)
    if existing is not None and not _due(existing, now):
        return False
    connection = _connection()
    with connection:
        connection.execute(
            """
            INSERT INTO credential_research (credential_key, issuer, credential, status, started_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(credential_key) DO UPDATE SET
                status = excluded.status, started_at = excluded.started_at,
                issuer = excluded.issuer, credential = excluded.credential
            """,
            (
                key,
                issuer[: MAX_KEY_PART * 2],
                credential[: MAX_KEY_PART * 2],
                LookupStatus.RESEARCHING.value,
                now.isoformat(),
            ),
        )
    return True


def finish(
    key: str,
    profile: CredentialProfile | None,
    sources: tuple[str, ...] = (),
    model: str = "",
    tokens: int = 0,
    seconds: float = 0.0,
    note: str = "",
) -> None:
    """Record what a lookup found - or that it found nothing, when ``profile`` is None."""
    status = LookupStatus.LEARNED if profile is not None else LookupStatus.NOTHING_FOUND
    connection = _connection()
    with connection:
        connection.execute(
            """
            UPDATE credential_research SET
                status = ?, profile_json = CASE WHEN ? = '' THEN profile_json ELSE ? END,
                sources_json = ?, model = ?, tokens = ?, seconds = ?, note = ?, finished_at = ?
            WHERE credential_key = ?
            """,
            (
                status.value,
                json.dumps(profile_to_dict(profile)) if profile else "",
                json.dumps(profile_to_dict(profile)) if profile else "",
                json.dumps(list(sources)),
                model,
                int(tokens),
                float(seconds),
                note[:500],
                _now().isoformat(),
                key,
            ),
        )


def learned(limit: int = 200) -> list[LearnedCredential]:
    """Every row, newest first, for the Internal Team."""
    connection = _connection()  # rows come back as sqlite3.Row, set by the workflow store
    records = connection.execute(
        "SELECT * FROM credential_research ORDER BY started_at DESC LIMIT ?", (int(limit),)
    ).fetchall()
    return [_row(record) for record in records]


def forget(key: str) -> None:
    """Drop one row. For tests, and for a person correcting a wrong answer."""
    connection = _connection()
    with connection:
        connection.execute("DELETE FROM credential_research WHERE credential_key = ?", (key,))


__all__ = [
    "LearnedCredential",
    "LookupStatus",
    "claim",
    "credential_key",
    "finish",
    "forget",
    "get",
    "learned",
    "profile_from_dict",
    "profile_to_dict",
]
