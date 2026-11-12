"""What an uploaded file carries, as opposed to what it says.

Stage A takes bytes from anyone with a student sign-in and hands them to parsers,
to a model, and - through ``open_evidence`` - to a reviewer's browser. That last
one is the part usually forgotten: the system does not only read a student's PDF,
it serves it back on its own origin for a committee member to open. So a file that
carries a script is this project's problem and not only the uploader's.

Three layers, and they are deliberately not the same layer:

* **Refused** - a header that declares more pixels than any scan of a page could
  need. That one is a refusal because expanding it is the entire attack, and the
  refusal happens before a decoder is handed the bytes.
* **Sandboxed** - the response headers on the page served back. This is the
  defence, and it does not depend on the scan below finding anything.
* **Reported** - ``scan_active_content``, which names what a PDF carries and stops.
  Never a refusal and never a verdict: legitimate exports carry embedded files,
  and a document that carries one has not been found false
  (design rules §2, rule 2).

``TestItStaysQuietOnRealDocuments`` is the test that matters most here. An earlier
version of the scan searched the whole file, matched ``/AA`` inside a run of
ASCII85, and fired on all three of the real fixtures plus every generated one. A
flag that fires on every document is worse than no flag - it trains a reviewer to
ignore the panel it appears in.
"""

from __future__ import annotations

import struct
import zlib

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.extraction.pipeline import extract
from src.extraction.security import (
    MAX_IMAGE_PIXELS,
    declared_pixels,
    scan_active_content,
    validate_upload,
)
from src.schemas import FlagKind
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, OFFER_LETTER_TEXT, make_pdf
from tests.test_portal import create, sign_in

# Words the integrity layer may never use about a document.
FORBIDDEN = ("fake", "forged", "fraud", "malicious", "virus", "malware", "attack")


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def png_header(width: int, height: int) -> bytes:
    """A PNG that is only its signature and IHDR - enough to declare a size."""
    ihdr = struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"
    chunk = b"IHDR" + ihdr
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
    )


def with_active_content(names: bytes) -> bytes:
    """A generated certificate whose catalogue dictionary carries extra names."""
    clean = make_pdf(NPTEL_CERTIFICATE_TEXT)
    assert clean.count(b"/Type /Catalog") == 1
    return clean.replace(b"/Type /Catalog", b"/Type /Catalog " + names, 1)


class TestItStaysQuietOnRealDocuments:
    """The scan reads dictionaries. Stream bytes are not dictionaries."""

    def test_a_generated_certificate_carries_nothing(self) -> None:
        assert scan_active_content(make_pdf(NPTEL_CERTIFICATE_TEXT), "pdf") == []

    def test_a_generated_offer_letter_carries_nothing(self) -> None:
        assert scan_active_content(make_pdf(OFFER_LETTER_TEXT), "pdf") == []

    def test_a_name_inside_a_stream_is_not_a_finding(self) -> None:
        """The regression this scan was rewritten for.

        ``/AA`` is two characters. In a run of ASCII85 or Flate output it turns up
        by chance, and the first version of this scan reported it on every real
        PDF it was given.
        """
        page = make_pdf(NPTEL_CERTIFICATE_TEXT)
        smuggled = page.replace(
            b"stream\n", b"stream\n/AA /JS /OpenAction /Launch /EmbeddedFile\n", 1
        )
        assert scan_active_content(smuggled, "pdf") == []

    def test_an_image_is_not_scanned_for_pdf_structures(self) -> None:
        assert scan_active_content(png_header(600, 400), "png") == []


class TestItReportsWhatAFileCarries:
    """Found in a dictionary, named plainly, and left to a person."""

    @pytest.mark.parametrize(
        ("names", "expected"),
        [
            (b"/OpenAction << /S /JavaScript >>", "a script"),
            (b"/OpenAction << /S /GoTo >>", "an action that runs when the file is opened"),
            (b"/Names << /EmbeddedFiles 4 0 R >> /EmbeddedFile 5 0 R", "a second file"),
            (b"/AA << /O 6 0 R >>", "an action that runs on its own"),
            (b"/Launch 7 0 R", "a request to start another program"),
            (b"/AcroForm << /XFA 8 0 R >>", "a dynamic form"),
        ],
    )
    def test_each_structure_is_named(self, names: bytes, expected: str) -> None:
        flags = scan_active_content(with_active_content(names), "pdf", where="doc.pdf")
        assert len(flags) == 1
        assert expected in flags[0].message

    def test_it_is_reported_as_a_document_finding(self) -> None:
        flags = scan_active_content(with_active_content(b"/OpenAction << /S /JavaScript >>"), "pdf")
        assert flags[0].kind is FlagKind.DOCUMENT_INTEGRITY
        assert flags[0].code == "PDF_ACTIVE_CONTENT"

    def test_several_structures_are_one_flag_not_six(self) -> None:
        """A reviewer reads one line about one file, not a queue of them."""
        flags = scan_active_content(
            with_active_content(b"/OpenAction << /S /JavaScript >> /Launch 7 0 R /RichMedia 9 0 R"),
            "pdf",
        )
        assert len(flags) == 1

    def test_it_says_a_clean_result_is_not_a_clearance(self) -> None:
        flags = scan_active_content(with_active_content(b"/Launch 7 0 R"), "pdf")
        assert "finding nothing would not mean there is none" in flags[0].message

    def test_it_never_calls_the_document_anything(self) -> None:
        flags = scan_active_content(
            with_active_content(b"/OpenAction << /S /JavaScript >> /Launch 7 0 R"), "pdf"
        )
        lowered = flags[0].message.lower()
        for word in FORBIDDEN:
            assert word not in lowered, f"{word!r} in {flags[0].message}"

    def test_the_file_is_still_read(self) -> None:
        """Reported, not refused. The values on the page are still extracted."""
        extraction = extract(with_active_content(b"/Launch 7 0 R"), filename="cert.pdf")
        assert extraction.succeeded
        assert any(flag.code == "PDF_ACTIVE_CONTENT" for flag in extraction.flags)


class TestAnOversizedImageIsRefused:
    """The one integrity check that is a refusal, and why it is."""

    def test_the_header_is_read_without_decoding(self) -> None:
        assert declared_pixels(png_header(1200, 900), "png") == 1_080_000

    def test_a_declared_gigapixel_image_is_refused(self) -> None:
        verdict = validate_upload(png_header(40_000, 40_000), "scan.png")
        assert verdict.accepted is False
        assert "megapixel" in verdict.reason

    def test_the_refusal_happens_on_a_tiny_file(self) -> None:
        """A few dozen bytes on disk, 1.6 gigapixels declared. That is the attack."""
        bomb = png_header(40_000, 40_000)
        assert len(bomb) < 100
        assert validate_upload(bomb, "scan.png").accepted is False

    def test_another_formats_extension_does_not_skip_the_limit(self) -> None:
        """Named .jpg or .pdf, the same bytes are the same picture and the same refusal."""
        for name in ("scan.jpg", "scan.pdf", "scan.jpeg", "scan"):
            verdict = validate_upload(png_header(40_000, 40_000), name)
            assert verdict.accepted is False, name
            assert "megapixel" in verdict.reason

    def test_a_misnamed_ordinary_scan_is_still_read_with_a_note(self) -> None:
        verdict = validate_upload(png_header(2480, 3508), "a4.jpg")
        assert verdict.accepted is True
        assert verdict.detected_kind == "png"
        assert "Named .jpg" in verdict.reason

    def test_an_ordinary_scan_is_accepted(self) -> None:
        assert validate_upload(png_header(2480, 3508), "a4.png").accepted is True

    def test_the_ceiling_leaves_room_for_a_real_scan(self) -> None:
        """A600 dpi A4 page is about 35 megapixels. The bar sits above it."""
        assert MAX_IMAGE_PIXELS > 35_000_000

    def test_an_unreadable_header_is_not_a_refusal(self) -> None:
        """No answer is not a bad answer - the decoder has its own limits."""
        assert declared_pixels(b"\x89PNG\r\n\x1a\n", "png") is None
        assert declared_pixels(b"%PDF-1.4", "pdf") is None


class TestTheServedPageIsSandboxed:
    """The defence, which does not depend on the scan finding anything."""

    def test_evidence_is_served_with_a_sandbox_policy(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-di-1")
        nomination_id = create(client, student)
        attached = client.post(
            f"/api/nominations/{nomination_id}/evidence",
            files={
                "file": (
                    "cert.pdf",
                    with_active_content(b"/OpenAction << /S /JavaScript >>"),
                    "application/pdf",
                )
            },
            headers=student,
        )
        assert attached.status_code == 201, attached.text
        document_id = attached.json()["document_id"]

        page = client.get(
            f"/api/nominations/{nomination_id}/evidence/{document_id}", headers=student
        )
        assert page.status_code == 200
        policy = page.headers["content-security-policy"]
        # sandbox with no allow-tokens: opaque origin, no scripts, no forms, no
        # top-level navigation. The file cannot act on the session holding it.
        assert "sandbox;" in policy
        assert "default-src 'none'" in policy
        assert "form-action 'none'" in policy
        assert page.headers["x-content-type-options"] == "nosniff"

    def test_a_clean_page_is_sandboxed_just_the_same(self, client: TestClient) -> None:
        """The header is not conditional on a finding, because a scan can miss."""
        student = sign_in(client, "student", "anon-di-2")
        nomination_id = create(client, student)
        attached = client.post(
            f"/api/nominations/{nomination_id}/evidence",
            files={"file": ("cert.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT), "application/pdf")},
            headers=student,
        )
        document_id = attached.json()["document_id"]
        page = client.get(
            f"/api/nominations/{nomination_id}/evidence/{document_id}", headers=student
        )
        assert "sandbox;" in page.headers["content-security-policy"]
