"""PDFium is entered by one thread at a time (src/extraction/pdfium_guard.py).

On 25 October 2026 a hundred students sending a certificate together crashed the
server within thirty seconds: PDFium is not thread-safe, and the readers below ran it
from several worker threads at once. The crash is heap corruption, which ends the
process without a Python traceback - so the many-threads test runs in a child
process, where a regression fails this test instead of killing the suite.

Since 13 November 2026 PDFium draws in a helper process of its own
(tests/test_pdfium_helper.py). The guard still gives it one file at a time, and
still does so when the helper is switched off and PDFium runs in the server.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src.extraction import links, ocr, pdfium_guard, pdfium_helper, qr
from src.extraction.pdfium_guard import PDFIUM
from src.learning import features
from tests.pdf_builder import make_pdf, make_scan

PROJECT = Path(__file__).resolve().parents[1]

PAGE = make_pdf(
    [
        "CERTIFICATE OF COMPLETION",
        "This is to certify that",
        "Aarav Sharma",
        "has successfully completed the online course",
        "Applied Machine Learning",
        "Certificate ID: T-000001",
    ]
)

# Eight threads reading the same page through every PDFium reader the upload and
# the reviewer's page load use. Without the guard this ended the process in three
# runs out of three (exit 3 or 127); with it, about eight seconds and no error.
MANY_THREADS = textwrap.dedent(
    """
    import sys
    import threading

    sys.path.insert(0, {project!r})
    from src.extraction import links, qr
    from src.learning import features
    from tests.pdf_builder import make_pdf

    page = make_pdf(["CERTIFICATE OF COMPLETION", "Aarav Sharma", "Certificate ID: T-000001"])
    failures = []

    def read_many():
        for _ in range(16):
            try:
                links.read_link_annotations(page, "pdf")
                features._render(page, "pdf")
                qr.read_codes(page, "pdf")
            except Exception as error:
                failures.append(repr(error))

    threads = [threading.Thread(target=read_many) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    print("failures:", failures[:3])
    sys.exit(1 if failures else 0)
    """
)


def test_many_threads_reading_pdfs_at_once_do_not_crash_the_process() -> None:
    """The shape of a crowd uploading: several readers inside PDFium together."""
    result = subprocess.run(
        [sys.executable, "-c", MANY_THREADS.format(project=str(PROJECT))],
        capture_output=True,
        text=True,
        timeout=300,
        cwd=PROJECT,
    )
    assert result.returncode == 0, (result.returncode, result.stdout[-500:], result.stderr[-500:])


@pytest.mark.parametrize("helper", ["1", "0"])
def test_every_reader_asks_pdfium_only_while_holding_the_guard(
    helper: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each place that has PDFium draw a PDF does so inside PDFIUM, however PDFium is run."""
    monkeypatch.setenv("PDFIUM_HELPER", helper)
    opened: list[bool] = []
    in_the_helper = pdfium_guard._HELPER.ask
    in_this_process = pdfium_helper.answer

    def watched_helper(ask, data, seconds):
        opened.append(PDFIUM._is_owned())
        return in_the_helper(ask, data, seconds)

    def watched_process(ask, data):
        opened.append(PDFIUM._is_owned())
        return in_this_process(ask, data)

    monkeypatch.setattr(pdfium_guard._HELPER, "ask", watched_helper)
    monkeypatch.setattr(pdfium_helper, "answer", watched_process)
    monkeypatch.setattr(ocr, "available", lambda: True)
    monkeypatch.setattr(ocr, "_read_page", lambda frame: ("", 0.0))
    monkeypatch.setattr(ocr, "_run", lambda frame: ("", 0.0))

    qr.read_codes(PAGE, "pdf")
    links.read_link_annotations(PAGE, "pdf")
    features._render(PAGE, "pdf")
    ocr.read_scanned_pdf(make_scan())
    ocr.read_enlarged(make_scan(), "pdf")

    assert len(opened) == 5
    assert all(opened)


def test_a_scan_is_read_outside_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """OCR takes seconds a page, so only the drawing of the page holds PDFium."""
    held_while_reading: list[bool] = []

    def read_page(frame):
        held_while_reading.append(PDFIUM._is_owned())
        return "", 0.0

    monkeypatch.setattr(ocr, "available", lambda: True)
    monkeypatch.setattr(ocr, "_read_page", read_page)

    ocr.read_scanned_pdf(make_scan())

    assert held_while_reading == [False]
