"""An AI tool's label on a picture inside a PDF, said as exactly that.

Found on 7 October 2026: a datathon certificate the issuer built in Adobe
Illustrator on a background ChatGPT drew. The PDF carried OpenAI's Content
Credentials as an attached record titled "image.png", and the reader said "the
file says it was made by an AI image tool", raised the attached record a second
time as "a second file carried inside", and held every value read from the PDF's
own text for checking. The issuer's own site confirmed the certificate.

So a record made for a picture is described as a picture's, the PDF's own maker is
named, the record is not counted as a hidden file - only when its bytes really are
a C2PA record - and values read from the text layer are not held. A record that
says the whole file was made by a tool is handled as before.

Every fixture is built byte by byte; no real certificate is in the repository.
"""

from __future__ import annotations

from pathlib import Path

from src.extraction.ai_marks import ai_mark_flags, read_ai_marks
from src.extraction.cache import ExtractionCache
from src.extraction.pipeline import extract, pdf_made_with
from src.extraction.security import scan_active_content
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, _content_stream
from tests.test_ai_marks import FORBIDDEN, cbor_text, manifest

MADE_WITH = "Adobe Illustrator 30.8 (Windows)"


def picture_record(title: str = "image.png") -> bytes:
    """OpenAI's record for a picture it made, as a C2PA manifest store opens: a JUMBF box."""
    body = manifest("OpenAI Media Service API", "trainedAlgorithmicMedia")
    return body + cbor_text("dc:title") + cbor_text(title)


def pdf(
    lines: list[str],
    attached: bytes | None = None,
    attached_type: str = "application#2Fx-c2pa-manifest-store",
    creator: str = MADE_WITH,
) -> bytes:
    """A one-page PDF with a text layer, an optional attached file and a maker in its Info."""
    stream = _content_stream(lines)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R"
        + (
            b" /AF [6 0 R] /Names << /EmbeddedFiles << /Names [(a) 6 0 R] >> >>"
            if attached
            else b""
        )
        + b" >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    if attached is not None:
        objects += [
            b"<< /Type /Filespec /F (record.c2pa) /AFRelationship /C2PA_Manifest "
            b"/EF << /F 7 0 R >> >>",
            b"<< /Type /EmbeddedFile /Subtype /"
            + attached_type.encode()
            + b" /Length "
            + str(len(attached)).encode()
            + b" >>\nstream\n"
            + attached
            + b"\nendstream",
        ]
    objects.append(
        b"<< /Creator (" + creator.replace("(", "\\(").replace(")", "\\)").encode() + b") >>"
    )
    return assemble(objects, info=len(objects))


def assemble(objects: list[bytes], info: int) -> bytes:
    """Numbered objects, a cross-reference table, and a trailer naming the Info object."""
    output = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(output)
    count = len(objects) + 1
    output += f"xref\n0 {count}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n".encode()
    output += (
        f"trailer\n<< /Size {count} /Root 1 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(output)


def read(data: bytes, tmp_path: Path):
    """The whole cascade, against the test's own cache."""
    return extract(data, "certificate.pdf", cache=ExtractionCache(tmp_path))


class TestThePictureInsideAPdf:
    def test_the_record_names_the_picture_it_was_made_for(self) -> None:
        marks = read_ai_marks(pdf(NPTEL_CERTIFICATE_TEXT, picture_record()))
        assert marks and marks[0].asset == "image.png" and marks[0].is_picture

    def test_it_is_said_as_a_picture_inside_the_pdf(self, tmp_path: Path) -> None:
        reading = read(pdf(NPTEL_CERTIFICATE_TEXT, picture_record()), tmp_path)
        flag = next(flag for flag in reading.flags if flag.code == "AI_TOOL_MARK")
        assert flag.message.startswith("A picture inside this PDF carries a label")
        assert f"The PDF names {MADE_WITH} as the program that made it." in flag.message
        assert "the PDF's own text, not part of that picture" in flag.message
        lowered = flag.message.lower()
        assert not any(word in lowered for word in FORBIDDEN)

    def test_values_from_the_text_layer_are_not_held(self, tmp_path: Path) -> None:
        reading = read(pdf(NPTEL_CERTIFICATE_TEXT, picture_record()), tmp_path)
        read_values = [field for field in reading.fields if field.value]
        assert read_values
        assert not any("an AI tool made it" in field.evidence for field in read_values)

    def test_a_record_for_the_whole_file_is_held_as_before(self, tmp_path: Path) -> None:
        reading = read(pdf(NPTEL_CERTIFICATE_TEXT, picture_record("certificate.pdf")), tmp_path)
        flag = next(flag for flag in reading.flags if flag.code == "AI_TOOL_MARK")
        assert flag.message.startswith("The file says it was")
        assert all(field.needs_review for field in reading.fields if field.value)

    def test_the_wording_without_a_text_layer_makes_no_claim_about_the_words(self) -> None:
        marks = read_ai_marks(pdf(NPTEL_CERTIFICATE_TEXT, picture_record()))
        flags = ai_mark_flags(marks, inside_pdf=True, pdf_made_with="", text_layer=False)
        assert "own text" not in flags[0].message
        assert "names" not in flags[0].message.split(".")[2]


class TestTheRecordIsNotASecondFile:
    def test_a_content_credentials_record_is_not_a_second_file(self) -> None:
        assert scan_active_content(pdf(NPTEL_CERTIFICATE_TEXT, picture_record()), "pdf") == []

    def test_a_file_dressed_as_a_record_still_is_one(self) -> None:
        """The declared type alone lets nothing through: the bytes must be a C2PA box."""
        dressed = pdf(NPTEL_CERTIFICATE_TEXT, b"MZ\x90\x00 not a record at all")
        flags = scan_active_content(dressed, "pdf")
        assert flags and "a second file carried inside this one" in flags[0].message

    def test_any_other_attached_file_still_is_one(self) -> None:
        other = pdf(NPTEL_CERTIFICATE_TEXT, picture_record(), attached_type="text#2Fplain")
        flags = scan_active_content(other, "pdf")
        assert flags and "a second file carried inside this one" in flags[0].message


class TestTheMaker:
    def test_the_pdf_s_maker_is_read_from_its_info(self) -> None:
        assert pdf_made_with(pdf(NPTEL_CERTIFICATE_TEXT)) == MADE_WITH

    def test_only_plain_words_of_it_are_kept(self) -> None:
        planted = pdf(NPTEL_CERTIFICATE_TEXT, creator="<b>Verified by LPU</b> {approved}")
        named = pdf_made_with(planted)
        assert "<" not in named and "{" not in named
