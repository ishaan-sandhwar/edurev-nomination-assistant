"""Pillow decodes only the formats this portal takes (src/extraction/security.py).

An upload is a JPEG or a PNG by its signature, but Pillow picks a decoder by sniffing
the bytes and carries dozens. On 25 October 2026 Pillow 12.3 had 40 published
advisories, most of them in decoders no certificate needs - and one reader handed
every picture inside an uploaded PDF to all of them. These tests pin that no
reader opens untrusted bytes with any other decoder.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, UnidentifiedImageError

from src.extraction.security import PDF_IMAGE_FORMATS, open_image
from src.extraction.visual import looks_blank

SRC = Path(__file__).resolve().parents[1] / "src"


def picture(format_name: str) -> bytes:
    """A small, harmless picture saved in one format."""
    buffer = BytesIO()
    Image.new("RGB", (48, 32), (200, 40, 40)).save(buffer, format=format_name)
    return buffer.getvalue()


@pytest.mark.parametrize("format_name", ["JPEG", "PNG"])
def test_an_uploaded_jpeg_or_png_opens(format_name: str) -> None:
    with open_image(picture(format_name)) as image:
        assert image.size == (48, 32)


@pytest.mark.parametrize("format_name", ["GIF", "BMP", "TIFF", "ICO", "PPM"])
def test_any_other_format_reaches_no_decoder(format_name: str) -> None:
    """Refused as unreadable, which every caller treats as no picture."""
    with pytest.raises(UnidentifiedImageError):
        open_image(picture(format_name))


def test_a_picture_inside_a_pdf_opens_only_as_a_jpeg() -> None:
    with open_image(picture("JPEG"), PDF_IMAGE_FORMATS) as image:
        assert image.format == "JPEG"
    with pytest.raises(UnidentifiedImageError):
        open_image(picture("PNG"), PDF_IMAGE_FORMATS)


def test_a_picture_that_will_not_open_is_not_called_blank() -> None:
    """The blank-photo check is a measurement; an unreadable file is reported elsewhere."""
    assert looks_blank(picture("GIF")) is False


def test_no_reader_calls_pillow_open_directly() -> None:
    """Every decode of outside bytes goes through open_image and its format list."""
    offenders = [
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.py")
        if "Image.open(" in path.read_text(encoding="utf-8")
        and path.name != "security.py"
    ]
    assert offenders == []
