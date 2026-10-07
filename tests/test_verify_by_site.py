"""Verifying on the site a certificate names: find the box, press the tab, type the number.

The author's ask, 7 October 2026: understand the certificate, find how it verifies,
open the site, work out where the number goes, type it in and read the answer - or,
where the site wants a login, say so for the Standing Committee. The case behind it
is a Pickl.ai datathon certificate: its address is printed as text ("Verify at
https://www.pickl.ai/verify-certificate"), with no QR code; the page is built in a
JavaScript framework, with no form and no id or name on its boxes; it opens on
"Verify with Email" and shows its certificate number box only after "Verify with
Certificate Number" is pressed; and it answers on the same page after "Verifying...".

Nothing here opens a browser or a socket: the portal is held in memory, as in
``tests/test_discovery.py``. The live run against Pickl.ai is recorded in the
build notes, not repeated in the suite.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from src.discovery import store, use
from src.discovery.graph import build_graph, initial_state, route_entry
from src.discovery.page import PageRead, RunRead
from src.discovery.recipe import DiscoveredRecipe
from src.discovery.synthesize import RuleSynthesizer, has_identifier_field, rule_recipe
from src.discovery.use import (
    check_with_approved_recipe,
    document_portal,
    issuer_for,
    verify_by_discovery,
    with_discovered_picture,
)
from src.extraction.pipeline import read_generic
from src.extraction.schema import ExtractedField, Extraction, ExtractionRoute
from src.verification.capture import APPROVED_PORTAL, CANDIDATE_PORTAL
from src.verification.schema import (
    FORBIDDEN_VERDICT_WORDS,
    CheckOutcome,
    DocumentVerification,
    PageCapture,
    VerificationTier,
)
from src.workflow.store import get_store

PORTAL = "https://www.verify-example.org/verify-certificate"
HOLDER = "Asha Verma"
REAL_ID = "LPUAIQD24092026015"
TAB = 'button:has-text("Verify with Certificate Number")'

# The page as it opens: the email way in, the tab to the number box, no form.
OPENING_HTML = """<html><body><main>
<h1>Verify Certificate</h1>
<div><button type="submit" class="tab">Verify with Email</button>
<button type="submit" class="tab">Verify with Certificate Number</button></div>
<input type="email" placeholder="Enter your registered email">
<button type="submit" class="go">Verify Certificate</button>
</main></body></html>"""

# The same page once the tab is pressed.
NUMBER_HTML = OPENING_HTML.replace(
    '<input type="email" placeholder="Enter your registered email">',
    '<input type="text" placeholder="Enter certificate verification number">',
)


class TabbedPortal:
    """A portal held in memory that needs its tab pressed, as the real browser reports it."""

    def __init__(self, records: dict[str, str] | None = None, login: bool = False) -> None:
        self.records = {REAL_ID: HOLDER} if records is None else records
        self.login = login
        self.runs: list[tuple[str, str]] = []

    async def read(self, url: str) -> PageRead:
        if self.login:
            return PageRead(
                final_url=url,
                html='<form><input name="user"><input type="password" name="pw"></form>',
                is_login_gated=True,
            )
        return PageRead(final_url=url, html=NUMBER_HTML, revealed_by=TAB)

    async def run(
        self,
        recipe: DiscoveredRecipe,
        certificate_id: str,
        candidate_name: str,
        secondary_value: str = "",
    ) -> RunRead:
        self.runs.append((recipe.reveal_selector, certificate_id))
        holder = self.records.get(certificate_id)
        text = (
            f"Candidate Name {holder} Course Name AgentIQ DATATHON Certificate ID {certificate_id}"
            if holder
            else "Your certificate could not be found with the provided details."
        )
        return RunRead(final_url=recipe.portal_url, text=text, screenshot_bytes=b"jpeg")


def site(name: str) -> str:
    """A verification page on a site of its own: the store is shared by the whole session."""
    return f"https://www.{name}.org/verify-certificate"


def public(host: str) -> list[str]:
    """DNS that puts every name on a public address."""
    return ["93.184.216.34"]


def run_agent(portal: TabbedPortal, *, printed: str | None = PORTAL, issuer: str = "x") -> dict:
    """One run of the agent from an address printed on the certificate."""
    graph = build_graph(search=None, browser=portal, synthesizer=RuleSynthesizer(), resolver=public)
    state = initial_state(issuer, REAL_ID, HOLDER, None, printed)
    return asyncio.run(graph.ainvoke(state))


def certificate(organization: str = "") -> tuple[DocumentVerification, Extraction]:
    """A certificate whose issuer the registry does not know, as Stage A read it."""
    extraction = Extraction(
        document_id="7a1b",
        route=ExtractionRoute.TEXT_LAYER,
        fields=(
            ExtractedField(name="organization", value=organization or None, confidence=0.9),
            ExtractedField(name="verification_id", value=REAL_ID, confidence=0.9),
            ExtractedField(name="holder_name", value=HOLDER, confidence=0.9),
        ),
    )
    return DocumentVerification(
        document_id="7a1b", tier=VerificationTier.CROSS_DOCUMENT
    ), extraction


class TestTheCertificatesOwnAddress:
    def test_an_address_printed_to_verify_at_is_found(self) -> None:
        text = f"Certificate Number - {REAL_ID}\nVerify at {PORTAL} Naveen Jain"
        assert document_portal(text) == (PORTAL, "printed")

    def test_a_qr_address_comes_first(self) -> None:
        assert document_portal(f"Verify at {PORTAL}", ("https://qr.example.org/r/1",)) == (
            "https://qr.example.org/r/1",
            "qr",
        )

    def test_an_address_that_is_not_for_verifying_is_left_alone(self) -> None:
        assert document_portal("Learn more at https://www.example.org/courses/python") == ("", "")
        assert document_portal("Visit http://verify.example.org/check") == ("", "")

    def test_the_site_names_the_issuer_when_the_page_does_not(self) -> None:
        _, extraction = certificate()
        assert issuer_for(extraction, PORTAL) == "verify-example.org"
        _, named = certificate("TransOrg Analytics")
        assert issuer_for(named, PORTAL) == "TransOrg Analytics"

    def test_a_number_after_a_dash_is_read(self) -> None:
        found = read_generic(f"Certificate Number - {REAL_ID}\n24th Sep, 2026")
        assert found["verification_id"][0] == REAL_ID


class TestTheTabbedPage:
    def test_the_opening_page_shows_no_number_box(self) -> None:
        assert not has_identifier_field(OPENING_HTML)
        assert has_identifier_field(NUMBER_HTML)

    def test_the_box_the_tab_and_the_button_are_read(self) -> None:
        recipe = rule_recipe(NUMBER_HTML, PORTAL, TAB)
        assert recipe is not None
        assert recipe.input_selector == 'input[placeholder="Enter certificate verification number"]'
        assert recipe.reveal_selector == TAB
        # The first button after the box, not the "Verify with Email" tab before it.
        assert recipe.submit_selector == 'button:has-text("Verify Certificate")'

    def test_a_placeholder_carrying_markup_is_never_quoted(self) -> None:
        planted = NUMBER_HTML.replace(
            "Enter certificate verification number", "certificate number&quot;] , script[x=&quot;"
        )
        assert rule_recipe(planted, PORTAL) is None


class TestTheAgentFromAPrintedAddress:
    def test_the_printed_address_is_read_without_a_search(self) -> None:
        assert route_entry(initial_state("x", printed_url=PORTAL)) == "inspect_dom"
        final = run_agent(TabbedPortal())
        assert final["source"] == "printed"
        assert final["reveal_selector"] == TAB

    def test_the_real_number_goes_to_the_site_the_certificate_names(self) -> None:
        """Its domain carries no issuer name; the certificate pointing there is enough."""
        portal = TabbedPortal()
        final = run_agent(portal, issuer="TransOrg Analytics")
        assert final["sandbox_success"] is True
        assert [number for _, number in portal.runs][-1] == REAL_ID
        assert all(reveal == TAB for reveal, _ in portal.runs)

    def test_a_site_behind_a_login_is_said_to_be_one(self) -> None:
        final = run_agent(TabbedPortal(login=True))
        assert final["is_login_gated"] is True


class TestUsedForTheCertificate:
    def test_a_passed_run_checks_the_next_certificate_from_that_site(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        run_agent(TabbedPortal(), printed=site("passed-run"))
        verification, extraction = certificate()
        out = asyncio.run(
            check_with_approved_recipe(
                verification, extraction, TabbedPortal(), portal=site("passed-run")
            )
        )
        assert out.outcome is CheckOutcome.CONFIRMED
        assert out.capture is not None and out.capture.address_source == CANDIDATE_PORTAL
        assert "has not approved" in out.tier_detail
        spoken = " ".join(out.lines()).lower()
        assert not any(word in spoken for word in FORBIDDEN_VERDICT_WORDS)

    def test_without_the_certificate_s_address_a_candidate_confirms_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        run_agent(TabbedPortal(), printed=site("no-address"))
        verification, extraction = certificate()
        out = asyncio.run(check_with_approved_recipe(verification, extraction, TabbedPortal()))
        assert out == verification

    def test_a_login_wall_is_told_to_the_committee(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        run_agent(TabbedPortal(login=True), printed=site("walled"))
        verification, extraction = certificate()
        out = asyncio.run(
            check_with_approved_recipe(
                verification, extraction, TabbedPortal(), portal=site("walled")
            )
        )
        assert out.outcome is CheckOutcome.NOT_ATTEMPTED
        assert "asks for a login" in out.outcome_detail
        assert "Standing Committee" in out.outcome_detail

    def test_a_search_found_candidate_is_never_used_on_its_own(self) -> None:
        run_agent(TabbedPortal(), printed=site("searched"))
        with store._connection() as connection:
            connection.execute(
                "UPDATE discovered_recipes SET source = 'search' WHERE portal_domain = ?",
                ("searched.org",),
            )
        assert store.usable_for_portal("searched.org") is None


def picture(source: str = CANDIDATE_PORTAL, names: bool = True) -> PageCapture:
    """A picture of the issuer's answer, as a discovery run keeps one."""
    return PageCapture(
        url=PORTAL,
        final_url=PORTAL,
        issuer_name="verify-example.org",
        captured_at=datetime.now(UTC).isoformat(timespec="seconds"),
        image=b"jpeg",
        name_sought=True,
        names_holder=names,
        marked=False,
        media_type="image/jpeg",
        page_text="",
        address_source=source,
    )


class TestThePictureJoinsTheCertificate:
    def test_a_run_s_picture_confirms_the_certificate_it_was_for(self) -> None:
        verification, extraction = certificate()
        out = with_discovered_picture(verification, extraction, picture())
        assert out.outcome is CheckOutcome.CONFIRMED
        assert out.capture is not None and out.link is not None
        assert out.identifier == REAL_ID

    def test_a_picture_without_the_name_only_answers(self) -> None:
        verification, extraction = certificate()
        out = with_discovered_picture(verification, extraction, picture(names=False))
        assert out.outcome is CheckOutcome.ANSWERED

    def test_a_picture_from_another_route_is_left_to_it(self) -> None:
        verification, extraction = certificate()
        assert with_discovered_picture(verification, extraction, picture("qr_code")) == verification

    def test_a_denial_stands(self) -> None:
        verification, extraction = certificate()
        denied = DocumentVerification(
            document_id="7a1b", tier=VerificationTier.CROSS_DOCUMENT, outcome=CheckOutcome.NO_RECORD
        )
        assert with_discovered_picture(denied, extraction, picture()) == denied


class TestVerifyWaits:
    def test_verify_returns_with_the_answer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def run_now(*args, **kwargs):
            get_store().stage_capture(kwargs["student_id"], kwargs["document_id"], picture())
            return {"status": "candidate", "sandbox_success": True}

        monkeypatch.setattr(use, "discover_for_document", run_now)
        verification, extraction = certificate()
        out = asyncio.run(
            verify_by_discovery(
                verification, extraction, portal=PORTAL, source="printed", student_id="anon-waits"
            )
        )
        assert out.outcome is CheckOutcome.CONFIRMED

    def test_verify_says_when_the_site_wants_a_login(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def walled(*args, **kwargs):
            return {"status": "needs_person", "is_login_gated": True}

        monkeypatch.setattr(use, "discover_for_document", walled)
        verification, extraction = certificate()
        out = asyncio.run(
            verify_by_discovery(
                verification, extraction, portal=PORTAL, source="printed", student_id="anon-walled"
            )
        )
        assert out.outcome is CheckOutcome.NOT_ATTEMPTED

    def test_verify_says_why_when_no_run_could_start(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def refused(*args, **kwargs):
            return None

        monkeypatch.setattr(use, "discover_for_document", refused)
        verification, extraction = certificate()
        out = asyncio.run(
            verify_by_discovery(
                verification, extraction, portal=PORTAL, source="printed", student_id="anon-refused"
            )
        )
        assert out.outcome is verification.outcome
        assert any("Press Verify again" in note for note in out.notes)

    def test_an_approved_method_wins_over_a_candidate(self) -> None:
        run_agent(TabbedPortal(), printed=site("approved-first"))
        final = run_agent(TabbedPortal(), printed=site("approved-first"))
        store.review(final["recipe_id"], approve=True, reviewer="team-01", reason="theirs")
        chosen = store.usable_for_portal("approved-first.org")
        assert chosen is not None and chosen.status is store.RecipeStatus.APPROVED
        assert APPROVED_PORTAL != CANDIDATE_PORTAL


# ------------------------------------------------- the system's own search
# Saylor Academy, 7 October 2026: the search's first page was a help article about
# verifying, with no box on it; the form was further down the results. The real
# number then came back "This certificate is valid" under another person's name.

HELP_ARTICLE = "https://support.example-academy.org/articles/verify-your-certificate"
FORM_PAGE = "https://learn.example-academy.org/admin/tool/certificate/index.php"
CODE_FORM_HTML = """<html><body><form action="index.php" method="post">
<label for="id_code">Code</label><input type="text" name="code" id="id_code">
<input type="submit" name="verify" id="id_verify" value="Verify"></form></body></html>"""


class SearchedPortal(TabbedPortal):
    """Search results held in memory: an article without a box, then the real form."""

    def __init__(self, records: dict[str, str] | None = None) -> None:
        super().__init__(records)
        self.read_urls: list[str] = []

    async def read(self, url: str) -> PageRead:
        self.read_urls.append(url)
        if url == HELP_ARTICLE:
            return PageRead(
                final_url=url, html="<article><h1>Verify your certificate</h1></article>"
            )
        return PageRead(final_url=url, html=CODE_FORM_HTML)


class FakeSearch:
    def search(self, query: str) -> list:
        from src.discovery.search import SearchHit

        return [
            SearchHit("Verify your certificate - Example Academy", HELP_ARTICLE),
            SearchHit("Verify certificates", FORM_PAGE + "?trk=profile"),
            SearchHit("Verify certificates", FORM_PAGE),
        ]


def search_agent(portal: SearchedPortal) -> dict:
    """One run that starts from the issuer's name alone, as the system's search does."""
    graph = build_graph(
        search=FakeSearch(), browser=portal, synthesizer=RuleSynthesizer(), resolver=public
    )
    return asyncio.run(graph.ainvoke(initial_state("Example Academy", REAL_ID, HOLDER)))


class TestTheSystemsOwnSearch:
    def test_a_page_without_a_box_sends_it_to_the_next_result(self) -> None:
        portal = SearchedPortal()
        final = search_agent(portal)
        assert portal.read_urls[0] == HELP_ARTICLE
        assert final["portal_url"].startswith(FORM_PAGE)
        assert final["sandbox_success"] is True

    def test_the_same_page_with_a_tracking_parameter_is_read_once(self) -> None:
        portal = SearchedPortal()
        search_agent(portal)
        pages = [url.split("?", 1)[0] for url in portal.read_urls]
        assert len(pages) == len(set(pages))

    def test_a_box_called_only_code_is_a_box_for_the_number(self) -> None:
        assert has_identifier_field(CODE_FORM_HTML)
        assert not has_identifier_field('<input type="text" name="full_name">')
        assert not has_identifier_field('<input type="email" name="email">')


class TestAnAnswerUnderAnotherName:
    def test_the_issuer_s_answer_is_kept_when_the_name_is_not_on_it(self) -> None:
        final = {
            "sandbox_success": False,
            "control_result": {"error": "", "on_portal_domain": True, "text_sha256": "a"},
            "positive_result": {"error": "", "on_portal_domain": True, "text_sha256": "b"},
        }
        assert use._answered_for_it(final)

    def test_the_control_s_page_or_a_failed_run_is_never_kept(self) -> None:
        same = {
            "control_result": {"text_sha256": "a"},
            "positive_result": {"error": "", "on_portal_domain": True, "text_sha256": "a"},
        }
        failed = {"positive_result": {"error": "no answer", "on_portal_domain": False}}
        assert not use._answered_for_it(same)
        assert not use._answered_for_it(failed)

    def test_it_is_said_as_an_answer_without_the_name(self) -> None:
        verification, extraction = certificate()
        out = with_discovered_picture(verification, extraction, picture(names=False))
        assert out.outcome is CheckOutcome.ANSWERED
        assert "name printed on the certificate is not on its answer" in out.outcome_detail
        assert out.asks_for_a_person is True
        spoken = " ".join(out.lines()).lower()
        assert not any(word in spoken for word in FORBIDDEN_VERDICT_WORDS)

    def test_the_picture_is_staged_for_the_committee(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def answered(*args, **kwargs):
            return {
                "status": "needs_person",
                "sandbox_success": False,
                "portal_url": FORM_PAGE,
                "control_result": {"error": "", "on_portal_domain": True, "text_sha256": "a"},
                "positive_result": {"error": "", "on_portal_domain": True, "text_sha256": "b"},
                "result_screenshot": b"issuer-answer",
                "notes": [],
            }

        monkeypatch.setattr("src.discovery.graph.discover", answered)
        asyncio.run(
            use.discover_for_document(
                "Example Academy", REAL_ID, HOLDER, student_id="anon-other", document_id="7a1b"
            )
        )
        kept = get_store().staged_capture("anon-other", "7a1b")
        assert kept is not None and kept.image == b"issuer-answer"
        assert kept.names_holder is False


# ------------------------------------------------ the issuer's own scanner
# Infosys Springboard's page has no box: "To verify, scan the QR code at
# https://verify.onwingspan.com". Proven live on 7 October 2026: the altered
# record read as nothing, the certificate's own record showed the holder's name.

SCANNER_HTML = """<html><body><h1>Verify certificate</h1>
<button type="button" class="custom-button"><span>Scan QR code</span><img src="qr.svg"></button>
</body></html>"""
RECORD = (
    b'{"credentialSubject":{"name":"Asha Verma"},'
    b'"id":"urn:uuid:3f9a1c2e5b","proof":"z5T8kq9LmN2pQ7rS4tU6vWx"}'
)


class Scanner(TabbedPortal):
    """An issuer's scanner page held in memory: it knows one record, byte for byte."""

    def __init__(self, echo: bool = False) -> None:
        super().__init__()
        self.echo = echo
        self.shown: list[bytes] = []

    async def read(self, url: str) -> PageRead:
        return PageRead(final_url=url, html=SCANNER_HTML)

    async def run(
        self,
        recipe: DiscoveredRecipe,
        certificate_id: str,
        candidate_name: str,
        secondary_value: str = "",
        qr_payload: bytes = b"",
    ) -> RunRead:
        self.shown.append(qr_payload)
        if qr_payload == RECORD:
            text = f"Certificate Successfully Verified Issued To {HOLDER}"
        elif self.echo:
            text = f"Could not verify the certificate of {HOLDER}"
        else:
            text = "This certificate could not be verified."
        return RunRead(final_url=recipe.portal_url, text=text, screenshot_bytes=b"jpeg")


def scan_agent(portal: Scanner, record: bytes = RECORD) -> dict:
    """One run from the scanner address a certificate printed, with its QR record."""
    graph = build_graph(search=None, browser=portal, synthesizer=RuleSynthesizer(), resolver=public)
    state = initial_state("Example Skills", "", HOLDER, None, site("scanner-portal"), record)
    return asyncio.run(graph.ainvoke(state))


class TestTheIssuersScanner:
    def test_a_page_with_only_a_scan_button_is_a_scan_method(self) -> None:
        from src.discovery.synthesize import has_scan_control

        recipe = rule_recipe(SCANNER_HTML, site("scanner-portal"))
        assert recipe is not None and recipe.kind.value == "scan"
        assert recipe.scan_selector == 'button:has-text("Scan QR code")'
        assert has_scan_control(SCANNER_HTML) and not has_identifier_field(SCANNER_HTML)

    def test_the_control_record_keeps_the_words_and_changes_the_codes(self) -> None:
        from src.discovery.sandbox import control_record

        control = control_record(RECORD)
        assert len(control) == len(RECORD) and control != RECORD
        assert b"Asha Verma" in control and b"credentialSubject" in control
        assert control_record(b"no codes here") == b""

    def test_the_scanner_is_shown_the_control_first_then_the_record(self) -> None:
        portal = Scanner()
        final = scan_agent(portal)
        assert final["sandbox_success"] is True
        assert portal.shown[0] != RECORD and portal.shown[-1] == RECORD

    def test_a_scanner_that_shows_the_name_on_any_record_is_not_trusted(self) -> None:
        final = scan_agent(Scanner(echo=True))
        assert final["sandbox_success"] is False
        assert any("repeats what it is given" in note for note in final["notes"])

    def test_a_certificate_without_a_record_cannot_test_a_scanner(self) -> None:
        final = scan_agent(Scanner(), record=b"")
        assert final["sandbox_success"] is False


class TestSavedForTheNextCertificate:
    def test_a_searched_method_checks_the_next_certificate_of_that_issuer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        search_agent(SearchedPortal())  # "Example Academy", found by search, sandbox passed
        verification, extraction = certificate("Example Academy")
        out = asyncio.run(check_with_approved_recipe(verification, extraction, SearchedPortal()))
        assert out.outcome is CheckOutcome.CONFIRMED
        assert out.capture is not None and out.capture.address_source == CANDIDATE_PORTAL

    def test_verify_searches_when_the_certificate_names_no_site(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_DISCOVERY", "1")
        verification, extraction = certificate("Unsearched Issuer")
        assert use.verify_can_discover(verification, extraction, "")
        search_agent(SearchedPortal())
        _, known = certificate("Example Academy")
        assert not use.verify_can_discover(verification, known, "")


# ------------------------------------------- the name outlined, and why not
# His ask, 7 October 2026: "its opened but not marked my name like circling or
# squaring" - the registered issuers' pictures outline the holder's name; the
# agent's did not.


class OutliningPortal(TabbedPortal):
    """A portal held in memory whose browser can outline a name, as the real one does."""

    def __init__(self) -> None:
        super().__init__()
        self.marks: list[str] = []

    async def run(
        self,
        recipe: DiscoveredRecipe,
        certificate_id: str,
        candidate_name: str,
        secondary_value: str = "",
        mark_name: str = "",
    ) -> RunRead:
        self.marks.append(mark_name)
        read = await super().run(recipe, certificate_id, candidate_name, secondary_value)
        return RunRead(
            final_url=read.final_url,
            text=read.text,
            screenshot_bytes=read.screenshot_bytes,
            marked=bool(mark_name) and mark_name in read.text,
        )


class TestTheNameIsOutlined:
    def test_only_the_real_run_s_answer_is_outlined(self) -> None:
        portal = OutliningPortal()
        final = run_agent(portal, printed=site("outlined"))
        assert portal.marks == ["", HOLDER]
        assert final["result_marked"] is True

    def test_the_kept_picture_says_its_outline_is_ours(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def outlined(*args, **kwargs):
            return {
                "status": "candidate",
                "sandbox_success": True,
                "result_marked": True,
                "result_screenshot": b"marked-answer",
                "portal_url": PORTAL,
                "notes": [],
            }

        monkeypatch.setattr("src.discovery.graph.discover", outlined)
        asyncio.run(
            use.discover_for_document(
                "Example Skills", REAL_ID, HOLDER, student_id="anon-marked", document_id="7a1b"
            )
        )
        kept = get_store().staged_capture("anon-marked", "7a1b")
        assert kept is not None and kept.marked is True


class TestWhyACheckDidNotRun:
    def test_a_site_that_would_not_load_is_said_and_not_recorded(self) -> None:
        class Down(TabbedPortal):
            async def read(self, url: str) -> PageRead:
                return PageRead(final_url=url, html="", error="the portal could not be loaded")

        final = run_agent(Down(), printed=site("down"), issuer="Down Skills")
        assert final["unreachable"] is True
        assert not store.recently_tried("Down Skills", "2000-01-01T00:00:00+00:00")
        assert "network" in use._why_not_checked(final)

    def test_a_spent_daily_budget_is_said_as_that(self) -> None:
        said = use._why_not_checked(
            {"status": "refused", "refused": "this student's discovery budget of 3 a day is spent"}
        )
        assert "tomorrow" in said
