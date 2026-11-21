"""PDFium runs in a process of its own, under a clock and a memory limit.

PDFium draws a PDF's pages for OCR and QR codes. It reads whatever a stranger
uploaded, it ends the process it is in when memory runs out, and a page can ask
it for work with no end. A file of two kilobytes - five forms, each drawing the
next ten times - made it take 588 MB in under half a second on the development
machine (13 November 2026), and ten times the forms would have taken ten times
the memory. So the server does not call PDFium: a helper does
(src/extraction/pdfium_helper.py), and what used to end the server ends a helper.

Nothing here is a harmful file. The helpers that hang, end, or grab memory are
stand-in programs written by these tests, and every one of them runs under the
same limits the real one does.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from src.extraction import links, ocr, pdfium_guard, pdfium_helper, process_limits, qr
from src.extraction.cache import ExtractionCache
from src.extraction.pdfium_guard import (
    PDFIUM,
    HelperStopped,
    HelperUnavailable,
    first_page_gray,
    helper_counts,
    link_addresses,
    page_pictures,
)
from src.extraction.pdfium_helper import FrameError, read_frame, write_frame
from src.extraction.pipeline import extract
from src.extraction.schema import ExtractionRoute
from src.learning import features
from tests.pdf_builder import (
    NPTEL_CERTIFICATE_TEXT,
    letters,
    make_pages,
    make_pdf,
    make_pdf_with_link,
    make_scan,
)

PROJECT = Path(__file__).resolve().parents[1]
MEGABYTE = 1024 * 1024
WINDOWS = os.name == "nt"
# Off Windows the real helper lowers its own address-space limit
# (pdfium_helper._limit_memory); the stand-in below does not, so only tests of the
# real helper can count on a limit there.
try:
    import resource

    LIMITS_ITSELF = not WINDOWS and hasattr(resource, "RLIMIT_AS")
except ImportError:  # Windows has no resource module; its limit is the job
    LIMITS_ITSELF = False

# The real interpreter, not a virtual environment's launcher (pdfium_guard._command).
PYTHON = getattr(sys, "_base_executable", None) or sys.executable

# A helper that does as the real one does, except on a file carrying one of these
# marks, where it does the one thing the mark names. Everything a helper can do
# wrong is here, done on purpose.
STAND_IN = """
import importlib.util, os, sys, time

for name, value in zip(sys.argv[1:], sys.argv[2:]):
    if name == "--site":
        sys.path.insert(0, value)
spec = importlib.util.spec_from_file_location("pdfium_helper", HELPER_FILE)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
answers = os.fdopen(os.dup(1), "wb")
asks = os.fdopen(0, "rb", closefd=False)
if os.name == "nt":
    import msvcrt
    msvcrt.setmode(0, os.O_BINARY)
    msvcrt.setmode(answers.fileno(), os.O_BINARY)
helper.write_frame(answers, {"ready": True})
while True:
    frame = helper.read_frame(asks, 64 * 2**20)
    if frame is None:
        break
    ask, parts = frame
    data = parts[0]
    if b"%%SLOW" in data:
        time.sleep(600)
    elif b"%%EXIT" in data:
        os._exit(7)
    elif b"%%NOISE" in data:
        answers.write(b"\\xff\\xff\\xff\\xfe not a frame at all")
        answers.flush()
        time.sleep(600)
    elif b"%%HUGE" in data:
        body = b'{"ok": true, "sizes": [1000000000000]}'
        answers.write(len(body).to_bytes(4, "big") + body)
        answers.flush()
        time.sleep(600)
    elif b"%%SHAPE" in data:
        helper.write_frame(answers, {"ok": True, "shapes": [[10, 10]], "gray": False}, [b"abc"])
    elif b"%%NAMES" in data:
        helper.write_frame(answers, {"ok": True, "names": sorted(os.environ)})
    elif b"%%GRAB" in data:
        held = bytearray(500 * 2**20)
        helper.write_frame(answers, {"ok": True, "held": len(held)})
    elif b"%%WORDS" in data:
        words = "no such page\\r\\n2026-11-13 ERROR a line the server never wrote \\x1b[31m"
        helper.write_frame(answers, {"error": "PdfiumError", "message": words + "x" * 5000})
    elif b"%%ODD" in data:
        helper.write_frame(answers, {"error": ["not", "a", "name"], "message": "text"})
    else:
        reply, sent = helper.answer(ask, data)
        helper.write_frame(answers, {"ok": True, **reply}, sent)
"""


def marked(mark: bytes) -> bytes:
    """An ordinary one-page PDF with a mark after its end, for the stand-in to act on."""
    return make_scan() + b"\n%%" + mark + b"\n"


@pytest.fixture(autouse=True)
def a_helper_of_its_own():
    """Each test starts with no helper running and leaves none behind."""
    pdfium_guard.stop_helper()
    yield
    pdfium_guard.stop_helper()


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Start the stand-in program wherever the real helper would be started."""
    script = tmp_path / "stand_in_helper.py"
    script.write_text(
        STAND_IN.replace("HELPER_FILE", repr(str(pdfium_guard.HELPER_FILE))), encoding="utf-8"
    )
    real = pdfium_guard._command

    def command() -> list[str]:
        return [str(script) if part == str(pdfium_guard.HELPER_FILE) else part for part in real()]

    monkeypatch.setattr(pdfium_guard, "_command", command)


# --------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------


class TestFrames:
    def frame(self, header: dict, parts: list[bytes] | None = None) -> io.BytesIO:
        stream = io.BytesIO()
        write_frame(stream, header, parts or [])
        stream.seek(0)
        return stream

    def test_a_frame_comes_back_as_it_was_sent(self) -> None:
        stream = self.frame({"op": "pictures", "pages": 3}, [b"%PDF-1.4", b"", b"\x00\xff" * 50])
        header, parts = read_frame(stream, MEGABYTE)
        assert header["op"] == "pictures" and header["pages"] == 3
        assert parts == [b"%PDF-1.4", b"", b"\x00\xff" * 50]
        assert read_frame(stream, MEGABYTE) is None

    def test_a_closed_stream_between_frames_is_the_end_and_not_an_error(self) -> None:
        assert read_frame(io.BytesIO(b""), MEGABYTE) is None

    @pytest.mark.parametrize("keep", [1, 3, 10, -1])
    def test_a_stream_that_ends_inside_a_frame_is_an_error(self, keep: int) -> None:
        whole = self.frame({"ok": True}, [b"picture bytes"]).getvalue()
        with pytest.raises(FrameError):
            read_frame(io.BytesIO(whole[:keep]), MEGABYTE)

    def test_a_part_larger_than_agreed_is_refused_before_it_is_read(self) -> None:
        """The length is believed only after it has been checked against the ceiling."""
        body = json.dumps({"ok": True, "sizes": [10**12]}).encode()
        with pytest.raises(FrameError):
            read_frame(io.BytesIO(len(body).to_bytes(4, "big") + body), MEGABYTE)

    def test_parts_that_together_pass_the_ceiling_are_refused(self) -> None:
        stream = self.frame({"ok": True}, [b"x" * 600, b"y" * 600])
        with pytest.raises(FrameError):
            read_frame(stream, 1000)

    @pytest.mark.parametrize(
        "sizes", [None, "12", [-1], [1.5], [True], [[3]], list(range(40)), {"0": 3}]
    )
    def test_sizes_that_are_not_sizes_are_refused(self, sizes: object) -> None:
        body = json.dumps({"ok": True, "sizes": sizes}).encode()
        with pytest.raises(FrameError):
            read_frame(io.BytesIO(len(body).to_bytes(4, "big") + body + b"x" * 64), MEGABYTE)

    def test_a_header_longer_than_any_header_is_refused_unread(self) -> None:
        with pytest.raises(FrameError):
            read_frame(io.BytesIO((2**31).to_bytes(4, "big") + b"{}"), MEGABYTE)

    @pytest.mark.parametrize("body", [b"not json", b"[1, 2]", b'"text"', b"[" * 5000])
    def test_a_header_that_is_not_an_object_is_refused(self, body: bytes) -> None:
        with pytest.raises(FrameError):
            read_frame(io.BytesIO(len(body).to_bytes(4, "big") + body), MEGABYTE)

    def test_nothing_is_pickled(self) -> None:
        """An answer is made by a program reading a stranger's file. It is data, never an object."""
        source = pdfium_guard.HELPER_FILE.read_text(encoding="utf-8")
        guard = Path(pdfium_guard.__file__).read_text(encoding="utf-8")
        for text in (source, guard):
            assert "import pickle" not in text and "marshal" not in text


# --------------------------------------------------------------------------
# What the helper draws
# --------------------------------------------------------------------------


class TestWhatTheHelperDraws:
    def test_the_pictures_are_the_ones_pdfium_draws_in_this_process(self) -> None:
        page = make_pdf(NPTEL_CERTIFICATE_TEXT)
        drawn = page_pictures(page, qr.MAX_PAGES, qr.RENDER_SCALE)
        reply, parts = pdfium_helper.answer(
            {"op": "pictures", "pages": qr.MAX_PAGES, "scale": qr.RENDER_SCALE}, page
        )
        assert [picture.mode for picture in drawn] == ["RGB"]
        assert [list(picture.size) for picture in drawn] == reply["shapes"]
        assert [picture.tobytes() for picture in drawn] == parts

    def test_every_page_asked_for_and_no_more(self) -> None:
        four_pages = make_pages([letters(3)] * 4)
        assert len(page_pictures(four_pages, 3, 1.0)) == 3
        assert len(page_pictures(four_pages, 6, 1.0)) == 4

    def test_the_grey_first_page_is_the_one_pdfium_draws_in_this_process(self) -> None:
        drawn = first_page_gray(make_scan(), features.RENDER_EDGE)
        _reply, parts = pdfium_helper.answer(
            {"op": "pictures", "pages": 1, "fit": features.RENDER_EDGE, "gray": True}, make_scan()
        )
        assert drawn.mode == "L"
        assert max(drawn.size) in (features.RENDER_EDGE, features.RENDER_EDGE + 1)
        assert drawn.tobytes() == parts[0]

    def test_the_link_behind_a_click_is_read(self) -> None:
        linked = make_pdf_with_link(NPTEL_CERTIFICATE_TEXT, "https://example.org/verify/1")
        assert link_addresses(linked, links.MAX_PAGES, links.MAX_LINKS) == (
            "https://example.org/verify/1",
        )
        assert links.read_link_annotations(linked, "pdf") == ("https://example.org/verify/1",)

    def test_a_link_that_is_not_a_web_address_is_left_out(self) -> None:
        for address in ("javascript:alert(1)", "file:///C:/Windows/win.ini", "mailto:a@b.example"):
            assert links.read_link_annotations(
                make_pdf_with_link(NPTEL_CERTIFICATE_TEXT, address), "pdf"
            ) == ()

    def test_it_is_another_process_and_one_serves_many_files(self) -> None:
        for _ in range(5):
            page_pictures(make_scan(), 1, 1.0)
        assert helper_counts()["started"] - self.started_before == 1
        assert pdfium_guard._HELPER._process.pid != os.getpid()

    @pytest.fixture(autouse=True)
    def count_from_here(self) -> None:
        self.started_before = helper_counts()["started"]
        self.stopped_before = helper_counts()["stopped"]

    def test_a_file_pdfium_cannot_open_is_an_error_and_the_helper_carries_on(self) -> None:
        with pytest.raises(RuntimeError, match="PdfiumError"):
            page_pictures(b"%PDF-1.4\nnot a document at all", 1, 1.0)
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1
        assert helper_counts()["started"] - self.started_before == 1
        assert helper_counts()["stopped"] == self.stopped_before

    def test_every_reader_still_reads_through_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ocr, "available", lambda: True)
        monkeypatch.setattr(ocr, "_read_page", lambda frame: ("words on the page", 0.9))
        text, confidence, pages = ocr.read_scanned_pdf(make_scan())
        assert (text, confidence, pages) == ("words on the page", 0.9, 1)
        assert features._render(make_scan(), "pdf").shape[0] > 100
        assert qr.read_codes(make_pdf(NPTEL_CERTIFICATE_TEXT), "pdf") is not None


class TestOneFileOneAnswer:
    def test_a_wait_that_is_interrupted_ends_the_helper(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Once a file is sent its answer is coming, and it must not be taken for the next file's.

        Nothing pairs an answer with its file but their order. So if the wait for
        one is cut short by anything at all, the helper is ended with it.
        """
        page_pictures(make_scan(), 1, 1.0)
        waiting = pdfium_guard._HELPER._answers
        take = waiting.get
        interrupted: list[bool] = []

        def interrupted_once(*args: object, **kwargs: object) -> object:
            if not interrupted:
                interrupted.append(True)
                raise OverflowError("timeout value is too large")
            return take(*args, **kwargs)

        monkeypatch.setattr(waiting, "get", interrupted_once)
        with pytest.raises(OverflowError):
            page_pictures(make_scan(), 1, 1.0)  # 612 by 792, drawn and never collected
        assert pdfium_guard._HELPER._process is None

        (half,) = page_pictures(make_scan(), 1, 0.5)
        assert half.size == (306, 396)


class TestTheCeilingsOnAnAnswer:
    """Checked in this process, where the helper's constants can be brought down."""

    def test_a_very_large_sheet_is_drawn_at_a_lower_scale(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pdfium_helper, "MAX_PAGE_PIXELS", 10_000)
        reply, parts = pdfium_helper.answer(
            {"op": "pictures", "pages": 1, "scale": 3.0}, make_scan()
        )
        ((width, height),) = reply["shapes"]
        assert width * height <= 10_000 * 1.05
        assert len(parts[0]) == width * height * 3
        assert abs(width / height - 612 / 792) < 0.02  # the page, smaller; not cropped

    def test_an_answer_carries_only_so_many_pixels(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Four pages of 484,704 pixels each and room for a million: two are sent."""
        monkeypatch.setattr(pdfium_helper, "MAX_ANSWER_PIXELS", 1_000_000)
        reply, parts = pdfium_helper.answer(
            {"op": "pictures", "pages": 4, "scale": 1.0}, make_pages([letters(3)] * 4)
        )
        assert len(parts) == len(reply["shapes"]) == 2

    def test_the_first_page_is_always_sent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(pdfium_helper, "MAX_ANSWER_PIXELS", 10)
        reply, _parts = pdfium_helper.answer(
            {"op": "pictures", "pages": 4, "scale": 1.0}, make_pages([letters(3)] * 4)
        )
        assert len(reply["shapes"]) == 1

    @pytest.mark.parametrize(
        "size", [(0.0, 792.0), (612.0, -1.0), (math.nan, 792.0), (math.inf, 1.0)]
    )
    def test_a_page_with_no_size_is_not_drawn(self, size: tuple[float, float]) -> None:
        class Page:
            def get_width(self) -> float:
                return size[0]

            def get_height(self) -> float:
                return size[1]

        with pytest.raises(ValueError, match="no size"):
            pdfium_helper._scale(Page(), 3.0, 0.0)

    def test_an_address_longer_than_any_is_left_out_and_not_cut_short(self) -> None:
        long_address = "https://example.org/" + "a" * 3000
        reply, _parts = pdfium_helper.answer(
            {"op": "links", "pages": 1, "most": 20},
            make_pdf_with_link(NPTEL_CERTIFICATE_TEXT, long_address),
        )
        assert reply["addresses"] == []

    def test_something_the_helper_does_not_do_is_refused(self) -> None:
        with pytest.raises(ValueError, match="nothing this helper does"):
            pdfium_helper.answer({"op": "run"}, make_scan())


# --------------------------------------------------------------------------
# What happens when a helper goes wrong
# --------------------------------------------------------------------------


class TestAHelperThatGoesWrong:
    @pytest.fixture(autouse=True)
    def count_from_here(self, stand_in: None) -> None:
        self.started_before = helper_counts()["started"]

    def started(self) -> int:
        return helper_counts()["started"] - self.started_before

    def test_the_stand_in_draws_like_the_real_one_on_an_ordinary_file(self) -> None:
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1

    def test_one_that_takes_too_long_is_stopped_at_the_clock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER_SECONDS", "1")
        began = time.perf_counter()
        with pytest.raises(HelperStopped, match="no answer"):
            page_pictures(marked(b"SLOW"), 1, 1.0)
        assert time.perf_counter() - began < 15
        assert pdfium_guard._HELPER._process is None

    def test_the_file_it_was_stopped_on_is_not_given_to_it_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A held page is read every time its nomination is opened. Once is enough."""
        monkeypatch.setenv("PDFIUM_HELPER_SECONDS", "1")
        with pytest.raises(HelperStopped):
            page_pictures(marked(b"SLOW"), 1, 1.0)
        began = time.perf_counter()
        with pytest.raises(HelperStopped, match="before"):
            page_pictures(marked(b"SLOW"), 1, 1.0)
        assert time.perf_counter() - began < 0.5
        assert self.started() == 1

    def test_the_next_file_is_drawn_by_a_new_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PDFIUM_HELPER_SECONDS", "1")
        with pytest.raises(HelperStopped):
            page_pictures(marked(b"SLOW"), 1, 1.0)
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1
        assert self.started() == 2

    def test_every_reader_takes_a_stopped_helper_as_nothing_to_draw(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No reader raises, and none reports anything about the document."""
        monkeypatch.setenv("PDFIUM_HELPER_SECONDS", "1")
        monkeypatch.setattr(ocr, "available", lambda: True)
        slow = marked(b"SLOW")
        assert ocr.read_scanned_pdf(slow) == ("", 0.0, 0)
        assert ocr.read_enlarged(slow, "pdf") is None
        assert links.read_link_annotations(slow, "pdf") == ()
        assert features._render(slow, "pdf") is None
        assert qr.read_codes(slow, "pdf") == qr.Codes((), (), ())
        assert self.started() == 1  # stopped once; the other four readers did not start another

    def test_one_that_ends_is_tried_once_more_before_the_file_is_blamed(self) -> None:
        """A process can be ended by something other than the file in its hand."""
        with pytest.raises(HelperStopped, match="exit code 7"):
            page_pictures(marked(b"EXIT"), 1, 1.0)
        assert self.started() == 2
        with pytest.raises(HelperStopped, match="before"):
            page_pictures(marked(b"EXIT"), 1, 1.0)
        assert self.started() == 2

    def test_a_file_is_not_blamed_for_a_helper_that_was_already_gone(self) -> None:
        page_pictures(make_scan(), 1, 1.0)
        pdfium_guard._HELPER._process.kill()
        pdfium_guard._HELPER._process.wait(timeout=10)
        assert len(page_pictures(make_pages([letters(4)]), 1, 1.0)) == 1
        assert not pdfium_guard._STOPPED_ON

    @pytest.mark.parametrize("mark", [b"NOISE", b"HUGE"])
    def test_an_answer_that_is_not_a_frame_ends_it(self, mark: bytes) -> None:
        with pytest.raises(HelperStopped):
            page_pictures(marked(mark), 1, 1.0)
        assert pdfium_guard._HELPER._process is None
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1

    def test_a_picture_that_is_not_the_size_it_claims_is_not_believed(self) -> None:
        """Ten by ten pixels, three bytes sent: the helper is stopped, not the reader fooled."""
        with pytest.raises(HelperStopped, match="not what was asked for"):
            page_pictures(marked(b"SHAPE"), 1, 1.0)
        assert pdfium_guard._HELPER._process is None

    def test_what_it_says_went_wrong_is_one_short_line_by_the_time_it_is_logged(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Its words were written while reading a stranger's file, and they go into the log."""
        with pytest.raises(RuntimeError) as raised:
            page_pictures(marked(b"WORDS"), 1, 1.0)
        said = str(raised.value)
        assert said.startswith("PdfiumError: no such page 2026-11-13 ERROR a line")
        assert len(said) == pdfium_guard.MAX_SAID_CHARS
        assert said.isprintable() and "\n" not in said and "\x1b" not in said
        # One file's failure is that file's answer: the helper was not stopped for it.
        assert pdfium_guard._HELPER._process is not None

        monkeypatch.setattr(ocr, "available", lambda: True)
        with caplog.at_level("WARNING", logger=ocr.logger.name):
            assert ocr.read_scanned_pdf(marked(b"WORDS")) == ("", 0.0, 0)
        (line,) = [record.getMessage() for record in caplog.records]
        assert "\n" not in line and "\r" not in line and len(line) < 400

    def test_an_error_that_is_not_a_name_and_a_message_is_not_believed(self) -> None:
        with pytest.raises(HelperStopped, match="not what was asked for"):
            page_pictures(marked(b"ODD"), 1, 1.0)
        assert pdfium_guard._HELPER._process is None
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1

    def test_it_is_started_with_none_of_the_servers_secrets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CERTVIEW_IMAP_PASSWORD", "not for a program that reads uploads")
        assert os.environ.get("PORTAL_SECRET_KEY")
        with PDFIUM:
            reply, _parts = pdfium_guard._HELPER.ask({"op": "pictures"}, marked(b"NAMES"), 20.0)
        names = set(reply["names"])
        assert "PORTAL_SECRET_KEY" not in names and "CERTVIEW_IMAP_PASSWORD" not in names
        allowed = {name.upper() for name in pdfium_guard._PASSED_ON}
        assert {name.upper() for name in names} <= allowed

    @pytest.mark.skipif(not WINDOWS, reason="the memory limit is a Windows job; see process_limits")
    def test_one_that_takes_more_memory_than_it_may_is_ended(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Half a gigabyte asked for under a limit of two hundred megabytes."""
        monkeypatch.setenv("PDFIUM_HELPER_MEMORY_MB", "200")
        with pytest.raises(HelperStopped):
            page_pictures(marked(b"GRAB"), 1, 1.0)
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1


class TestAHelperThatNeverStarts:
    def test_it_is_given_up_on_and_said_so(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        script = tmp_path / "silent.py"
        script.write_text("import time\ntime.sleep(600)\n", encoding="utf-8")
        monkeypatch.setattr(pdfium_guard, "_command", lambda: [PYTHON, "-I", str(script)])
        monkeypatch.setattr(pdfium_guard, "START_SECONDS", 1.5)
        with pytest.raises(HelperUnavailable):
            page_pictures(make_scan(), 1, 1.0)
        assert pdfium_guard._HELPER._process is None
        # The file is not blamed for a helper that never was.
        assert not pdfium_guard._STOPPED_ON

    def test_a_program_that_cannot_be_found_is_the_same(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        missing = str(tmp_path / "no-such-python.exe")
        monkeypatch.setattr(pdfium_guard, "_command", lambda: [missing, "-I", "helper.py"])
        with pytest.raises(HelperUnavailable):
            page_pictures(make_scan(), 1, 1.0)
        assert links.read_link_annotations(make_scan(), "pdf") == ()

    def test_a_start_that_failed_is_not_tried_again_for_a_while(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tried: list[str] = []
        missing = str(tmp_path / "no-such-python.exe")

        def command() -> list[str]:
            tried.append("a start")
            return [missing, "-I", "helper.py"]

        monkeypatch.setattr(pdfium_guard, "_command", command)
        monkeypatch.setattr(pdfium_guard, "RETRY_START_SECONDS", 0.4)
        with pytest.raises(HelperUnavailable, match="could not be started"):
            page_pictures(make_scan(), 1, 1.0)
        with pytest.raises(HelperUnavailable, match="a moment ago"):
            page_pictures(make_scan(), 1, 1.0)
        assert len(tried) == 1
        time.sleep(0.5)
        with pytest.raises(HelperUnavailable):
            page_pictures(make_scan(), 1, 1.0)
        assert len(tried) == 2

    def test_the_next_file_does_not_wait_out_a_start_that_is_not_coming(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Four readers a file, each holding the one lock for as long as a start may take."""
        script = tmp_path / "silent.py"
        script.write_text("import time\ntime.sleep(600)\n", encoding="utf-8")
        monkeypatch.setattr(pdfium_guard, "_command", lambda: [PYTHON, "-I", str(script)])
        monkeypatch.setattr(pdfium_guard, "START_SECONDS", 1.5)
        monkeypatch.setattr(ocr, "available", lambda: True)
        with pytest.raises(HelperUnavailable, match=r"did not say it was ready in 1\.5 s"):
            page_pictures(make_scan(), 1, 1.0)
        began = time.perf_counter()
        assert ocr.read_scanned_pdf(make_scan()) == ("", 0.0, 0)
        assert links.read_link_annotations(make_scan(), "pdf") == ()
        assert features._render(make_scan(), "pdf") is None
        assert qr.read_codes(make_scan(), "pdf") == qr.Codes((), (), ())
        assert time.perf_counter() - began < 1.0

    def test_one_that_ends_as_it_starts_is_said_to_have_ended(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Said once, as an error, with what it costs and the switch that does without it."""
        script = tmp_path / "leaves.py"
        script.write_text("raise SystemExit(3)\n", encoding="utf-8")
        monkeypatch.setattr(pdfium_guard, "_command", lambda: [PYTHON, "-I", str(script)])
        with (
            caplog.at_level("ERROR", logger=pdfium_guard.logger.name),
            pytest.raises(HelperUnavailable, match=r"ended before it was ready \(exit code 3\)"),
        ):
            page_pictures(make_scan(), 1, 1.0)
        with pytest.raises(HelperUnavailable, match="a moment ago"):
            page_pictures(make_scan(), 1, 1.0)
        (line,) = [record.getMessage() for record in caplog.records]
        assert "exit code 3" in line and "no OCR" in line and "PDFIUM_HELPER=0" in line

    def test_the_real_helper_without_its_libraries_says_which_is_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Started with no folder named for it, and with Python's own left out (-S)."""
        monkeypatch.setattr(
            pdfium_guard, "_command", lambda: [PYTHON, "-I", "-S", str(pdfium_guard.HELPER_FILE)]
        )
        with pytest.raises(HelperUnavailable, match="ModuleNotFoundError: No module named 'PIL'"):
            page_pictures(make_scan(), 1, 1.0)
        assert pdfium_guard._HELPER._process is None

    def test_one_whose_first_word_is_not_that_it_is_ready_is_not_used(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        script = tmp_path / "other.py"
        script.write_text(
            "import sys, time\n"
            "body = b'{\"ok\": true, \"sizes\": []}'\n"
            "sys.stdout.buffer.write(len(body).to_bytes(4, 'big') + body)\n"
            "sys.stdout.buffer.flush()\n"
            "time.sleep(600)\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(pdfium_guard, "_command", lambda: [PYTHON, "-I", str(script)])
        with pytest.raises(HelperUnavailable, match="first thing it sent was not"):
            page_pictures(make_scan(), 1, 1.0)
        assert pdfium_guard._HELPER._process is None


SCAN_WORDS = "\n".join(
    [
        "NPTEL Online Certification",
        "Indian Institute of Technology Madras",
        "Introduction to Machine Learning",
        "12 week course",
        "Roll No NPTEL26CS41S334900123",
    ]
)


class TestAReadingMadeWithoutPDFium:
    """What could not be drawn this time may be drawn the next, so the reading is not kept.

    A reading is kept by the file's hash and handed back for ever after. One made
    while the helper was not running says of a scan that nothing here could read
    it - and would go on saying so after the helper was back.
    """

    @pytest.fixture(autouse=True)
    def a_scan_ocr_can_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ocr, "available", lambda: True)
        monkeypatch.setattr(ocr, "_read_page", lambda frame: (SCAN_WORDS, 0.93))

    @pytest.fixture
    def cache(self, tmp_path: Path) -> ExtractionCache:
        return ExtractionCache(tmp_path / "readings")

    def test_a_scan_read_while_the_helper_could_not_start_is_read_again_when_it_can(
        self, cache: ExtractionCache, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scan = make_scan()
        missing = str(tmp_path / "no-such-python.exe")
        with monkeypatch.context() as while_it_is_down:
            while_it_is_down.setattr(
                pdfium_guard, "_command", lambda: [missing, "-I", "helper.py"]
            )
            without = extract(scan, "scan.pdf", cache=cache)
        assert without.route is ExtractionRoute.FAILED
        assert cache.get(scan) is None

        pdfium_guard.stop_helper()  # put right, and the server started again
        again = extract(scan, "scan.pdf", cache=cache)
        assert again.route is ExtractionRoute.OCR
        assert again.value("verification_id") == "NPTEL26CS41S334900123"
        assert extract(scan, "scan.pdf", cache=cache).route is ExtractionRoute.CACHE

    def test_a_scan_the_helper_was_stopped_on_is_not_kept_either(
        self, cache: ExtractionCache, stand_in: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The clock can run out on a busy machine as well as on a hostile page."""
        monkeypatch.setenv("PDFIUM_HELPER_SECONDS", "1")
        slow = marked(b"SLOW")
        before = helper_counts()["unanswered"]
        assert extract(slow, "scan.pdf", cache=cache).route is ExtractionRoute.FAILED
        assert helper_counts()["unanswered"] == before + 1
        assert cache.get(slow) is None
        # Refused at once the second time, and still not kept.
        assert extract(slow, "scan.pdf", cache=cache).route is ExtractionRoute.FAILED
        assert helper_counts()["unanswered"] == before + 2
        assert cache.get(slow) is None

    def test_nor_is_one_made_when_this_side_had_no_room_for_the_pictures(
        self, cache: ExtractionCache, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The helper drew the page; the server could not take it. Not a fact about the file."""
        scan = make_scan()

        def no_room(reply: dict, parts: list[bytes], *, gray: bool) -> list:
            raise MemoryError

        before = helper_counts()["unanswered"]
        with monkeypatch.context() as short_of_memory:
            short_of_memory.setattr(pdfium_guard, "_pictures", no_room)
            assert extract(scan, "scan.pdf", cache=cache).route is ExtractionRoute.FAILED
        assert helper_counts()["unanswered"] == before + 1
        assert cache.get(scan) is None
        assert extract(scan, "scan.pdf", cache=cache).route is ExtractionRoute.OCR

    def test_a_file_pdfium_itself_cannot_open_is_kept_as_before(
        self, cache: ExtractionCache
    ) -> None:
        """That is an answer about the file, and it will be the same answer tomorrow."""
        broken = make_scan()[:-200]
        with pytest.raises(pdfium_guard.NotDrawable, match="PdfiumError"):
            page_pictures(broken, 1, 1.0)
        before = helper_counts()["unanswered"]
        first = extract(broken, "scan.pdf", cache=cache)
        assert helper_counts()["unanswered"] == before
        assert first.route is ExtractionRoute.FAILED
        assert extract(broken, "scan.pdf", cache=cache).route is ExtractionRoute.CACHE


class TestStartedWithTheServer:
    def test_it_is_running_before_any_file_arrives(self) -> None:
        before = helper_counts()["started"]
        assert pdfium_guard.start_helper() is True
        assert helper_counts()["started"] == before + 1
        assert pdfium_guard._HELPER._process.poll() is None
        assert pdfium_guard.start_helper() is True  # running already: not a second one
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1
        assert helper_counts()["started"] == before + 1

    def test_one_that_cannot_start_is_found_out_then_and_not_by_a_certificate(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        missing = str(tmp_path / "no-such-python.exe")
        monkeypatch.setattr(pdfium_guard, "_command", lambda: [missing, "-I", "helper.py"])
        with caplog.at_level("ERROR", logger=pdfium_guard.logger.name):
            assert pdfium_guard.start_helper() is False
        (line,) = [record.getMessage() for record in caplog.records]
        assert "cannot be started" in line and "PDFIUM_HELPER=0" in line

    def test_switched_off_nothing_is_started_and_what_that_means_is_said(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER", "0")
        before = helper_counts()["started"]
        with caplog.at_level("WARNING", logger=pdfium_guard.logger.name):
            assert pdfium_guard.start_helper() is True
        assert helper_counts()["started"] == before
        assert "no clock and no memory limit" in caplog.text

    def test_the_server_starts_it_as_it_starts_and_does_not_wait_for_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Off the event loop: a helper that is not coming takes a minute to give up on."""
        from src.api import main

        called = threading.Event()
        let_go = threading.Event()
        where: list[str] = []

        def start_helper() -> bool:
            where.append(threading.current_thread().name)
            called.set()
            let_go.wait(20)  # a start that takes its time
            return True

        monkeypatch.setattr(pdfium_guard, "start_helper", start_helper)
        monkeypatch.setattr(main, "get_retriever", lambda: object())
        monkeypatch.setenv("POLISH_WARM", "0")

        async def through_startup() -> bool:
            async with main.lifespan(main.app):
                # The server is serving here, with the start still under way.
                return called.wait(10) and not let_go.is_set()

        try:
            assert asyncio.run(through_startup())
        finally:
            let_go.set()
        assert where == ["pdf-helper"]


class TestRealPDFiumUnderTheLimits:
    @pytest.mark.skipif(
        not (WINDOWS or LIMITS_ITSELF), reason="no memory limit this system can set"
    )
    def test_forms_that_draw_forms_end_the_helper_and_nothing_else(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Five forms, each drawing the next ten times: 2 KB of file, 100,000 drawings.

        Measured on 13 November 2026: PDFium reached 588 MB in under half a second
        on this file and had not finished. Under a limit of 300 MB it is ended,
        the file is remembered, and the next file is drawn. On Linux (21 November,
        WSL2, the same pypdfium2 5.13.0) the address-space limit ends it the same
        way: PDFium aborts (exit code -6) and nothing else is touched.
        """
        monkeypatch.setenv("PDFIUM_HELPER_MEMORY_MB", "300")
        forms = {f"F{level}": f"/F{level + 1} Do ".encode() * 10 for level in range(1, 5)}
        forms["F5"] = letters(1)
        nested = make_pages([b"/F1 Do " * 10], forms=forms)
        assert len(nested) < 3000
        with pytest.raises(HelperStopped):
            page_pictures(nested, 1, 1.0)
        with pytest.raises(HelperStopped, match="before"):
            page_pictures(nested, 1, 1.0)
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1


# --------------------------------------------------------------------------
# Inside the server, when the helper is switched off
# --------------------------------------------------------------------------


class TestWithTheHelperSwitchedOff:
    @pytest.mark.parametrize("value", ["0", "off", "inline", "no", " OFF "])
    def test_pdfium_draws_in_this_process_and_no_helper_is_started(
        self, value: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER", value)
        before = helper_counts()["started"]
        assert not pdfium_guard.in_a_process()
        inside = page_pictures(make_pdf(NPTEL_CERTIFICATE_TEXT), 1, 2.0)
        assert helper_counts()["started"] == before
        monkeypatch.delenv("PDFIUM_HELPER")
        assert [p.tobytes() for p in page_pictures(make_pdf(NPTEL_CERTIFICATE_TEXT), 1, 2.0)] == [
            p.tobytes() for p in inside
        ]

    @pytest.mark.parametrize("value", ["", "1", "on", "process"])
    def test_anything_else_uses_the_helper(
        self, value: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER", value)
        assert pdfium_guard.in_a_process()


class TestTheTwoSettings:
    """Whoever runs the server may write anything after the equals sign."""

    @pytest.mark.parametrize(
        ("written", "seconds"),
        [
            ("", 20.0),
            ("soon", 20.0),
            ("0", 20.0),
            ("-3", 20.0),
            ("nan", 20.0),
            ("7.5", 7.5),
            ("3600", 3600.0),
            ("1e9", 3600.0),
            ("inf", 3600.0),
        ],
    )
    def test_the_clock_is_a_time_a_wait_can_last(
        self, written: str, seconds: float, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER_SECONDS", written)
        assert pdfium_guard._seconds() == seconds

    @pytest.mark.parametrize(
        ("written", "megabytes"),
        [
            ("", 1024),
            ("plenty", 1024),
            ("0", 1024),
            ("-200", 1024),
            ("nan", 1024),
            ("300", 300),
            ("300.9", 300),
            ("0.2", 1),
            ("1e30", 1024 * 1024),
            ("inf", 1024 * 1024),
        ],
    )
    def test_the_limit_is_a_whole_number_of_megabytes_an_address_can_hold(
        self, written: str, megabytes: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER_MEMORY_MB", written)
        assert pdfium_guard._memory_megabytes() == megabytes
        command = pdfium_guard._command()
        assert command[command.index("--memory-mb") + 1] == str(megabytes)
        assert megabytes * MEGABYTE < 2**63

    @pytest.mark.parametrize("written", ["inf", "1e9"])
    def test_a_clock_longer_than_any_wait_still_draws(
        self, written: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Before the ceiling, the wait itself raised - after the file had been sent."""
        monkeypatch.setenv("PDFIUM_HELPER_SECONDS", written)
        monkeypatch.setenv("PDFIUM_HELPER_MEMORY_MB", "inf")
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1


# --------------------------------------------------------------------------
# How it is started
# --------------------------------------------------------------------------


class TestTheCommand:
    def test_python_is_started_in_isolated_mode_on_the_helper_file(self) -> None:
        command = pdfium_guard._command()
        assert command[1] == "-I"
        assert Path(command[2]) == pdfium_guard.HELPER_FILE
        assert Path(command[0]).is_file()

    @pytest.mark.skipif(not WINDOWS, reason="a virtual environment's launcher is a Windows matter")
    def test_on_windows_it_is_the_real_interpreter_and_not_the_launcher(self) -> None:
        """A launcher starts the interpreter as a second process, outside the limit of one."""
        assert Path(pdfium_guard._command()[0]) == Path(sys._base_executable)

    def test_the_folders_named_hold_pdfium_and_pillow(self) -> None:
        command = pdfium_guard._command()
        folders = [
            Path(value)
            for name, value in zip(command, command[1:], strict=False)
            if name == "--site"
        ]
        assert folders
        assert any((folder / "pypdfium2").is_dir() for folder in folders)
        assert any((folder / "PIL").is_dir() for folder in folders)

    def test_the_helper_imports_nothing_of_this_project(self) -> None:
        source = pdfium_guard.HELPER_FILE.read_text(encoding="utf-8")
        assert "from src" not in source and "import src" not in source

    def test_the_server_side_does_not_import_pdfium(self) -> None:
        guard = Path(pdfium_guard.__file__).read_text(encoding="utf-8")
        assert "import pypdfium2" not in guard

    def test_the_helper_file_runs_alone_and_says_it_is_ready(self) -> None:
        """Started as the server starts it, with nothing but its own file and the folders named."""
        process = subprocess.Popen(
            pdfium_guard._command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={name: os.environ[name] for name in pdfium_guard._PASSED_ON if name in os.environ},
        )
        try:
            header, parts = read_frame(process.stdout, MEGABYTE)
            assert header["ready"] is True and header["pid"] == process.pid and parts == []
            write_frame(process.stdin, {"op": "pictures", "pages": 1, "scale": 1.0}, [make_scan()])
            header, parts = read_frame(process.stdout, 16 * MEGABYTE)
            assert header["ok"] is True and header["shapes"] == [[612, 792]]
            process.stdin.close()
            assert process.wait(timeout=20) == 0  # its input closing is how it is told to leave
        finally:
            process.kill()
            process.stdout.close()


# --------------------------------------------------------------------------
# The limit set from outside (Windows)
# --------------------------------------------------------------------------


@pytest.mark.skipif(
    not WINDOWS, reason="a job is a Windows object; elsewhere the helper limits itself"
)
class TestTheJob:
    def child(self, program: str) -> subprocess.Popen:
        return subprocess.Popen(
            [PYTHON, "-I", "-c", program],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def test_the_structure_is_the_size_the_system_expects(self) -> None:
        import ctypes

        if ctypes.sizeof(ctypes.c_void_p) == 8:
            assert ctypes.sizeof(process_limits._limits_structure()) == 144

    def test_memory_past_the_limit_is_refused(self) -> None:
        """The child waits to be told before it asks, so the limit is in place when it does."""
        child = self.child(
            "import sys\nsys.stdin.readline()\n"
            "held = bytearray(500 * 2**20)\nprint('held', flush=True)\n"
        )
        job = process_limits.confine(child.pid, 200 * MEGABYTE)
        try:
            assert job
            output, _ = child.communicate(b"go\n", timeout=30)
            assert b"held" not in output
            assert child.returncode != 0
        finally:
            process_limits.release(job)

    def test_inside_the_limit_nothing_changes(self) -> None:
        child = self.child(
            "import sys\nsys.stdin.readline()\n"
            "held = bytearray(50 * 2**20)\nprint('held', flush=True)\n"
        )
        job = process_limits.confine(child.pid, 200 * MEGABYTE)
        try:
            output, _ = child.communicate(b"go\n", timeout=30)
            assert b"held" in output and child.returncode == 0
        finally:
            process_limits.release(job)

    def test_it_may_not_start_another_program(self) -> None:
        child = self.child(
            "import subprocess, sys\n"
            "sys.stdin.readline()\n"
            "try:\n"
            "    subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"
            "    print('started another', flush=True)\n"
            "except Exception:\n"
            "    print('refused', flush=True)\n"
        )
        job = process_limits.confine(child.pid, 200 * MEGABYTE)
        try:
            output, _ = child.communicate(b"go\n", timeout=30)
            assert b"refused" in output and b"started another" not in output
        finally:
            process_limits.release(job)

    def test_letting_go_of_the_job_ends_what_is_in_it(self) -> None:
        """The server holds the only handle. When the server goes, so does its helper."""
        child = self.child("import time\ntime.sleep(600)\n")
        job = process_limits.confine(child.pid, 200 * MEGABYTE)
        assert child.poll() is None
        process_limits.release(job)
        assert child.wait(timeout=20) is not None
        child.stdin.close()
        child.stdout.close()

    def test_the_helper_runs_inside_one(self) -> None:
        page_pictures(make_scan(), 1, 1.0)
        assert pdfium_guard._HELPER._job
