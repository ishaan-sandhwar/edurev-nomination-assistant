"""Tests for showing Infosys Springboard's own scanner page the certificate's QR code.

What the feature claims, and so what these tests hold it to:

``TestTheCameraPicture`` - the camera is shown exactly the bytes read off the
certificate: the redrawn code decodes back to them, and so does the frame in the
feed file itself, read back the way a camera would deliver it.

``TestWhatThePageMayLoad`` - the scanner page reaches the issuer's own domain and
nothing else, lookalike and user-info addresses included.

``TestTheStage`` - it runs only after the signature has checked, adds a picture and
a sentence, never raises or lowers a tier, reuses a picture already taken, and a
page that does not answer changes nothing but a note.

No test here launches a browser; ``TestTheRealScannerStaysShut`` makes sure of it.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import numpy
import pytest
import zxingcpp

from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.verification.capture import SCANNED_BY_ISSUER, RenderedRecord, caption
from src.verification.scanned_page import (
    FEED_SIZE,
    SCAN_WINDOW,
    PlaywrightScannerRenderer,
    capture_scanned_record,
    may_load,
    redraw,
    write_feed,
)
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    PageCapture,
    VerificationTier,
)
from src.verification.signed_qr import (
    INFOSYS_SPRINGBOARD,
    SignatureOutcome,
    SignedRecord,
)

HOLDER = "Asha Verma"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
VERIFY_URL = INFOSYS_SPRINGBOARD.verify_url

# Shaped like the real payload: bare JSON with a proof block, 600-odd bytes.
PAYLOAD = json.dumps(
    {
        "@context": ["https://www.w3.org/2018/credentials/v1"],
        "type": ["VerifiableCredential"],
        "credentialSubject": {"issuedTo": HOLDER, "course": "Database Management System"},
        "issuanceDate": "2026-08-02T17:21:49.833Z",
        "proof": {"type": "Ed25519Signature2018", "jws": "eyJhbGciOiJFZERTQSJ9..sig" * 12},
    }
).encode()


def run(coroutine):
    return asyncio.run(coroutine)


def reading(holder: str | None = HOLDER) -> Extraction:
    """One reading of a Springboard certificate: the name, and nothing else is printed."""
    found = {"holder_name": (holder, 0.95, "test")} if holder else {}
    return Extraction(
        document_id="doc-springboard-1",
        route=ExtractionRoute.TEXT_LAYER,
        document_type=DocumentType.MOOC_CERTIFICATE,
        fields=merge_fields(empty_fields(), found),
    )


def confirmed() -> DocumentVerification:
    """The verification as the signature check leaves it on a genuine certificate."""
    return DocumentVerification(
        document_id="doc-springboard-1",
        tier=VerificationTier.ISSUER_CONFIRMED,
        issuer_name=INFOSYS_SPRINGBOARD.name,
        outcome=CheckOutcome.CONFIRMED,
    )


def checked(outcome: SignatureOutcome = SignatureOutcome.CHECKS) -> SignedRecord:
    return SignedRecord(outcome, INFOSYS_SPRINGBOARD, holder_name=HOLDER)


def decode_luma(path: Path) -> list[bytes]:
    """Every QR payload in the feed's first frame, read from its luma plane."""
    data = path.read_bytes()
    header, _, rest = data.partition(b"\n")
    width = int(header.split(b" W")[1].split(b" ")[0])
    height = int(header.split(b" H")[1].split(b" ")[0])
    assert rest.startswith(b"FRAME\n")
    luma = numpy.frombuffer(rest[6 : 6 + width * height], dtype=numpy.uint8).reshape(height, width)
    return [result.bytes for result in zxingcpp.read_barcodes(luma)]


class FakeScanner:
    """The issuer's scanner page, in memory. Keeps what it was shown."""

    def __init__(
        self, text: str = f"Certificate Successfully Verified Issued To {HOLDER}", **record
    ) -> None:
        self.text = text
        self.record = record
        self.shown: list[list[bytes]] = []

    async def render(self, issuer, route, feed: Path, candidate_name: str) -> RenderedRecord:
        self.shown.append(decode_luma(feed))
        values = {"final_url": f"{VERIFY_URL}/", "text": self.text, "image": PNG, "marked": True}
        values.update(self.record)
        return RenderedRecord(**values)


@pytest.fixture
def browser_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")


# ---------------------------------------------------------------------------


class TestTheCameraPicture:
    def test_the_redrawn_code_carries_exactly_the_certificate_s_bytes(self) -> None:
        drawn = redraw(PAYLOAD)
        results = zxingcpp.read_barcodes(numpy.array(drawn.convert("L")))
        assert [result.bytes for result in results] == [PAYLOAD]

    def test_the_code_fits_the_scanner_s_window(self) -> None:
        """The scanner reads only the middle of the frame; a code larger than that never decodes."""
        for size in (100, 671, 2_500):
            drawn = redraw(b"{" + b"x" * size + b"}")
            assert drawn.width <= SCAN_WINDOW and drawn.height <= SCAN_WINDOW

    def test_the_feed_shows_the_camera_the_same_bytes(self, tmp_path: Path) -> None:
        feed = write_feed(redraw(PAYLOAD), tmp_path)
        assert feed.read_bytes().startswith(f"YUV4MPEG2 W{FEED_SIZE} H{FEED_SIZE}".encode())
        assert decode_luma(feed) == [PAYLOAD]

    def test_a_code_too_large_for_the_window_is_refused(self, tmp_path: Path) -> None:
        from PIL import Image

        with pytest.raises(ValueError):
            write_feed(Image.new("RGB", (SCAN_WINDOW + 1, SCAN_WINDOW + 1), "white"), tmp_path)


class TestWhatThePageMayLoad:
    @pytest.mark.parametrize(
        "url",
        [
            "https://verify.onwingspan.com/main.js",
            "https://verify.onwingspan.com/assets/img/favicon.png",
            "data:image/png;base64,AAAA",
            "blob:https://verify.onwingspan.com/5b1c",
        ],
    )
    def test_the_issuer_s_own_page_may_load(self, url: str) -> None:
        assert may_load(url, INFOSYS_SPRINGBOARD)

    @pytest.mark.parametrize(
        "url",
        [
            "https://evil.example/collect",
            "https://onwingspan.com.evil.example/x",
            "https://verify.onwingspan.com@evil.example/x",
            "https://fonts.googleapis.com/css",
            "ws://verify.onwingspan.com.evil.example/socket",
        ],
    )
    def test_nothing_else_may(self, url: str) -> None:
        assert not may_load(url, INFOSYS_SPRINGBOARD)


class TestTheStage:
    def test_off_unless_the_browser_route_is_switched_on(self) -> None:
        scanner = FakeScanner()
        result = run(
            capture_scanned_record(confirmed(), reading(), (PAYLOAD,), checked(), renderer=scanner)
        )
        assert result == confirmed()
        assert scanner.shown == []

    @pytest.mark.parametrize(
        "record",
        [
            None,
            SignedRecord(SignatureOutcome.DOES_NOT_CHECK, INFOSYS_SPRINGBOARD),
            SignedRecord(SignatureOutcome.CANNOT_CHECK, INFOSYS_SPRINGBOARD),
            SignedRecord(SignatureOutcome.CHECKS, None),
        ],
    )
    def test_only_a_record_whose_signature_checked_is_shown_to_the_issuer(
        self, browser_on, record
    ) -> None:
        scanner = FakeScanner()
        result = run(
            capture_scanned_record(confirmed(), reading(), (PAYLOAD,), record, renderer=scanner)
        )
        assert result.capture is None
        assert scanner.shown == []

    def test_the_issuer_s_answer_is_kept_and_nothing_is_raised_or_lowered(
        self, browser_on
    ) -> None:
        scanner = FakeScanner()
        result = run(
            capture_scanned_record(confirmed(), reading(), (PAYLOAD,), checked(), renderer=scanner)
        )
        assert scanner.shown == [[PAYLOAD]]
        assert result.capture is not None
        assert result.capture.address_source == SCANNED_BY_ISSUER
        assert result.capture.url == VERIFY_URL
        assert result.capture.names_holder
        assert result.tier is VerificationTier.ISSUER_CONFIRMED
        assert result.outcome is CheckOutcome.CONFIRMED
        assert not result.asks_for_a_person
        assert "scanner" in result.notes[-1]
        assert "its own scanner read the QR code" in caption(result.capture)

    def test_an_answer_without_the_name_is_left_for_a_person(self, browser_on) -> None:
        scanner = FakeScanner(text="Certificate Successfully Verified Issued To Somebody Else")
        result = run(
            capture_scanned_record(confirmed(), reading(), (PAYLOAD,), checked(), renderer=scanner)
        )
        assert result.capture is not None and not result.capture.names_holder
        assert result.asks_for_a_person
        assert result.tier is VerificationTier.ISSUER_CONFIRMED  # never lowered

    def test_a_page_that_does_not_answer_adds_only_a_note(self, browser_on) -> None:
        scanner = FakeScanner(image=b"", error="the issuer's scanner page did not answer")
        result = run(
            capture_scanned_record(confirmed(), reading(), (PAYLOAD,), checked(), renderer=scanner)
        )
        assert result.capture is None
        assert replace(result, notes=()) == confirmed()
        assert "signature check above stands" in result.notes[-1]

    def test_a_picture_already_taken_is_reused(self, browser_on) -> None:
        earlier = PageCapture(
            url=VERIFY_URL,
            final_url=f"{VERIFY_URL}/",
            issuer_name=INFOSYS_SPRINGBOARD.name,
            captured_at="2026-09-22T05:00:00+00:00",
            image=PNG,
            name_sought=True,
            names_holder=True,
            address_source=SCANNED_BY_ISSUER,
        )
        scanner = FakeScanner()
        result = run(
            capture_scanned_record(
                confirmed(), reading(), (PAYLOAD,), checked(), renderer=scanner, earlier=earlier
            )
        )
        assert result.capture is earlier
        assert scanner.shown == []

    def test_a_payload_that_carries_no_record_is_never_shown(self, browser_on) -> None:
        scanner = FakeScanner()
        result = run(
            capture_scanned_record(
                confirmed(), reading(), (b"https://example.org",), checked(), renderer=scanner
            )
        )
        assert result.capture is None
        assert scanner.shown == []


class TestTheRealScannerStaysShut:
    def test_no_browser_launches_in_the_suite(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """With the route off, the real renderer is never reached."""
        import playwright.async_api

        def refuse():
            raise AssertionError("a test tried to launch a browser")

        monkeypatch.setattr(playwright.async_api, "async_playwright", refuse)
        result = run(capture_scanned_record(confirmed(), reading(), (PAYLOAD,), checked()))
        assert result.capture is None
        assert isinstance(PlaywrightScannerRenderer(), PlaywrightScannerRenderer)
