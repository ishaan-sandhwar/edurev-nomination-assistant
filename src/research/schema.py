"""What the research engine found out about one document, and where each part came from.

A student uploads a certificate and wants to know two things: what is this worth,
and where do I put it. The suggester in ``src/suggest`` answers the second from
the kind of document alone - a MOOC certificate could support NPTEL/MOOC, prior
learning or a grade upgradation. That is true of every certificate, so it cannot
tell an AWS Associate from a free platform course, and the difference is the whole
of the student's decision.

This layer finds out the difference: which credential it is, whether it is on the
University's MOOC list for one of the student's courses, and what its exam costs.
Every one of those answers carries its source, because they are not equally firm:

* read off the document itself,
* the University's own MOOC list, as this system holds it,
* the catalogue researched on 23 September 2026 from issuers' own pages,
* researched on this laptop when the credential first arrived, and kept,
* the local model's reading with no page behind it,
* the student's record at the seam, and
* practice reported by the author and not written in the Manual.

A reviewer who sees "Rs 12,829.50 - AWS pricing page" and a student who sees
"reported practice - the school decides" are being told different kinds of thing,
and the interface must never render them the same way.

Nothing here decides anything. A finding ranks categories and preselects one; the
student changes it with one click, every category stays open, and nothing is
submitted (design rules §2, rules 1, 3, 6 and 7).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from src.schemas import Category
from src.suggest.schema import SuggestionSet

# The two lines the author reported on 23 September 2026 (docs/data_gaps.md §5a):
# a paid industry certification from Rs 2,000 carries real weight toward a grade
# upgradation, and from Rs 10,000 it is the strongest case there is. Not in the
# Manual, which says only "as recommended by the school" (criteria.md §8 row 5), so
# they live here and not in src/eligibility/constants.py, which holds published
# thresholds only.
FEE_PAID_MIN_INR = 2_000
FEE_PREMIUM_MIN_INR = 10_000


class CredentialKind(str, Enum):
    """What kind of credential a certificate turned out to be."""

    # On the University's MOOC list against one of the student's courses - the
    # MOOCs the school selected because their syllabus matches (docs/img/7.png).
    LISTED_MOOC = "listed_mooc"
    # NPTEL or SWAYAM, with a proctored exam, but not found on the list this system
    # holds. The list is partial, so this is not "not listed".
    UNIVERSITY_MOOC = "university_mooc"
    # A proctored exam from a certification body: AWS, Microsoft, Cisco, CompTIA...
    INDUSTRY_CERTIFICATION = "industry_certification"
    # A course completion on a learning platform: Coursera, Udemy, Springboard...
    PLATFORM_COURSE = "platform_course"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        """The kind in the student's words."""
        return {
            CredentialKind.LISTED_MOOC: "MOOC on your UMS list",
            CredentialKind.UNIVERSITY_MOOC: "University MOOC (NPTEL / SWAYAM)",
            CredentialKind.INDUSTRY_CERTIFICATION: "Industry certification",
            CredentialKind.PLATFORM_COURSE: "Online course certificate",
            CredentialKind.UNKNOWN: "Certificate",
        }[self]


class FeeTier(str, Enum):
    """Where an exam fee sits against the two reported-practice lines."""

    UNKNOWN = "unknown"
    FREE = "free"
    LOW = "low"  # below Rs 2,000
    PAID = "paid"  # Rs 2,000 to Rs 9,999
    PREMIUM = "premium"  # Rs 10,000 or more

    @property
    def label(self) -> str:
        """The tier in the student's words."""
        return {
            FeeTier.UNKNOWN: "fee not known yet",
            FeeTier.FREE: "free",
            FeeTier.LOW: "under Rs 2,000",
            FeeTier.PAID: "Rs 2,000 or more",
            FeeTier.PREMIUM: "Rs 10,000 or more",
        }[self]


class FactSource(str, Enum):
    """Where one fact came from. Ordered from the document outwards."""

    DOCUMENT = "document"
    UMS_LIST = "ums_list"
    CATALOGUE = "catalogue"
    RESEARCHED = "researched"
    MODEL = "model"
    RECORD = "record"
    MANUAL = "manual"
    PRACTICE = "practice"

    @property
    def label(self) -> str:
        """How the interface names the source."""
        return {
            FactSource.DOCUMENT: "read from your file",
            FactSource.UMS_LIST: "University MOOC list",
            FactSource.CATALOGUE: "our list of known certifications",
            FactSource.RESEARCHED: "looked up online",
            FactSource.MODEL: "our best reading, with no source page",
            FactSource.RECORD: "your record",
            FactSource.MANUAL: "EDU Revolution Manual",
            FactSource.PRACTICE: "from past decisions, not in the Manual",
        }[self]


class ResearchStatus(str, Enum):
    """Whether anything is still being looked up for this document."""

    COMPLETE = "complete"  # nothing left to find out
    RESEARCHING = "researching"  # a lookup is running on this laptop now
    OFF = "off"  # the credential is not known and research is switched off
    UNAVAILABLE = "unavailable"  # research ran and found nothing it could use


@dataclass(frozen=True)
class Fact:
    """One thing the engine knows about the document, with its source."""

    label: str
    value: str
    source: FactSource
    link: str = ""


@dataclass(frozen=True)
class Fee:
    """What a credential's exam costs, in its own currency and in rupees."""

    amount: float
    currency: str
    inr: int | None  # None when the currency could not be converted
    note: str = ""
    # Where the fee was read. Carried by the fee itself rather than by the profile,
    # because the two often come from different places: the catalogue can know a
    # credential is an industry certification while its price is looked up later,
    # and "what it is" must not borrow the lookup's label when the lookup only
    # found the price.
    source: FactSource = FactSource.CATALOGUE
    url: str = ""
    source_kind: str = ""  # "issuer" or "third_party"
    checked_on: str = ""

    @property
    def tier(self) -> FeeTier:
        """Where the fee sits against Rs 2,000 and Rs 10,000."""
        if self.inr is None:
            return FeeTier.UNKNOWN
        if self.inr <= 0:
            return FeeTier.FREE
        if self.inr < FEE_PAID_MIN_INR:
            return FeeTier.LOW
        if self.inr < FEE_PREMIUM_MIN_INR:
            return FeeTier.PAID
        return FeeTier.PREMIUM

    def display(self) -> str:
        """The fee as a student reads it: "USD 150 (about Rs 12,830)"."""
        if self.amount <= 0:
            return "Free"
        if self.currency == "INR":
            return f"Rs {self.amount:,.2f}".replace(".00", "")
        shown = f"{self.currency} {self.amount:,.2f}".replace(".00", "")
        return f"{shown} (about Rs {self.inr:,})" if self.inr is not None else shown


@dataclass(frozen=True)
class CredentialProfile:
    """What one credential is, as far as the catalogue or a lookup can say."""

    issuer: str
    credential: str
    kind: CredentialKind
    origin: str = ""  # "international", "national" or unknown
    proctored: bool | None = None
    fee: Fee | None = None
    # Where the kind, proctoring and origin came from. The fee carries its own.
    source: FactSource = FactSource.CATALOGUE
    source_url: str = ""
    source_kind: str = ""  # "issuer" or "third_party" for a catalogue row
    checked_on: str = ""
    catalogue_id: str = ""

    @property
    def fee_tier(self) -> FeeTier:
        """The fee's tier, or UNKNOWN when no fee is known."""
        return self.fee.tier if self.fee is not None else FeeTier.UNKNOWN


@dataclass(frozen=True)
class MoocListing:
    """One row of the University's MOOC list: a MOOC mapped to one course."""

    course_code: str
    course_title: str
    mooc_title: str
    provider: str = ""
    url: str = ""
    syllabus_mapping_percent: float | None = None


@dataclass(frozen=True)
class MoocMatch:
    """A certificate found on the MOOC list, and how it was recognised."""

    listing: MoocListing
    matched_on: str


@dataclass(frozen=True)
class Pick:
    """The category the form opens in, and what goes with it.

    A preselection, never a decision. The student sees why, changes it with one
    click, and nothing here is submitted (design rules §2, rules 3 and 6).
    """

    category: Category
    grade_up_route: str = ""
    grade_up_level: str = ""
    seeks_full_course_equivalence: bool | None = None
    claimed_course_code: str = ""
    benefit: str = ""
    benefit_source: FactSource = FactSource.MANUAL
    practice: str = ""  # reported practice, always labelled as such where shown


@dataclass(frozen=True)
class Finding:
    """Everything the engine worked out about one document."""

    document_id: str
    headline: str
    kind: str
    kind_label: str
    facts: tuple[Fact, ...]
    ranking: SuggestionSet
    pick: Pick | None
    raises: tuple[str, ...]
    status: ResearchStatus
    note: str = ""
    # True for a certificate whose fee counts (engine.FEE_SHOWN) and nothing knows
    # yet, so a receipt in the same packet can be offered to it.
    needs_fee: bool = False
    # How Grade Upgradation would read this document - its route and level - whichever
    # category ranks first, so a student who chose Grade Upgradation sees the type
    # read from the page rather than "upload a document" under the one they uploaded
    # (7 October 2026). Empty when nothing on the page places it.
    grade_up_route: str = ""
    grade_up_level: str = ""
