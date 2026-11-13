"""PDFium, kept at arm's length: one file at a time, in a process of its own.

PDFium - the library under ``pypdfium2`` - draws a PDF's pages for OCR and QR codes
and walks its link annotations. Three things were learned about it the hard way.

**It is not thread-safe.** This server reads uploads in worker threads (four at
once, behind the upload slots in ``src/api/portal.py``) while reviewers' page loads
read held files on other threads. Measured on 25 October 2026: a hundred students
sending a certificate together crashed the server within thirty seconds - Windows
reported heap corruption (0xc0000374) in ``python.exe``, with no Python traceback,
because the process was gone. So every use of PDFium takes one lock, ``PDFIUM``,
and only the drawing is done inside it: OCR and QR decoding of the pictures that
come back run outside, in parallel as before.

**It keeps what it unpacks.** A stream that inflates to gigabytes is held until it
ends, and when memory runs out PDFium ends the process. So a file is measured
before it is drawn (``unpacking.measure``), and one past the limits never is.

**A page can ask it for work with no end** - forms that draw forms - and nothing
can interrupt a library call from inside the process that made it. So since 13
November 2026 the server does not call PDFium at all. It starts a small program
(``pdfium_helper.py``) that does, hands it one file at a time over a pipe, and
waits ``PDFIUM_HELPER_SECONDS`` for the answer. The program runs under a memory
limit it cannot lift (``process_limits``). If it is too slow, or ends, it is
stopped and started again for the next file; the file it was drawing is
remembered and not drawn again; and every reader already treats a PDF that could
not be drawn as one with nothing to draw. What used to end the server now ends a
helper.

The three functions below are the only way to PDFium from anywhere in this
project. What comes back from the helper is checked before it is believed: it was
produced by a program reading a stranger's file.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import importlib.util
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.extraction import pdfium_helper, process_limits
from src.extraction.unpacking import UnpacksTooLarge, measure

logger = logging.getLogger(__name__)

# Re-entrant, so a helper that already holds it can call another that takes it.
PDFIUM = threading.RLock()

# "0", "off", "inline" or "no" runs PDFium inside the server, as it ran until 13
# November 2026: no clock and no memory limit, for a machine where a second
# process cannot be started. Anything else, or nothing, uses the helper.
HELPER_ENV = "PDFIUM_HELPER"
# The most memory the helper may commit. Drawing three pages of a certificate
# takes about a tenth of this; a sheet at the pixel ceiling takes most of it.
MEMORY_ENV = "PDFIUM_HELPER_MEMORY_MB"
DEFAULT_MEMORY_MB = 1024
# How long one answer may take. Drawing the pages of a real certificate takes
# under two seconds here, and the same under a crowd takes several times that.
SECONDS_ENV = "PDFIUM_HELPER_SECONDS"
DEFAULT_SECONDS = 20.0
# The longest clock and the largest limit either setting may ask for. Past these a
# number stops meaning what was meant by it: a wait longer than seven weeks, or
# "inf", is refused by the system as the wait begins - after the file has been
# sent - and more bytes than an address holds wraps round to a small limit.
MOST_SECONDS = 3600.0
MOST_MEMORY_MB = 1024 * 1024
# How long the helper may take to start: Python, PDFium and Pillow, from cold, on
# a machine that may be busy with a class of uploads.
START_SECONDS = 60.0
# After a start that failed, how long before another is tried. Without it every
# reader of every upload would wait out a start that is not going to happen -
# four readers a file, a minute each - with the one lock held.
RETRY_START_SECONDS = 60.0
# The most bytes one answer may carry: the pictures of one request at the helper's
# own ceilings, with room to spare (pdfium_helper.MAX_ANSWER_PIXELS).
MAX_ANSWER_BYTES = 512 * 1024 * 1024
# The most of the helper's own words about a failure that is kept. Its real
# messages are cut to this before they are sent (pdfium_helper.main); nothing but
# the size of a header limits what something else in its place could send.
MAX_SAID_CHARS = 300

HELPER_FILE = Path(pdfium_helper.__file__).resolve()

# The settings the helper is started with from this process's own. Nothing else is
# passed on: the server's environment holds its key and its mailbox password, and
# a program that reads uploaded files has no use for either.
_PASSED_ON = (
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "LD_LIBRARY_PATH",
    "TZ",
)


class HelperStopped(Exception):
    """The helper ended, or was stopped for taking too long, while drawing a file."""


class HelperEnded(HelperStopped):
    """The helper's process ended with the file in hand, rather than running out of time."""


class HelperUnavailable(Exception):
    """The helper could not be started at all."""


class NotDrawable(RuntimeError):
    """PDFium's own answer about a file: it cannot open it, or cannot do with it what was asked.

    The one failure that is a fact about the file, and the same fact tomorrow.
    """


def in_a_process() -> bool:
    """Whether PDFium runs in the helper (the default) or inside this process."""
    return os.environ.get(HELPER_ENV, "").strip().lower() not in {"0", "off", "inline", "no"}


def _number(name: str, default: float, most: float) -> float:
    """A number above zero from the environment, no larger than ``most``; else the default."""
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    if not value > 0:  # zero, below zero, or "nan"
        return default
    return min(value, most)  # "inf" and 1e30 are numbers too


def _seconds() -> float:
    """How long one answer from the helper may take."""
    return _number(SECONDS_ENV, DEFAULT_SECONDS, MOST_SECONDS)


def _memory_megabytes() -> int:
    """How many megabytes the helper may commit: a whole number, and at least one."""
    return max(1, int(_number(MEMORY_ENV, DEFAULT_MEMORY_MB, MOST_MEMORY_MB)))


def _command() -> list[str]:
    """The command that starts the helper.

    ``-I`` is Python's isolated mode: nothing from the environment, the user's own
    packages or the current folder is put on the import path, so the helper loads
    what is named here and nothing that happens to be lying about. The folders
    holding pypdfium2 and Pillow are found without importing either and passed by
    name.

    On Windows a virtual environment's ``python.exe`` is a launcher that starts the
    real interpreter as a second process. The memory limit is put on the process
    started here and allows one process, so the real interpreter is started
    directly.
    """
    executable = sys.executable
    base = getattr(sys, "_base_executable", None)
    if os.name == "nt" and base and Path(base).is_file():
        executable = base
    command = [
        executable,
        "-I",
        str(HELPER_FILE),
        "--memory-mb",
        str(_memory_megabytes()),
    ]
    folders: list[str] = []
    for package in ("pypdfium2", "PIL"):
        found = importlib.util.find_spec(package)
        if found is not None and found.origin:
            folder = str(Path(found.origin).resolve().parents[1])
            if folder not in folders:
                folders.append(folder)
    for folder in folders:
        command += ["--site", folder]
    return command


class _Helper:
    """The PDFium program: started when first needed, started again after it ends.

    Asked one thing at a time. Every caller holds ``PDFIUM``, so nothing here is
    reached by two threads at once.
    """

    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._answers: queue.Queue = queue.Queue()
        self._job: int | None = None
        self._not_before = 0.0
        self.started = 0
        self.stopped = 0
        self.unanswered = 0

    def _could_not_start(self, why: str) -> HelperUnavailable:
        """Note a start that failed, say what it costs, and hold off the next attempt."""
        self._not_before = time.monotonic() + RETRY_START_SECONDS
        logger.error(
            "The PDF helper cannot be started (%s). Until it can, PDFs are not drawn: no OCR, "
            "no QR codes, no links read. %s=0 draws them inside the server instead.",
            why,
            HELPER_ENV,
        )
        return HelperUnavailable(f"the PDF helper could not be started: {why}")

    def allow_start(self) -> None:
        """Forget a start that failed, so that the next one is tried at once."""
        self._not_before = 0.0

    def _start(self) -> subprocess.Popen:
        """Start the program, put it under its memory limit, and wait for it to say it is ready."""
        if time.monotonic() < self._not_before:
            raise HelperUnavailable("the PDF helper could not be started a moment ago")
        environment = {name: os.environ[name] for name in _PASSED_ON if name in os.environ}
        try:
            process = subprocess.Popen(  # noqa: S603 - the interpreter and a file of this project
                _command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as error:
            raise self._could_not_start(str(error)) from error

        # Noted before anything else is done with it, so that whatever goes wrong
        # from here the process is one ``end`` knows about, and never one left
        # running with no limit on it and nobody waiting for it.
        self._process = process
        try:
            self._job = process_limits.confine(process.pid, _memory_megabytes() * 1024 * 1024)
            self._answers = answers = queue.Queue()
            threading.Thread(
                target=_collect, args=(process.stdout, answers), daemon=True, name="pdfium-answers"
            ).start()
            try:
                first = answers.get(timeout=START_SECONDS)
            except queue.Empty:
                first = _NO_WORD
        except BaseException:
            self.end()
            raise

        if isinstance(first, tuple) and first[0].get("ready") is True:
            self.started += 1
            logger.info("The PDF helper is running (start number %d).", self.started)
            return process
        code = self.end()
        if first is _NO_WORD:
            why = f"it did not say it was ready in {START_SECONDS:g} s"
        elif first is None:
            why = f"it ended before it was ready (exit code {code})"
        else:
            try:
                why = _said(first[0])
            except ValueError:
                why = "the first thing it sent was not that it was ready"
        raise self._could_not_start(why)

    def running(self) -> subprocess.Popen:
        """The program, started now if it is not running."""
        process = self._process
        if process is None or process.poll() is not None:
            self.end()
            process = self._start()
        return process

    def ask(self, ask: dict[str, Any], data: bytes, seconds: float) -> tuple[dict, list[bytes]]:
        """One request and its answer, or ``HelperStopped`` when there is none in time."""
        process = self.running()
        # Nothing pairs an answer with its file but their order: one file goes in,
        # one answer comes out. So from the first byte sent until that answer is
        # taken, anything that cuts this short ends the helper with it. A helper
        # left running would still send the answer, and the next file - somebody
        # else's - would be given it.
        try:
            pdfium_helper.write_frame(process.stdin, ask, [data])
        except (OSError, ValueError) as error:
            self._stop("it had ended before the file was sent")
            raise HelperEnded("the PDF helper had ended") from error
        except BaseException:
            self._stop("the file could not be sent whole")
            raise
        try:
            reply = self._answers.get(timeout=seconds)
        except queue.Empty:
            self._stop(f"no answer in {seconds:g} s")
            raise HelperStopped(f"no answer from the PDF helper in {seconds:g} s") from None
        except BaseException:
            self._stop("the wait for its answer was cut short")
            raise
        if not isinstance(reply, tuple):
            code = self._stop("it ended while drawing")
            raise HelperEnded(f"the PDF helper ended while drawing (exit code {code})")
        return reply

    def distrust(self, why: str) -> None:
        """End a program that answered, but can no longer be relied on."""
        self._stop(why)

    def _stop(self, why: str) -> int | None:
        """End the program because of the file it was given, and say so once."""
        self.stopped += 1
        code = self.end()
        logger.warning("The PDF helper was stopped: %s. It starts again with the next file.", why)
        return code

    def end(self) -> int | None:
        """End the program if it is running. Returns its exit code when it gave one."""
        process, self._process = self._process, None
        job, self._job = self._job, None
        if process is None:
            process_limits.release(job)
            return None
        with contextlib.suppress(OSError):
            process.kill()
        try:
            code = process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            code = None
        with contextlib.suppress(OSError, ValueError):
            process.stdin.close()
        process_limits.release(job)
        return code


def _collect(stream: Any, answers: queue.Queue) -> None:
    """Put each frame the helper sends on the queue; None when it stops sending.

    Runs on a thread of its own because a pipe cannot be read with a time limit;
    the caller waits on the queue with one instead.
    """
    try:
        while True:
            frame = pdfium_helper.read_frame(stream, MAX_ANSWER_BYTES)
            answers.put(frame)
            if frame is None:
                return
    except Exception:  # noqa: BLE001 - a broken frame or a closed pipe: the helper is gone
        answers.put(None)
    finally:
        with contextlib.suppress(OSError, ValueError):
            stream.close()


# What ``_start`` holds when the helper sent nothing at all in the time it had.
_NO_WORD = object()

_HELPER = _Helper()
atexit.register(_HELPER.end)

# The files the helper was stopped on, by SHA-256. A held page is read every time
# its nomination is opened; one that stops the helper is not given to it again.
_STOPPED_ON: OrderedDict[str, None] = OrderedDict()
STOPPED_KEPT = 256

# What the helper reports when PDFium ran out of memory or failed inside itself.
# It ends after reporting either (pdfium_helper.main), and the file is remembered
# like one it had to be stopped on.
_BROKE_PDFIUM = frozenset({"MemoryError", "OSError"})


def _remember(digest: str) -> None:
    """Note a file the helper is not to be given again. The caller holds ``PDFIUM``."""
    # The document, never the sender: the hash names no one (design rules §2, rule 8).
    logger.warning("PDF %s is not given to the PDF helper again.", digest[:12])
    _STOPPED_ON[digest] = None
    while len(_STOPPED_ON) > STOPPED_KEPT:
        _STOPPED_ON.popitem(last=False)


def stop_helper() -> None:
    """End the helper and forget which files it was stopped on. For tests and shutdown."""
    with PDFIUM:
        _HELPER.end()
        _HELPER.allow_start()
        _STOPPED_ON.clear()


def start_helper() -> bool:
    """Start the helper now, and say whether PDFs can be drawn.

    Called as the server starts, so that the first upload does not wait for the
    helper, and so that a helper that cannot start is found out then - in the log
    somebody is reading - and not by a certificate that quietly got no QR reading.
    """
    if not in_a_process():
        logger.warning(
            "%s is off: PDFium draws inside the server, with no clock and no memory limit.",
            HELPER_ENV,
        )
        return True
    with PDFIUM:
        try:
            _HELPER.running()
        except HelperUnavailable:
            return False  # said in the log by the start that failed
    return True


def helper_counts() -> dict[str, int]:
    """Counts kept in this process: the helper's starts, its stops on a file, and asks unanswered.

    ``unanswered`` is every time a reader asked the helper for a drawing and got
    no answer about the file: the helper could not be started, or was stopped at
    the clock, or the file was one it had been stopped on before, or something
    failed on this side of it. None of those is sure to be the same tomorrow - a
    machine may only have been busy - so a reader that keeps what it read
    compares this count before and after, and does not keep a reading made
    across a change in it (src/extraction/pipeline.py).
    """
    return {
        "started": _HELPER.started,
        "stopped": _HELPER.stopped,
        "unanswered": _HELPER.unanswered,
    }


# Held only to add one to a count. Not ``PDFIUM``: that one may be held for a
# whole clock by somebody else's file, and a reader that has just been told
# "nothing to draw" should not then wait twenty seconds to have it counted.
_COUNTING = threading.Lock()


def _ask(ask: dict[str, Any], data: bytes, read: Callable[[dict, list[bytes]], Any]) -> Any:
    """Have PDFium do one thing with one file, and count it when the file got no answer.

    Two failures are answers about the file and are passed on as they are: it
    unpacks past the limits, or PDFium itself says it cannot draw it. Anything
    else the helper's side of this raises - no helper, a stopped one, this
    process short of memory for the pictures - is counted (``helper_counts``).
    """
    try:
        return _answer_for(ask, data, read)
    except (UnpacksTooLarge, NotDrawable):
        raise
    except Exception:
        if in_a_process():
            with _COUNTING:
                _HELPER.unanswered += 1
        raise


def _answer_for(
    ask: dict[str, Any], data: bytes, read: Callable[[dict, list[bytes]], Any]
) -> Any:
    """PDFium's answer about one file, after the file has been measured.

    ``read`` turns the answer into what the caller asked for, and raises
    ``ValueError`` when the answer is not that. The helper read a stranger's file
    to produce it, so an answer that does not check out is treated as a helper that
    can no longer be relied on: it is stopped, and the file remembered.
    """
    measured = measure(data)
    if measured.refusal:
        raise UnpacksTooLarge("the file unpacks past the limits")

    if not in_a_process():
        # Inside the server nothing stops PDFium once it has the file, so only a
        # file every stream of which was measured is given to it.
        if not measured.listed:
            raise UnpacksTooLarge("the file was not measured")
        with PDFIUM:
            reply, parts = pdfium_helper.answer(ask, data)
        return read(reply, parts)

    digest = hashlib.sha256(data).hexdigest()
    seconds = _seconds()
    with PDFIUM:
        if digest in _STOPPED_ON:
            raise HelperStopped("this file stopped the PDF helper before")
        try:
            try:
                reply, parts = _HELPER.ask(ask, data, seconds)
            except HelperEnded:
                # A process that ends with a file in hand may have been ended by
                # something else - by whoever runs the machine, or by the file
                # before this one. The file is asked about once more, of a helper
                # that has seen nothing else, before it is held to be the cause.
                reply, parts = _HELPER.ask(ask, data, seconds)
        except HelperStopped:
            _remember(digest)
            raise
        failed = reply.get("error")
        if isinstance(failed, str) and failed in _BROKE_PDFIUM:
            # The helper ends itself after saying this; it is ended from here as
            # well, now, so that the next file cannot arrive while it is going.
            _HELPER.distrust(f"PDFium failed on a file ({failed})")
            _remember(digest)
            raise HelperStopped(f"PDFium failed on this file ({failed})")
    try:
        if failed:
            # One file's failure is that file's answer, and the helper carries on.
            raise NotDrawable(_said(reply))
        return read(reply, parts)
    except ValueError as error:
        with PDFIUM:
            _HELPER.distrust("its answer was not what was asked for")
            _remember(digest)
        raise HelperStopped("the PDF helper's answer was not what was asked for") from error


def page_pictures(data: bytes, pages: int, scale: float) -> list[Any]:
    """The first ``pages`` pages of a PDF drawn at ``scale``, as RGB pictures (PIL).

    Raises when the file cannot be drawn - past the unpacking limits, not a PDF
    PDFium can open, or one the helper was stopped on. An empty list is a PDF
    with no pages.
    """
    return _ask(
        {"op": "pictures", "pages": pages, "scale": scale},
        data,
        lambda reply, parts: _pictures(reply, parts, gray=False),
    )


def first_page_gray(data: bytes, edge: int) -> Any | None:
    """The first page drawn in grey with its longer side ``edge`` pixels, or None for no pages."""
    drawn = _ask(
        {"op": "pictures", "pages": 1, "fit": edge, "gray": True},
        data,
        lambda reply, parts: _pictures(reply, parts, gray=True),
    )
    return drawn[0] if drawn else None


def link_addresses(data: bytes, pages: int, most: int) -> tuple[str, ...]:
    """Up to ``most`` web addresses the first ``pages`` pages' link annotations open."""
    return _ask(
        {"op": "links", "pages": pages, "most": most},
        data,
        lambda reply, _parts: _addresses(reply, most),
    )


def _said(reply: dict[str, Any]) -> str:
    """What the helper says went wrong, as one short printable line.

    The words were written by a program that was reading a stranger's file, and
    they end up in the server's log. A line break among them would start a line
    the server never wrote, so anything that is not a printable character becomes
    a space. ``ValueError`` when what was sent is not a name and a message at all.
    """
    name, message = reply.get("error"), reply.get("message", "")
    if not isinstance(name, str) or not isinstance(message, str):
        raise ValueError("the PDF helper's answer is not an error it could have sent")
    words = "".join(mark if mark.isprintable() else " " for mark in f"{name}: {message}")
    return " ".join(words.split())[:MAX_SAID_CHARS]


def _addresses(reply: dict[str, Any], most: int) -> tuple[str, ...]:
    """The answer's addresses, each filtered again here; ``ValueError`` when it names none."""
    addresses = reply.get("addresses")
    if not isinstance(addresses, list) or len(addresses) > most:
        raise ValueError("the PDF helper's answer is not the addresses that were asked for")
    found: list[str] = []
    for address in addresses:
        if (
            isinstance(address, str)
            and len(address) <= pdfium_helper.MAX_ADDRESS_CHARS
            and pdfium_helper.WEB_ADDRESS.match(address)
            and address not in found
        ):
            found.append(address)
    return tuple(found)


def _pictures(reply: dict[str, Any], parts: list[bytes], *, gray: bool) -> list[Any]:
    """The answer's parts as pictures, each checked against the size it claims."""
    from PIL import Image

    shapes = reply.get("shapes")
    if not isinstance(shapes, list) or len(shapes) != len(parts) or bool(reply.get("gray")) != gray:
        raise ValueError("the PDF helper's answer is not the pictures that were asked for")
    channels = 1 if gray else 3
    drawn = []
    for shape, part in zip(shapes, parts, strict=True):
        if (
            not isinstance(shape, list)
            or len(shape) != 2
            or not all(type(side) is int and side > 0 for side in shape)
            or shape[0] * shape[1] > pdfium_helper.MAX_PAGE_PIXELS * 1.05
            or shape[0] * shape[1] * channels != len(part)
        ):
            raise ValueError("the PDF helper's answer is not a picture of the size it claims")
        drawn.append(Image.frombytes("L" if gray else "RGB", (shape[0], shape[1]), part))
    return drawn


__all__ = [
    "PDFIUM",
    "HelperEnded",
    "HelperStopped",
    "HelperUnavailable",
    "NotDrawable",
    "first_page_gray",
    "helper_counts",
    "in_a_process",
    "link_addresses",
    "page_pictures",
    "start_helper",
    "stop_helper",
]
