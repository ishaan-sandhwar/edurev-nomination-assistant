"""PDFium, one caller at a time.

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
"""

from __future__ import annotations

import threading

# Re-entrant, so a helper that already holds it can call another that takes it.
PDFIUM = threading.RLock()

__all__ = ["PDFIUM"]
