"""Budgets for the work an upload can start after its response has gone.

Two background jobs run because a student uploaded something: the discovery agent,
for an issuer the registry does not know (a web search, a headless browser, a
model), and the credential research lookup, for a certificate the catalogue has no
fee for (a web search and the local model on the GPU). Each is cheap once and
ruinous a thousand times, and the thing that decides whether it runs - an issuer
name, a credential title - is printed on the document, so whoever makes the
document chooses it. A script uploading PDFs with a new made-up issuer on each
would start a browser per upload.

So each job draws from a budget: how many may run at once, how many an hour across
the server, and how many a day for one student. When the budget is spent the job
simply does not start. Nothing is refused to the student - the upload still reads,
ranks and saves - the extra lookup just is not made, and the security log says so.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

HOUR = 3600.0
DAY = 24 * HOUR


@dataclass
class Budget:
    """How much of one kind of background work may run."""

    name: str
    at_once: int
    per_hour: int
    per_student_per_day: int
    _running: int = 0
    _recent: deque[float] = field(default_factory=deque)
    _by_student: dict[str, deque[float]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def take(self, student: str = "", now: float | None = None) -> str | None:
        """Claim one run. None when it may start, else why it may not."""
        moment = time.monotonic() if now is None else now
        with self._lock:
            if self._running >= self.at_once:
                return f"{self.at_once} {self.name} run(s) already under way"
            while self._recent and moment - self._recent[0] > HOUR:
                self._recent.popleft()
            if len(self._recent) >= self.per_hour:
                return f"the server's {self.name} budget of {self.per_hour} an hour is spent"
            mine = self._by_student.setdefault(student or "-", deque())
            while mine and moment - mine[0] > DAY:
                mine.popleft()
            if student and len(mine) >= self.per_student_per_day:
                return (
                    f"this student's {self.name} budget of {self.per_student_per_day} "
                    "a day is spent"
                )
            self._running += 1
            self._recent.append(moment)
            mine.append(moment)
            if len(self._by_student) > 10_000:
                self._by_student = {
                    key: runs for key, runs in self._by_student.items()
                    if runs and moment - runs[-1] <= DAY
                }
            return None

    def release(self) -> None:
        """One claimed run has finished, however it ended."""
        with self._lock:
            self._running = max(0, self._running - 1)

    def reset(self) -> None:
        """Forget every run. For tests."""
        with self._lock:
            self._running = 0
            self._recent.clear()
            self._by_student.clear()


# One agent at a time: each is a browser and a model. Twelve an hour is far more
# unknown issuers than a term of honest uploads produces.
DISCOVERY = Budget("discovery", at_once=1, per_hour=12, per_student_per_day=3)
# Lookups queue behind one worker on the GPU; ten waiting is already a long queue.
RESEARCH = Budget("research", at_once=10, per_hour=30, per_student_per_day=10)


__all__ = ["DISCOVERY", "RESEARCH", "Budget"]
