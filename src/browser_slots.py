"""How many headless browsers this server runs at once, and whose turn it is.

Every browser route starts a Chromium of its own - the issuer's page pictured
(``verification/capture.py``), a scanner page shown a QR code
(``verification/scanned_page.py``), Simplilearn's credential page
(``verification/simplilearn.py``), the search forms (``verification/browser.py``)
and the portal runs of the issuer search (``discovery/page.py``). One browser per
check is deliberate: a page opened for one student's certificate shares no
process, cookie or cache with a page opened for another's.

Until 10 November 2026 nothing counted them. Uploads are read four at a time
(``src/api/portal.py``, ``UPLOAD_SLOTS``), but the browser stage runs after that
slot is given back, so a class uploading certificates together started one
Chromium per student at the same moment. Measured on the development laptop
(``scripts/measure_browser_slots.py``, 16 logical processors, 4.7 GB free): one
check holds about 0.45 GB that nothing else shares. Eight at once took 3.1 GB,
kept the processors at 84% and lost a browser; twenty-four at once would have
needed about 8 GB. With four slots the same twenty-four finish in 18.5 s inside
1.7 GB, and each check takes 2.5 s instead of 4.6 s.

So a browser is started only inside a slot:

* at most ``VERIFICATION_BROWSER_SLOTS`` run at once (four unless set);
* the rest wait on the event loop, holding no worker thread - the same shape as
  an upload waiting for a reading slot;
* **people take turns.** Uploads are limited to thirty a minute for each network
  address (``src/api/hardening.py``), which is more than four slots can serve, so
  in a plain first-come line one account sending files in a loop would keep every
  browser for itself and everybody behind it would give up. A check is made on
  somebody's behalf (``on_behalf_of``, set where an upload is read), and a free
  slot goes to the person in line who was given a browser longest ago - first of
  all to one who has had none. Between two alike it goes to the earlier arrival,
  so one person's own files keep their order, and somebody alone in the line
  still gets every slot: none is left idle while work waits for it;
* a check that has waited ``PATIENCE_SECONDS`` gives up with ``BrowserBusy``. Every
  browser route already treats a browser that could not be driven as "nothing
  learned": no tier is lowered, no record is reported missing, and the Verify
  button tries again (design rules §2, rule 2);
* one browser job is cut off after ``JOB_SECONDS``, so a page that never settles
  cannot hold a slot for good.

The count is per server process. A deployment that runs several worker processes
divides the number it wants by the number of workers.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar

logger = logging.getLogger(__name__)

SLOTS_ENV = "VERIFICATION_BROWSER_SLOTS"
DEFAULT_SLOTS = 4
MAX_SLOTS = 16

# How long a check waits for a slot before it gives up. The same minute an upload
# waits for a reading slot (src/api/portal.py, UPLOAD_WAIT_SECONDS).
PATIENCE_SECONDS = 60.0
# A search form is driven from inside one of the server's worker threads
# (verification/browser.py), so its wait is kept short: forty forms waiting a minute
# each would leave no thread for anybody's sign-in or queue.
QUICK_PATIENCE_SECONDS = 3.0
# The longest one browser job may run, launch to close. Each route's own timeouts
# add up to less; this is the backstop for a page that defeats them.
JOB_SECONDS = 120.0
POLL_SECONDS = 0.1

# Whose check this is: the student whose file is being read. Set where an upload is
# read (src/api/portal.py) and where the issuer search runs for one
# (src/discovery/use.py), and carried to wherever the browser is started - across
# the thread a browser job may run on, which is handed a copy of the context
# (src/browser_loop.py, verification/browser.py). Empty for work that is nobody's
# in particular - the Internal Team trying a method - which counts as somebody who
# has had no turn yet.
_on_behalf_of: ContextVar[str] = ContextVar("browser_check_on_behalf_of", default="")


class BrowserBusy(RuntimeError):
    """Every browser slot stayed taken for as long as this check could wait."""


def configured_slots() -> int:
    """How many browsers may run at once: the environment's number, within 1 to 16."""
    raw = os.environ.get(SLOTS_ENV, "").strip()
    if not raw:
        return DEFAULT_SLOTS
    try:
        wanted = int(raw)
    except ValueError:
        logger.warning("%s is not a whole number; using %d.", SLOTS_ENV, DEFAULT_SLOTS)
        return DEFAULT_SLOTS
    return max(1, min(MAX_SLOTS, wanted))


@contextmanager
def on_behalf_of(person: str) -> Iterator[None]:
    """Mark the browser checks started inside the block as this person's.

    ``person`` is the handle a session carries, never a name: it is compared with
    other handles to share the slots out and is written nowhere.
    """
    token = _on_behalf_of.set(person or "")
    try:
        yield
    finally:
        _on_behalf_of.reset(token)


class BrowserSlots:
    """Counts the browsers running and decides which waiting check starts next.

    Plain threads-and-a-lock state, because the checks that share it do not share
    an event loop: under ``uvicorn --reload`` on Windows each browser job runs on
    a loop of its own (``src/browser_loop.py``), and the search forms run on
    worker threads with no loop at all.
    """

    def __init__(self, slots: int) -> None:
        self.slots = max(1, slots)
        self._lock = threading.Lock()
        self._tickets = itertools.count(1)
        # Waiting tickets in arrival order (a dict keeps it), each with its person.
        self._waiting: dict[int, str] = {}
        # Tickets whose browser is running, each with its person.
        self._running: dict[int, str] = {}
        # When each person was last given a browser, counted in browsers started.
        # Kept only while something of theirs runs or waits, so it holds a handful
        # of handles at most and none once the line is empty.
        self._turns = itertools.count(1)
        self._last_turn: dict[str, int] = {}
        self._served = 0
        self._turned_away = 0
        self._most_running = 0
        self._most_waiting = 0

    def join(self, person: str = "") -> int:
        """Take a place at the back of the line and return its ticket."""
        with self._lock:
            ticket = next(self._tickets)
            self._waiting[ticket] = person
            self._most_waiting = max(self._most_waiting, len(self._waiting))
            return ticket

    def _next_in_line(self) -> int | None:
        """The ticket that starts when a slot is free: called with the lock held.

        The one whose person was given a browser longest ago, and the earlier
        arrival between two alike. A person with nothing running and nothing else
        waiting has no turn on record, which reads as "longest ago of all".
        """
        chosen: int | None = None
        chosen_turn = 0
        for ticket, person in self._waiting.items():
            turn = self._last_turn.get(person, 0)
            if chosen is None or turn < chosen_turn:
                chosen, chosen_turn = ticket, turn
            if chosen_turn == 0:
                break  # nobody is ahead of the first arrival that has had no turn
        return chosen

    def _forget_if_gone(self, person: str) -> None:
        """Drop a person's turn once nothing of theirs runs or waits: lock held."""
        if person not in self._last_turn:
            return
        if person in self._running.values() or person in self._waiting.values():
            return
        del self._last_turn[person]

    def try_start(self, ticket: int) -> bool:
        """Start this ticket's browser if a slot is free and it is this ticket's turn."""
        with self._lock:
            if len(self._running) >= self.slots or self._next_in_line() != ticket:
                return False
            person = self._waiting.pop(ticket)
            self._running[ticket] = person
            if person:
                self._last_turn[person] = next(self._turns)
            self._most_running = max(self._most_running, len(self._running))
            return True

    def leave(self, ticket: int, *, turned_away: bool) -> None:
        """Step out of the line without having started: patience ran out, or the caller went."""
        with self._lock:
            person = self._waiting.pop(ticket, None)
            if person is None:
                return
            if turned_away:
                self._turned_away += 1
            self._forget_if_gone(person)

    def finish(self, ticket: int) -> None:
        """Give a slot back once its browser has closed."""
        with self._lock:
            person = self._running.pop(ticket, None)
            if person is None:
                return
            self._served += 1
            self._forget_if_gone(person)

    def snapshot(self) -> dict[str, int]:
        """The counts as they stand: for the measurement script and tests. No person is in it."""
        with self._lock:
            return {
                "slots": self.slots,
                "running": len(self._running),
                "waiting": len(self._waiting),
                "served": self._served,
                "turned_away": self._turned_away,
                "most_running": self._most_running,
                "most_waiting": self._most_waiting,
            }


_slots: BrowserSlots | None = None
_slots_lock = threading.Lock()


def browser_slots() -> BrowserSlots:
    """This process's slots, sized from the environment the first time they are needed."""
    global _slots
    if _slots is None:
        with _slots_lock:
            if _slots is None:
                _slots = BrowserSlots(configured_slots())
    return _slots


def reset(slots: int | None = None) -> BrowserSlots:
    """Start counting afresh, optionally at another size. For tests and the measurement script."""
    global _slots
    with _slots_lock:
        _slots = BrowserSlots(configured_slots() if slots is None else slots)
        return _slots


def snapshot() -> dict[str, int]:
    """The counts of this process's slots."""
    return browser_slots().snapshot()


def _busy(waited: float) -> BrowserBusy:
    """The refusal for a check that waited as long as it could."""
    return BrowserBusy(
        f"every browser slot stayed taken for {waited:.0f} s; nothing was opened"
    )


@asynccontextmanager
async def browser_slot(
    patience: float | None = None, job_seconds: float | None = None
) -> AsyncIterator[None]:
    """Hold one browser slot for the block, waiting in line for it on the event loop.

    Raises ``BrowserBusy`` when no slot came free within ``patience`` seconds, and
    ``TimeoutError`` inside the block when the job runs past ``job_seconds``. Both
    are ordinary exceptions, so each route's own "the browser could not be driven"
    handling covers them.
    """
    patience = PATIENCE_SECONDS if patience is None else patience
    job_seconds = JOB_SECONDS if job_seconds is None else job_seconds
    gate = browser_slots()
    ticket = gate.join(_on_behalf_of.get())
    started = time.monotonic()
    try:
        while not gate.try_start(ticket):
            waited = time.monotonic() - started
            if waited >= patience:
                gate.leave(ticket, turned_away=True)
                counts = gate.snapshot()
                logger.info(
                    "A browser check gave up after %.0f s in line (%d running, %d waiting).",
                    waited,
                    counts["running"],
                    counts["waiting"],
                )
                raise _busy(waited)
            await asyncio.sleep(POLL_SECONDS)
    except BrowserBusy:
        raise
    except BaseException:
        # Cancelled while waiting - the student closed the page. Not a refusal.
        gate.leave(ticket, turned_away=False)
        raise

    try:
        async with asyncio.timeout(job_seconds):
            yield
    finally:
        gate.finish(ticket)


@contextmanager
def browser_slot_sync(patience: float | None = None) -> Iterator[None]:
    """Hold one browser slot for the block, from a thread with no event loop.

    For the search forms, which Playwright's synchronous API drives from a worker
    thread. The wait is short on purpose (``QUICK_PATIENCE_SECONDS``).
    """
    patience = QUICK_PATIENCE_SECONDS if patience is None else patience
    gate = browser_slots()
    ticket = gate.join(_on_behalf_of.get())
    started = time.monotonic()
    try:
        while not gate.try_start(ticket):
            waited = time.monotonic() - started
            if waited >= patience:
                gate.leave(ticket, turned_away=True)
                raise _busy(waited)
            time.sleep(POLL_SECONDS)
    except BrowserBusy:
        raise
    except BaseException:
        gate.leave(ticket, turned_away=False)
        raise

    try:
        yield
    finally:
        gate.finish(ticket)


__all__ = [
    "DEFAULT_SLOTS",
    "JOB_SECONDS",
    "PATIENCE_SECONDS",
    "QUICK_PATIENCE_SECONDS",
    "SLOTS_ENV",
    "BrowserBusy",
    "BrowserSlots",
    "browser_slot",
    "browser_slot_sync",
    "browser_slots",
    "configured_slots",
    "on_behalf_of",
    "reset",
    "snapshot",
]
