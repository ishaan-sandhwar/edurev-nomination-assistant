"""The label an AI image tool writes into a file: read, reported, never a verdict.

The case behind it: on 5 October 2026 a classmate's test upload - a certificate
drawn with ChatGPT four minutes before it was sent - carried OpenAI's Content
Credentials and reached two Heads of Department with nothing said about it,
because nothing read the label. The same afternoon a photo of a dark table went
to them as a nomination's only document.

Every fixture here is built byte by byte. No real person's certificate is in the
repository.
"""

from __future__ import annotations

import io
import struct
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.extraction.ai_marks import ai_mark_flags, printed_date, read_ai_marks
from src.extraction.cache import ExtractionCache
from src.extraction.pipeline import extract
from src.extraction.visual import looks_blank
from src.schemas import FlagKind
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, OFFER_LETTER_TEXT, make_pdf

# Words the integrity layer may never use about a document (design rules §2, rule 2).
FORBIDDEN = ("fake", "forged", "forgery", "fraud", "counterfeit", "not genuine", "false")

OPENAI_WHEN = "2026-10-05T06:16:28.836881167Z"


def cbor_text(value: str) -> bytes:
    """One CBOR text string, as a C2PA manifest stores it."""
    raw = value.encode("utf-8")
    if len(raw) < 24:
        return bytes([0x60 + len(raw)]) + raw
    if len(raw) < 256:
        return b"\x78" + bytes([len(raw)]) + raw
    return b"\x79" + len(raw).to_bytes(2, "big") + raw


def manifest(generator: str, source_type: str | None, when: str | None = OPENAI_WHEN) -> bytes:
    """The parts of a C2PA manifest the reader looks at, in the order a tool writes them."""
    body = b"\x00\x00\x00\x1ejumb\x00\x00\x00\x1ejumdc2pa" + cbor_text("c2pa.claim.v2")
    body += cbor_text("claim_generator_info") + b"\xa1" + cbor_text("name") + cbor_text(generator)
    if source_type:
        body += cbor_text("digitalSourceType") + cbor_text(
            f"http://cv.iptc.org/newscodes/digitalsourcetype/{source_type}"
        )
    if when:
        body += cbor_text("when") + b"\xc0" + cbor_text(when)
    return body


def certificate_png() -> bytes:
    """A small white page with a dark block on it, as PNG."""
    image = Image.new("RGB", (400, 280), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 60, 360, 90), fill="black")
    draw.rectangle((40, 130, 300, 150), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def png_with_chunk(kind: bytes, data: bytes) -> bytes:
    """The page above with one more chunk placed right after IHDR."""
    png = certificate_png()
    ihdr_end = 8 + 4 + 4 + 13 + 4
    chunk = struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return png[:ihdr_end] + chunk + png[ihdr_end:]


def jpeg_with_xmp(xmp: str) -> bytes:
    """A JPEG of the same page carrying an XMP packet in APP1, as Google writes one."""
    image = Image.open(io.BytesIO(certificate_png())).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    jpeg = buffer.getvalue()
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + xmp.encode("utf-8")
    segment = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    return jpeg[:2] + segment + jpeg[2:]


GOOGLE_XMP = (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description '
    'Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/'
    'trainedAlgorithmicMedia" Credit="Made with Google AI"/></rdf:RDF></x:xmpmeta>'
)


class TestItReadsTheLabel:
    """What the file says about the tool that made it, word for word."""

    def test_openai_content_credentials_are_read(self) -> None:
        data = png_with_chunk(
            b"caBX", manifest("OpenAI Media Service API", "trainedAlgorithmicMedia")
        )
        marks = read_ai_marks(data)
        assert len(marks) == 1
        assert marks[0].made_by == "OpenAI Media Service API"
        assert marks[0].how == "made by an AI image tool"
        assert "OpenAI" in marks[0].tool
        assert marks[0].made_at == datetime(2026, 10, 5, 6, 16, 28, tzinfo=UTC)

    def test_an_iptc_label_alone_is_read(self) -> None:
        """Google writes the IPTC term in XMP on every Gemini picture."""
        marks = read_ai_marks(jpeg_with_xmp(GOOGLE_XMP))
        assert len(marks) == 1
        assert marks[0].how == "made by an AI image tool"
        assert marks[0].record == "IPTC label"

    def test_a_partly_generated_picture_says_partly(self) -> None:
        data = png_with_chunk(
            b"caBX", manifest("Adobe Firefly", "compositeWithTrainedAlgorithmicMedia")
        )
        marks = read_ai_marks(data)
        assert marks[0].how == "partly made with an AI image tool"
        assert marks[0].tool == "Adobe Firefly"

    def test_a_named_generator_without_a_source_type_is_still_read(self) -> None:
        marks = read_ai_marks(png_with_chunk(b"caBX", manifest("ChatGPT", None)))
        assert len(marks) == 1
        assert marks[0].how == ""

    def test_stable_diffusion_settings_are_read(self) -> None:
        settings = (
            b"parameters\x00a certificate on white paper\nSteps: 20, Sampler: Euler a, CFG scale: 7"
        )
        marks = read_ai_marks(png_with_chunk(b"tEXt", settings))
        assert [mark.made_by for mark in marks] == ["Stable Diffusion"]


class TestItStaysQuiet:
    """A label from a camera, or no label at all, is not a finding."""

    def test_a_camera_s_content_credentials_are_not_a_finding(self) -> None:
        data = png_with_chunk(b"caBX", manifest("Leica M11-P", "digitalCapture"))
        assert read_ai_marks(data) == []

    def test_a_plain_picture_carries_nothing(self) -> None:
        assert read_ai_marks(certificate_png()) == []

    @pytest.mark.parametrize("lines", [NPTEL_CERTIFICATE_TEXT, OFFER_LETTER_TEXT])
    def test_a_generated_pdf_carries_nothing(self, lines: list[str]) -> None:
        assert read_ai_marks(make_pdf(lines)) == []

    def test_no_label_is_not_reported_as_anything(self) -> None:
        """A screenshot removes the label, so its absence must say nothing at all."""
        assert ai_mark_flags([]) == []


class TestTheFlag:
    """Worded for student and reviewer: what it says, the innocent reading, what settles it."""

    def flag(self, printed: str | None = "September 10, 2023"):
        data = png_with_chunk(
            b"caBX", manifest("OpenAI Media Service API", "trainedAlgorithmicMedia")
        )
        flags = ai_mark_flags(read_ai_marks(data), printed=printed, where="doc.png")
        assert len(flags) == 1
        return flags[0]

    def test_it_is_a_document_finding(self) -> None:
        flag = self.flag()
        assert flag.kind is FlagKind.DOCUMENT_INTEGRITY
        assert flag.code == "AI_TOOL_MARK"
        assert flag.source == "doc.png"

    def test_it_says_what_the_file_says_and_when(self) -> None:
        message = self.flag().message
        assert "made by an AI image tool" in message
        assert "OpenAI" in message
        assert "5 October 2026" in message

    def test_a_printed_date_far_from_the_making_is_set_beside_it(self) -> None:
        message = self.flag().message
        assert "prints 10 September 2023" in message

    def test_no_printed_date_no_comparison(self) -> None:
        assert "prints" not in self.flag(printed=None).message

    def test_it_names_the_innocent_reading_and_what_settles_it(self) -> None:
        message = self.flag().message
        assert "sharpen or enlarge" in message
        assert "issuer" in message

    def test_it_never_reaches_a_verdict(self) -> None:
        lowered = self.flag().message.lower()
        for word in FORBIDDEN:
            assert word not in lowered, word

    @pytest.mark.parametrize(
        ("printed", "expected"),
        [
            ("September 10, 2023", datetime(2023, 9, 10, tzinfo=UTC)),
            ("10 Sep 2023", datetime(2023, 9, 10, tzinfo=UTC)),
            ("10th September, 2023", datetime(2023, 9, 10, tzinfo=UTC)),
            ("2023-09-10", datetime(2023, 9, 10, tzinfo=UTC)),
            ("Jan-Apr 2026", None),
            ("", None),
        ],
    )
    def test_printed_dates_are_read_as_printed(self, printed: str, expected) -> None:
        assert printed_date(printed) == expected


class TestThroughTheReader:
    """The whole cascade: the flag reaches the reading, and every value is held for checking."""

    def test_an_ai_labelled_certificate_is_flagged_and_held(self, tmp_path: Path) -> None:
        labelled = make_pdf(NPTEL_CERTIFICATE_TEXT) + manifest(
            "OpenAI Media Service API", "trainedAlgorithmicMedia"
        )
        reading = extract(labelled, "certificate.pdf", cache=ExtractionCache(tmp_path))
        codes = [flag.code for flag in reading.flags]
        assert "AI_TOOL_MARK" in codes
        read = [field for field in reading.fields if field.value]
        assert read, "the certificate's values are still read and shown"
        assert all(field.needs_review for field in read)

    def test_an_unlabelled_certificate_is_read_as_before(self, tmp_path: Path) -> None:
        reading = extract(
            make_pdf(NPTEL_CERTIFICATE_TEXT), "c.pdf", cache=ExtractionCache(tmp_path)
        )
        assert "AI_TOOL_MARK" not in [flag.code for flag in reading.flags]


def dark_photo() -> bytes:
    """A phone photo of nothing: a smooth dark gradient, as JPEG."""
    width, height = 600, 800
    image = Image.new("L", (width, height))
    image.putdata(
        [18 + (x + y) * 30 // (width + height) for y in range(height) for x in range(width)]
    )
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


class TestABlankPicture:
    """A picture with nothing written on it is said to be one, and does not count as a document."""

    def test_a_dark_photo_looks_blank(self) -> None:
        assert looks_blank(dark_photo())

    def test_a_plain_white_frame_looks_blank(self) -> None:
        buffer = io.BytesIO()
        Image.new("RGB", (500, 700), (248, 248, 246)).save(buffer, format="PNG")
        assert looks_blank(buffer.getvalue())

    def test_a_page_with_marks_on_it_does_not(self) -> None:
        assert not looks_blank(certificate_png())

    def test_the_reader_says_blank_instead_of_a_person_will_read_it(self, tmp_path: Path) -> None:
        reading = extract(dark_photo(), "photo.jpg", cache=ExtractionCache(tmp_path))
        codes = [flag.code for flag in reading.flags]
        assert "BLANK_PICTURE" in codes
        assert "NEEDS_MODEL_READ" not in codes
