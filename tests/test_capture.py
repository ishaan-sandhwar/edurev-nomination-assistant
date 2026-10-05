"""Tests for the picture of an issuer's page kept for the committee.

What the feature claims, and so what these tests hold it to:

``TestWhichIssuer`` - the two issuers read off real certificates on 2026-09-17 are
known by the domain their QR code points at and never by a name, because matching
by name is containment and "Unstoppable Foundation" contains "unstop".

``TestReadingTheCode`` - an address only zxing-cpp could read still becomes a link;
LPU's CodeXtreme certificate was read by it and missed by OpenCV.

``TestWhatTheBrowserMayLoad`` - the page can reach the issuer and nobody else;
asset hosts serve pictures and styles and nothing that can put words on the page.

``TestTheStage`` - a confirmation needs the printed name on a certificate-shaped
address that does not itself carry the name; a denial is never overturned; a tier
is never lowered; a page that cannot be rendered changes nothing.

``TestHeldLikeTheDocuments`` and ``TestOverHttp`` - the picture is held on the
server, reaches a nomination only from the server's own copy, is served only to
people who may see that nomination, and is deleted with the documents.

No test here launches a browser. ``TestTheRealRendererStaysShut`` makes sure of it.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.api import portal
from src.api.main import app
from src.extraction.qr import _urls_in_payloads
from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.verification.capture import (
    PlaywrightRecordRenderer,
    RenderedRecord,
    caption,
    capture_issuer_page,
    may_load,
    may_open_socket,
    names_the_student,
    record_address,
)
from src.verification.issuers import (
    COURSERA,
    EXAMLY,
    NPTEL,
    UNSTOP,
    VerifyMode,
    any_registered_issuer,
    find,
)
from src.verification.router import (
    ExtractedCredential,
    check_document,
    credential_from,
    handle_public_url,
)
from src.verification.schema import (
    FORBIDDEN_VERDICT_WORDS,
    AddressSource,
    CheckOutcome,
    DocumentVerification,
    IssuerLink,
    PageCapture,
    VerificationTier,
)
from src.verification.verify import verify_extraction
from src.workflow.store import STAGED_CAPTURE_HOURS, Store
from tests.pdf_builder import make_pdf
from tests.test_evidence import act, unique_certificate
from tests.test_portal import create, sign_in

HOLDER = "Asha Verma"
UNSTOP_RECORD = "https://unstop.com/certificate-preview/72a27760-60fe-423b-95ea-f3e2e46a1aa9"
EXAMLY_RECORD = "https://lpucolab438.examly.io/certificate/U2FsdGVkX19cKijSMZ4wfQaIYu2VZdhb%3D"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
# A category the nominations in these tests are not in.
OTHER_CATEGORY = "revenue_generation"


def run(coroutine):
    return asyncio.run(coroutine)


def extraction(
    holder: str | None = HOLDER,
    organization: str | None = "Asha Verma from lovely",
    verification_id: str | None = None,
    document_id: str = "doc-capture-1",
    title: str | None = None,
) -> Extraction:
    """One reading, holding only what the capture stage and verification read."""
    found: dict[str, tuple[str, float, str]] = {}
    if holder is not None:
        found["holder_name"] = (holder, 0.95, "test")
    if title is not None:
        found["role"] = (title, 0.95, "test")
    if organization is not None:
        found["organization"] = (organization, 0.95, "test")
    if verification_id is not None:
        found["verification_id"] = (verification_id, 0.95, "test")
    return Extraction(
        document_id=document_id,
        route=ExtractionRoute.OCR,
        document_type=DocumentType.MOOC_CERTIFICATE,
        fields=merge_fields(empty_fields(), found),
    )


def scanned(url: str = UNSTOP_RECORD, **reading) -> tuple[DocumentVerification, Extraction]:
    """A verification made the way the upload route makes it, from a QR address."""
    read = extraction(**reading)
    return verify_extraction(read, "", qr_urls=(url,)), read


def a_capture(url: str = UNSTOP_RECORD, **overrides) -> PageCapture:
    """A picture as the stage would have produced it a moment ago."""
    values = {
        "url": url,
        "final_url": url,
        "issuer_name": "Unstop",
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "image": PNG,
        "name_sought": True,
        "names_holder": True,
        "marked": True,
    }
    values.update(overrides)
    return PageCapture(**values)


class FakeRenderer:
    """Issuer pages in memory. Records every address it was asked to open."""

    def __init__(self, text: str = f"{HOLDER} earned a Certificate!", **record) -> None:
        self.text = text
        self.record = record
        self.opened: list[str] = []

    async def render(self, url: str, issuer, candidate_name: str) -> RenderedRecord:
        self.opened.append(url)
        values = {"final_url": url, "text": self.text, "image": PNG, "marked": True}
        values.update(self.record)
        return RenderedRecord(**values)


@pytest.fixture
def browser_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")


# ---------------------------------------------------------------------------


class TestWhichIssuer:
    def test_the_qr_domain_names_the_issuer_when_the_text_does_not(self) -> None:
        """The real Unstop certificate's organisation read as "Ishaan Sandhwar from lovely"."""
        verification, _ = scanned()
        assert verification.issuer_name == "Unstop"
        assert verification.link is not None and verification.link.url == UNSTOP_RECORD

    def test_an_institution_subdomain_belongs_to_examly(self) -> None:
        assert any_registered_issuer(EXAMLY_RECORD) is EXAMLY

    def test_qr_only_issuers_are_never_found_by_name(self) -> None:
        for name in ("Unstop", "Unstoppable Foundation", "Examly", "LPU Examly Colab"):
            assert find(name) is None, name

    def test_a_qr_address_needs_no_identifier_read_off_the_page(self) -> None:
        """The lookup uses the address whole; no characters from the scan go into it."""
        verification, _ = scanned(verification_id=None)
        assert verification.link is not None and verification.link.from_qr
        assert verification.identifier_confirmed
        assert verification.may_fetch

    def test_qr_only_issuers_build_nothing_from_text(self) -> None:
        for issuer in (UNSTOP, EXAMLY):
            assert issuer.mode is VerifyMode.QR_ONLY
            assert not issuer.is_fetchable
            assert issuer.url_for("17Cg2ah4Ci2c16C62BJ1") == issuer.verify_url

    @pytest.mark.parametrize(
        ("issuer", "url", "expected"),
        [
            (UNSTOP, UNSTOP_RECORD, True),
            (UNSTOP, "https://unstop.com/competitions?search=Asha+Verma", False),
            (UNSTOP, "https://unstop.com/certificate-preview/not-a-uuid", False),
            (UNSTOP, UNSTOP_RECORD.replace("unstop.com", "unstop.com.example.net"), False),
            (EXAMLY, EXAMLY_RECORD, True),
            (EXAMLY, "https://lpucolab438.examly.io/login", False),
            (COURSERA, "https://www.coursera.org/verify/ABC123", True),  # no shape declared
        ],
    )
    def test_record_addresses_have_the_issuers_shape(self, issuer, url, expected) -> None:
        assert issuer.is_record_address(url) is expected


RECORD_PATH = UNSTOP_RECORD[len("https://unstop.com") :]


class TestAddressesTwoParsersReadDifferently:
    r"""A QR code is written by whoever made the certificate.

    Python's parser and a browser's disagree about a backslash: the first reads
    "https://evil.example\@unstop.com/x" as a page on unstop.com, the second opens
    evil.example. The reviewer's link is followed by the browser, so such an address
    must never be reported as the issuer's.
    """

    @pytest.mark.parametrize(
        "url",
        [
            r"https://evil.example\@unstop.com" + RECORD_PATH,
            "https://attacker@unstop.com" + RECORD_PATH,
            "https://unstop.com@evil.example" + RECORD_PATH,
            r"https://unstop.com\.evil.example" + RECORD_PATH,
        ],
    )
    def test_it_is_never_the_issuers_address(self, url: str) -> None:
        assert any_registered_issuer(url) is None
        verification, _ = scanned(url)
        assert verification.link is None or verification.link.url != url

    def test_a_space_in_the_path_is_still_the_issuers_address(self) -> None:
        """An identifier read with an invented space builds an odd path, not another host."""
        assert COURSERA.is_record_address("https://www.coursera.org/verify/ABC 123")


class TestReadingTheCode:
    def test_an_address_only_the_byte_decoder_read_becomes_a_link(self) -> None:
        payloads = (
            EXAMLY_RECORD.encode(),
            b'{"@context": ["https://www.w3.org/2018/credentials/v1"]}',
            b"PK\x03\x04\xff\xfe binary record",
            b"javascript:alert(1)",
            b"https://unstop.com/certificate-preview/with a space",
        )
        assert _urls_in_payloads(payloads) == (EXAMLY_RECORD,)


class TestWhatTheBrowserMayLoad:
    @pytest.mark.parametrize("kind", ["document", "script", "xhr", "fetch", "image"])
    def test_anything_from_the_issuers_domains(self, kind: str) -> None:
        assert may_load("https://cdn.unstop.com/app.js", kind, UNSTOP)

    @pytest.mark.parametrize("kind", ["image", "font", "stylesheet", "media"])
    def test_pictures_and_styles_from_the_issuers_asset_host(self, kind: str) -> None:
        assert may_load("https://d8it4huxumps7.cloudfront.net/logo.png", kind, UNSTOP)

    @pytest.mark.parametrize("kind", ["script", "xhr", "fetch", "document", "other"])
    def test_nothing_that_could_write_the_page_from_an_asset_host(self, kind: str) -> None:
        assert not may_load("https://d8it4huxumps7.cloudfront.net/x", kind, UNSTOP)

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.googletagmanager.com/gtag/js",
            "https://unstop.com.example.net/page",
            "https://another.cloudfront.net/logo.png",
        ],
    )
    def test_nobody_else(self, url: str) -> None:
        assert not may_load(url, "image", UNSTOP)

    def test_inline_data_is_not_a_request_to_anyone(self) -> None:
        assert may_load("data:image/png;base64,AAAA", "image", UNSTOP)

    def test_sockets_only_to_the_issuer(self) -> None:
        assert may_open_socket("wss://api.examly.io/socket", EXAMLY)
        assert not may_open_socket("wss://client.crisp.chat/w", EXAMLY)
        assert not may_open_socket("ws://examly.io.example.net/", EXAMLY)


class TestWhichPageIsOpened:
    def test_a_search_form_is_not_a_record(self) -> None:
        verification = DocumentVerification(
            document_id="d",
            tier=VerificationTier.ISSUER_CHECKABLE,
            issuer_name="NPTEL",
            link=IssuerLink(
                url="https://nptel.ac.in/noc", issuer_name="NPTEL", is_search_form=True
            ),
        )
        assert record_address(verification, NPTEL) == ""

    def test_a_scanner_page_is_not_a_record(self) -> None:
        verification, _ = scanned()
        scanner = replace(
            verification,
            link=IssuerLink(url=UNSTOP_RECORD, issuer_name="Unstop", scans_qr=True),
        )
        assert record_address(scanner, UNSTOP) == ""

    def test_an_address_built_from_an_unconfirmed_identifier_is_not_opened(self) -> None:
        built = DocumentVerification(
            document_id="d",
            tier=VerificationTier.ISSUER_CHECKABLE,
            issuer_name="Coursera",
            identifier="ABC 123",
            link=IssuerLink(url="https://www.coursera.org/verify/ABC 123", issuer_name="Coursera"),
            identifier_confirmed=False,
        )
        assert record_address(built, COURSERA) == ""
        assert record_address(replace(built, identifier_confirmed=True), COURSERA)


class TestTheStage:
    def test_it_stays_shut_without_the_browser_switch(self) -> None:
        verification, read = scanned()
        renderer = FakeRenderer()
        assert run(capture_issuer_page(verification, read, renderer)) is verification
        assert renderer.opened == []

    def test_the_printed_name_on_the_issuers_page_confirms_it(self, browser_on) -> None:
        verification, read = scanned()
        renderer = FakeRenderer()
        result = run(capture_issuer_page(verification, read, renderer))

        assert renderer.opened == [UNSTOP_RECORD]
        assert result.outcome is CheckOutcome.CONFIRMED
        assert result.tier is VerificationTier.ISSUER_CONFIRMED
        assert result.capture is not None
        assert result.capture.image == PNG
        assert result.capture.names_holder and result.capture.marked

    def test_a_page_without_the_name_goes_to_a_person_with_the_picture(self, browser_on) -> None:
        verification, read = scanned()
        result = run(
            capture_issuer_page(verification, read, FakeRenderer("Round 1 results", marked=False))
        )
        assert result.outcome is CheckOutcome.ANSWERED
        assert result.asks_for_a_person
        assert result.capture is not None and not result.capture.names_holder
        assert result.tier is VerificationTier.ISSUER_CHECKABLE

    def test_with_no_name_read_the_picture_is_kept_and_nothing_is_confirmed(
        self, browser_on
    ) -> None:
        """The CodeXtreme certificate: OCR read the institution and the id, not the name."""
        verification, read = scanned(EXAMLY_RECORD, holder=None)
        result = run(capture_issuer_page(verification, read, FakeRenderer("Awarded To Asha Verma")))
        assert result.outcome is CheckOutcome.ANSWERED
        assert result.capture is not None and not result.capture.name_sought
        assert "compare" in result.outcome_detail

    def test_an_address_carrying_the_name_confirms_nothing(self, browser_on) -> None:
        """A page repeating what it was asked for carries the name exactly as a record does."""
        echo = f"{UNSTOP_RECORD}?n=Asha%20Verma"
        verification, read = scanned(echo)
        result = run(capture_issuer_page(verification, read, FakeRenderer()))
        assert result.outcome is not CheckOutcome.CONFIRMED
        assert result.capture is not None

    def test_a_page_of_the_wrong_shape_confirms_nothing(self, browser_on) -> None:
        search = "https://unstop.com/competitions/search"
        verification, read = scanned(search)
        result = run(capture_issuer_page(verification, read, FakeRenderer()))
        assert result.outcome is CheckOutcome.ANSWERED
        assert "shaped" in result.outcome_detail

    def test_a_redirect_to_the_wrong_shape_confirms_nothing(self, browser_on) -> None:
        verification, read = scanned()
        renderer = FakeRenderer(final_url="https://unstop.com/search?q=Asha+Verma")
        result = run(capture_issuer_page(verification, read, renderer))
        assert result.outcome is not CheckOutcome.CONFIRMED

    def test_a_denial_is_never_overturned(self, browser_on) -> None:
        verification, read = scanned()
        denied = replace(verification, outcome=CheckOutcome.NO_RECORD)
        result = run(capture_issuer_page(denied, read, FakeRenderer()))
        assert result.outcome is CheckOutcome.NO_RECORD
        assert result.capture is not None  # what "no record" looked like is still shown

    def test_a_confirmation_is_never_lowered(self, browser_on) -> None:
        verification, read = scanned()
        confirmed = replace(
            verification, outcome=CheckOutcome.CONFIRMED, tier=VerificationTier.ISSUER_CONFIRMED
        )
        result = run(capture_issuer_page(confirmed, read, FakeRenderer("nothing here")))
        assert result.outcome is CheckOutcome.CONFIRMED
        assert result.tier is VerificationTier.ISSUER_CONFIRMED

    def test_a_page_that_cannot_be_rendered_changes_nothing_it_decided(self, browser_on) -> None:
        verification, read = scanned()
        broken = FakeRenderer(error="the issuer's page could not be rendered", image=b"")
        result = run(capture_issuer_page(verification, read, broken))
        assert result.capture is None
        assert (result.outcome, result.tier) == (verification.outcome, verification.tier)
        assert result.link == verification.link

    def test_an_earlier_picture_of_the_same_page_is_reused(self, browser_on) -> None:
        verification, read = scanned()
        renderer = FakeRenderer()
        earlier = a_capture()
        result = run(capture_issuer_page(verification, read, renderer, earlier=earlier))
        assert renderer.opened == []
        assert result.capture is earlier
        assert result.outcome is CheckOutcome.CONFIRMED

    def test_an_earlier_picture_of_another_page_is_not(self, browser_on) -> None:
        verification, read = scanned()
        renderer = FakeRenderer()
        run(capture_issuer_page(verification, read, renderer, earlier=a_capture(EXAMLY_RECORD)))
        assert renderer.opened == [UNSTOP_RECORD]

    def test_an_unregistered_issuer_is_left_alone(self, browser_on) -> None:
        read = extraction(organization="Ishaan's Coaching Centre")
        verification = verify_extraction(read, "", qr_urls=("https://anything.example/x",))
        renderer = FakeRenderer()
        assert run(capture_issuer_page(verification, read, renderer)) is verification
        assert renderer.opened == []

    def test_the_picture_never_prints_itself_into_a_log(self) -> None:
        printed = repr(a_capture())
        assert "image=" not in printed
        assert "PNG" not in printed


class TestTheRouterAfterIt:
    def test_the_qr_address_reaches_the_router(self) -> None:
        verification, read = scanned()
        assert credential_from(verification, read).qr_url == UNSTOP_RECORD

    def test_a_page_the_browser_already_read_is_not_fetched_again(self) -> None:
        verification, read = scanned()
        pictured = replace(verification, outcome=CheckOutcome.ANSWERED, capture=a_capture())
        assert check_document(pictured, read) is pictured

    def test_qr_only_without_a_code_says_where_the_address_would_be(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_LIVE_CHECK", "1")
        result = handle_public_url(
            ExtractedCredential(issuer_name="Examly", certificate_id="17Cg2ah4Ci2c16C62BJ1"),
            EXAMLY,
        )
        assert result.outcome is CheckOutcome.NOT_ATTEMPTED
        assert "QR code" in result.detail

    @pytest.mark.parametrize(
        "url",
        [
            "https://unstop.com/competitions/search",
            UNSTOP_RECORD + "?name=Asha+Verma",
        ],
    )
    def test_a_fetched_page_obeys_the_same_rule(
        self, monkeypatch: pytest.MonkeyPatch, url: str
    ) -> None:
        monkeypatch.setenv("VERIFICATION_LIVE_CHECK", "1")

        class Page:
            status_code = 200
            text = f"<html><body><h1>{HOLDER}</h1></body></html>"

            def __init__(self, address: str) -> None:
                self.url = address

        class Session:
            def get(self, address: str, **_: object) -> Page:
                return Page(address)

        credential = ExtractedCredential(candidate_name=HOLDER, qr_url=url)
        assert handle_public_url(credential, UNSTOP, Session()).outcome is CheckOutcome.ANSWERED
        record = ExtractedCredential(candidate_name=HOLDER, qr_url=UNSTOP_RECORD)
        assert handle_public_url(record, UNSTOP, Session()).outcome is CheckOutcome.CONFIRMED


class TestHardRules:
    def test_nothing_it_says_is_a_verdict(self, browser_on) -> None:
        """design rules §2, rule 2, over every sentence this stage and its captions emit."""
        spoken: list[str] = []
        cases = [
            (UNSTOP_RECORD, HOLDER, FakeRenderer()),
            (UNSTOP_RECORD, HOLDER, FakeRenderer("someone else", marked=False)),
            (EXAMLY_RECORD, None, FakeRenderer("Awarded To Asha Verma", marked=False)),
            ("https://unstop.com/competitions/search", HOLDER, FakeRenderer()),
        ]
        for url, holder, renderer in cases:
            verification, read = scanned(url, holder=holder)
            result = run(capture_issuer_page(verification, read, renderer))
            spoken.extend(result.lines())
            if result.capture is not None:
                spoken.append(caption(result.capture))
        for variant in (
            a_capture(),
            a_capture(marked=False),
            a_capture(names_holder=False, marked=False),
            a_capture(name_sought=False, names_holder=False, marked=False),
        ):
            spoken.append(caption(variant))
            spoken.append(caption(variant, names_student=True))

        joined = " ".join(spoken).lower()
        for word in FORBIDDEN_VERDICT_WORDS:
            assert word not in joined, word


class TestTheRealRendererStaysShut:
    def test_no_browser_launches_in_the_suite(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import playwright.async_api

        def refuse():
            raise AssertionError("a test tried to launch a browser")

        monkeypatch.setattr(playwright.async_api, "async_playwright", refuse)
        rendered = run(PlaywrightRecordRenderer().render(UNSTOP_RECORD, UNSTOP, HOLDER))
        assert rendered.error and not rendered.image


class TestHeldLikeTheDocuments:
    @pytest.fixture
    def store(self, tmp_path) -> Store:
        held = Store(tmp_path / "captures.sqlite")
        yield held
        held.close()

    @staticmethod
    def held_nomination(store: Store, student: str, document_id: str) -> str:
        """A draft holding one page, the way the attach route leaves it."""
        nomination = store.create(student, "nptel_mooc", "A certificate", {})
        store.attach_evidence(nomination.id, document_id, "application/pdf", "a.pdf", b"%PDF")
        return nomination.id

    def test_a_staged_picture_is_the_students_own(self, store: Store) -> None:
        store.stage_capture("student-a", "doc", a_capture())
        assert store.staged_capture("student-a", "doc") is not None
        assert store.staged_capture("student-b", "doc") is None

    def test_an_unattached_picture_expires(self, store: Store) -> None:
        old = (datetime.now(UTC) - timedelta(hours=STAGED_CAPTURE_HOURS + 1)).isoformat(
            timespec="seconds"
        )
        store.stage_capture("student-a", "old", a_capture(captured_at=old))
        assert store.staged_capture("student-a", "old") is None
        store.stage_capture("student-a", "new", a_capture())  # any write sweeps
        rows = store.connection().execute(
            "SELECT COUNT(*) FROM issuer_captures WHERE document_id = 'old'"
        ).fetchone()[0]
        assert rows == 0

    def test_attaching_the_page_brings_its_picture_to_the_nomination(self, store: Store) -> None:
        store.stage_capture("student-a", "doc", a_capture())
        nomination_id = self.held_nomination(store, "student-a", "doc")

        assert store.adopt_capture(nomination_id, "student-a", "doc")
        [(document_id, listed)] = store.captures_for(nomination_id)
        assert document_id == "doc"
        assert listed.image == b""  # a listing carries no bytes
        assert store.read_capture(nomination_id, "doc").image == PNG

    def test_another_students_picture_never_joins(self, store: Store) -> None:
        store.stage_capture("student-b", "doc", a_capture())
        nomination_id = self.held_nomination(store, "student-a", "doc")
        assert not store.adopt_capture(nomination_id, "student-a", "doc")
        assert store.captures_for(nomination_id) == []

    def test_a_picture_without_its_page_is_not_shown(self, store: Store) -> None:
        store.stage_capture("student-a", "doc", a_capture())
        nomination = store.create("student-a", "nptel_mooc", "No pages", {})
        store.adopt_capture(nomination.id, "student-a", "doc")
        assert store.captures_for(nomination.id) == []
        assert store.read_capture(nomination.id, "doc") is None

    @pytest.mark.parametrize("decision", ["accept", "reject"])
    def test_a_decision_deletes_the_picture_with_the_pages(
        self, store: Store, decision: str
    ) -> None:
        from src.workflow.models import Action, Role

        store.stage_capture("student-a", "doc", a_capture())
        nomination_id = self.held_nomination(store, "student-a", "doc")
        store.adopt_capture(nomination_id, "student-a", "doc")

        store.apply(nomination_id, Role.STUDENT, "student-a", Action.SUBMIT)
        store.apply(nomination_id, Role.COMMITTEE, "reviewer", Action.APPROVE)
        final = Action.APPROVE if decision == "accept" else Action.REJECT
        store.apply(nomination_id, Role.INCHARGE, "incharge", final, "Recorded reason.")

        remaining = store.connection().execute(
            "SELECT COUNT(*) FROM issuer_captures WHERE nomination_id = ?", (nomination_id,)
        ).fetchone()[0]
        assert remaining == 0

    def test_a_decision_also_deletes_the_upload_copy(self, store: Store) -> None:
        from src.workflow.models import Action, Role

        store.stage_capture("student-a", "doc", a_capture())
        nomination_id = self.held_nomination(store, "student-a", "doc")
        store.adopt_capture(nomination_id, "student-a", "doc")
        store.apply(nomination_id, Role.STUDENT, "student-a", Action.SUBMIT)
        store.apply(nomination_id, Role.COMMITTEE, "reviewer", Action.APPROVE)
        store.apply(nomination_id, Role.INCHARGE, "incharge", Action.APPROVE)

        assert store.staged_capture("student-a", "doc") is None

    def test_an_expired_upload_copy_is_swept_when_the_store_opens(self, tmp_path) -> None:
        path = tmp_path / "restarted.sqlite"
        old = (datetime.now(UTC) - timedelta(hours=STAGED_CAPTURE_HOURS + 1)).isoformat(
            timespec="seconds"
        )
        first = Store(path)
        first.stage_capture("student-a", "old", a_capture(captured_at=old))
        first.close()

        reopened = Store(path)
        try:
            rows = reopened.connection().execute(
                "SELECT COUNT(*) FROM issuer_captures"
            ).fetchone()[0]
            assert rows == 0
        finally:
            reopened.close()

    def test_purging_the_pages_purges_the_pictures(self, store: Store) -> None:
        store.stage_capture("student-a", "doc", a_capture())
        nomination_id = self.held_nomination(store, "student-a", "doc")
        store.adopt_capture(nomination_id, "student-a", "doc")
        store.purge_evidence(nomination_id)
        remaining = store.connection().execute(
            "SELECT COUNT(*) FROM issuer_captures WHERE nomination_id = ?", (nomination_id,)
        ).fetchone()[0]
        assert remaining == 0


# ---------------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def pictured_uploads(monkeypatch: pytest.MonkeyPatch) -> None:
    """The upload route's capture stage, as if a browser had opened Unstop's page."""

    async def fake_stage(verification, read, earlier=None):
        return replace(
            verification,
            outcome=CheckOutcome.CONFIRMED,
            tier=VerificationTier.ISSUER_CONFIRMED,
            capture=earlier or a_capture(),
        )

    monkeypatch.setattr(portal, "capture_enabled", lambda: True)
    monkeypatch.setattr(portal, "capture_issuer_page", fake_stage)


def upload(client: TestClient, headers: dict[str, str], body: bytes) -> dict:
    """Send one file through the student's upload route."""
    response = client.post(
        "/api/extract",
        files={"file": ("certificate.pdf", body, "application/pdf")},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def attach(client: TestClient, headers: dict[str, str], nomination_id: str, body: bytes) -> str:
    """Attach one file to a draft and return its document id."""
    response = client.post(
        f"/api/nominations/{nomination_id}/evidence",
        files={"file": ("certificate.pdf", body, "application/pdf")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["document_id"]


class TestOverHttp:
    def test_the_student_sees_the_picture_their_upload_produced(
        self, client: TestClient, pictured_uploads
    ) -> None:
        student = sign_in(client, "student", "anon-capture-1")
        body = upload(client, student, unique_certificate("900000101"))

        described = body["verification"]["capture"]
        assert described["image_url"] == f"/api/captures/{body['document_id']}"
        assert described["issuer"] == "Unstop" and described["names_holder"]
        assert "drawn by this system" in described["caption"]

        picture = client.get(described["image_url"], headers=student)
        assert picture.status_code == 200
        assert picture.headers["content-type"] == "image/png"
        assert picture.headers["x-content-type-options"] == "nosniff"
        assert picture.content == PNG

    def test_nobody_else_can_open_a_students_staged_picture(
        self, client: TestClient, pictured_uploads
    ) -> None:
        owner = sign_in(client, "student", "anon-capture-2")
        body = upload(client, owner, unique_certificate("900000102"))
        path = body["verification"]["capture"]["image_url"]

        other = sign_in(client, "student", "anon-capture-3")
        assert client.get(path, headers=other).status_code == 404
        reviewer = sign_in(client, "committee", "anon-rev-c1")
        assert client.get(path, headers=reviewer).status_code in (401, 403)
        assert client.get(path).status_code == 401

    def test_the_reviewer_sees_the_servers_copy_beside_the_page(
        self, client: TestClient, pictured_uploads
    ) -> None:
        student = sign_in(client, "student", "anon-capture-4")
        certificate = unique_certificate("900000104")
        upload(client, student, certificate)
        nomination_id = create(client, student)
        document_id = attach(client, student, nomination_id, certificate)
        act(client, student, nomination_id, "submit")

        committee = sign_in(client, "committee", "anon-rev-c2")
        detail = client.get(f"/api/nominations/{nomination_id}", headers=committee).json()
        [described] = detail["issuer_captures"]
        assert described["document_id"] == document_id
        assert described["image_url"] == (
            f"/api/nominations/{nomination_id}/captures/{document_id}"
        )

        picture = client.get(described["image_url"], headers=committee)
        assert picture.status_code == 200
        assert picture.content == PNG

    def test_a_picture_carried_in_the_payload_is_not_believed(self, client: TestClient) -> None:
        """The draft's payload came through the student's browser."""
        student = sign_in(client, "student", "anon-capture-5")
        forged = {
            "eligibility": [],
            "packet": {},
            "evidence": [
                {
                    "document_id": "whatever",
                    "verification": {"capture": {"image_url": "/api/captures/whatever"}},
                }
            ],
        }
        nomination_id = create(client, student, payload=forged)
        detail = client.get(f"/api/nominations/{nomination_id}", headers=student).json()
        assert detail["issuer_captures"] == []

    def test_an_incharge_of_another_category_cannot_open_it(
        self, client: TestClient, pictured_uploads
    ) -> None:
        student = sign_in(client, "student", "anon-capture-6")
        certificate = unique_certificate("900000106")
        upload(client, student, certificate)
        nomination_id = create(client, student)
        document_id = attach(client, student, nomination_id, certificate)
        act(client, student, nomination_id, "submit")
        act(client, sign_in(client, "committee", "anon-rev-c3"), nomination_id, "approve")

        elsewhere = sign_in(client, "incharge", "anon-incharge-c1", category=OTHER_CATEGORY)
        path = f"/api/nominations/{nomination_id}/captures/{document_id}"
        assert client.get(path, headers=elsewhere).status_code == 404

    def test_acceptance_deletes_the_picture(self, client: TestClient, pictured_uploads) -> None:
        student = sign_in(client, "student", "anon-capture-7")
        certificate = unique_certificate("900000107")
        upload(client, student, certificate)
        nomination_id = create(client, student)
        document_id = attach(client, student, nomination_id, certificate)

        act(client, student, nomination_id, "submit")
        act(client, sign_in(client, "committee", "anon-rev-c4"), nomination_id, "approve")
        incharge = sign_in(client, "incharge", "anon-incharge-c2")
        assert act(client, incharge, nomination_id, "approve").status_code == 200

        path = f"/api/nominations/{nomination_id}/captures/{document_id}"
        assert client.get(path, headers=incharge).status_code == 404
        detail = client.get(f"/api/nominations/{nomination_id}", headers=incharge).json()
        assert detail["issuer_captures"] == []


class TestTheNameTheStudentGave:
    """For a certificate whose name no scan could read: LPU's CodeXtreme certificate."""

    def test_the_stated_name_on_the_page_is_reported(self) -> None:
        picture = a_capture(
            EXAMLY_RECORD,
            issuer_name="Examly",
            name_sought=False,
            names_holder=False,
            marked=False,
            page_text="Certificate of Participation Awarded To Asha Verma 12416912 Verified",
        )
        assert names_the_student(picture, HOLDER)
        assert not names_the_student(picture, "Rahul Mehta")
        assert "the student's own statement" in caption(picture, names_student=True)

    def test_a_page_that_could_repeat_its_address_says_nothing(self) -> None:
        echo = f"{UNSTOP_RECORD}?for=Asha+Verma"
        picture = a_capture(echo, page_text=f"Search results for {HOLDER}")
        assert not names_the_student(picture, HOLDER)

    def test_no_words_kept_means_nothing_to_compare(self) -> None:
        assert not names_the_student(a_capture(page_text=""), HOLDER)

    def test_it_never_confirms_the_certificate(self, browser_on) -> None:
        verification, read = scanned(EXAMLY_RECORD, holder=None)
        result = run(capture_issuer_page(verification, read, FakeRenderer(f"Awarded To {HOLDER}")))
        assert result.outcome is CheckOutcome.ANSWERED
        assert result.tier is VerificationTier.ISSUER_CHECKABLE
        assert result.capture is not None and HOLDER in result.capture.page_text


class TestTheWordsBesideAPicture:
    """The generic tier sentences describe a page nobody opened, found by identifier."""

    @pytest.mark.parametrize("page", [f"{HOLDER} earned a Certificate!", "Round 1 results"])
    def test_no_line_says_nobody_opened_the_page(self, browser_on, page: str) -> None:
        verification, read = scanned(verification_id=None)
        result = run(capture_issuer_page(verification, read, FakeRenderer(page)))
        spoken = " ".join(result.lines()).lower()
        assert "nobody has opened" not in spoken
        assert "for this identifier" not in spoken
        assert "qr code" in result.lines()[0].lower()


class TestAnOlderDatabase:
    def test_a_table_made_before_the_words_were_kept_gains_the_column(self, tmp_path) -> None:
        import sqlite3

        path = tmp_path / "older.sqlite"
        connection = sqlite3.connect(path)
        connection.execute(
            "CREATE TABLE issuer_captures (student_id TEXT NOT NULL, document_id TEXT NOT NULL,"
            " nomination_id TEXT NOT NULL DEFAULT '', issuer TEXT NOT NULL, url TEXT NOT NULL,"
            " final_url TEXT NOT NULL, captured_at TEXT NOT NULL,"
            " name_sought INTEGER NOT NULL DEFAULT 0, names_holder INTEGER NOT NULL DEFAULT 0,"
            " marked INTEGER NOT NULL DEFAULT 0, media_type TEXT NOT NULL, image BLOB NOT NULL,"
            " PRIMARY KEY (student_id, document_id, nomination_id))"
        )
        connection.commit()
        connection.close()

        store = Store(path)
        try:
            store.stage_capture("student-a", "doc", a_capture(page_text="Asha Verma"))
            assert store.staged_capture("student-a", "doc").page_text == "Asha Verma"
        finally:
            store.close()


class TestTheReviewerIsToldAboutTheStatedName:
    def test_the_nomination_reports_the_stated_name_on_the_page(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def unreadable_name(verification, read, earlier=None):
            return replace(
                verification,
                capture=earlier
                or a_capture(
                    EXAMLY_RECORD,
                    issuer_name="Examly",
                    name_sought=False,
                    names_holder=False,
                    marked=False,
                    page_text=f"Lovely Professional University Awarded To {HOLDER} Verified",
                ),
            )

        monkeypatch.setattr(portal, "capture_enabled", lambda: True)
        monkeypatch.setattr(portal, "capture_issuer_page", unreadable_name)

        student = sign_in(client, "student", "anon-capture-8")
        certificate = unique_certificate("900000108")
        upload(client, student, certificate)
        nomination_id = create(
            client, student, identity={"full_name": HOLDER, "registration_number": "12300008"}
        )
        attach(client, student, nomination_id, certificate)

        committee = sign_in(client, "committee", "anon-rev-c5")
        act(client, student, nomination_id, "submit")
        detail = client.get(f"/api/nominations/{nomination_id}", headers=committee).json()
        [described] = detail["issuer_captures"]
        assert described["names_student"] is True
        assert described["names_holder"] is False
        assert "text" not in described and "page_text" not in described
        assert "the student's own statement" in described["caption"]


# ---------------------------------------------------------------------------
# Addresses the certificate does not carry as a QR code
# ---------------------------------------------------------------------------

ORACLE_BADGE = "https://catalog-education.oracle.com/pls/certview/sharebadge?id=AB12CD34EF56"
CREDLY_BADGE = "https://www.credly.com/badges/0b5a1b2c-3d4e-4f60-8a9b-0c1d2e3f4a5b/public_url"
# The words Oracle's badge page carried for the real certificate on 2026-09-17, with
# the holder's name swapped for the test one.
ORACLE_TITLE = "Oracle Data Platform 2025 Certified Foundations Associate"
ORACLE_PAGE = (
    f"This badge was issued to {HOLDER} 27 May 2026 by Oracle {ORACLE_TITLE} Issued by "
    "Oracle Expiration Date: May 27, 2028"
)
MICROSOFT_SHARE = (
    "https://learn.microsoft.com/api/credentials/share/en-us/AshaV-1234/ABCDEF123456"
    "?sharingId=00000000-0000-0000-0000-000000000000"
)


def given(url: str, organization: str | None = "Oracle", **reading):
    """A verification made from a link the student gave for the certificate."""
    read = extraction(organization=organization, **reading)
    return verify_extraction(read, "", given_urls=(url,)), read


class TestLinksHiddenInThePdf:
    def test_a_link_behind_a_click_is_read(self) -> None:
        from src.extraction.links import read_link_annotations
        from tests.pdf_builder import make_pdf_with_link

        pdf = make_pdf_with_link(["Verify this credential"], CREDLY_BADGE)
        assert read_link_annotations(pdf, "pdf") == (CREDLY_BADGE,)

    def test_only_web_addresses_and_only_pdfs(self) -> None:
        from src.extraction.links import read_link_annotations
        from tests.pdf_builder import make_pdf, make_pdf_with_link

        assert read_link_annotations(make_pdf(["no links"]), "pdf") == ()
        assert read_link_annotations(make_pdf_with_link(["x"], "javascript:alert(1)"), "pdf") == ()
        assert read_link_annotations(b"\x89PNG", "png") == ()
        assert read_link_annotations(b"%PDF-1.4 broken", "pdf") == ()


class TestAddressesPrintedOnTheCertificate:
    def test_a_printed_certificate_page_becomes_the_link(self) -> None:
        read = extraction(organization="Credly", holder=HOLDER)
        verification = verify_extraction(read, f"Verify at {CREDLY_BADGE}")
        assert verification.link is not None
        assert verification.link.url == CREDLY_BADGE
        assert verification.link.source is AddressSource.PRINTED
        assert verification.identifier_confirmed

    def test_a_printed_link_names_the_issuer_when_the_text_does_not(self) -> None:
        read = extraction(organization="Illegible Logo Text")
        verification = verify_extraction(read, f"Verify at {CREDLY_BADGE}")
        assert verification.issuer_name == "Credly"

    def test_a_footer_link_to_a_platform_names_nothing(self) -> None:
        """A certificate saying 'hosted on coursera.org' is not a Coursera certificate."""
        read = extraction(organization="Ishaan's Coaching Centre")
        verification = verify_extraction(read, "Powered by https://www.coursera.org/")
        assert verification.link is None

    def test_the_qr_code_still_comes_first(self) -> None:
        read = extraction(organization="Unstop")
        verification = verify_extraction(
            read, "https://unstop.com/certificate-preview/11111111-2222-3333-4444-555555555555",
            qr_urls=(UNSTOP_RECORD,),
        )
        assert verification.link is not None and verification.link.url == UNSTOP_RECORD
        assert verification.link.source is AddressSource.QR_CODE


class TestLinksTheStudentGives:
    @pytest.mark.parametrize(
        ("url", "organization", "issuer"),
        [
            (ORACLE_BADGE, "Oracle", "Oracle"),
            (CREDLY_BADGE, "Oracle", "Oracle"),  # Oracle's older badges are on Credly
            (MICROSOFT_SHARE, "Microsoft", "Microsoft"),
            (MICROSOFT_SHARE, None, "Microsoft"),  # named by the link when the page is not read
            (CREDLY_BADGE, "Amazon Web Services", "Amazon Web Services"),
        ],
    )
    def test_a_certificate_page_link_is_used(self, url, organization, issuer) -> None:
        verification, _ = given(url, organization)
        assert verification.issuer_name == issuer
        assert verification.link is not None and verification.link.url == url
        assert verification.link.source is AddressSource.GIVEN
        assert any("given by the student" in note for note in verification.notes)

    @pytest.mark.parametrize(
        ("url", "organization", "said"),
        [
            ("https://www.oracle.com/education/", "Oracle", "not shaped like"),
            ("https://oracle-badges.example.net/badge/1", "Oracle", "not registered"),
            (ORACLE_BADGE, "Coursera", "the document names Coursera"),
            ("https://my-verify-page.example/asha", None, "not registered"),
            ("not a link at all", "Oracle", "could not be read"),
        ],
    )
    def test_anything_else_is_not_opened_and_says_why(self, url, organization, said) -> None:
        verification, _ = given(url, organization)
        assert verification.link is None or verification.link.url != url
        assert any(said in note for note in verification.notes), verification.notes

    def test_the_issuers_own_address_comes_before_the_students(self) -> None:
        read = extraction(organization="Credly")
        printed = "https://www.credly.com/badges/11111111-2222-3333-4444-555555555555"
        verification = verify_extraction(read, printed, given_urls=(CREDLY_BADGE,))
        assert verification.link is not None and verification.link.url == printed

    def test_it_reaches_the_router_whole(self) -> None:
        verification, read = given(ORACLE_BADGE)
        assert credential_from(verification, read).qr_url == ORACLE_BADGE


class TestTheStageWithAGivenLink:
    def test_a_given_badge_page_naming_the_holder_confirms(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE, title=ORACLE_TITLE)
        renderer = FakeRenderer(ORACLE_PAGE)
        result = run(capture_issuer_page(verification, read, renderer))
        assert renderer.opened == [ORACLE_BADGE]
        assert result.outcome is CheckOutcome.CONFIRMED
        assert result.capture is not None and result.capture.address_source == "given"
        assert "link the student gave" in caption(result.capture)
        assert "link the student gave" in result.lines()[0]

    def test_a_given_link_of_the_wrong_shape_is_never_opened(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE)
        sneaked = replace(
            verification,
            link=IssuerLink(
                url="https://www.oracle.com/search?q=Asha+Verma",
                issuer_name="Oracle",
                source=AddressSource.GIVEN,
            ),
        )
        renderer = FakeRenderer()
        assert run(capture_issuer_page(sneaked, read, renderer)) is sneaked
        assert renderer.opened == []

    def test_a_page_that_could_not_be_opened_says_so(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE)
        broken = FakeRenderer(error="the issuer's page could not be rendered", image=b"")
        result = run(capture_issuer_page(verification, read, broken))
        assert result.capture is None
        assert result.outcome is verification.outcome
        assert any("could not be opened in a browser" in note for note in result.notes)

    def test_nothing_it_says_about_links_is_a_verdict(self) -> None:
        spoken: list[str] = []
        for url, organization in [
            ("https://www.oracle.com/education/", "Oracle"),
            ("https://oracle-badges.example.net/badge/1", "Oracle"),
            (ORACLE_BADGE, "Coursera"),
            ("not a link", None),
            (ORACLE_BADGE, "Oracle"),
        ]:
            verification, _ = given(url, organization)
            spoken.extend(verification.lines())
        spoken.append(caption(a_capture(address_source="given")))
        spoken.append(caption(a_capture(address_source="printed", marked=False)))
        joined = " ".join(spoken).lower()
        for word in FORBIDDEN_VERDICT_WORDS:
            assert word not in joined, word


class TestAGivenLinkOverHttp:
    def test_the_upload_takes_a_link_and_uses_it(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        async def record_it(verification, read, earlier=None):
            seen["link"] = verification.link
            return verification

        monkeypatch.setattr(portal, "capture_enabled", lambda: True)
        monkeypatch.setattr(portal, "capture_issuer_page", record_it)

        student = sign_in(client, "student", "anon-capture-9")
        # A certificate whose issuer the page does not name, so the link names it.
        certificate = make_pdf(
            ["Certificate of Achievement", "Awarded for Cloud Practitioner", "900000109"]
        )
        response = client.post(
            "/api/extract",
            files={"file": ("badge.pdf", certificate, "application/pdf")},
            data={"link": CREDLY_BADGE},
            headers=student,
        )
        assert response.status_code == 200, response.text
        link = seen["link"]
        assert link is not None and link.url == CREDLY_BADGE
        body = response.json()["verification"]
        assert body["link"]["source"] == "given"
        # No picture came back, and the browser route is on: the box stays offered.
        assert body["accepts_link"] is True

    def test_no_box_is_offered_when_the_browser_route_is_off(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-capture-10")
        body = upload(client, student, unique_certificate("900000110"))
        assert body["verification"]["accepts_link"] is False

    def test_no_box_once_a_picture_was_kept(
        self, client: TestClient, pictured_uploads
    ) -> None:
        student = sign_in(client, "student", "anon-capture-11")
        body = upload(client, student, unique_certificate("900000111"))
        assert body["verification"]["accepts_link"] is False

    def test_an_overlong_link_is_refused_at_the_door(self, client: TestClient) -> None:
        student = sign_in(client, "student", "anon-capture-12")
        response = client.post(
            "/api/extract",
            files={"file": ("x.pdf", unique_certificate("900000112"), "application/pdf")},
            data={"link": "https://www.credly.com/badges/" + "a" * 3000},
            headers=student,
        )
        assert response.status_code == 422


class TestTheSourceIsKept:
    def test_a_stored_picture_remembers_where_it_was_opened(self, tmp_path) -> None:
        store = Store(tmp_path / "source.sqlite")
        try:
            store.stage_capture("student-a", "doc", a_capture(address_source="given"))
            assert store.staged_capture("student-a", "doc").address_source == "given"
        finally:
            store.close()


class TestAGivenLinkMustBeThisCertificate:
    """One person can hold several credentials from one issuer.

    A badge link the student pastes proves the page is theirs by its name. It proves
    the page is about this certificate only when the certificate's title or its
    identifier is on it too - otherwise any of their Oracle badges would confirm any
    Oracle certificate.
    """

    def test_the_title_on_the_page_ties_it(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE, title=ORACLE_TITLE)
        result = run(capture_issuer_page(verification, read, FakeRenderer(ORACLE_PAGE)))
        assert result.outcome is CheckOutcome.CONFIRMED

    def test_another_credential_of_the_same_person_confirms_nothing(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE, title=ORACLE_TITLE)
        other = f"Issued to {HOLDER} by Oracle: OCI 2025 Certified AI Foundations Associate"
        result = run(capture_issuer_page(verification, read, FakeRenderer(other)))
        assert result.outcome is CheckOutcome.ANSWERED
        assert result.asks_for_a_person
        assert "another credential" in result.outcome_detail
        assert result.capture is not None and result.capture.names_holder  # still pictured

    def test_another_year_of_the_same_title_confirms_nothing(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE, title=ORACLE_TITLE)
        last_year = ORACLE_PAGE.replace("2025", "2024")
        result = run(capture_issuer_page(verification, read, FakeRenderer(last_year)))
        assert result.outcome is CheckOutcome.ANSWERED

    def test_the_identifier_on_the_page_ties_it(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE, verification_id="323475231OCI25DCFA")
        page = f"{HOLDER} Certification number 3234 7523 1OCI 25DCFA"
        result = run(capture_issuer_page(verification, read, FakeRenderer(page)))
        assert result.outcome is CheckOutcome.CONFIRMED

    def test_nothing_read_to_tie_it_with_goes_to_a_person(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE)
        result = run(capture_issuer_page(verification, read, FakeRenderer(ORACLE_PAGE)))
        assert result.outcome is CheckOutcome.ANSWERED
        assert "no title or certificate ID" in result.outcome_detail

    def test_a_qr_code_on_the_certificate_needs_no_title(self, browser_on) -> None:
        """The code is part of the certificate the issuer printed; the rule is for pasted links."""
        verification, read = scanned()
        result = run(capture_issuer_page(verification, read, FakeRenderer()))
        assert result.outcome is CheckOutcome.CONFIRMED

    @pytest.mark.parametrize(
        ("page", "title", "expected"),
        [
            (ORACLE_PAGE, ORACLE_TITLE, True),
            (ORACLE_PAGE.upper(), ORACLE_TITLE, True),
            (ORACLE_PAGE, f"Certificate of {ORACLE_TITLE}", True),  # generic words at the edge
            (ORACLE_PAGE.replace("Foundations ", ""), ORACLE_TITLE, False),  # a word missing
            (  # every word present, but a different credential
                f"{HOLDER} Oracle Cloud Infrastructure 2025 Certified AI Foundations Associate",
                "Oracle Cloud Infrastructure 2025 Certified Foundations Associate",
                False,
            ),
            (ORACLE_PAGE, "Oracle", False),  # one word says nothing
            (ORACLE_PAGE, "", False),
        ],
    )
    def test_title_matching(self, page: str, title: str, expected: bool) -> None:
        from src.verification.capture import title_on_page

        assert title_on_page(page, title) is expected

    def test_the_words_stay_on_the_right_side_of_rule_two(self) -> None:
        from src.verification.capture import unties_from_the_certificate

        spoken = " ".join(
            [
                unties_from_the_certificate("page", "", ""),
                unties_from_the_certificate("page", ORACLE_TITLE, "ABC123456"),
            ]
        ).lower()
        for word in FORBIDDEN_VERDICT_WORDS:
            assert word not in spoken, word


class TestTheStatedNameAndAPastedLink:
    def test_a_pasted_badge_never_carries_the_stated_name_chip(self) -> None:
        """Every badge a person holds carries their name; only the title ties one to this."""
        picture = a_capture(
            ORACLE_BADGE,
            issuer_name="Oracle",
            name_sought=False,
            names_holder=False,
            marked=False,
            page_text=ORACLE_PAGE,
            address_source="given",
        )
        assert not names_the_student(picture, HOLDER)

    def test_a_confirmed_pasted_link_says_what_matched(self, browser_on) -> None:
        verification, read = given(ORACLE_BADGE, title=ORACLE_TITLE)
        result = run(capture_issuer_page(verification, read, FakeRenderer(ORACLE_PAGE)))
        assert result.outcome_detail == (
            "That page carries the name and the title printed on the certificate."
        )
