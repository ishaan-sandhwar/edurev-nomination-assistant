"""Tests for the photo and signature lifted out of a document PDF.

The defect these exist for: an Infosys Springboard certificate's only embedded
image is its QR code, square and large - the shape of a passport photo - and it was
shown to the Committee as the "candidate photo". A machine-readable code is neither
a face nor a signature, and a two-tone image is never a photograph.
"""

from __future__ import annotations

import io

import numpy
import zxingcpp
from PIL import Image

from src.extraction.visual import extract_visual_assets, is_machine_code, is_two_tone


def pdf_of(image: Image.Image) -> bytes:
    """A one-page PDF holding exactly this image."""
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PDF")
    return buffer.getvalue()


def qr_image(text: str = "https://verify.example.org/certificate/12345") -> Image.Image:
    drawn = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode).to_image(scale=8)
    return Image.fromarray(numpy.array(drawn)).convert("RGB")


def barcode_image() -> Image.Image:
    """A Code 128 barcode on a canvas shaped like a signature strip."""
    drawn = zxingcpp.create_barcode("EDUREV-2026", zxingcpp.BarcodeFormat.Code128).to_image(scale=2)
    bars = Image.fromarray(numpy.array(drawn)).convert("RGB")
    canvas = Image.new("RGB", (max(400, bars.width + 20), 100), "white")
    canvas.paste(bars, (10, max(0, (100 - bars.height) // 2)))
    return canvas


def photo_image() -> Image.Image:
    """Mid-tones everywhere, portrait-shaped: what a scanned photograph looks like here."""
    rng = numpy.random.default_rng(7)
    pixels = rng.integers(70, 190, size=(250, 200, 3), dtype=numpy.uint8)
    return Image.fromarray(pixels)


class TestCodesAreNotPeople:
    def test_a_qr_code_is_not_the_candidate_photo(self) -> None:
        image = qr_image()
        assert image.width >= 150 and abs(image.width / image.height - 1) < 0.01
        assert "candidate_photo" not in extract_visual_assets(pdf_of(image))

    def test_a_barcode_is_not_the_candidate_signature(self) -> None:
        image = barcode_image()
        assert 2.0 <= image.width / image.height <= 5.5  # the signature's shape
        assert "candidate_signature" not in extract_visual_assets(pdf_of(image))

    def test_a_photograph_is_still_found(self) -> None:
        assert "candidate_photo" in extract_visual_assets(pdf_of(photo_image()))


class TestTheTwoTests:
    def test_codes_decode(self) -> None:
        assert is_machine_code(qr_image())
        assert is_machine_code(barcode_image())
        assert not is_machine_code(photo_image())

    def test_ink_on_paper_is_two_tone_and_a_photo_is_not(self) -> None:
        signature = Image.new("L", (300, 90), 255)
        signature.paste(0, (40, 40, 260, 48))  # a stroke of ink
        assert is_two_tone(signature)
        assert is_two_tone(qr_image())
        assert not is_two_tone(photo_image())
