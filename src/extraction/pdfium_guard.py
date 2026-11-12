"""PDFium, one caller at a time, and only on a file that has been measured.

PDFium - the library under ``pypdfium2`` - is not thread-safe, and pypdfium2 says so
in as many words. This server reads uploads in worker threads (four at once, behind
the upload slots in ``src/api/portal.py``) while reviewers' page loads read held
files on other threads, so two documents could be inside PDFium at the same moment.

Measured on 25 October 2026: a hundred students sending a certificate together
crashed the server within thirty seconds - Windows reported heap corruption
(0xc0000374) in ``python.exe``, with no Python traceback, because the process was
gone. Eight threads rendering one harmless page reproduce it every time; with the
threads taking turns, 320 renders run with no error at all.

So every use of pypdfium2 in this codebase opens its document inside ``PDFIUM`` and
copies out whatever it needs before letting go. A bitmap belongs to the document
that drew it, so a picture leaving the lock is converted - which copies it - inside.
Only PDFium is serialised: OCR, QR decoding and everything else done with the copied
pictures runs outside the lock, in parallel as before.

The same reasoning - a failure inside PDFium has no traceback, because it ends the
process - is why the document is opened by ``open_document`` and nowhere else.
PDFium keeps every chunk of a stream it inflates until the stream ends, so a PDF
whose streams unpack to gigabytes takes the server with it. ``open_document``
asks ``unpacking.measure`` first and raises instead of opening such a file; every
caller already treats a PDF that will not open as one with nothing to draw.
"""

from __future__ import annotations

import threading
from typing import Any

from src.extraction.unpacking import UnpacksTooLarge, measure

# Re-entrant, so a helper that already holds it can call another that takes it.
PDFIUM = threading.RLock()


def open_document(data: bytes) -> Any:
    """A ``pypdfium2.PdfDocument`` over ``data``, for a caller already inside ``PDFIUM``.

    Raises ``UnpacksTooLarge`` for a file whose streams pass the limits, and for
    one whose streams could not be listed and measured at all (a password, damage
    the text reader cannot get past, an LZW stream): what has not been measured is
    not drawn. The measurement was almost always made when the file came in and
    is remembered, so this is a lookup.
    """
    import pypdfium2

    measured = measure(data)
    if not measured.may_be_drawn:
        raise UnpacksTooLarge(
            "the file unpacks past the limits" if measured.refusal else "the file was not measured"
        )
    return pypdfium2.PdfDocument(data)


__all__ = ["PDFIUM", "open_document"]
