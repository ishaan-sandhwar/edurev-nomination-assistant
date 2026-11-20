"""Tests for credential provenance.

Four groups carry the weight.

``TestDomains`` is the security test. A student's certificate carries its own
verification link, and that link is the single most attractive thing on the page
to control. The suffix match must accept a subdomain and reject a lookalike, and
``coursera.org.example.net`` is the case that decides whether the check is real.

``TestNoOutboundRequests`` asserts the property the privacy argument rests on:
with live checking off - the default - nothing is fetched, and a URL printed on a
student's document is never fetched even with it on.

``TestLowConfidenceIdentifier`` covers the failure recorded in experiments.md,
where OCR returned a roll number with one invented space. A lookup on a damaged
identifier returns nothing, and nothing reads to a human exactly like a record
that does not exist. The system must decline the lookup rather than manufacture
that ambiguity.

``TestHardRules`` reads every reader-facing string this package can emit and
fails if any of it concludes a document is genuine or false (design rules §2,
rule 2).
"""

from __future__ import annotations

import pytest

from src.extraction.schema import (
    REVIEW_CONFIDENCE_THRESHOLD,
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.verification import live
from src.verification.issuers import (
    COURSERA,
    ISSUERS,
    NPTEL,
    VerifyMode,
    any_registered_issuer,
    domain_of,
    find,
    is_registered_domain,
)
from src.verification.schema import (
    FORBIDDEN_VERDICT_WORDS,
    CheckOutcome,
    LinkOrigin,
    VerificationTier,
)
from src.verification.verify import (
    choose_printed_link,
    classify_printed_link,
    find_printed_links,
    summarise,
    verify_extraction,
    verify_packet,
)

CONFIDENT = 0.97
UNCERTAIN = REVIEW_CONFIDENCE_THRESHOLD - 0.1


def make_extraction(
    document_type: DocumentType = DocumentType.MOOC_CERTIFICATE,
    organization: str | None = "Coursera",
    verification_id: str | None = "ABC123XYZ456",
    identifier_confidence: float = CONFIDENT,
    document_id: str = "a1b2c3d4e5f6",
) -> Extraction:
    """One extraction, with only the fields verification actually reads."""
    found: dict[str, tuple[str, float, str]] = {}
    if organization is not None:
        found["organization"] = (organization, CONFIDENT, "test")
    if verification_id is not None:
        found["verification_id"] = (verification_id, identifier_confidence, "test")
    return Extraction(
        document_id=document_id,
        route=ExtractionRoute.REGISTRY,
        document_type=document_type,
        fields=merge_fields(empty_fields(), found),
    )


class TestDomains:
    """The allowlist. A check on a string, never a claim about a site."""

    def test_exact_domain_matches(self) -> None:
        assert is_registered_domain("https://www.coursera.org/verify/ABC", COURSERA)

    def test_subdomain_matches(self) -> None:
        assert is_registered_domain("https://verify.coursera.org/x", COURSERA)

    def test_lookalike_suffix_does_not_match(self) -> None:
        # The case the whole check exists for. A substring test would pass this.
        assert not is_registered_domain("https://coursera.org.example.net/verify/ABC", COURSERA)

    def test_lookalike_prefix_does_not_match(self) -> None:
        assert not is_registered_domain("https://notcoursera.org/verify/ABC", COURSERA)

    def test_hyphenated_lookalike_does_not_match(self) -> None:
        assert not is_registered_domain("https://coursera-verify.com/ABC", COURSERA)

    def test_non_http_scheme_is_rejected(self) -> None:
        assert domain_of("javascript:alert(1)") == ""
        assert domain_of("file:///etc/passwd") == ""

    def test_bare_host_is_read_as_https(self) -> None:
        assert domain_of("coursera.org/verify/ABC") == "coursera.org"

    def test_www_is_stripped(self) -> None:
        assert domain_of("https://www.coursera.org") == "coursera.org"

    def test_any_registered_issuer_finds_the_owner(self) -> None:
        assert any_registered_issuer("https://nptel.ac.in/noc") is NPTEL
        assert any_registered_issuer("https://example.com/verify") is None


class TestIssuerLookup:
    """Resolving an organisation name to a register."""

    @pytest.mark.parametrize(
        "organization",
        ["Coursera", "coursera", "COURSERA INC", "Coursera Inc."],
    )
    def test_name_variants_reach_the_same_entry(self, organization: str) -> None:
        assert find(organization) is COURSERA

    def test_unknown_organisation_returns_nothing(self) -> None:
        assert find("Ishaan's Coaching Centre") is None

    def test_empty_organisation_returns_nothing(self) -> None:
        assert find(None) is None
        assert find("   ") is None

    def test_search_form_issuers_are_never_fetchable(self) -> None:
        for issuer in ISSUERS:
            if issuer.mode is VerifyMode.SEARCH_FORM:
                assert not issuer.is_fetchable

    def test_unconfirmed_endpoints_are_never_fetchable(self) -> None:
        # An address not yet read off a real credential cannot tell "no such
        # record" from "wrong URL", so it is offered to a person and not resolved.
        for issuer in ISSUERS:
            if not issuer.endpoint_confirmed:
                assert not issuer.is_fetchable

    # Every provider the manual names as an accepted credential. criteria.md §7
    # lists the sources of prior learning and §8 row 6 turns on a "proctored
    # certification (e.g. Oracle)".
    #
    # This list is the point of the test. An unregistered issuer does not fail
    # loudly - it produces the weakest possible answer, attested-only with no
    # address, which looks exactly like a category nobody can verify. Oracle sat
    # in that state while being named twice in the criteria, and the only symptom
    # was a student uploading a real certificate and nothing happening.
    #
    # Adding a provider to the manual means adding it here, which fails until the
    # entry exists.
    NAMED_IN_CRITERIA = [
        "Oracle",
        "Amazon Web Services",
        "Microsoft",
        "Cisco",
        "CompTIA",
        "Google Cloud",
        "EC-Council",
        "ISC2",
        "SAP",
        "NPTEL",
        "SWAYAM",
    ]

    @pytest.mark.parametrize("organization", NAMED_IN_CRITERIA)
    def test_every_provider_the_criteria_name_has_a_register(
        self, organization: str
    ) -> None:
        assert find(organization) is not None, (
            f"{organization} is an accepted credential in criteria.md but no issuer "
            f"covers it, so a certificate from it verifies to nothing."
        )

    @pytest.mark.parametrize(
        "written_as",
        ["Oracle", "oracle", "Oracle University", "Oracle Corporation", "ORACLE ACADEMY"],
    )
    def test_oracle_resolves_however_the_certificate_spells_it(
        self, written_as: str
    ) -> None:
        issuer = find(written_as)
        assert issuer is not None and issuer.key == "oracle"

    def test_direct_url_places_the_identifier(self) -> None:
        assert COURSERA.url_for("ABC123") == "https://www.coursera.org/verify/ABC123"

    def test_search_form_ignores_the_identifier(self) -> None:
        assert NPTEL.url_for("NPTEL26CS41S334900123") == NPTEL.verify_url


class TestVerifyOffline:
    """What can be said with no network at all."""

    def test_known_issuer_with_identifier_is_checkable(self) -> None:
        result = verify_extraction(make_extraction())
        assert result.tier is VerificationTier.ISSUER_CHECKABLE
        assert result.link is not None
        assert result.link.url == "https://www.coursera.org/verify/ABC123XYZ456"
        assert result.outcome is CheckOutcome.NOT_ATTEMPTED

    def test_badge_names_the_issuer(self) -> None:
        assert (
            verify_extraction(make_extraction()).badge
            == "Can be checked with the issuer - Coursera"
        )

    def test_unknown_issuer_falls_back_to_the_document_type(self) -> None:
        result = verify_extraction(
            make_extraction(organization="Some Local Institute", verification_id=None)
        )
        assert result.tier is VerificationTier.CROSS_DOCUMENT

    def test_ngo_certificate_is_attested_only(self) -> None:
        result = verify_extraction(
            make_extraction(
                document_type=DocumentType.NGO_CERTIFICATE,
                organization="A Registered Trust",
                verification_id=None,
            )
        )
        assert result.tier is VerificationTier.ATTESTED_ONLY
        assert "nothing outside the packet can confirm" in result.tier.committee_note.lower()

    def test_a_direct_url_issuer_without_an_identifier_gets_no_link(self) -> None:
        """Coursera's address is built from the identifier, so without one there is none.

        Guessing a URL is the invention §13 forbids, and a guessed address
        returning 404 looks exactly like a credential that does not exist.
        """
        result = verify_extraction(make_extraction(verification_id=None))
        assert result.tier is not VerificationTier.ISSUER_CHECKABLE
        assert result.issuer_name == "Coursera"
        assert result.link is None
        assert any("none was read from this document" in note for note in result.notes)

    def test_a_search_form_issuer_without_an_identifier_still_gets_its_link(self) -> None:
        """The case that sent a real Oracle certificate to a reviewer with nothing to open.

        A search form does not need the identifier to be useful - the reviewer
        opens the issuer's own page and types what is printed on the certificate
        in front of them. Withholding that address because a pattern failed to
        read a number leaves a reviewer able to see the issuer named and unable to
        reach it, which is the opposite of what this stage is for.
        """
        result = verify_extraction(
            make_extraction(organization="Oracle", verification_id=None)
        )
        assert result.issuer_name == "Oracle"
        assert result.tier is VerificationTier.ISSUER_CHECKABLE
        assert result.link is not None and result.link.is_search_form
        assert result.link.url.startswith("https://")
        # Still never fetched: the address was not read off a real certificate.
        assert not result.may_fetch

    def test_search_form_issuer_produces_an_instruction(self) -> None:
        result = verify_extraction(
            make_extraction(organization="NPTEL", verification_id="NPTEL26CS41S334900123")
        )
        assert result.link is not None
        assert result.link.is_search_form
        assert "NPTEL26CS41S334900123" in result.link.instruction
        assert not result.may_fetch

    def test_document_id_travels_and_no_student_does(self) -> None:
        # design rules §2, rule 8: a flag attaches to a page, not to a person.
        result = verify_extraction(make_extraction(document_id="deadbeef1234"))
        assert result.document_id == "deadbeef1234"
        assert not hasattr(result, "student_id")


class TestPrintedLinks:
    """The address printed on the page, and which domain it turned out to be on."""

    def test_finds_links_in_order(self) -> None:
        text = "Verify at https://www.coursera.org/verify/ABC or https://example.com/x."
        assert find_printed_links(text) == (
            "https://www.coursera.org/verify/ABC",
            "https://example.com/x",
        )

    def test_trailing_punctuation_is_not_part_of_the_link(self) -> None:
        assert find_printed_links("see https://doi.org/10.1000/xyz.") == (
            "https://doi.org/10.1000/xyz",
        )

    def test_issuer_link_wins_over_an_unregistered_one(self) -> None:
        links = ("https://example.com/x", "https://www.coursera.org/verify/ABC")
        assert choose_printed_link(links, COURSERA) == "https://www.coursera.org/verify/ABC"

    def test_unregistered_domain_is_reported_not_judged(self) -> None:
        origin = classify_printed_link("https://coursera-verify.example/ABC", COURSERA)
        assert origin is LinkOrigin.UNRECOGNISED_DOMAIN
        assert origin.steer_to_registry_url
        message = origin.message.lower()
        assert "not on this issuer's website" in message
        assert not any(word in message for word in FORBIDDEN_VERDICT_WORDS)

    def test_a_document_with_no_link_says_so(self) -> None:
        assert classify_printed_link("", COURSERA) is LinkOrigin.ABSENT

    def test_unregistered_printed_link_reaches_a_reviewer(self) -> None:
        extraction = make_extraction()
        result = verify_extraction(
            extraction, document_text="Verify here: https://coursera-verify.example/ABC123XYZ456"
        )
        assert result.printed_link_origin is LinkOrigin.UNRECOGNISED_DOMAIN
        assert result.needs_reviewer_attention
        # The reviewer is still handed the issuer's own address.
        assert result.link is not None
        assert is_registered_domain(result.link.url, COURSERA)

    def test_issuer_domain_link_does_not_raise_attention(self) -> None:
        result = verify_extraction(
            make_extraction(),
            document_text="Verify: https://www.coursera.org/verify/ABC123XYZ456",
        )
        assert result.printed_link_origin is LinkOrigin.ISSUER_DOMAIN
        assert not result.needs_reviewer_attention


class TestLowConfidenceIdentifier:
    """experiments.md: OCR splits identifiers, and a damaged lookup accuses nobody."""

    def test_low_confidence_identifier_is_never_looked_up(self) -> None:
        result = verify_extraction(make_extraction(identifier_confidence=UNCERTAIN))
        assert not result.may_fetch

    def test_low_confidence_identifier_says_why(self) -> None:
        result = verify_extraction(make_extraction(identifier_confidence=UNCERTAIN))
        assert any("confirm the characters" in note.lower() for note in result.notes)

    def test_a_confident_identifier_on_a_confirmed_endpoint_may_be_fetched(self) -> None:
        assert verify_extraction(make_extraction()).may_fetch


class TestNoOutboundRequests:
    """The privacy property: off by default, and never the student's URL."""

    def test_live_checking_is_off_unless_switched_on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(live.LIVE_CHECK_ENV, raising=False)
        assert not live.live_checking_enabled()

    def test_check_does_nothing_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(live.LIVE_CHECK_ENV, raising=False)

        def explode(*args: object, **kwargs: object) -> None:
            raise AssertionError("A request was made with live checking disabled.")

        monkeypatch.setattr(live, "_fetch", explode)
        result = verify_extraction(make_extraction())
        assert live.check(result).outcome is CheckOutcome.NOT_ATTEMPTED

    def test_fetch_refuses_an_address_outside_the_issuer_domains(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The server-side request forgery guard. Even called directly, an address
        # off the allowlist is refused before any client is constructed.
        def explode(*args: object, **kwargs: object) -> None:
            raise AssertionError("A client was constructed for an off-allowlist address.")

        monkeypatch.setattr("httpx.Client", explode)
        outcome = live._fetch("https://coursera-verify.example/ABC", COURSERA)
        assert outcome is CheckOutcome.NOT_ATTEMPTED

    def test_a_search_form_issuer_is_never_fetched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(live.LIVE_CHECK_ENV, "1")

        def explode(*args: object, **kwargs: object) -> None:
            raise AssertionError("A search form was fetched.")

        monkeypatch.setattr(live, "_fetch", explode)
        result = verify_extraction(make_extraction(organization="NPTEL", verification_id="X123456"))
        assert live.check(result).outcome is CheckOutcome.NOT_ATTEMPTED


class TestOutcomeFolding:
    """What an issuer's answer is allowed to change."""

    def test_a_record_promotes_the_tier(self) -> None:
        result = verify_extraction(make_extraction())
        confirmed = live._applied(result, CheckOutcome.CONFIRMED)
        assert confirmed.tier is VerificationTier.ISSUER_CONFIRMED

    def test_no_record_never_lowers_the_tier(self) -> None:
        result = verify_extraction(make_extraction())
        silent = live._applied(result, CheckOutcome.NO_RECORD)
        assert silent.tier is VerificationTier.ISSUER_CHECKABLE
        assert silent.needs_reviewer_attention

    def test_no_record_names_the_innocent_readings_first(self) -> None:
        message = CheckOutcome.NO_RECORD.message.lower()
        assert "misread" in message
        assert "too new" in message
        assert "may not be public" in message

    def test_unreachable_says_nothing_about_the_document(self) -> None:
        assert "says nothing about the document" in CheckOutcome.UNREACHABLE.message


class TestSummary:
    """The one line at the top of a reviewer's packet."""

    def test_counts_what_can_be_checked(self) -> None:
        results = verify_packet(
            [
                make_extraction(document_id="aaa"),
                make_extraction(
                    document_id="bbb",
                    document_type=DocumentType.NGO_CERTIFICATE,
                    organization="A Trust",
                    verification_id=None,
                ),
            ]
        )
        assert "1 of 2 documents" in summarise(results)

    def test_empty_packet(self) -> None:
        assert summarise([]) == "No documents to verify."


class TestHardRules:
    """design rules §2, rules 2 and 8. This package reports a lookup; it does not judge."""

    def every_string(self):
        """Every reader-facing string this package can produce."""
        for tier in VerificationTier:
            yield tier.label
            yield tier.committee_note
        for outcome in CheckOutcome:
            yield outcome.message
        for origin in LinkOrigin:
            yield origin.message
        for issuer in ISSUERS:
            yield issuer.name
            yield issuer.note

        packets = [
            verify_extraction(make_extraction()),
            verify_extraction(make_extraction(identifier_confidence=UNCERTAIN)),
            verify_extraction(make_extraction(organization="NPTEL", verification_id="X1")),
            verify_extraction(make_extraction(organization="Unknown Co", verification_id=None)),
            verify_extraction(
                make_extraction(), document_text="https://coursera-verify.example/x"
            ),
            verify_extraction(
                make_extraction(
                    document_type=DocumentType.NGO_CERTIFICATE,
                    organization="A Trust",
                    verification_id=None,
                )
            ),
        ]
        for result in packets:
            yield result.badge
            yield from result.lines()
            yield from result.notes
            if result.link is not None:
                yield result.link.instruction
            for outcome in CheckOutcome:
                yield from live._applied(result, outcome).lines()
        yield summarise(packets)

    def test_no_string_judges_whether_a_document_is_genuine(self) -> None:
        offences = [
            (word, text)
            for text in self.every_string()
            for word in FORBIDDEN_VERDICT_WORDS
            if word in (text or "").lower()
        ]
        assert not offences, f"Verdict language reached a reader: {offences}"

    def test_confirmed_still_only_claims_the_issuer_answered(self) -> None:
        # The strongest thing the system may say is that a lookup returned a
        # record. It must not shade into a claim about the document itself.
        note = VerificationTier.ISSUER_CONFIRMED.committee_note.lower()
        assert "found this certificate" in note

    def test_a_verification_carries_no_student_identifier(self) -> None:
        result = verify_extraction(make_extraction())
        fields = result.__dataclass_fields__
        assert not any("student" in name or name == "name" for name in fields)


class TestAStatusCodeIsNotAConfirmation:
    """The fault that made an automatic check worse than no check at all.

    A 200 was read as CONFIRMED, so a fabricated Coursera identifier came back
    ``issuer_confirmed``. Coursera serves its "no such certificate" page with a
    200, as most verification sites do - a status line says the server replied,
    not what it replied with, and nothing here reads the body.

    Reporting a made-up code as confirmed is worse than reporting nothing: a
    reviewer who is told the issuer confirmed it has been given a reason to stop
    looking. Every one of these tests exists to keep that from coming back.
    """

    class Reply:
        """The parts of an httpx response these paths actually read."""

        def __init__(self, status: int, url: str) -> None:
            self.status_code = status
            self.url = url
            self.is_success = 200 <= status < 300

    def fetch_with(self, monkeypatch: pytest.MonkeyPatch, status: int) -> CheckOutcome:
        url = "https://www.coursera.org/verify/ABC123XYZ456"
        reply = self.Reply(status, url)

        class Client:
            def __init__(self, **kwargs: object) -> None: ...
            def __enter__(self):
                return self
            def __exit__(self, *args: object) -> None: ...
            def get(self, _: str):
                return reply

        monkeypatch.setattr("httpx.Client", Client)
        return live._fetch(url, COURSERA)

    def test_two_hundred_does_not_confirm(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The regression itself."""
        assert self.fetch_with(monkeypatch, 200) is not CheckOutcome.CONFIRMED

    def test_two_hundred_is_reported_as_answered(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert self.fetch_with(monkeypatch, 200) is CheckOutcome.ANSWERED

    def test_an_answered_lookup_does_not_raise_the_tier(self) -> None:
        """It must leave the document exactly where it was: checkable by a person."""
        result = verify_extraction(make_extraction())
        applied = live._applied(result, CheckOutcome.ANSWERED)
        assert applied.tier is not VerificationTier.ISSUER_CONFIRMED
        assert applied.tier is VerificationTier.ISSUER_CHECKABLE

    @pytest.mark.parametrize("status", [404, 410])
    def test_only_a_denial_is_legible_from_the_status_line(
        self, monkeypatch: pytest.MonkeyPatch, status: int
    ) -> None:
        """404 is the issuer saying there is no page for this identifier.

        Still not an accusation - an identifier can be misread, a certificate can
        be too new to be indexed - which is what ``CheckOutcome.NO_RECORD``'s own
        docstring is careful about.
        """
        assert self.fetch_with(monkeypatch, status) is CheckOutcome.NO_RECORD

    @pytest.mark.parametrize("status", [429, 500, 503])
    def test_a_server_problem_is_never_a_finding(
        self, monkeypatch: pytest.MonkeyPatch, status: int
    ) -> None:
        """A rate limit is a fact about the server, not about the credential."""
        assert self.fetch_with(monkeypatch, status) is CheckOutcome.UNREACHABLE

    def test_the_answered_message_tells_the_reviewer_to_read_the_page(self) -> None:
        message = CheckOutcome.ANSWERED.message.lower()
        assert "was not read here" in message
        assert "open the link" in message

    def test_no_outcome_message_claims_a_document_is_genuine(self) -> None:
        """design rules §2, rule 2, over every string this enum can emit."""
        for outcome in CheckOutcome:
            words = outcome.message.lower()
            assert not any(word in words for word in FORBIDDEN_VERDICT_WORDS), outcome


class TestAddressReadFromTheDocument:
    """The way a search-form issuer becomes checkable.

    Thirteen of nineteen issuers publish a form, not a per-record URL, so nothing
    could be built for them from an identifier - Oracle, NPTEL, AWS, Microsoft.
    That is a limit on *building* an address, not on *having* one, because the
    issuer very often prints one on the certificate as a QR code.

    Using it is not this system guessing a URL. It is reading one the issuer put
    there. What keeps that safe is that the decoded string is treated exactly like
    a printed link: run through the registered-domain allowlist before anything
    opens or resolves it, and reported as a mismatch when it points elsewhere.
    """

    ORACLE_OWN = "https://certview.oracle.com/verify/323475231OCI25DCFA"
    SOMEWHERE_ELSE = "https://oracle-verify.example.net/323475231OCI25DCFA"

    def oracle(self, identifier: str | None = "323475231OCI25DCFA") -> Extraction:
        return make_extraction(organization="Oracle", verification_id=identifier)

    def test_a_code_on_the_issuers_domain_becomes_the_link(self) -> None:
        result = verify_extraction(self.oracle(), qr_urls=(self.ORACLE_OWN,))
        assert result.link is not None
        assert result.link.url == self.ORACLE_OWN
        assert not result.link.is_search_form

    def test_that_link_may_be_resolved(self) -> None:
        """It is the issuer's own address on a domain the allowlist covers."""
        assert verify_extraction(self.oracle(), qr_urls=(self.ORACLE_OWN,)).may_fetch

    def test_a_code_pointing_elsewhere_is_never_followed(self) -> None:
        """The whole reason the allowlist is applied to a decoded string.

        A QR is the one thing on a certificate an attacker would most want to
        control, and it is not human-readable - nobody notices it is wrong by
        looking at the page.
        """
        result = verify_extraction(self.oracle(), qr_urls=(self.SOMEWHERE_ELSE,))
        assert result.link is not None
        assert result.link.url != self.SOMEWHERE_ELSE
        assert not result.may_fetch

    def test_a_code_pointing_elsewhere_is_reported_for_a_person(self) -> None:
        result = verify_extraction(self.oracle(), qr_urls=(self.SOMEWHERE_ELSE,))
        assert any("not registered to Oracle" in note for note in result.notes)

    def test_the_mismatch_note_accuses_nobody(self) -> None:
        """design rules §2, rules 2 and 8. A domain is a string, not a person."""
        result = verify_extraction(self.oracle(), qr_urls=(self.SOMEWHERE_ELSE,))
        joined = " ".join(result.notes).lower()
        assert not any(word in joined for word in FORBIDDEN_VERDICT_WORDS)

    def test_a_code_works_even_when_no_identifier_was_read(self) -> None:
        """The QR is itself the per-record address; the identifier is a bonus."""
        result = verify_extraction(self.oracle(identifier=None), qr_urls=(self.ORACLE_OWN,))
        assert result.link is not None and result.link.url == self.ORACLE_OWN

    def test_a_document_with_no_code_is_unchanged(self) -> None:
        """A certificate without a QR is the ordinary case, not a finding."""
        result = verify_extraction(self.oracle(), qr_urls=())
        assert result.link is not None
        assert result.link.is_search_form
        assert not result.may_fetch

    def test_a_code_on_an_unregistered_issuers_document_is_ignored(self) -> None:
        """With no issuer resolved there is no domain list to check against."""
        result = verify_extraction(
            make_extraction(organization="Ishaan's Coaching Centre"),
            qr_urls=("https://anything.example/x",),
        )
        assert result.link is None


class TestAReSigningNetwork:
    """The college firewall re-signs some connections (src/verification/network.py).

    A re-signed handshake is tried again on a fresh connection. When every try is
    re-signed, the reviewer reads that, and nothing is cached.
    """

    class Reply:
        """The parts of an httpx response the live check reads."""

        def __init__(self, url: str) -> None:
            self.status_code = 200
            self.url = url
            self.is_success = True
            self.headers: dict[str, str] = {}

    def checked(self, monkeypatch: pytest.MonkeyPatch, tmp_path, failures: int):
        import ssl

        import httpx

        monkeypatch.setenv(live.LIVE_CHECK_ENV, "1")
        monkeypatch.setattr(live, "CACHE_DIR", tmp_path / "cache")
        calls: list[str] = []
        reply = self.Reply

        def re_signed() -> httpx.ConnectError:
            tls = ssl.SSLCertVerificationError(
                1, "certificate verify failed: self-signed certificate in certificate chain"
            )
            tls.verify_code = 19
            error = httpx.ConnectError(str(tls))
            error.__cause__ = tls
            return error

        class Client:
            def __init__(self, **_: object) -> None: ...

            def __enter__(self):
                return self

            def __exit__(self, *_: object) -> None: ...

            def get(self, url: str):
                calls.append(url)
                if len(calls) <= failures:
                    raise re_signed()
                return reply(url)

        monkeypatch.setattr("httpx.Client", Client)
        return live.check(verify_extraction(make_extraction())), calls

    def test_a_re_signed_try_still_gets_the_answer(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        result, calls = self.checked(monkeypatch, tmp_path, failures=2)
        assert result.outcome is CheckOutcome.ANSWERED
        assert len(calls) == 3

    def test_every_try_re_signed_is_named_and_not_cached(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        from src.verification.network import BLOCKED_MESSAGE, RETRIES

        result, calls = self.checked(monkeypatch, tmp_path, failures=99)
        assert result.outcome is CheckOutcome.UNREACHABLE
        assert BLOCKED_MESSAGE in result.lines()
        assert CheckOutcome.UNREACHABLE.message not in result.lines()
        assert len(calls) == RETRIES + 1
        assert not (tmp_path / "cache").exists()
