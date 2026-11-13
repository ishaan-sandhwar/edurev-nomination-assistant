"""PDFium in a process of its own: the program that process runs, and how it is spoken to.

PDFium draws a PDF's pages for OCR and for QR codes, and walks its link
annotations. It is a large C++ library reading whatever a stranger uploaded, and
three things about it cannot be fixed from outside while it shares the server's
process: it is not thread-safe, it ends the process when memory runs out, and a
page can ask it for work with no end - forms that draw forms - which nothing can
interrupt (src/extraction/unpacking.py bounds what a file unpacks to, not how long
a page takes to draw).

So the server does not call PDFium at all. ``pdfium_guard`` starts this file as a
program of its own, ``python -I pdfium_helper.py``, gives it one file at a time
over a pipe, and waits a fixed number of seconds for the answer. The program has a
memory limit set from outside (``process_limits``). When it is too slow, or ends,
it is stopped and started again for the next file, and what was lost is one
drawing of one document.

This file imports nothing of this project, on purpose: it starts in a fraction of a
second, and what it can reach is what is written here. It is also not a sandbox,
and does not say it is: the program runs as the same user as the server, so this
contains a crash, a hang and a memory grab - not code that has taken PDFium over.
That is why nothing it sends back is trusted either. An answer is a small JSON
header and raw bytes, never a pickled object, and the server checks every size in
it before believing one (``read_frame``, and ``pdfium_guard``).

The same functions answer inside the server when the helper is switched off
(``PDFIUM_HELPER=0``), so both ways of running give the same pixels.
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
import sys
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any, BinaryIO

# --------------------------------------------------------------------------
# Frames: how the two sides speak
# --------------------------------------------------------------------------

# One frame is the header's length in four bytes, the header as JSON, then each
# part's bytes one after another. The header says how long each part is.
_LENGTH = struct.Struct(">I")
MAX_HEADER_BYTES = 256 * 1024
MAX_PARTS = 16


class FrameError(Exception):
    """What arrived is not a frame, or is one larger than was agreed."""


def write_frame(stream: BinaryIO, header: dict[str, Any], parts: Sequence[bytes] = ()) -> None:
    """Send a header and its parts as one frame."""
    body = json.dumps({**header, "sizes": [len(part) for part in parts]}).encode("utf-8")
    stream.write(_LENGTH.pack(len(body)))
    stream.write(body)
    for part in parts:
        stream.write(part)
    stream.flush()


def _exactly(stream: BinaryIO, count: int) -> bytes:
    """``count`` bytes from the stream, or ``FrameError`` if it ends first."""
    data = stream.read(count)
    if len(data) != count:
        raise FrameError("the stream ended inside a frame")
    return data


def read_frame(stream: BinaryIO, most_bytes: int) -> tuple[dict[str, Any], list[bytes]] | None:
    """The next frame, or None when the other side has closed between frames.

    Every length is checked before anything of that length is read, so the other
    side cannot make this one allocate more than ``most_bytes`` for the parts and
    ``MAX_HEADER_BYTES`` for the header, whatever it sends.
    """
    first = stream.read(_LENGTH.size)
    if not first:
        return None
    if len(first) != _LENGTH.size:
        raise FrameError("the stream ended inside a frame")
    (length,) = _LENGTH.unpack(first)
    if length > MAX_HEADER_BYTES:
        raise FrameError("a header longer than any header is")
    try:
        header = json.loads(_exactly(stream, length))
    except (ValueError, RecursionError) as error:
        raise FrameError("a header that is not JSON") from error
    if not isinstance(header, dict):
        raise FrameError("a header that is not an object")
    sizes = header.get("sizes")
    if (
        not isinstance(sizes, list)
        or len(sizes) > MAX_PARTS
        or not all(type(size) is int and 0 <= size <= most_bytes for size in sizes)
        or sum(sizes) > most_bytes
    ):
        raise FrameError("parts that are not what a frame carries")
    return header, [_exactly(stream, size) for size in sizes]


# --------------------------------------------------------------------------
# What PDFium is asked for
# --------------------------------------------------------------------------

# The most pixels one page is drawn at, whatever scale was asked for. An A1 sheet
# at the scale QR codes are looked for is 36 megapixels; past that the scale is
# lowered instead, since a code or a line of text on a sheet that size is large
# too. It is what keeps one answer to about 120 MB a page.
MAX_PAGE_PIXELS = 40_000_000

# The most pixels one answer carries over all its pages. Six A4 pages at the scale
# OCR reads them are 23 megapixels and three at the scale QR codes are looked for
# are 14; a file of very large sheets gets its first pages and not the rest.
MAX_ANSWER_PIXELS = 100_000_000

# A web address a link may carry. Kept here because the helper filters by it, and
# imported from here by src/extraction/links.py; the server filters again. An
# address longer than any verification page's is left out, not cut short: half an
# address is a different address.
WEB_ADDRESS = re.compile(r"^https?://\S+$", re.IGNORECASE)
MAX_ADDRESS_CHARS = 2000


def _scale(page: Any, asked: float, fit_edge: float) -> float:
    """The scale to draw this page at: the one asked for, lowered for a very large sheet."""
    width = float(page.get_width())
    height = float(page.get_height())
    if not (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0):
        raise ValueError("a page with no size")
    wanted = fit_edge / max(width, height, 1.0) if fit_edge else asked
    return min(wanted, math.sqrt(MAX_PAGE_PIXELS / (width * height)))


def pictures(data: bytes, ask: dict[str, Any]) -> tuple[dict[str, Any], list[bytes]]:
    """The first pages of a PDF, drawn: RGB pixels, or grey ones, for each.

    ``pages`` is how many at most; ``scale`` is points to pixels, or ``fit`` is the
    longer edge in pixels; ``gray`` asks for one byte a pixel instead of three.
    """
    import pypdfium2

    gray = bool(ask.get("gray"))
    shapes: list[list[int]] = []
    parts: list[bytes] = []
    pixels = 0
    document = pypdfium2.PdfDocument(data)
    try:
        for index in range(min(len(document), int(ask["pages"]))):
            page = document[index]
            scale = _scale(page, float(ask.get("scale") or 0.0), float(ask.get("fit") or 0.0))
            pixels += math.ceil(page.get_width() * scale) * math.ceil(page.get_height() * scale)
            if parts and pixels > MAX_ANSWER_PIXELS:
                break
            bitmap = page.render(scale=scale, grayscale=gray)
            image = bitmap.to_pil().convert("L" if gray else "RGB")
            shapes.append([image.width, image.height])
            parts.append(image.tobytes())
            bitmap.close()
            page.close()
    finally:
        document.close()
    return {"shapes": shapes, "gray": gray}, parts


def links(data: bytes, ask: dict[str, Any]) -> tuple[dict[str, Any], list[bytes]]:
    """Every web address the first pages' link annotations open, in page order.

    A malformed annotation ends the walk and what was found before it is kept.
    """
    import ctypes

    import pypdfium2
    import pypdfium2.raw as pdfium

    most = int(ask["most"])
    found: list[str] = []
    whole = True
    document = pypdfium2.PdfDocument(data)
    try:
        for index in range(min(len(document), int(ask["pages"]))):
            page = document[index]
            position = ctypes.c_int(0)
            link = pdfium.FPDF_LINK()
            while len(found) < most and pdfium.FPDFLink_Enumerate(
                page.raw, ctypes.byref(position), ctypes.byref(link)
            ):
                address = _uri_of(document, link, pdfium, ctypes)
                if (
                    address
                    and len(address) <= MAX_ADDRESS_CHARS
                    and WEB_ADDRESS.match(address)
                    and address not in found
                ):
                    found.append(address)
    except Exception:  # noqa: BLE001 - a malformed annotation ends the walk
        whole = False
    finally:
        document.close()
    return {"addresses": found, "whole": whole}, []


def _uri_of(document: Any, link: Any, pdfium: Any, ctypes: Any) -> str:
    """The URI a link's action opens, or "" when it opens something else."""
    action = pdfium.FPDFLink_GetAction(link)
    if not action:
        return ""
    size = pdfium.FPDFAction_GetURIPath(document.raw, action, None, 0)
    if not size:
        return ""
    buffer = ctypes.create_string_buffer(size)
    pdfium.FPDFAction_GetURIPath(document.raw, action, buffer, size)
    return buffer.value.decode("utf-8", "replace").strip()


Operation = Callable[[bytes, dict[str, Any]], tuple[dict[str, Any], list[bytes]]]
OPERATIONS: dict[str, Operation] = {"pictures": pictures, "links": links}


def answer(ask: dict[str, Any], data: bytes) -> tuple[dict[str, Any], list[bytes]]:
    """Do one thing that was asked. Used by the helper, and by the server when it has none."""
    operation = OPERATIONS.get(str(ask.get("op")))
    if operation is None:
        raise ValueError("nothing this helper does")
    return operation(data, ask)


# --------------------------------------------------------------------------
# The program
# --------------------------------------------------------------------------

# The largest file the helper is handed: the upload limit, with room to spare.
MAX_ASK_BYTES = 64 * 1024 * 1024
# How often the helper looks to see whether the server that started it is gone.
PARENT_CHECK_SECONDS = 2.0


def _quiet_failures() -> None:
    """On Windows, end without a dialog box when the process fails.

    A window asking somebody to press "Close program" on a server nobody is sitting
    at would hold the helper, and the file it was drawing, for ever.
    """
    if os.name != "nt":
        return
    import ctypes

    fail_critical_errors, no_fault_box, no_open_file_box = 0x0001, 0x0002, 0x8000
    ctypes.windll.kernel32.SetErrorMode(fail_critical_errors | no_fault_box | no_open_file_box)


def _limit_memory(megabytes: int) -> None:
    """Where the system offers it, refuse this process memory past ``megabytes``.

    On Windows the limit is set from outside, on the job the process is put in
    (src/extraction/process_limits.py), and there is nothing to do here.
    """
    if megabytes <= 0 or os.name == "nt":
        return
    try:
        import resource

        limit = megabytes * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass  # no limit to set here; the clock in the server still holds


def _leave_with_the_parent() -> None:
    """End this process when the one that started it is gone.

    Its standard input closing ends it between files. This is for the other case:
    PDFium busy with a page, never returning to read that the pipe has closed.
    Windows gives a process no new parent to notice, so there the job does it
    (the helper is ended when the server's handle on the job goes).
    """
    if os.name == "nt":
        return
    parent = os.getppid()

    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(PARENT_CHECK_SECONDS)
        os._exit(0)

    threading.Thread(target=watch, daemon=True, name="parent-watch").start()


def _binary(descriptor: int) -> None:
    """On Windows, stop the C runtime translating line endings on this descriptor."""
    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(descriptor, os.O_BINARY)


def main(arguments: list[str]) -> int:
    """Answer one request after another until standard input closes."""
    megabytes = 0
    for name, value in zip(arguments, arguments[1:], strict=False):
        if name == "--memory-mb":
            megabytes = int(value)
        elif name == "--site":
            # Where pypdfium2 and Pillow are installed, named by the server: in
            # isolated mode nothing else puts them on the import path.
            sys.path.insert(0, value)
    _quiet_failures()
    _limit_memory(megabytes)
    _leave_with_the_parent()

    # The answers go out on what was standard output, and standard output itself
    # is pointed at standard error, so that a line some library prints cannot land
    # in the middle of a frame.
    answers_descriptor = os.dup(1)
    os.dup2(2, 1)
    _binary(0)
    _binary(answers_descriptor)
    asks = os.fdopen(0, "rb", closefd=False)
    answers = os.fdopen(answers_descriptor, "wb")

    try:
        import PIL.Image  # noqa: F401 - loaded now, so the first file does not pay for it
        import pypdfium2  # noqa: F401
    except Exception as error:  # noqa: BLE001 - said to the server, which logs it
        write_frame(answers, {"error": type(error).__name__, "message": str(error)[:300]})
        return 1
    write_frame(answers, {"ready": True, "pid": os.getpid()})

    while True:
        frame = read_frame(asks, MAX_ASK_BYTES)
        if frame is None:
            return 0
        ask, parts = frame
        try:
            reply, sent = answer(ask, parts[0] if parts else b"")
        except (MemoryError, OSError) as error:
            # PDFium ran out of memory, or failed inside itself (on Windows a fault
            # in the library arrives as an OSError). What it still holds is not to
            # be relied on for the next file: say what happened, and end. The
            # server starts a new helper when it next needs one.
            write_frame(answers, {"error": type(error).__name__, "message": str(error)[:300]})
            return 2
        except Exception as error:  # noqa: BLE001 - one file's failure is that file's answer
            write_frame(answers, {"error": type(error).__name__, "message": str(error)[:300]})
        else:
            write_frame(answers, {"ok": True, **reply}, sent)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
