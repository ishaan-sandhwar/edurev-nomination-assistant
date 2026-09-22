"""Tests for the barcode a document prints, compared with what the page prints beside it.

What the feature claims, and so what these tests hold it to:

``TestReadingTheBarcode`` - a printed barcode is read as text from the same
rendering as the QR codes, and a QR code is never reported twice as a barcode.

``TestTheComparison`` - agreement is said plainly and asks for nothing; a barcode the
page does not print asks for a person; nothing to compare with is said as that; the
tier is never touched and no sentence reads as a verdict (design rules §2, rule 2).

``TestTheUploadRoute`` - the comparison reaches the student's card and the reviewer.
"""

from __future__ import annotations

import io

import numpy
import pytest
import zxingcpp
from fastapi.testclient import TestClient
from PIL import Image

from src.api import portal
from src.api.main import app
from src.extraction import qr
from src.extraction.qr import PrintedCode
from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.verification.barcodes import compare_barcodes
from src.verification.schema import (
    FORBIDDEN_VERDICT_WORDS,
    DocumentVerification,
    VerificationTier,
)
from tests.pdf_builder import make_pdf
from tests.test_portal import sign_in

ENROLLMENT = "Q204K58"
CODE_39 = PrintedCode("Code 39", ENROLLMENT)


def barcode_png(text: str = ENROLLMENT) -> bytes:
    """A Code 39 barcode on white, as a phone photo of an admit card would carry one."""
    drawn = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.Code39).to_image(scale=3)
    bars = Image.fromarray(numpy.array(drawn)).convert("RGB")
    canvas = Image.new("RGB", (bars.width + 80, bars.height + 80), "white")
    canvas.paste(bars, (40, 40))
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()


def reading(**fields: str) -> Extraction:
    found = {name: (value, 0.95, "test") for name, value in fields.items()}
    return Extraction(
        document_id="doc-barcode-1",
        route=ExtractionRoute.TEXT_LAYER,
        document_type=DocumentType.ADMIT_CARD,
        fields=merge_fields(empty_fields(), found),
    )


def unchecked() -> DocumentVerification:
    return DocumentVerification(document_id="doc-barcode-1", tier=VerificationTier.CROSS_DOCUMENT)


class TestReadingTheBarcode:
    def test_a_printed_barcode_is_read_as_text(self) -> None:
        found = qr.read_codes(barcode_png(), "png")
        assert found.barcodes == (CODE_39,)
        assert found.urls == () and found.payloads == ()

    def test_a_qr_code_is_not_also_a_barcode(self) -> None:
        drawn = zxingcpp.create_barcode("https://example.org/x", zxingcpp.BarcodeFormat.QRCode)
        buffer = io.BytesIO()
        Image.fromarray(numpy.array(drawn.to_image(scale=6))).save(buffer, format="PNG")
        assert qr.read_codes(buffer.getvalue(), "png").barcodes == ()


class TestTheComparison:
    def test_a_barcode_that_matches_the_printed_id_is_said_plainly(self) -> None:
        result = compare_barcodes(
            unchecked(), reading(verification_id=ENROLLMENT), (CODE_39,), "Enrollment ID Q204K58"
        )
        assert "reads Q204K58, the same as the ID printed on it" in result.notes[-1]
        assert "not a check with the issuer" in result.notes[-1]
        assert not result.asks_for_a_person

    def test_a_barcode_found_only_in_the_printed_text_still_agrees(self) -> None:
        result = compare_barcodes(unchecked(), reading(), (CODE_39,), "Zone code 8GE Q204-K58")
        assert "also appears in the printed text" in result.notes[-1]
        assert not result.asks_for_a_person

    def test_a_barcode_the_page_does_not_print_asks_for_a_person(self) -> None:
        result = compare_barcodes(
            unchecked(), reading(verification_id="Q204K59"), (CODE_39,), "Enrollment ID Q204K59"
        )
        assert "not printed anywhere on the page" in result.notes[-1]
        assert result.asks_for_a_person

    def test_a_scan_compares_against_what_was_read_off_it(self) -> None:
        result = compare_barcodes(unchecked(), reading(verification_id="Q204K59"), (CODE_39,), "")
        assert "not the ID read off the page" in result.notes[-1]
        assert result.asks_for_a_person

    def test_nothing_to_compare_with_is_said_as_that(self) -> None:
        result = compare_barcodes(unchecked(), reading(), (CODE_39,), "")
        assert "No printed text could be read" in result.notes[-1]
        assert not result.asks_for_a_person

    def test_a_short_barcode_says_nothing(self) -> None:
        short = PrintedCode("Code 128", "12")
        assert compare_barcodes(unchecked(), reading(), (short,), "12 August") == unchecked()

    def test_the_tier_is_never_touched(self) -> None:
        for page in ("Enrollment ID Q204K58", "Enrollment ID Q204K59", ""):
            result = compare_barcodes(unchecked(), reading(), (CODE_39,), page)
            assert result.tier is VerificationTier.CROSS_DOCUMENT

    @pytest.mark.parametrize("page", ["Enrollment ID Q204K58", "Enrollment ID X9", ""])
    def test_no_sentence_reads_as_a_verdict(self, page: str) -> None:
        result = compare_barcodes(unchecked(), reading(verification_id="X9"), (CODE_39,), page)
        said = " ".join(result.notes).lower()
        assert not any(word in said for word in FORBIDDEN_VERDICT_WORDS)


class TestTheUploadRoute:
    def test_the_comparison_reaches_the_student_s_card(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            portal, "read_qr_codes", lambda data, kind: qr.Codes((), (), (CODE_39,))
        )
        client = TestClient(app)
        headers = sign_in(client, "student", "anon-barcode-1")
        page = make_pdf(
            [
                "GATE 2027 Application Form",
                "Candidate Name ISHAAN SANDHWAR",
                f"{ENROLLMENT} (Enrollment ID)",
            ]
        )
        response = client.post(
            "/api/extract",
            files={"file": ("gate.pdf", page, "application/pdf")},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        lines = " ".join(response.json()["verification"]["lines"])
        assert "The barcode printed on this document (Code 39) reads Q204K58" in lines
