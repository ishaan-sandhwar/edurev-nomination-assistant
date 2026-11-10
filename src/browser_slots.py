"""How many headless browsers this server runs at once.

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
(``scripts/measure_browser_slots.py``, 16 logical processors, 16 GB): each one
holds a few hundred megabytes while its page is open, and past the number of
processor cores every page loads slower than it would have alone - so the checks
finish later *and* the portal beside them stalls.

So a browser is started only inside a slot:

* at most ``VERIFICATION_BROWSER_SLOTS`` run at once (four unless set);
* the rest wait in the order they arrived, on the event loop, holding no worker
  thread - the same shape as an upload waiting for a reading slot;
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
from collections import deque
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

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


class BrowserSlots:
    """Counts the browsers running and keeps the ones waiting in arrival order.

    Plain threads-and-a-lock state, because the checks that share it do not share
    an event loop: under ``uvicorn --reload`` on Windows each browser job runs on
    a loop of its own (``src/browser_loop.py``), and the search forms run on
    worker threads with no loop at all.
    """

    def __init__(self, slots: int) -> None:
        self.slots = max(1, slots)
        self._lock = threading.Lock()
        self._running = 0
        self._waiting: deque[int] = deque()
        self._tickets = itertools.count(1)
        self._served = 0
        self._turned_away = 0
        self._most_running = 0
        self._most_waiting = 0

    def join(self) -> int:
        """Take a place at the back of the line and return its ticket."""
        with self._lock:
            ticket = next(self._tickets)
            self._waiting.append(ticket)
            self._most_waiting = max(self._most_waiting, len(self._waiting))
            return ticket

    def try_start(self, ticket: int) -> bool:
        """Start this ticket's browser if a slot is free and nobody arrived before it."""
        with self._lock:
            if self._running >= self.slots or not self._waiting or self._waiting[0] != ticket:
                return False
            self._waiting.popleft()
            self._running += 1
            self._most_running = max(self._most_running, self._running)
            return True

    def leave(self, ticket: int, *, turned_away: bool) -> None:
        """Step out of the line without having started: patience ran out, or the caller went."""
        with self._lock:
            try:
                self._waiting.remove(ticket)
            except ValueError:
                return
            if turned_away:
                self._turned_away += 1

    def finish(self) -> None:
        """Give a slot back once its browser has closed."""
        with self._lock:
            self._running = max(0, self._running - 1)
            self._served += 1

    def snapshot(self) -> dict[str, int]:
        """The counts as they stand: for the health line, the measurement script and tests."""
        with self._lock:
            return {
                "slots": self.slots,
                "running": self._running,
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
    ticket = gate.join()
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
        gate.finish()


@contextmanager
def browser_slot_sync(patience: float | None = None) -> Iterator[None]:
    """Hold one browser slot for the block, from a thread with no event loop.

    For the search forms, which Playwright's synchronous API drives from a worker
    thread. The wait is short on purpose (``QUICK_PATIENCE_SECONDS``).
    """
    patience = QUICK_PATIENCE_SECONDS if patience is None else patience
    gate = browser_slots()
    ticket = gate.join()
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
        gate.finish()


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
    "reset",
    "snapshot",
]
