"""What the server noticed about the requests it refused.

A wrong code, a burst of requests, a draft whose prepared content was changed in
the browser, a request naming a host this server is not - each is refused where it
happens. This module keeps a record of them, so the Internal Team can see an attack
while it is going on rather than reconstruct it from a log file afterwards.

What an event holds, and what it never holds:

* **The network address** the request came from, the **kind** of refusal, and a
  short **detail** written by the code that refused it.
* **A handle, never a name.** When the request carried a session, the event names
  the pseudonymous handle and role (``anon-0417``, ``student``), as the audit log
  does (design rules §5). Never a code, never a token, never what was typed into
  the login box - an unknown login ID is recorded as "an unknown login ID", because
  what was typed may be somebody's UMS password (design rules §2, rule 5).
* **This is not a finding about anybody.** A refused request is a fact about a
  request. The log is read by the Internal Team only and never reaches a
  reviewer's screen, so it cannot become a note beside a student's nomination
  (design rules §2, rule 8).

**It cannot be flooded.** An attack is thousands of refusals, and one database
write each would turn the log into the thing that takes the server down. The same
kind of event from the same address and handle is written at most once a minute;
the ones in between are counted in memory, and the count is written out whenever
the log is read, so whoever is watching sees the whole of a burst as it happens.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.workflow.store import Store, get_store

logger = logging.getLogger("edurev.security")

SCHEMA = """
CREATE TABLE IF NOT EXISTS security_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    at       TEXT NOT NULL,
    kind     TEXT NOT NULL,
    severity TEXT NOT NULL,
    client   TEXT NOT NULL DEFAULT '',
    subject  TEXT NOT NULL DEFAULT '',
    detail   TEXT NOT NULL DEFAULT '',
    -- How many events of this kind, from this address and handle, this row stands
    -- for: itself and the ones counted in memory since the previous row.
    repeats  INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_security_events_at ON security_events(at);
"""

INFO = "info"
WARNING = "warning"
CRITICAL = "critical"
SEVERITIES = (INFO, WARNING, CRITICAL)

# One row per (kind, address, handle) per this many seconds.
COALESCE_SECONDS = 60
# Rows kept. Older ones are deleted as new ones arrive.
MAX_EVENTS = 20_000
MAX_DETAIL = 300

# Anything that could forge a second line in a log file, or hide text in one.
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def clean(value: object, limit: int = MAX_DETAIL) -> str:
    """One line of printable text, bounded. What a caller passes is never trusted."""
    text = _CONTROL.sub(" ", str(value or ""))
    return " ".join(text.split())[:limit]


@dataclass
class _Pending:
    """Events held in memory since the last row written for one key."""

    written_at: float
    count: int = 0
    severity: str = WARNING
    detail: str = ""


class SecurityLog:
    """Every read and write of security events, on the nomination store's database."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.store.connection().executescript(SCHEMA)
        self._pending: dict[tuple[str, str, str], _Pending] = {}
        self._lock = threading.Lock()

    def record(
        self,
        kind: str,
        *,
        severity: str = WARNING,
        client: str = "",
        subject: str = "",
        detail: str = "",
    ) -> None:
        """Note one refused request. Never raises: a log that fails must not fail the refusal."""
        if severity not in SEVERITIES:
            severity = WARNING
        key = (clean(kind, 64), clean(client, 64), clean(subject, 64))
        now = time.monotonic()
        with self._lock:
            pending = self._pending.get(key)
            if pending is not None and now - pending.written_at < COALESCE_SECONDS:
                pending.count += 1
                pending.severity = severity
                pending.detail = clean(detail)
                return
            repeats = 1 + (pending.count if pending is not None else 0)
            self._pending[key] = _Pending(written_at=now)
            if len(self._pending) > 10_000:
                # Addresses that stopped long ago; their counts are not worth the memory.
                cutoff = now - COALESCE_SECONDS
                self._pending = {
                    held: value for held, value in self._pending.items()
                    if value.written_at >= cutoff
                }

        self._write(key, severity, clean(detail), repeats)

    def _write(self, key: tuple[str, str, str], severity: str, text: str, repeats: int) -> None:
        """One row, and the matching line in the log file."""
        logger.warning(
            "security %s [%s] client=%s subject=%s x%d: %s",
            key[0], severity, key[1] or "-", key[2] or "-", repeats, text,
        )
        try:
            connection = self.store.connection()
            with connection:
                connection.execute(
                    "INSERT INTO security_events (at, kind, severity, client, subject, detail,"
                    " repeats) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        datetime.now(UTC).isoformat(timespec="seconds"),
                        key[0], severity, key[1], key[2], text, repeats,
                    ),
                )
                connection.execute(
                    "DELETE FROM security_events WHERE event_id <= ("
                    " SELECT max(event_id) FROM security_events) - ?",
                    (MAX_EVENTS,),
                )
        except Exception:  # noqa: BLE001 - see the docstring
            logger.exception("A security event could not be written.")

    def flush(self) -> None:
        """Write out every count still held in memory.

        Called before the log is read, so the Internal Team watching an attack sees
        all of it now, not the first attempt of each minute and the rest a minute
        later. One row per address and kind at most, so a flush stays small however
        large the burst was.
        """
        with self._lock:
            held = [
                (key, pending.count, pending.severity, pending.detail)
                for key, pending in self._pending.items()
                if pending.count
            ]
            for key, *_ in held:
                self._pending[key].count = 0
        for key, count, severity, detail in held:
            self._write(key, severity, detail, count)

    def recent(self, limit: int = 200) -> list[dict[str, Any]]:
        """The newest events first."""
        self.flush()
        rows = self.store.connection().execute(
            "SELECT event_id, at, kind, severity, client, subject, detail, repeats"
            " FROM security_events ORDER BY event_id DESC LIMIT ?",
            (max(1, min(limit, 1000)),),
        ).fetchall()
        return [dict(row) for row in rows]

    def summary(self, hours: int = 24) -> dict[str, Any]:
        """How many refusals of each kind in the last ``hours``, and from how many addresses."""
        self.flush()
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
        connection = self.store.connection()
        by_kind = connection.execute(
            "SELECT kind, severity, sum(repeats) AS total, count(DISTINCT client) AS clients"
            " FROM security_events WHERE at > ? GROUP BY kind, severity ORDER BY total DESC",
            (since,),
        ).fetchall()
        busiest = connection.execute(
            "SELECT client, sum(repeats) AS total FROM security_events"
            " WHERE at > ? AND client != '' GROUP BY client ORDER BY total DESC LIMIT 10",
            (since,),
        ).fetchall()
        return {
            "hours": hours,
            "by_kind": [dict(row) for row in by_kind],
            "busiest_clients": [dict(row) for row in busiest],
        }


_log: SecurityLog | None = None
_log_lock = threading.Lock()


def get_security_log() -> SecurityLog:
    """The process-wide log, bound to the current store (rebuilt when a test swaps it)."""
    global _log
    store = get_store()
    with _log_lock:
        if _log is None or _log.store is not store:
            _log = SecurityLog(store)
        return _log


def record(kind: str, **fields: Any) -> None:
    """Shorthand for ``get_security_log().record``. Never raises."""
    try:
        get_security_log().record(kind, **fields)
    except Exception:  # noqa: BLE001 - a refusal must never fail because its log did
        logger.exception("The security log is unavailable.")


__all__ = [
    "CRITICAL",
    "INFO",
    "WARNING",
    "SecurityLog",
    "clean",
    "get_security_log",
    "record",
]
