"""Turn one extraction into a statement about what can be checked, and where.

This module does the whole job offline. It resolves an issuer, builds the address
that answers about the identifier, reads the link printed on the page and reports
which domain it is on. No network is required for any of that, and none is used:
a reviewer with a prepared packet and no automatic lookup still gets one click to
the issuing authority, which is most of the value.

``live.py`` is the optional layer on top. Keeping the two apart is deliberate -
the property worth defending is that the committee's trust rests on the issuer's
page, and that holds whether or not this system ever made a request.

**No address off an issuer's registered domains is ever opened.** An address this
system builds from ``issuers.py`` may be resolved, and so may one that arrived
whole - from the certificate's QR code, from a link printed on it, or from the
student - but only once it sits on the domains the registry holds for that issuer,
and a student's link must also be shaped like one certificate's page there.
Anything else is displayed and its domain reported. That keeps server-side request
forgery out as a category rather than defending against it case by case (design
rules §5, upload security).
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from src.extraction.schema import REVIEW_CONFIDENCE_THRESHOLD, DocumentType, Extraction
from src.verification.issuers import (
    FALLBACK_TIER,
    Issuer,
    any_registered_issuer,
    domain_of,
    for_document,
    is_registered_domain,
)
from src.verification.schema import (
    AddressSource,
    CheckOutcome,
    DocumentVerification,
    IssuerLink,
    LinkOrigin,
    VerificationTier,
)

# Web addresses as they survive a text layer or an OCR pass. Trailing sentence
# punctuation is excluded so that "see https://x.org/a." does not capture the dot.
URL_PATTERN = re.compile(r"\bhttps?://[^\s<>\"')\]]+[^\s<>\"')\].,;:]", re.IGNORECASE)


def find_printed_links(text: str) -> tuple[str, ...]:
    """Every web address printed on the document, in the order they appear.

    Kept here rather than in the extraction schema on purpose. That schema is
    closed as an injection defence (design rules §5) and widening it to carry a
    URL would hand a document a field it could aim at something downstream.
    """
    if not text:
        return ()
    seen: list[str] = []
    for match in URL_PATTERN.finditer(text):
        url = match.group(0)
        if url not in seen:
            seen.append(url)
    return tuple(seen)


def choose_printed_link(links: tuple[str, ...], issuer: Issuer | None) -> str:
    """The one printed address worth showing a reviewer.

    A link on the issuer's own domain wins. Failing that, a link on any
    registered issuer's domain, then the first link on the page - because a link
    pointing somewhere unregistered is precisely the one a reviewer should be
    told about, not the one to quietly drop.
    """
    if not links:
        return ""
    if issuer is not None:
        on_issuer = [url for url in links if is_registered_domain(url, issuer)]
        if on_issuer:
            return on_issuer[0]
    on_any = [url for url in links if any_registered_issuer(url) is not None]
    if on_any:
        return on_any[0]
    return links[0]


def classify_printed_link(url: str, issuer: Issuer | None) -> LinkOrigin:
    """Report which domain a printed address sits on. Never judges the site.

    An unrecognised domain is a fact about a string. It is not evidence of
    anything about the document or the student, and the message a reviewer reads
    says so (design rules §2, rules 2 and 8).
    """
    if not url.strip():
        return LinkOrigin.ABSENT
    if not URL_PATTERN.fullmatch(url.strip()):
        return LinkOrigin.MALFORMED
    if issuer is not None and is_registered_domain(url, issuer):
        return LinkOrigin.ISSUER_DOMAIN
    if issuer is None and any_registered_issuer(url) is not None:
        return LinkOrigin.ISSUER_DOMAIN
    return LinkOrigin.UNRECOGNISED_DOMAIN


def _identifier_confidence(extraction: Extraction) -> float:
    """How well the verification identifier itself was read."""
    field = extraction.get("verification_id")
    return field.confidence if field is not None else 0.0


def looks_like_a_record(url: str, issuer: Issuer) -> bool:
    """True when an address could be one certificate's page at this issuer.

    It must sit on the issuer's registered domains, have the shape of the issuer's
    certificate pages where the registry declares one, and have some path at all -
    a certificate's footer linking the platform's home page names the platform, not
    the certificate.
    """
    if not issuer.is_record_address(url):
        return False
    try:
        return bool(urlparse(url.strip()).path.strip("/"))
    except ValueError:
        return False


def _issuer_claiming(urls: tuple[str, ...], record_only: bool) -> Issuer | None:
    """The first registered issuer one of these addresses belongs to."""
    for url in urls:
        found = any_registered_issuer(url)
        if found is not None and (not record_only or looks_like_a_record(url, found)):
            return found
    return None


def _refused_link_note(url: str, issuer: Issuer | None) -> str:
    """Why a link the student gave was not opened, as a fact about the address."""
    host = domain_of(url)
    owner = any_registered_issuer(url)
    if not host:
        return (
            "The link given for this certificate could not be read as a web address, so it "
            "was not opened."
        )
    if owner is None:
        return (
            f"The link given for this certificate is on {host}, which is not registered to "
            "any issuer this system knows, so it was not opened. A reviewer can look at it."
        )
    if issuer is not None and owner is not issuer and not is_registered_domain(url, issuer):
        return (
            f"The link given for this certificate is on {owner.name}'s website, but the "
            f"document names {issuer.name}, so it was not opened. A reviewer can compare them."
        )
    return (
        f"The link given for this certificate is on {(issuer or owner).name}'s website but is "
        "not shaped like a certificate's own page there, so it was not opened."
    )


def verify_extraction(
    extraction: Extraction,
    document_text: str = "",
    qr_urls: tuple[str, ...] = (),
    given_urls: tuple[str, ...] = (),
) -> DocumentVerification:
    """Everything that can be said about one document without asking anyone.

    ``document_text`` is the page as read - its text layer and the addresses its
    PDF links open. It is used only to find printed links; nothing in it reaches an
    issuer, and nothing in it becomes a field.

    ``qr_urls`` are addresses decoded from QR codes on the page. They matter most
    for the issuers that publish a search form rather than a per-record address -
    Oracle, NPTEL, AWS - where nothing could be built from an identifier and the
    reviewer was the only route. A code the issuer printed on their own
    certificate *is* that per-record address, and using it is not this system
    guessing a URL: it is reading one the issuer put there.

    ``given_urls`` are badge or share links the student supplied for a certificate
    that carries none: an Oracle badge link, a Credly badge, a Microsoft Learn share
    link. They are the student's strings, so they are held to more than a code on
    the page: an address shaped like one certificate's page, on the domains of the
    issuer the document names.

    Every address is untrusted string data throughout. It is checked against the
    registered-domain allowlist before anything opens or resolves it, and one
    pointing off the issuer's domains is reported rather than followed.
    """
    organization = extraction.value("organization")
    identifier = (extraction.value("verification_id") or "").strip()
    document_type = extraction.document_type
    if document_type is DocumentType.PAYMENT_RECEIPT:
        # A receipt names whom a fee was paid to, and that is often an issuer the
        # registry knows - Oracle, Coursera, Simplilearn. Resolved like a
        # certificate, its order number would be looked up as a credential and its
        # packet counted as checkable at the issuer. It proves a payment, which no
        # issuer's register holds; what it can be compared with is the certificate
        # it paid for, in the same packet.
        return DocumentVerification(
            document_id=extraction.document_id,
            tier=FALLBACK_TIER[DocumentType.PAYMENT_RECEIPT],
            notes=(
                "A payment receipt shows what was paid, not what was earned, so no "
                "issuer is asked about it. Its amount and payee can be compared with "
                "the certificate it paid for.",
            ),
        )
    printed_links = find_printed_links(document_text)
    # The printed name first, then the addresses. A QR code pointing at a registered
    # issuer's domain names that issuer as surely as the text does, and more surely
    # than an OCR reading of a logo-heavy page: the Unstop certificate this was
    # written against reads its organisation as "Ishaan Sandhwar from lovely". A
    # printed or given address names an issuer only when it is shaped like a
    # certificate's page there, not merely when it mentions the platform.
    issuer = (
        for_document(organization, document_type)
        or _issuer_claiming(qr_urls, record_only=False)
        or _issuer_claiming(printed_links, record_only=True)
        or _issuer_claiming(given_urls, record_only=True)
    )

    printed = choose_printed_link(printed_links, issuer)
    origin = classify_printed_link(printed, issuer)

    notes: list[str] = []
    fallback = FALLBACK_TIER.get(document_type, VerificationTier.CROSS_DOCUMENT)

    # An address the issuer printed on their own certificate, if there is one and
    # it is on a domain they own. Everything else the code carried is dropped.
    scanned = ""
    printed_record = ""
    given_record = ""
    if issuer is not None:
        on_issuer = [url for url in qr_urls if is_registered_domain(url, issuer)]
        scanned = on_issuer[0] if on_issuer else ""
        if qr_urls and not on_issuer:
            notes.append(
                "A QR code on this document points to a domain that is not "
                f"registered to {issuer.name}. It has not been opened. Use the "
                "issuer's own address below and have someone look at the code."
            )
        printed_record = next(
            (url for url in printed_links if looks_like_a_record(url, issuer)), ""
        )
        given_record = next((url for url in given_urls if looks_like_a_record(url, issuer)), "")
        if given_urls and not given_record:
            notes.append(_refused_link_note(given_urls[0], issuer))

    if issuer is None:
        if organization:
            notes.append(
                f"This system holds no way to check with {organization} yet. The "
                "Internal Team can add one when that issuer publishes a lookup."
            )
        if given_urls:
            notes.append(_refused_link_note(given_urls[0], None))
        return DocumentVerification(
            document_id=extraction.document_id,
            tier=fallback,
            printed_link_origin=origin,
            printed_link=printed,
            notes=tuple(notes),
        )

    if issuer.note:
        notes.append(issuer.note)

    # An address that arrived whole wins over one built from the identifier: it
    # points at this record, and for a search-form issuer it is the only per-record
    # address that exists. The issuer's own - the QR code, then the printed link -
    # comes before the student's. The identifier is still shown beside it.
    for url, source, said in (
        (
            scanned,
            AddressSource.QR_CODE,
            f"This address was read from a QR code printed on the document and is "
            f"on {issuer.name}'s own website.",
        ),
        (
            printed_record,
            AddressSource.PRINTED,
            f"This address is printed on the document and is on {issuer.name}'s own website.",
        ),
        (
            given_record,
            AddressSource.GIVEN,
            "This link was given by the student rather than printed on the document. "
            f"It is on {issuer.name}'s own website, so the page it opens is "
            f"{issuer.name}'s.",
        ),
    ):
        if not url:
            continue
        notes.append(said)
        return DocumentVerification(
            document_id=extraction.document_id,
            tier=VerificationTier.ISSUER_CHECKABLE,
            issuer_name=issuer.name,
            identifier=identifier,
            link=IssuerLink(
                url=url,
                issuer_name=issuer.name,
                is_search_form=False,
                identifier=identifier,
                source=source,
            ),
            outcome=CheckOutcome.NOT_ATTEMPTED,
            printed_link_origin=origin,
            printed_link=printed,
            notes=tuple(notes),
            # Fetchable: the address is the issuer's, on a domain the allowlist
            # covers, and it is re-checked before and after any redirect.
            may_fetch=True,
            # Confirmed because no characters read off the page go into this
            # lookup: the address came whole. Holding it back until a person
            # confirmed an identifier it does not use would stop the one route that
            # needs no identifier at all.
            identifier_confirmed=True,
        )

    if not identifier:
        # No identifier was read. Whether that costs the reviewer the link depends
        # on how the issuer publishes verification, and the two cases are not the
        # same.
        #
        # A **search form** works without one. The reviewer opens the issuer's own
        # page and types what is printed on the certificate in front of them.
        # Withholding that address because a pattern failed to read a number would
        # leave a reviewer with an issuer they can see named and no way to reach
        # it - which is the opposite of what this stage is for.
        #
        # A **direct URL** cannot be built without the identifier, and guessing
        # one is the invention design rules §13 forbids. There the honest answer
        # is the note, and the reviewer reads the code off the page above.
        if not issuer.is_fetchable:
            notes.append(
                f"No certificate ID could be read from this document, so it is not "
                f"filled in for you. Open {issuer.name} and enter the one printed "
                "on the certificate."
            )
            return DocumentVerification(
                document_id=extraction.document_id,
                tier=VerificationTier.ISSUER_CHECKABLE,
                issuer_name=issuer.name,
                link=IssuerLink(
                    url=issuer.verify_url,
                    issuer_name=issuer.name,
                    is_search_form=True,
                    identifier="",
                ),
                outcome=CheckOutcome.NOT_ATTEMPTED,
                printed_link_origin=origin,
                printed_link=printed,
                notes=tuple(notes),
            )

        notes.append(
            f"{issuer.name} verifies by an address built from the certificate ID, and "
            "none was read from this document. Read it off the page and look it up "
            f"at {issuer.name} directly."
        )
        return DocumentVerification(
            document_id=extraction.document_id,
            tier=fallback,
            issuer_name=issuer.name,
            printed_link_origin=origin,
            printed_link=printed,
            notes=tuple(notes),
        )

    confidence = _identifier_confidence(extraction)
    identifier_is_confirmed = confidence >= REVIEW_CONFIDENCE_THRESHOLD
    if not identifier_is_confirmed:
        # An identifier read off a poor scan is the one input that must not be
        # looked up automatically. OCR splits identifiers - a roll number can come
        # back with an invented space, every character otherwise correct - and a
        # lookup on a damaged identifier returns nothing, which reads to a human
        # exactly like a record that does not exist. Confirming the characters
        # first is the difference between a lookup and an insinuation.
        notes.append(
            f"The certificate ID was read at {confidence:.0%} confidence. Confirm the "
            "characters against the page before relying on any lookup - a single "
            "wrong character returns nothing whatever the record says."
        )

    link = IssuerLink(
        url=issuer.url_for(identifier),
        issuer_name=issuer.name,
        is_search_form=not issuer.is_fetchable,
        identifier=identifier,
    )
    return DocumentVerification(
        document_id=extraction.document_id,
        tier=VerificationTier.ISSUER_CHECKABLE,
        issuer_name=issuer.name,
        identifier=identifier,
        link=link,
        outcome=CheckOutcome.NOT_ATTEMPTED,
        printed_link_origin=origin,
        printed_link=printed,
        notes=tuple(notes),
        may_fetch=issuer.is_fetchable and identifier_is_confirmed,
        identifier_confirmed=identifier_is_confirmed,
    )


def verify_packet(
    extractions: list[Extraction], text_by_document: dict[str, str] | None = None
) -> list[DocumentVerification]:
    """Verify every document in one packet."""
    texts = text_by_document or {}
    return [
        verify_extraction(extraction, texts.get(extraction.document_id, ""))
        for extraction in extractions
    ]


def summarise(results: list[DocumentVerification]) -> str:
    """One line for the reviewer's header: how much of this packet has a source.

    Counts documents by what can be checked, not by what was found. A packet
    where every document is attested-only is not a worse packet; it is a packet in
    a category the guide gives no register for, and the reviewer should know that
    before opening the first page rather than after the last.
    """
    if not results:
        return "No documents to verify."
    by_tier: dict[VerificationTier, int] = {}
    for item in results:
        by_tier[item.tier] = by_tier.get(item.tier, 0) + 1
    source_backed = sum(count for tier, count in by_tier.items() if tier.is_source_backed)
    parts = [
        f"{source_backed} of {len(results)} documents can be checked against the "
        f"issuing authority"
    ]
    attention = sum(1 for item in results if item.needs_reviewer_attention)
    if attention:
        verb = "needs" if attention == 1 else "need"
        parts.append(f"{attention} {verb} a look before being relied on")
    return "; ".join(parts) + "."


def unregistered_document_types() -> tuple[DocumentType, str]:
    """Document types with no register, so the gap is reportable rather than implicit."""
    return (
        DocumentType.NGO_CERTIFICATE,
        "criteria.md §9 admits university-approved organisations, which no public "
        "register covers.",
    )
