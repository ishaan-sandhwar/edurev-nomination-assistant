"""Routing, page reading, and the CertView mail parser.

Every test here runs with an injected transport. Nothing opens a socket and
nothing logs into a mailbox: a suite that needs the network is a suite that fails
on a train, and a verification test that depends on Coursera being up is testing
Coursera.
"""

from __future__ import annotations

import email.utils

import pytest

from src.extraction.schema import ExtractedField, Extraction, ExtractionRoute
from src.verification.issuers import BY_KEY
from src.verification.router import (
    ExtractedCredential,
    Route,
    RouteResult,
    Secret,
    VerificationRouter,
    check_document,
    handle_public_url,
    handle_shared_credential,
    parse_certview_mail,
)
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    VerificationTier,
)

ORACLE = BY_KEY["oracle"]
COURSERA = BY_KEY["coursera"]

CREDENTIAL = ExtractedCredential(
    issuer_name="Oracle",
    candidate_name="Ishaan Sandhwar",
    certificate_id="323475231OCI25DCFA",
    issue_date="2025-06-14",
)


@pytest.fixture(autouse=True)
def gates_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both outbound gates on, so the handlers actually run against the fakes."""
    monkeypatch.setenv("VERIFICATION_LIVE_CHECK", "1")
    monkeypatch.setenv("VERIFICATION_MAILBOX_CHECK", "1")
    monkeypatch.setenv("CERTVIEW_IMAP_HOST", "imap.example.org")
    monkeypatch.setenv("CERTVIEW_IMAP_USER", "verify@example.org")
    monkeypatch.setenv("CERTVIEW_IMAP_PASSWORD", "not-a-real-password")


# --------------------------------------------------------------------- fakes


class FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "", url: str = "") -> None:
        self.status_code = status_code
        self.text = text
        self.url = url


class FakeSession:
    """Answers with one prepared response and records what it was asked for."""

    def __init__(self, response: FakeResponse | Exception) -> None:
        self.response = response
        self.requested: list[str] = []

    def get(self, url: str, **_: object) -> FakeResponse:
        self.requested.append(url)
        if isinstance(self.response, Exception):
            raise self.response
        if not self.response.url:
            self.response.url = url
        return self.response


class FakeMailbox:
    """Enough of imaplib to exercise the search, and to prove it stays read-only."""

    def __init__(self, messages: dict[bytes, bytes]) -> None:
        self.messages = messages
        self.selected_readonly: bool | None = None
        self.search_criteria: tuple[str, ...] = ()

    def login(self, user: str, password: str) -> tuple[str, list]:
        return "OK", []

    def select(self, mailbox: str, readonly: bool = False) -> tuple[str, list]:
        self.selected_readonly = readonly
        return "OK", []

    def search(self, charset, *criteria: str) -> tuple[str, list[bytes]]:
        self.search_criteria = criteria
        return "OK", [b" ".join(self.messages)]

    def fetch(self, message_id: bytes, parts: str) -> tuple[str, list]:
        return "OK", [(b"1 (RFC822 {n}", self.messages[message_id]), b")"]

    def close(self) -> tuple[str, list]:
        return "OK", []

    def logout(self) -> tuple[str, list]:
        return "OK", []


def certview_mail(
    body: str,
    sender: str = "certview_ww@oracle.com",
    subject: str = "A credential has been shared with you",
) -> bytes:
    """One plain-text mail as Oracle's sharing flow sends it."""
    return (
        f"From: Oracle CertView <{sender}>\r\n"
        f"To: verify@example.org\r\n"
        f"Subject: {subject}\r\n"
        f"Date: {email.utils.formatdate()}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        f"{body}\r\n"
    ).encode()


SHARED_BODY = (
    "Ishaan Sandhwar has shared a credential with you.\n"
    "Certificate: Oracle Data Platform 2025 Certified Foundations Associate\n"
    "Credential ID: 323475231OCI25DCFA\n"
    "View it here: https://catalog-education.oracle.com/pls/certview/sharebadge?id=ABC123\n"
    "Password: Xk7rTp2Qz9\n"
)


# ------------------------------------------------------------------- routing


class TestRouting:
    def test_each_kind_of_issuer_reaches_its_own_handler(self) -> None:
        router = VerificationRouter()
        expected = {
            "Coursera": Route.PUBLIC_URL,
            "Oracle": Route.SHARED_CREDENTIAL,
            # AWS publishes a form of its own. Where the student also has the
            # Credly badge identifier, that is the stronger route and the issuer
            # name reaches it directly.
            "AWS Training and Certification": Route.WEB_AUTOMATION,
            "NPTEL": Route.WEB_AUTOMATION,
        }
        for issuer_name, route in expected.items():
            credential = ExtractedCredential(issuer_name=issuer_name)
            assert router.route_for(router.resolve_issuer(credential)) is route, issuer_name

    def test_an_unregistered_issuer_has_no_route_and_says_so(self) -> None:
        """Guessing a route for an unknown issuer is how a wrong site gets opened."""
        result = VerificationRouter().verify({"issuer_name": "Kumar Institute of Technology"})
        assert result.route is Route.NONE
        assert result.outcome is CheckOutcome.NOT_ATTEMPTED
        assert "not in the register" in result.detail

    def test_a_badge_platform_is_read_and_never_stubbed(self) -> None:
        """Credly and Accredible publish the record at a per-record address.

        They were briefly routed to the REST stub, which traded a check that
        works for one that needs a token nobody has. This is the guard against
        that happening again.
        """
        for issuer_name in ("Credly", "Accredible"):
            credential = ExtractedCredential(issuer_name=issuer_name)
            issuer = VerificationRouter.resolve_issuer(credential)
            assert issuer is not None and issuer.is_fetchable, issuer_name
            assert VerificationRouter.route_for(issuer) is Route.PUBLIC_URL, issuer_name

    def test_a_qr_code_identifies_an_issuer_a_bad_scan_did_not(self) -> None:
        """A mangled issuer name still leaves the address the issuer printed."""
        credential = ExtractedCredential(
            issuer_name="C0URSERA INC",
            qr_url="https://www.coursera.org/verify/ABC123",
        )
        assert VerificationRouter.resolve_issuer(credential) is COURSERA


# ----------------------------------------------------------------- handler A


class TestPublicUrl:
    def test_the_holders_name_on_the_page_is_a_confirmation(self) -> None:
        session = FakeSession(
            FakeResponse(text="<html><body><h1>ISHAAN SANDHWAR</h1><p>Completed</p></body></html>")
        )
        credential = ExtractedCredential(
            issuer_name="Coursera", candidate_name="Ishaan Sandhwar", certificate_id="ABC123"
        )
        result = handle_public_url(credential, COURSERA, session)
        assert result.outcome is CheckOutcome.CONFIRMED
        assert session.requested == ["https://www.coursera.org/verify/ABC123"]

    def test_a_page_without_the_name_is_answered_and_never_a_denial(self) -> None:
        """Most issuers serve "no such certificate" with a 200. So does a page
        that renders the name in JavaScript this fetch never ran."""
        session = FakeSession(FakeResponse(text="<html><body>Certificate not found</body></html>"))
        credential = ExtractedCredential(
            issuer_name="Coursera", candidate_name="Ishaan Sandhwar", certificate_id="ABC123"
        )
        result = handle_public_url(credential, COURSERA, session)
        assert result.outcome is CheckOutcome.ANSWERED

    def test_a_404_is_no_record_and_reads_as_a_lookup_not_an_accusation(self) -> None:
        session = FakeSession(FakeResponse(status_code=404))
        result = handle_public_url(
            ExtractedCredential(issuer_name="Coursera", certificate_id="NOPE"), COURSERA, session
        )
        assert result.outcome is CheckOutcome.NO_RECORD
        assert "may have been misread" in result.to_json()["detail"]
        for word in ("fake", "forged", "fraud", "false"):
            assert word not in result.to_json()["detail"].lower()

    def test_a_transport_failure_says_nothing_about_the_document(self) -> None:
        session = FakeSession(TimeoutError("connection timed out"))
        result = handle_public_url(
            ExtractedCredential(issuer_name="Coursera", certificate_id="ABC123"), COURSERA, session
        )
        assert result.outcome is CheckOutcome.UNREACHABLE
        assert "about the network" in result.detail

    def test_a_redirect_off_the_issuers_domains_discards_the_reply(self) -> None:
        """The body is only meaningful if it came from the issuer (§5)."""
        session = FakeSession(
            FakeResponse(text="<html>Ishaan Sandhwar</html>", url="https://evil.example.net/x")
        )
        credential = ExtractedCredential(
            issuer_name="Coursera", candidate_name="Ishaan Sandhwar", certificate_id="ABC123"
        )
        result = handle_public_url(credential, COURSERA, session)
        assert result.outcome is CheckOutcome.UNREACHABLE
        assert result.evidence["redirected_to"] == "evil.example.net"

    def test_a_printed_address_off_the_issuers_domains_is_never_fetched(self) -> None:
        session = FakeSession(FakeResponse(text="<html>Ishaan Sandhwar</html>"))
        credential = ExtractedCredential(
            issuer_name="Coursera",
            candidate_name="Ishaan Sandhwar",
            certificate_id="ABC123",
            qr_url="https://coursera.org.attacker.example/verify/ABC123",
        )
        result = handle_public_url(credential, COURSERA, session)
        assert session.requested == ["https://www.coursera.org/verify/ABC123"]
        assert result.outcome is CheckOutcome.CONFIRMED

    def test_nothing_is_fetched_while_the_gate_is_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("VERIFICATION_LIVE_CHECK", raising=False)
        session = FakeSession(FakeResponse(text="<html>Ishaan Sandhwar</html>"))
        result = handle_public_url(
            ExtractedCredential(issuer_name="Coursera", certificate_id="ABC123"), COURSERA, session
        )
        assert session.requested == []
        assert result.outcome is CheckOutcome.NOT_ATTEMPTED
        assert result.url == "https://www.coursera.org/verify/ABC123"


# ----------------------------------------------------------------- handler C


class TestCertViewMail:
    def test_the_link_and_the_password_are_read_out_of_the_mail(self) -> None:
        parsed = parse_certview_mail(certview_mail(SHARED_BODY), CREDENTIAL, ORACLE)
        assert parsed is not None
        assert parsed["url"].startswith("https://catalog-education.oracle.com/")
        assert parsed["password"].reveal() == "Xk7rTp2Qz9"
        assert parsed["matched_on"] == "certificate ID"

    def test_a_password_never_prints_itself(self) -> None:
        """It reaches a log the day something formats the object holding it."""
        parsed = parse_certview_mail(certview_mail(SHARED_BODY), CREDENTIAL, ORACLE)
        password = parsed["password"]
        assert "Xk7rTp2Qz9" not in f"{password}"
        assert "Xk7rTp2Qz9" not in repr(password)
        result = RouteResult(
            route=Route.SHARED_CREDENTIAL,
            outcome=CheckOutcome.ANSWERED,
            evidence={"password": password},
        )
        assert result.to_json()["evidence"]["password"] == "[redacted]"
        assert "Xk7rTp2Qz9" not in str(result.to_json())

    def test_a_mail_from_anywhere_else_is_ignored(self) -> None:
        """The sending domain is checked, not the display name, which is free."""
        forged = certview_mail(SHARED_BODY, sender="certview@oracle.com.attacker.example")
        assert parse_certview_mail(forged, CREDENTIAL, ORACLE) is None

    def test_a_link_off_oracles_domains_is_not_offered(self) -> None:
        body = SHARED_BODY.replace(
            "https://catalog-education.oracle.com/pls/certview/sharebadge?id=ABC123",
            "https://oracle-certview.attacker.example/view?id=ABC123",
        )
        assert parse_certview_mail(certview_mail(body), CREDENTIAL, ORACLE) is None

    def test_a_mail_about_another_credential_is_not_answered_with(self) -> None:
        """A mailbox holding thirty shares must not answer about the wrong one."""
        other = ExtractedCredential(
            issuer_name="Oracle", candidate_name="Meera Krishnan", certificate_id="999999XYZ"
        )
        assert parse_certview_mail(certview_mail(SHARED_BODY), other, ORACLE) is None

    def test_a_mail_is_matched_on_the_holder_name_when_the_id_was_not_read(self) -> None:
        credential = ExtractedCredential(issuer_name="Oracle", candidate_name="SANDHWAR ISHAAN")
        parsed = parse_certview_mail(certview_mail(SHARED_BODY), credential, ORACLE)
        assert parsed is not None
        assert parsed["matched_on"] == "holder name"

    def test_an_html_only_mail_is_read(self) -> None:
        html = (
            b"From: Oracle CertView <certview_ww@oracle.com>\r\n"
            b"Subject: Shared credential\r\n"
            b"Content-Type: text/html; charset=utf-8\r\n\r\n"
            b"<html><body><p>Credential ID: 323475231OCI25DCFA</p>"
            b'<p><a href="https://catalog-education.oracle.com/pls/certview/x">View</a> '
            b"https://catalog-education.oracle.com/pls/certview/x</p>"
            b"<p>Password: Xk7rTp2Qz9</p></body></html>\r\n"
        )
        parsed = parse_certview_mail(html, CREDENTIAL, ORACLE)
        assert parsed is not None
        assert parsed["password"].reveal() == "Xk7rTp2Qz9"


class TestSharedCredentialHandler:
    def test_the_mailbox_is_opened_read_only(self) -> None:
        """A verification step that marks mail seen cannot be run twice."""
        mailbox = FakeMailbox({b"1": certview_mail(SHARED_BODY)})
        handle_shared_credential(CREDENTIAL, ORACLE, lambda: mailbox)
        assert mailbox.selected_readonly is True
        assert "FROM" in mailbox.search_criteria and "SINCE" in mailbox.search_criteria

    def test_a_shared_credential_hands_the_reviewer_a_link_not_a_verdict(self) -> None:
        mailbox = FakeMailbox({b"1": certview_mail(SHARED_BODY)})
        result = handle_shared_credential(CREDENTIAL, ORACLE, lambda: mailbox)
        # ANSWERED, not CONFIRMED: Oracle sent a record, and a person reads it.
        assert result.outcome is CheckOutcome.ANSWERED
        assert result.url.startswith("https://catalog-education.oracle.com/")
        assert isinstance(result.evidence["password"], Secret)
        assert result.needs_a_person is True

    def test_an_empty_inbox_asks_the_student_to_share(self) -> None:
        result = handle_shared_credential(CREDENTIAL, ORACLE, lambda: FakeMailbox({}))
        assert result.outcome is CheckOutcome.NOT_ATTEMPTED
        assert "CertView" in result.detail

    def test_a_mailbox_failure_says_nothing_about_the_document(self) -> None:
        def explode() -> FakeMailbox:
            raise OSError("connection refused")

        result = handle_shared_credential(CREDENTIAL, ORACLE, explode)
        assert result.outcome is CheckOutcome.UNREACHABLE
        assert "says nothing about the document" in result.detail

    def test_nothing_is_read_while_the_gate_is_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("VERIFICATION_MAILBOX_CHECK", raising=False)
        opened: list[str] = []

        def connect() -> FakeMailbox:
            opened.append("connected")
            return FakeMailbox({b"1": certview_mail(SHARED_BODY)})

        result = handle_shared_credential(CREDENTIAL, ORACLE, connect)
        assert opened == []
        assert result.outcome is CheckOutcome.NOT_ATTEMPTED


# --------------------------------------------------------------- B and D


class TestStubs:
    def test_the_unwritten_handlers_leave_the_reviewer_a_link(self) -> None:
        """A stub that raises takes a packet down. These report and carry on."""
        router = VerificationRouter()
        for issuer_name in ("AWS Training and Certification", "NPTEL"):
            result = router.verify(
                {"issuer_name": issuer_name, "certificate_id": "ABC123",
                 "candidate_name": "Ishaan Sandhwar"}
            )
            assert result.outcome is CheckOutcome.NOT_ATTEMPTED
            assert result.url.startswith("https://")


# ------------------------------------------------------- the seam into the app


class TestCheckDocument:
    """What ``check_document`` adds on top of ``verify.py`` and ``live.py``.

    Additive by construction: the tests that matter are the ones proving it
    cannot weaken an answer an earlier stage already gave.
    """

    @staticmethod
    def _verification(**overrides) -> DocumentVerification:
        base = {
            "document_id": "71a0c74fde2b",
            "tier": VerificationTier.ISSUER_CHECKABLE,
            "issuer_name": "Coursera",
            "identifier": "ABC123",
            "outcome": CheckOutcome.ANSWERED,
            "may_fetch": True,
            "identifier_confirmed": True,
        }
        return DocumentVerification(**{**base, **overrides})

    @staticmethod
    def _extraction(holder: str = "Ishaan Sandhwar") -> Extraction:
        return Extraction(
            document_id="71a0c74fde2b",
            route=ExtractionRoute.REGISTRY,
            fields=(ExtractedField(name="holder_name", value=holder, confidence=0.98),),
        )

    def test_an_answered_page_becomes_confirmed_when_it_names_the_holder(self) -> None:
        """The gap this closes: live.py reads the status line and stops there."""
        session = FakeSession(FakeResponse(text="<html><h1>ISHAAN SANDHWAR</h1></html>"))
        out = check_document(self._verification(), self._extraction(), session)
        assert out.outcome is CheckOutcome.CONFIRMED
        assert any("carries the holder's name" in note for note in out.notes)

    def test_a_confirmation_raises_the_tier_with_it(self) -> None:
        """Otherwise the badge reads "nobody has opened it yet" over a note
        saying the issuer's own page carries the name."""
        session = FakeSession(FakeResponse(text="<html><h1>Ishaan Sandhwar</h1></html>"))
        out = check_document(self._verification(), self._extraction(), session)
        assert out.tier is VerificationTier.ISSUER_CONFIRMED
        assert out.badge == "Confirmed by the issuer - Coursera"

    def test_a_tier_is_never_lowered(self) -> None:
        """A page this system could not read leaves the document where it was."""
        session = FakeSession(FakeResponse(text="<html>nothing useful</html>"))
        out = check_document(self._verification(), self._extraction(), session)
        assert out.outcome is CheckOutcome.ANSWERED
        assert out.tier is VerificationTier.ISSUER_CHECKABLE

    def test_a_confirmed_document_is_left_alone(self) -> None:
        confirmed = self._verification(outcome=CheckOutcome.CONFIRMED)
        session = FakeSession(FakeResponse(text="<html>nothing</html>"))
        assert check_document(confirmed, self._extraction(), session) == confirmed

    def test_a_denial_is_never_overturned(self) -> None:
        """NO_RECORD came from the issuer's own 404. Nothing here argues with it."""
        denied = self._verification(outcome=CheckOutcome.NO_RECORD)
        session = FakeSession(FakeResponse(text="<html>Ishaan Sandhwar</html>"))
        assert check_document(denied, self._extraction(), session) == denied

    def test_an_unconfirmed_identifier_is_not_looked_up(self) -> None:
        """Characters nobody trusts produce a lookup nobody can read."""
        unread = self._verification(identifier_confirmed=False)
        session = FakeSession(FakeResponse(text="<html>Ishaan Sandhwar</html>"))
        assert check_document(unread, self._extraction(), session) == unread
        assert session.requested == []

    def test_an_unregistered_issuer_passes_through(self) -> None:
        unknown = self._verification(issuer_name="Kumar Institute of Technology")
        assert check_document(unknown, self._extraction(), FakeSession(FakeResponse())) == unknown

    def test_oracle_takes_the_mail_route_and_not_a_fetch(self) -> None:
        """The whole point of Handler C: no address exists to fetch."""
        oracle = self._verification(issuer_name="Oracle", identifier="323475231OCI25DCFA")
        session = FakeSession(FakeResponse(text="<html>whatever</html>"))
        mailbox = FakeMailbox({b"1": certview_mail(SHARED_BODY)})
        out = check_document(oracle, self._extraction(), session, lambda: mailbox)
        assert session.requested == []
        assert out.outcome is CheckOutcome.ANSWERED
        assert any("CertView" in note or "Oracle has shared" in note for note in out.notes)
