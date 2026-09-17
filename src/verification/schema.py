"""What the system may and may not say about a piece of evidence.

Verification here means exactly one thing: **the issuing authority's own system
was asked, and this is what it answered.** The system does not inspect pixels,
does not score plausibility, and never concludes that a document is genuine or
false. That verdict is not its to issue (design rules §2, rule 2), and every
string in this module is phrased so a reviewer is told a fact about a lookup
rather than an opinion about a student.

The distinction carries the whole design. A committee trusting "our system says
this is verified" is trusting us, and has to take our word for it. A committee
reading "NPTEL's verification page returns this record - open it" is trusting
NPTEL, which is a source it already trusted before this project existed. The
second claim is smaller, costs nothing to defend, and is worth far more.

**This is not the evidence-integrity stage descoped in design rules §8.** That
was a classifier, and at roughly 3% fraud prevalence three-quarters of its flags
would have been false whatever its accuracy - a property of the base rate, not
of model quality. A lookup against the issuing authority has no such rate to
argue about. It returns a record or it does not, and when it does not, the only
honest reading is that nobody has checked yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

# Words this module must never emit about a document, in any field a human
# reads. Enforced by tests/test_verification.py rather than left to discipline:
# design rules §2 rule 2 is a hard rule, and a hard rule with no test is a
# preference. "Unverified" is deliberately absent - it describes the state of a
# lookup, not the state of a document.
FORBIDDEN_VERDICT_WORDS: frozenset[str] = frozenset(
    {
        "fake",
        "forged",
        "fraudulent",
        "fraud",
        "counterfeit",
        "falsified",
        "tampered",
        "doctored",
        "genuine",
        "authentic",
        "authenticity",
        "verified as",
        "invalid",
    }
)


class VerificationTier(str, Enum):
    """How strong the available check on a document is.

    Ordered strongest first. The tier describes *what can be checked*, not what
    the document is - a Community Service certificate sits in ATTESTED_ONLY
    however impeccable it is, because no register covers it.
    """

    ISSUER_CONFIRMED = "issuer_confirmed"
    ISSUER_CHECKABLE = "issuer_checkable"
    CROSS_DOCUMENT = "cross_document"
    ATTESTED_ONLY = "attested_only"

    @property
    def label(self) -> str:
        """The badge text a reviewer sees."""
        return {
            VerificationTier.ISSUER_CONFIRMED: "Issuer-confirmed",
            VerificationTier.ISSUER_CHECKABLE: "Checkable at issuer",
            VerificationTier.CROSS_DOCUMENT: "Cross-document only",
            VerificationTier.ATTESTED_ONLY: "Attested only",
        }[self]

    @property
    def committee_note(self) -> str:
        """One line telling a reviewer what the badge does and does not mean."""
        return {
            VerificationTier.ISSUER_CONFIRMED: (
                "The issuing authority's own system returned a record for this "
                "identifier. The link opens that record."
            ),
            VerificationTier.ISSUER_CHECKABLE: (
                "The issuing authority publishes a way to look this identifier up. "
                "Nobody has opened it yet - the link is one click."
            ),
            VerificationTier.CROSS_DOCUMENT: (
                "No public register covers this claim. The cross-checks available "
                "are the other documents in the same packet."
            ),
            VerificationTier.ATTESTED_ONLY: (
                "No external source exists for this claim. It rests on the issuing "
                "organisation's attestation and the committee's own judgement."
            ),
        }[self]

    @property
    def is_source_backed(self) -> bool:
        """True when an authority outside the packet can be consulted at all."""
        return self in (VerificationTier.ISSUER_CONFIRMED, VerificationTier.ISSUER_CHECKABLE)


class CheckOutcome(str, Enum):
    """What happened when the issuer's endpoint was actually asked.

    NO_RECORD is the delicate one. It is a statement about a lookup, never about
    a document: an identifier can be read wrongly off a scan, a certificate can
    be too recent to be indexed, and a record can be withheld from public search.
    All three produce NO_RECORD, and none of them is an accusation.

    ANSWERED is the one that had to be added. A 200 was being read as CONFIRMED,
    and a fabricated Coursera identifier came back "issuer-confirmed" because
    Coursera serves its "no such certificate" page with a 200 like every other
    page. A status code says the server replied; it does not say what it replied
    with. Reporting a made-up code as confirmed is worse than not checking at all,
    so a reply this system has not been taught to read is ANSWERED and goes to a
    person with the link.
    """

    CONFIRMED = "confirmed"
    ANSWERED = "answered"  # the endpoint replied; the reply was not interpreted
    NO_RECORD = "no_record"
    UNREACHABLE = "unreachable"
    NOT_ATTEMPTED = "not_attempted"

    @property
    def message(self) -> str:
        """What a reviewer is told about the lookup itself."""
        return {
            CheckOutcome.CONFIRMED: (
                "The issuer's verification endpoint returned a record for this identifier."
            ),
            CheckOutcome.ANSWERED: (
                "The issuer's page answered for this identifier, but this system does "
                "not read the page's contents - a 'no such record' page is served the "
                "same way as a real one. Open the link and read it."
            ),
            CheckOutcome.NO_RECORD: (
                "The issuer's verification endpoint returned no record for this "
                "identifier. That can mean the identifier was read wrongly from the "
                "page, that the certificate is too recent to be indexed, or that the "
                "record is not published. Open the link and check it directly."
            ),
            CheckOutcome.UNREACHABLE: (
                "The issuer's verification endpoint could not be reached, which says "
                "nothing about the document. Open the link and check it directly."
            ),
            CheckOutcome.NOT_ATTEMPTED: (
                "No automatic lookup was made. Open the link and check it directly."
            ),
        }[self]


class LinkOrigin(str, Enum):
    """Where a verification URL printed on a document actually points.

    A certificate carries its own verification link, and that link is the one
    thing on the page an attacker would most want to control. So the domain is
    checked against the issuer's registered domains, and the result is reported
    as a fact about the domain - never as a claim about the site or the student.
    """

    ISSUER_DOMAIN = "issuer_domain"
    UNRECOGNISED_DOMAIN = "unrecognised_domain"
    MALFORMED = "malformed"
    ABSENT = "absent"

    @property
    def message(self) -> str:
        """What a reviewer is told about the printed link."""
        return {
            LinkOrigin.ISSUER_DOMAIN: (
                "The link printed on the document is on the issuer's registered domain."
            ),
            LinkOrigin.UNRECOGNISED_DOMAIN: (
                "The link printed on the document is not on a domain registered to "
                "this issuer. Use the issuer's own verification address below rather "
                "than the printed link."
            ),
            LinkOrigin.MALFORMED: (
                "The link printed on the document could not be read as a web address. "
                "Use the issuer's own verification address below."
            ),
            LinkOrigin.ABSENT: "The document carries no printed verification link.",
        }[self]

    @property
    def steer_to_registry_url(self) -> bool:
        """True when the reviewer should be pointed at our URL, not the printed one."""
        return self in (LinkOrigin.UNRECOGNISED_DOMAIN, LinkOrigin.MALFORMED)


class AddressSource(str, Enum):
    """Where the address of a certificate's page came from.

    Only BUILT is assembled by this system, from an identifier read off the page.
    The other three arrive whole - two from the document and one from the student -
    and are opened only once they sit on the issuer's registered domains.
    """

    BUILT = "built"
    QR_CODE = "qr_code"  # decoded from the QR code printed on the certificate
    PRINTED = "printed"  # printed on the certificate as text, or as a PDF link
    GIVEN = "given"  # typed or pasted by the student: a badge or share link

    @property
    def where(self) -> str:
        """The address described for a reviewer, completing "…for this certificate, …"."""
        return {
            AddressSource.BUILT: "at the address built from its identifier",
            AddressSource.QR_CODE: "at the address in its QR code",
            AddressSource.PRINTED: "at the address printed on it",
            AddressSource.GIVEN: "at the link the student gave for it",
        }[self]


@dataclass(frozen=True)
class IssuerLink:
    """Where to go to check one identifier, and what to do on arrival."""

    url: str
    issuer_name: str
    is_search_form: bool = False
    identifier: str = ""
    # The issuer's page checks the certificate by reading its QR code rather than
    # by looking an identifier up (src/verification/signed_qr.py).
    scans_qr: bool = False
    source: AddressSource = AddressSource.BUILT

    @property
    def from_qr(self) -> bool:
        """True when the address was read out of the certificate's QR code."""
        return self.source is AddressSource.QR_CODE

    @property
    def is_given_whole(self) -> bool:
        """True when the address arrived complete rather than being built here."""
        return self.source is not AddressSource.BUILT

    @property
    def instruction(self) -> str:
        """What the reviewer does once the page is open."""
        if self.scans_qr:
            return (
                f"{self.issuer_name} checks a certificate by scanning its QR code on "
                "the page that opens."
            )
        if self.is_given_whole:
            return (
                f"Opens {self.issuer_name}'s own page for this certificate, "
                f"{self.source.where}."
            )
        if not self.is_search_form:
            return f"Opens {self.issuer_name}'s record for this identifier."
        if self.identifier:
            return (
                f"{self.issuer_name} verifies by search. Enter {self.identifier} "
                "on the page that opens."
            )
        return (
            f"{self.issuer_name} verifies by search. Enter the identifier "
            "on the page that opens."
        )


@dataclass(frozen=True)
class PageCapture:
    """A picture of the issuer's own page, taken the moment this system opened it.

    The reason it exists is the committee, not the system. "Issuer-confirmed" on a
    badge asks a reviewer to take this system's word; a picture of the issuer's page
    with the holder's name on it lets them read the issuer's answer for themselves,
    which is the claim design rules §2 rule 2 allows this system to make.

    It is the page as the issuer's own site rendered it. The one thing added is an
    outline around the holder's name where it was found, and ``marked`` says whether
    one was drawn, so nobody has to guess which marks are the issuer's.

    It shows a student's name, so it is held exactly as long as the documents are
    and deleted with them (design rules §5). It never enters a cache.
    """

    url: str  # the address that was opened
    final_url: str  # where the page ended up, after any redirect
    issuer_name: str
    captured_at: str  # ISO-8601, UTC, to the second
    image: bytes = field(repr=False)  # PNG; kept out of repr so a log line stays a line
    # Whether a name had been read off the certificate to look for at all.
    name_sought: bool = False
    names_holder: bool = False
    marked: bool = False
    media_type: str = "image/png"
    # The page's visible words, so a reviewer's screen can say whether the name
    # given in the nomination appears on it when none could be read off the
    # certificate. Held and deleted with the picture, which shows the same words.
    page_text: str = field(default="", repr=False)
    # Where the opened address came from. A reviewer weighs a link the student
    # pasted differently from one printed by the issuer, so the caption says which.
    address_source: str = ""


@dataclass(frozen=True)
class DocumentVerification:
    """Everything that can be said about one document's checkability.

    Attaches to a ``document_id`` - a content hash - and never to a student, so a
    flag travels with a page rather than with a person (design rules §2, rule 8).
    """

    document_id: str
    tier: VerificationTier
    issuer_name: str = ""
    identifier: str = ""
    link: IssuerLink | None = None
    outcome: CheckOutcome = CheckOutcome.NOT_ATTEMPTED
    printed_link_origin: LinkOrigin = LinkOrigin.ABSENT
    printed_link: str = ""
    notes: tuple[str, ...] = ()

    # Whether an automatic lookup may be made at all. False for a search form, for
    # an address not yet confirmed against a real credential, and - the case that
    # matters most - for an identifier read at low confidence, where a lookup would
    # return nothing and read to a human like a record that does not exist.
    may_fetch: bool = False

    # False when the identifier itself was read at low confidence. Separate from
    # may_fetch because it changes what a *person* is asked to do, not only what
    # the system is allowed to do: the characters have to be confirmed against the
    # page before any lookup - automatic or manual - means anything.
    identifier_confirmed: bool = True

    # What the tier and the check came to, where the generic sentences would
    # misdescribe them. A signature read off a QR code was not an endpoint
    # answering, and its link opens a scanner rather than a record - saying
    # otherwise would be a small untruth on the lines a reviewer reads first.
    tier_detail: str = ""
    outcome_detail: str = ""

    # True when the check ended somewhere only a person can settle that no outcome
    # names - a signature that does not check against the key held, or one that
    # checks for a name written differently from the page's.
    asks_for_a_person: bool = False

    # The issuer's page as it looked when it was opened, where a browser opened it
    # (src/verification/capture.py). Never serialised with the rest: the picture is
    # stored beside the documents and served on its own authorised route.
    capture: PageCapture | None = None

    @property
    def badge(self) -> str:
        """Short text for the reviewer's list."""
        if self.tier.is_source_backed and self.issuer_name:
            return f"{self.tier.label} - {self.issuer_name}"
        return self.tier.label

    @property
    def needs_reviewer_attention(self) -> bool:
        """True when a person should look at this before the document is relied on.

        True for a lookup that found nothing and for a printed link that is not on
        the issuer's domain. Neither is a finding against the document; both are
        places where only a person can settle the matter.
        """
        return (
            self.outcome in (CheckOutcome.NO_RECORD, CheckOutcome.UNREACHABLE)
            or self.printed_link_origin.steer_to_registry_url
            or not self.identifier_confirmed
            or self.asks_for_a_person
        )

    def lines(self) -> tuple[str, ...]:
        """The reviewer-facing explanation, in reading order."""
        parts = [self.tier_detail or self.tier.committee_note]
        if self.tier.is_source_backed:
            parts.append(self.outcome_detail or self.outcome.message)
        if self.printed_link_origin is not LinkOrigin.ABSENT:
            parts.append(self.printed_link_origin.message)
        parts.extend(self.notes)
        return tuple(parts)
