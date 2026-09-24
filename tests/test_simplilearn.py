"""The Simplilearn recipe: controls first, rendered pages only, no verdicts.

The renderer is a fake Accredible held in memory, so nothing opens a browser or a
socket. It renders a credential page for known ids, Accredible's not-found message
for everything else - or, when told to, repeats whatever name it is given, which is
the portal the control run exists to catch.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from src.extraction.schema import DocumentType, ExtractedField, Extraction, ExtractionRoute
from src.verification import simplilearn
from src.verification.schema import (
    FORBIDDEN_VERDICT_WORDS,
    CheckOutcome,
    DocumentVerification,
    VerificationTier,
)
from src.verification.simplilearn import (
    DUMMY_ID,
    RenderedPage,
    check_simplilearn,
    verify_simplilearn,
)

HOLDER = "Asha Verma"
REAL_ID = "58213317"
NOT_FOUND_PAGE = (
    "Skip to main content Oops! We can’t seem to find what you’re looking for. "
    "Retrieve your credential"
)


class FakeAccredible:
    """Credential pages in memory. ``echo`` repeats the name for every id."""

    def __init__(self, records=None, echo=False, broken=False, final_domain="www.credential.net"):
        self.records = {REAL_ID: (HOLDER, "Simplilearn")} if records is None else records
        self.echo = echo
        self.broken = broken
        self.final_domain = final_domain
        self.rendered: list[str] = []

    async def render(self, url: str) -> RenderedPage:
        self.rendered.append(url)
        if self.broken:
            return RenderedPage(url, "", "", error="the credential page could not be rendered")
        credential_id = url.rsplit("/", 1)[-1]
        final = f"https://{self.final_domain}/{credential_id}"
        if self.echo:
            return RenderedPage(url, final, f"Credential awarded to {HOLDER} - Simplilearn")
        if credential_id in self.records:
            holder, issuer = self.records[credential_id]
            text = (
                f"{holder} Post Graduate Program in Data Science "
                f"Issued by {issuer} Credential ID {credential_id}"
            )
            return RenderedPage(url, final, text)
        return RenderedPage(url, final, NOT_FOUND_PAGE)


@pytest.fixture(autouse=True)
def fresh_controls():
    simplilearn.reset_controls()
    yield
    simplilearn.reset_controls()


def run(coroutine):
    return asyncio.run(coroutine)


class TestTheCheck:
    def test_a_credential_naming_the_holder_and_simplilearn_is_confirmed(self) -> None:
        portal = FakeAccredible()
        result = run(verify_simplilearn(REAL_ID, HOLDER, portal))
        assert result["status"] == "ISSUER_CONFIRMED"
        assert portal.rendered[0].endswith(DUMMY_ID)  # the fixed dummy runs first
        assert len(portal.rendered) == 3  # two controls, then the real id

    def test_an_echoing_portal_is_rejected_before_the_real_id_is_sent(self) -> None:
        portal = FakeAccredible(echo=True)
        result = run(verify_simplilearn(REAL_ID, HOLDER, portal))
        assert result["status"] == "ECHO_PORTAL_REJECTED"
        assert not any(url.endswith(REAL_ID) for url in portal.rendered)

    def test_accredible_s_not_found_page_is_not_found_and_never_a_denial(self) -> None:
        result = run(verify_simplilearn("99887766", HOLDER, FakeAccredible()))
        assert result["status"] == "NOT_FOUND"
        assert result["details"]["template_confirmed"] is False
        assert "not a finding against the document" in result["details"]["reason"]

    def test_a_status_200_page_without_a_credential_confirms_nothing(self) -> None:
        """The trap: Accredible serves the same 200 shell for any id."""

        class Shell(FakeAccredible):
            async def render(self, url: str) -> RenderedPage:
                if url.endswith(REAL_ID):
                    return RenderedPage(
                        url, url, "Accredible - Certificates, Badges and Blockchain"
                    )
                return await super().render(url)

        result = run(verify_simplilearn(REAL_ID, HOLDER, Shell()))
        assert result["status"] == "UNREACHABLE"

    def test_a_credential_from_another_issuer_is_an_inconsistency(self) -> None:
        portal = FakeAccredible(records={REAL_ID: (HOLDER, "Another Academy")})
        assert (
            run(verify_simplilearn(REAL_ID, HOLDER, portal))["status"] == "INCONSISTENCY_DETECTED"
        )

    def test_a_credential_naming_someone_else_is_an_inconsistency(self) -> None:
        portal = FakeAccredible(records={REAL_ID: ("Rohan Mehta", "Simplilearn")})
        assert (
            run(verify_simplilearn(REAL_ID, HOLDER, portal))["status"] == "INCONSISTENCY_DETECTED"
        )

    def test_a_page_that_cannot_be_rendered_says_nothing_about_the_document(self) -> None:
        result = run(verify_simplilearn(REAL_ID, HOLDER, FakeAccredible(broken=True)))
        assert result["status"] == "UNREACHABLE"

    def test_a_page_that_ends_off_accredible_is_not_read(self) -> None:
        result = run(
            verify_simplilearn(REAL_ID, HOLDER, FakeAccredible(final_domain="collect.example.net"))
        )
        assert result["status"] == "UNREACHABLE"

    def test_a_control_without_the_not_found_message_stops_the_check(self) -> None:
        class Changed(FakeAccredible):
            async def render(self, url: str) -> RenderedPage:
                return RenderedPage(url, url, "A brand new page design")

        portal = Changed()
        result = run(verify_simplilearn(REAL_ID, HOLDER, portal))
        assert result["status"] == "UNREACHABLE"
        assert not any(url.endswith(REAL_ID) for url in portal.rendered)

    def test_passed_controls_are_reused_rather_than_rendered_every_time(self) -> None:
        portal = FakeAccredible()
        run(verify_simplilearn(REAL_ID, HOLDER, portal))
        run(verify_simplilearn(REAL_ID, HOLDER, portal))
        assert len(portal.rendered) == 4  # controls once, the real id twice


class TestInputs:
    @pytest.mark.parametrize("bad", ["../admin", "id?x=1", "a/b", "", "x"])
    def test_an_identifier_that_could_steer_the_address_is_refused(self, bad: str) -> None:
        with pytest.raises(ValueError):
            run(verify_simplilearn(bad, HOLDER, FakeAccredible()))

    def test_every_address_is_on_accredible(self) -> None:
        portal = FakeAccredible()
        run(verify_simplilearn(REAL_ID, HOLDER, portal))
        assert all(url.startswith("https://www.credential.net/") for url in portal.rendered)


class TestWording:
    def test_no_result_carries_a_verdict_word_or_the_holder_s_name(self) -> None:
        portals = [
            FakeAccredible(),
            FakeAccredible(echo=True),
            FakeAccredible(records={}),
            FakeAccredible(records={REAL_ID: ("Rohan Mehta", "Simplilearn")}),
            FakeAccredible(broken=True),
        ]
        for portal in portals:
            simplilearn.reset_controls()
            result = run(verify_simplilearn(REAL_ID, HOLDER, portal))
            spoken = str(result).lower()
            assert not any(word in spoken for word in FORBIDDEN_VERDICT_WORDS), result["status"]
            assert "asha" not in spoken


def _simplilearn_certificate(organisation: str = "Simplilearn") -> Extraction:
    return Extraction(
        document_id="7e2a",
        route=ExtractionRoute.REGISTRY,
        fields=(
            ExtractedField(name="organization", value=organisation, confidence=0.95),
            ExtractedField(name="verification_id", value=REAL_ID, confidence=0.95),
            ExtractedField(name="holder_name", value=HOLDER, confidence=0.95),
        ),
    )


def _unchecked() -> DocumentVerification:
    return DocumentVerification(document_id="7e2a", tier=VerificationTier.CROSS_DOCUMENT)


class TestPipelineStage:
    def test_a_confirmation_becomes_issuer_confirmed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        out = run(check_simplilearn(_unchecked(), _simplilearn_certificate(), FakeAccredible()))
        assert out.outcome is CheckOutcome.CONFIRMED
        assert out.badge == "Confirmed by the issuer - Simplilearn"

    def test_not_found_stays_an_answer_for_a_person_until_the_template_is_confirmed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        out = run(
            check_simplilearn(_unchecked(), _simplilearn_certificate(), FakeAccredible(records={}))
        )
        assert out.outcome is CheckOutcome.ANSWERED
        assert out.needs_reviewer_attention

    def test_it_stays_off_without_the_browser_switch(self) -> None:
        before = _unchecked()
        assert (
            run(check_simplilearn(before, _simplilearn_certificate(), FakeAccredible())) is before
        )

    def test_another_issuer_s_certificate_is_left_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        before = _unchecked()
        portal = FakeAccredible()
        assert (
            run(check_simplilearn(before, _simplilearn_certificate("Coursera"), portal)) is before
        )
        assert portal.rendered == []

    def test_a_simplilearn_receipt_is_never_looked_up(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Simplilearn's fee invoice names Simplilearn too; its order number is no credential."""
        monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")
        receipt = replace(_simplilearn_certificate(), document_type=DocumentType.PAYMENT_RECEIPT)
        before = _unchecked()
        portal = FakeAccredible()
        assert run(check_simplilearn(before, receipt, portal)) is before
        assert portal.rendered == []
