"""A watermarked scan is read a second time with its light ink lifted.

LPU's Certificate of Merit prints its name faintly across the whole sheet. OCR read
the watermark as 111 lines and lost the course the certificate was awarded for,
which runs in bold across it (8 October 2026). These pin when the second pass runs,
what it does to a page, and that it never makes a reading worse. The engine is
replaced by a stand-in, so they need no OCR model.
"""

from __future__ import annotations

import numpy

from src.extraction import ocr

WATERMARK = "\n".join(["LOVELYPROFESSIONALUNIVERSITY", "LOVELY PROFESSIONAL UNIVERSITY"] * 6)
CERTIFICATE = "\n".join(
    [
        "Certificate of Merit",
        "skill development course named",
        "Practical Data Structures for Placements",
        "organized by Example Centre",
    ]
)


class TestWhenTheSecondPassRuns:
    def test_a_page_made_mostly_of_one_repeated_line_reads_as_watermarked(self) -> None:
        assert ocr.looks_watermarked(WATERMARK + "\nCertificate of Merit")

    def test_an_ordinary_page_does_not(self) -> None:
        assert not ocr.looks_watermarked(CERTIFICATE)

    def test_one_repeated_heading_on_a_page_of_text_does_not(self) -> None:
        """A header printed three times on a long page is not a watermark."""
        lines = [f"line {number} of the letter" for number in range(20)]
        assert not ocr.looks_watermarked("\n".join(["Example Corp"] * 3 + lines))


class TestLiftingLightInk:
    def test_light_ink_turns_white_and_dark_ink_stays(self) -> None:
        frame = numpy.array(
            [[[230, 230, 230], [20, 20, 20], [255, 255, 0]]], dtype=numpy.uint8
        )
        lifted = ocr._lifted(frame)
        assert lifted.shape == frame.shape
        assert lifted[0, 0, 0] == 255, "a pale grey watermark is lifted"
        assert lifted[0, 1, 0] == 20, "black text is kept"
        assert lifted[0, 2, 0] == 255, "why only a watermarked page is lifted at all"


class TestTheSecondPass:
    def test_a_watermarked_page_is_read_again_and_the_clean_read_kept(
        self, monkeypatch
    ) -> None:
        reads = iter([(WATERMARK + "\nCertificate of Merit", 0.84), (CERTIFICATE, 0.86)])
        frames = []
        monkeypatch.setattr(ocr, "_run", lambda frame: frames.append(frame) or next(reads))

        text, confidence = ocr._read_page(numpy.full((4, 4, 3), 240, dtype=numpy.uint8))

        assert text == CERTIFICATE
        assert confidence == 0.86
        assert len(frames) == 2
        assert (frames[1] == 255).all(), "the second pass saw the page with light ink lifted"

    def test_an_ordinary_page_is_read_once(self, monkeypatch) -> None:
        calls = []
        monkeypatch.setattr(ocr, "_run", lambda frame: calls.append(frame) or (CERTIFICATE, 0.9))
        assert ocr._read_page(numpy.zeros((4, 4, 3), dtype=numpy.uint8)) == (CERTIFICATE, 0.9)
        assert len(calls) == 1

    def test_a_lifted_read_that_comes_back_empty_keeps_the_first(self, monkeypatch) -> None:
        first = (WATERMARK + "\nCertificate of Merit", 0.84)
        reads = iter([first, ("", 0.0)])
        monkeypatch.setattr(ocr, "_run", lambda frame: next(reads))
        assert ocr._read_page(numpy.zeros((4, 4, 3), dtype=numpy.uint8)) == first
