"""Deep Document Intelligence: what a document is, what it is worth, where it fits.

The suggester in ``src/suggest`` ranks categories from the kind of document. For a
patent, a bank statement or an admit card that is already most of the answer, and
this layer adds the level the page states and a preselected route. For a
certificate it is not: every certificate is "a MOOC certificate" to the suggester,
so an AWS Associate, a free platform course and an NPTEL course on the student's
own UMS list all used to open in the same category.

What decides a certificate, in order:

1. **Is it on the University's MOOC list for one of the student's courses?** Then
   it is what NPTEL/MOOC is for, and the course it counts for is known
   (criteria.md §4; ``mooc_list.py``).
2. **What kind of credential is it?** A proctored industry certification, a
   university MOOC, or a course completion on a learning platform
   (``catalogue.py``, or a lookup on this laptop - ``lookup.py``).
3. **What does its exam cost?** Rs 2,000 and Rs 10,000 are the two lines the
   author reported on 23 September 2026 (docs/data_gaps.md §5a): a paid industry
   certification from Rs 2,000 carries real weight toward a grade upgradation,
   and from Rs 10,000 it is the strongest case. An ordinary course completion is
   prior learning.

The kind decides the base ranking and the fee moves Grade Upgradation within it.
The weights are in ``CREDENTIAL_ROUTES`` and ``FEE_BONUS`` below, as numbers a
reader can check against the orderings the tests pin.

Rule 7 holds throughout. Every category a certificate could support stays in the
ranking - a free course still lists Grade Upgradation, below prior learning, with
the reason - and the preselection is one click from any other choice.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Final

from src.eligibility.constants import MIN_CGPA
from src.eligibility.matrices import GradeUpCategory, grade_up_benefit
from src.extraction.pipeline import TAKING_PART_PREFIX, is_participation_certificate
from src.extraction.schema import (
    DOCUMENT_TYPE_LABELS,
    DocumentType,
    Extraction,
    reads_as_a_label,
)
from src.learning.typed_levels import learned_level_on
from src.research import store
from src.research.catalogue import Catalogue, CatalogueEntry, load_catalogue, normalise
from src.research.levels import grade_up_route, is_competition
from src.research.lookup import LookupRequest, research_enabled, start
from src.research.mooc_list import MoocList, load_mooc_list
from src.research.receipt import amount_paid
from src.research.schema import (
    FEE_PAID_MIN_INR,
    FEE_PREMIUM_MIN_INR,
    CredentialKind,
    CredentialProfile,
    Fact,
    FactSource,
    Fee,
    FeeTier,
    Finding,
    MoocMatch,
    Pick,
    ResearchStatus,
)
from src.schemas import Category
from src.suggest.route import suggest
from src.suggest.schema import CategorySuggestion, Evidence, Reason, SuggestionSet

logger = logging.getLogger(__name__)

# How much of the page is read for matching. A certificate says what it is in its
# first few hundred words; a long appendix only adds chances of a false match.
MAX_TEXT_CHARS = 6_000

NOTE = (
    "Read from your file and checked against what this system knows about the "
    "credential. It suggests; you decide - every category stays open, and "
    "nothing is submitted until you submit it."
)

Route = tuple[Category, float, str]

# The base ranking for each kind of credential. The first entry is the reading the
# kind is for; the others stay, lower, because each is a real route the criteria
# admit - removing one would decide against the student (design rules §2, rule 7).
CREDENTIAL_ROUTES: Final[dict[CredentialKind, tuple[Route, ...]]] = {
    CredentialKind.LISTED_MOOC: (
        (
            Category.NPTEL_MOOC,
            2.0,
            # criteria.md §4
            "On the University's MOOC list for one of your courses - exactly what "
            "NPTEL / MOOC is for",
        ),
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            0.55,
            # criteria.md §7
            "NPTEL and SWAYAM courses also count as prior learning",
        ),
        (
            Category.GRADE_UPGRADATION,
            0.40,
            # criteria.md §8 row 6
            "A proctored certification can upgrade a grade once you hold B+ in the "
            "mapped course",
        ),
    ),
    CredentialKind.UNIVERSITY_MOOC: (
        (
            Category.NPTEL_MOOC,
            1.0,
            # criteria.md §4
            "NPTEL and SWAYAM are the platforms this category names; the Head of School "
            "decides which course it maps to",
        ),
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            0.55,
            # criteria.md §7
            "NPTEL and SWAYAM courses also count as prior learning",
        ),
        (
            Category.GRADE_UPGRADATION,
            0.40,
            # criteria.md §8 row 6
            "A proctored certification can upgrade a grade once you hold B+ in the "
            "mapped course",
        ),
    ),
    CredentialKind.INDUSTRY_CERTIFICATION: (
        (
            Category.GRADE_UPGRADATION,
            0.60,
            # criteria.md §8 row 5
            "An industry certification can upgrade a grade, as the school recommends",
        ),
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            0.80,
            # criteria.md §7
            "AWS, Azure, GCP, CISSP, CEH, CompTIA, SAP, Cisco and Oracle certifications "
            "count as prior learning",
        ),
        (
            Category.NPTEL_MOOC,
            0.40,
            # criteria.md §4
            "Certifications count here too, when the University has mapped one to a "
            "course",
        ),
    ),
    CredentialKind.PLATFORM_COURSE: (
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            1.0,
            # criteria.md §7
            "A completed online course counts as prior learning (at least 12 hours, "
            "where the certificate states a duration)",
        ),
        (
            Category.NPTEL_MOOC,
            0.55,
            # criteria.md §4
            "Applies if the University lists this course against one of yours",
        ),
        (
            Category.GRADE_UPGRADATION,
            0.40,
            # criteria.md §8
            "Certifications are graded as the school recommends; a course completion "
            "rarely qualifies on its own",
        ),
    ),
    # A certificate nothing has placed yet. Read as an ordinary course until the
    # lookup says otherwise, because that is what most unplaced certificates are,
    # and NPTEL/MOOC is for the MOOCs the University lists (data_gaps.md §5a).
    CredentialKind.UNKNOWN: (
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            1.0,
            # criteria.md §7
            "A completed course or certification counts as prior learning",
        ),
        (
            Category.NPTEL_MOOC,
            0.55,
            # criteria.md §4
            "Applies if the University lists it against one of your courses",
        ),
        (
            Category.GRADE_UPGRADATION,
            0.50,
            # criteria.md §8 row 5
            "Certifications are graded as the school recommends - more likely if this "
            "is a paid industry certification",
        ),
    ),
}

# What the exam fee adds to Grade Upgradation, by kind. An industry certification
# whose fee is not yet known still gets most of the paid bonus, because nearly
# every one is paid; a free one gets none, which puts prior learning first.
FEE_BONUS: Final[dict[CredentialKind, dict[FeeTier, float]]] = {
    CredentialKind.INDUSTRY_CERTIFICATION: {
        FeeTier.FREE: 0.0,
        FeeTier.LOW: 0.1,
        FeeTier.UNKNOWN: 0.4,
        FeeTier.PAID: 0.6,
        FeeTier.PREMIUM: 1.0,
    },
    CredentialKind.PLATFORM_COURSE: {FeeTier.PAID: 0.3, FeeTier.PREMIUM: 1.0},
}

# The kinds whose fee a finding shows, and so the kinds a receipt is offered to. A
# MOOC on the University's list, or NPTEL's, is placed by the list and its proctored
# exam, never by what it cost.
FEE_SHOWN: Final[frozenset[CredentialKind]] = frozenset(
    {
        CredentialKind.INDUSTRY_CERTIFICATION,
        CredentialKind.PLATFORM_COURSE,
        CredentialKind.UNKNOWN,
    }
)

PRACTICE_PAID = (
    f"Paid industry certifications from Rs {FEE_PAID_MIN_INR:,} carry real weight "
    "toward a grade upgradation."
)
PRACTICE_PREMIUM = (
    f"Certifications costing Rs {FEE_PREMIUM_MIN_INR:,} or more have been recommended "
    "for a grade up in any course, or one grade up in two to three courses."
)
PRACTICE_LISTED = (
    "A completed MOOC from the University's list has earned the whole course's "
    "marks, or all of its CA marks - which one depends on the MOOC."
)
PRACTICE_PLATFORM = "An ordinary online course certificate is treated as prior learning."

# One published line per category, for the preselected category's card. Each is
# docs/criteria.md in fewer words, without its section number: the student reads
# the benefit, not the layout of this project's transcription.
CATEGORY_BENEFITS: Final[dict[Category, str]] = {
    Category.REVENUE_GENERATION: (
        # criteria.md §3
        "From 1 CA equivalence (Rs 5,000) up to complete course equivalence (over "
        "Rs 1,25,000), by how much you earned"
    ),
    Category.INTERNSHIP_BEYOND_CURRICULUM: (
        # criteria.md §6
        "Set by stipend, duration and organisation - from full CA marks to grade "
        "upgradations"
    ),
    Category.PROJECTS: (
        # criteria.md §5
        "Up to 2 course equivalences, or CA equivalence in up to 3 courses"
    ),
    Category.COMMUNITY_SERVICE: (
        # criteria.md §9
        "Course equivalence in CDP in the first year, one grade upgradation in CDP "
        "after it"
    ),
    Category.ATTENDANCE_BENEFIT_10_PERCENT: (
        # criteria.md §10
        "Up to 10% attendance relaxation, credited at the end of term"
    ),
    Category.DUTY_LEAVE: (
        # criteria.md §11
        "Duty leave for the exam days and travel days, up to 3 days for a "
        "competitive exam"
    ),
    Category.RECOGNITION_OF_PRIOR_LEARNING: (
        # criteria.md §7
        "A complete course waiver, after the RPL exam at B+ or above; the final grade "
        "is the best of three evaluations"
    ),
    Category.GRADE_UPGRADATION: "As the school recommends",  # criteria.md §8
}

EXAM_DOCUMENTS: Final[frozenset[DocumentType]] = frozenset(
    {DocumentType.ADMIT_CARD, DocumentType.APPLICATION_FORM, DocumentType.SCORE_CARD}
)

# One name per type, kept with the type itself (src/extraction/schema.py).
DOCUMENT_LABELS: Final[dict[DocumentType, str]] = DOCUMENT_TYPE_LABELS


def _cgpa(standing: Mapping[str, object] | None) -> float | None:
    """The CGPA held at the seam, or None."""
    value = (standing or {}).get("cgpa")
    try:
        return float(value) if value is not None and str(value).strip() else None
    except (TypeError, ValueError):
        return None


def _page(extraction: Extraction, text: str, signed_issuer: str, signed_course: str) -> str:
    """Everything that names the credential: the fields read, the signed record, the page."""
    parts = [
        extraction.value("role") or "",
        extraction.value("organization") or "",
        extraction.value("issuing_authority") or "",
        extraction.value("verification_id") or "",
        signed_issuer,
        signed_course,
        text[:MAX_TEXT_CHARS],
    ]
    return "\n".join(part for part in parts if part)


def without_names(text: str, names: tuple[str, ...]) -> str:
    """The text with every word of the given people's names taken out.

    A layout pattern that reads the credential's title can run past it onto the
    next line, and on several certificates that line is the holder's name. What is
    searched for and kept is about the credential, so the names go before either.
    """
    words = {
        word.lower()
        for name in names
        for word in re.findall(r"[A-Za-z][A-Za-z.'-]+", name or "")
        if len(word) >= 2
    }
    if not words:
        return text
    kept = [token for token in text.split() if token.strip(".,:;-").lower() not in words]
    return " ".join(kept).strip(" -:")


def _credential_name(
    extraction: Extraction,
    signed_course: str,
    entry: CatalogueEntry | None,
    page: str,
    names: tuple[str, ...],
) -> str:
    """What the credential is called: the title printed, else what the catalogue matched.

    For an industry certification the catalogue's own match - "CompTIA Security+" -
    is the check on the field: a title that does not contain it ran somewhere else.
    For a course platform the match is only the platform's name, so the printed
    course title stands on its own.
    """
    named = entry.named_in(page) if entry is not None else ""
    industry = entry is not None and entry.kind is CredentialKind.INDUSTRY_CERTIFICATION
    for candidate in (signed_course, extraction.value("role") or ""):
        cleaned = without_names(" ".join(candidate.split()).strip(" -:"), names)
        if not 4 <= len(cleaned) <= 120 or reads_as_a_label(cleaned):
            continue
        if industry and named and named.lower() not in cleaned.lower():
            continue
        return cleaned
    if industry and named:
        return without_names(named, names)
    return entry.family if entry else ""


def _issuer_name(
    extraction: Extraction, signed_issuer: str, entry: CatalogueEntry | None, names: tuple[str, ...]
) -> str:
    """Who issued it: the catalogue's name when known, else what the page printed."""
    if entry is not None:
        return entry.issuer
    printed = (
        signed_issuer
        or extraction.value("organization")
        or extraction.value("issuing_authority")
        or ""
    )
    return without_names(printed.strip(), names)


def _learned(key: str) -> store.LearnedCredential | None:
    """The learned row for a credential, or None - never an error for a student."""
    try:
        return store.get(key)
    except Exception as error:  # a locked or missing table must not fail an upload
        logger.info("Learned research unavailable: %s", type(error).__name__)
        return None


@dataclass(frozen=True)
class Resolved:
    """What is known about a credential, and how far finding out has got."""

    profile: CredentialProfile | None
    status: ResearchStatus
    # True once a lookup has finished for this credential - so a fee still missing
    # is "not found on the pages read", not "not researched yet".
    searched: bool = False
    # True when the page did not give both an issuer and a title, so nothing was
    # looked up and nothing will be.
    unnamed: bool = False


def resolve_profile(
    extraction: Extraction,
    page: str,
    *,
    signed_issuer: str = "",
    signed_course: str = "",
    names: tuple[str, ...] = (),
    catalogue: Catalogue,
    learned: Callable[[str], store.LearnedCredential | None] = _learned,
    begin: Callable[[LookupRequest], bool] = start,
) -> Resolved:
    """What the credential is, from the catalogue, what was learned, or a new lookup."""
    names = (*names, extraction.value("holder_name") or "")
    entry = catalogue.match(page)
    issuer = _issuer_name(extraction, signed_issuer, entry, names)
    credential = _credential_name(extraction, signed_course, entry, page, names)
    profile = entry.profile(credential) if entry is not None else None

    if profile is not None and profile.fee is not None:
        return Resolved(profile, ResearchStatus.COMPLETE)
    # Nothing is looked up without both halves of a name. A title with no issuer
    # searched the web for "Duration" - a field label an LPU CoLab certificate
    # printed beside its course - and kept a price from a page about another exam,
    # learned under a key every issuer's "Duration" would share.
    if not issuer or not credential or reads_as_a_label(credential):
        return Resolved(profile, ResearchStatus.COMPLETE, unnamed=True)

    # What is looked up, and what it is learned under: for an industry certification
    # the words the catalogue matched - "CompTIA Security+" - because every holder's
    # certificate prints those, while the full title varies from one to the next.
    named = (
        without_names(entry.named_in(page), names)
        if entry is not None and entry.kind is CredentialKind.INDUSTRY_CERTIFICATION
        else ""
    )
    lookup_name = named or credential or (entry.family if entry else "")
    key = store.credential_key(issuer, lookup_name)
    row = learned(key)
    searched = row is not None and row.status is not store.LookupStatus.RESEARCHING
    if row is not None and row.profile is not None:
        found = row.profile
        # The catalogue's word on what the credential is stands; the lookup adds
        # the fee, which carries its own source.
        profile = (
            found
            if profile is None
            else replace(
                profile,
                origin=profile.origin or found.origin,
                proctored=profile.proctored if profile.proctored is not None else found.proctored,
                fee=found.fee,
            )
        )
        if row.status is not store.LookupStatus.RESEARCHING:
            return Resolved(profile, ResearchStatus.COMPLETE, searched=True)

    request = LookupRequest(
        key=key,
        issuer=issuer,
        credential=lookup_name,
        research_urls=entry.research_urls if entry is not None else (),
        known_kind=entry.kind if entry is not None else CredentialKind.UNKNOWN,
        known_origin=entry.origin if entry is not None else "",
        known_proctored=entry.proctored if entry is not None else None,
    )
    if row is not None and row.status is store.LookupStatus.RESEARCHING:
        return Resolved(profile, ResearchStatus.RESEARCHING)
    if row is not None and row.status is store.LookupStatus.NOTHING_FOUND:
        # Tried recently and found nothing; start() retries once the row is due.
        running = begin(request)
        return Resolved(
            profile,
            ResearchStatus.RESEARCHING if running else ResearchStatus.UNAVAILABLE,
            searched=not running,
        )
    if not research_enabled():
        return Resolved(profile, ResearchStatus.OFF if profile is None else ResearchStatus.COMPLETE)
    running = begin(request)
    return Resolved(
        profile,
        ResearchStatus.RESEARCHING if running else ResearchStatus.COMPLETE,
        searched=searched and not running,
    )


def _carried(base: SuggestionSet) -> dict[Category, list[Reason]]:
    """Reasons from the base ranking worth keeping on top of a credential's own."""
    carried: dict[Category, list[Reason]] = {}
    for suggestion in base.suggestions:
        for reason in suggestion.reasons:
            if reason.evidence is Evidence.APPROVED_PRECEDENT:
                carried.setdefault(suggestion.category, []).append(reason)
    return carried


def credential_ranking(
    kind: CredentialKind,
    profile: CredentialProfile | None,
    match: MoocMatch | None,
    base: SuggestionSet,
) -> SuggestionSet:
    """Rank the categories a certificate supports, from what the credential is."""
    collected: dict[Category, list[Reason]] = {}
    for category, weight, why in CREDENTIAL_ROUTES[kind]:
        detail = why
        if category is Category.NPTEL_MOOC and match is not None:
            listing = match.listing
            course = f"{listing.course_code} {listing.course_title}".strip()
            detail = f"{why}: {course}, matched on {match.matched_on}"
        collected.setdefault(category, []).append(
            Reason(evidence=Evidence.RESEARCH, detail=detail, weight=weight)
        )

    tier = profile.fee_tier if profile is not None else FeeTier.UNKNOWN
    bonus = FEE_BONUS.get(kind, {}).get(tier, 0.0)
    if bonus:
        fee_line = (
            f"The exam fee is {profile.fee.display()}"
            if profile is not None and profile.fee is not None
            else (
                "Industry certification exams are almost always paid; "
                "this one's fee is not known yet"
            )
        )
        practice = PRACTICE_PREMIUM if tier is FeeTier.PREMIUM else PRACTICE_PAID
        collected[Category.GRADE_UPGRADATION].append(
            Reason(
                evidence=Evidence.RESEARCH,
                detail=f"{fee_line} - {practice} (from past decisions, not in the Manual)",
                weight=bonus,
            )
        )

    for category, reasons in _carried(base).items():
        collected.setdefault(category, []).extend(reasons)

    suggestions = tuple(
        sorted(
            (
                CategorySuggestion(
                    category=category,
                    score=round(sum(reason.weight for reason in reasons), 4),
                    reasons=tuple(reasons),
                )
                for category, reasons in collected.items()
            ),
            key=lambda item: (-item.score, item.category.value),
        )
    )
    method = "research+precedent" if "precedent" in base.method else "research"
    return SuggestionSet(
        document_id=base.document_id,
        suggestions=suggestions,
        method=method,
        notes=base.notes if "precedent" in base.method else (),
    )


# A certificate of a result in a technical competition. The credential routes
# assume a course; a placing in a hackathon is a row of the Grade Upgradation table
# instead (criteria.md §8 row 4), and hackathons and innovation challenges are also a
# kind of project the Manual names (criteria.md §5).
COMPETITION_ROUTES: Final[tuple[Route, ...]] = (
    (
        Category.GRADE_UPGRADATION,
        1.0,
        "A 1st, 2nd or 3rd position in a technical competition or hackathon is on the "
        "Grade Upgradation table; an award the table does not list goes to the Committee",
    ),
    (
        Category.PROJECTS,
        0.55,
        "Hackathons and innovation challenges are a kind of project the Manual names",
    ),
)

COMPETITION_LABEL = "Certificate from a competition"

# What the student still has to say, in the Manual's terms - never a refusal.
COMPETITION_RAISE = (
    "Choose the level: the table grades a 1st, 2nd or 3rd position by the organiser's "
    "tier. An award it does not list can be typed in, and the Committee decides what "
    "it earns."
)


def competition_ranking(base: SuggestionSet) -> SuggestionSet:
    """Rank the categories a competition result supports: Grade Upgradation first."""
    collected: dict[Category, list[Reason]] = {}
    for category, weight, why in COMPETITION_ROUTES:
        collected.setdefault(category, []).append(
            Reason(evidence=Evidence.RESEARCH, detail=why, weight=weight)
        )
    for category, reasons in _carried(base).items():
        collected.setdefault(category, []).extend(reasons)
    suggestions = tuple(
        sorted(
            (
                CategorySuggestion(
                    category=category,
                    score=round(sum(reason.weight for reason in reasons), 4),
                    reasons=tuple(reasons),
                )
                for category, reasons in collected.items()
            ),
            key=lambda item: (-item.score, item.category.value),
        )
    )
    method = "research+precedent" if "precedent" in base.method else "research"
    return SuggestionSet(
        document_id=base.document_id,
        suggestions=suggestions,
        method=method,
        notes=base.notes if "precedent" in base.method else (),
    )


def with_standing(
    ranking: SuggestionSet, document_type: DocumentType, cgpa: float | None
) -> SuggestionSet:
    """Let the student's CGPA order the two exam categories. It adds; it never removes."""
    if document_type not in EXAM_DOCUMENTS or cgpa is None:
        return ranking
    bar = MIN_CGPA[Category.ATTENDANCE_BENEFIT_10_PERCENT]
    if cgpa >= bar:
        target = Category.ATTENDANCE_BENEFIT_10_PERCENT
        detail = (
            f"Your CGPA of {cgpa:g} meets the {bar:.1f} the 10% Attendance Benefit "
            "asks for"
        )
    else:
        target = Category.DUTY_LEAVE
        detail = (
            f"The 10% Attendance Benefit asks for a CGPA of {bar:.1f} by the end of term; "
            "Duty Leave sets no CGPA bar"
        )
    reason = Reason(evidence=Evidence.STUDENT_RECORD, detail=detail, weight=0.2)
    merged = [
        CategorySuggestion(
            category=item.category,
            score=round(item.score + reason.weight, 4),
            reasons=(*item.reasons, reason),
        )
        if item.category is target
        else item
        for item in ranking.suggestions
    ]
    merged.sort(key=lambda item: (-item.score, item.category.value))
    return SuggestionSet(
        document_id=ranking.document_id,
        suggestions=tuple(merged),
        method=ranking.method,
        notes=ranking.notes,
    )


def route_and_level(
    document_type: DocumentType, page: str, profile: CredentialProfile | None = None
) -> tuple[str, str]:
    """The route and level read off the page, and a level the Committee accepted before.

    The table's own levels are read first (src/research/levels.py). Where the page
    gives none of them, words the Committee has accepted for this route are looked
    for on the page itself - "Best Pipeline Position", once a decision has taught
    it - so the level is filled from what this page prints, never from what another
    student typed.
    """
    route, level = grade_up_route(document_type, page, profile)
    if route and not level:
        level = learned_level_on(route, page)
    return route, level


def _grade_up_benefit(route: str, level: str) -> str:
    """The published row for a route and level, or the Manual's general line."""
    if route and level:
        try:
            row, _ = grade_up_benefit(GradeUpCategory(route), level)
        except ValueError:
            row = None
        if row is not None:
            return row.benefit
    return CATEGORY_BENEFITS[Category.GRADE_UPGRADATION]


def certificate_pick(
    category: Category,
    kind: CredentialKind,
    profile: CredentialProfile | None,
    match: MoocMatch | None,
    cgpa: float | None,
    document_type: DocumentType,
    page: str,
) -> Pick:
    """What the form opens with for a certificate in its best category."""
    course_code = match.listing.course_code if match is not None else ""
    course = (
        f"{match.listing.course_code} {match.listing.course_title}".strip()
        if match
        else "the mapped course"
    )
    if category is Category.NPTEL_MOOC:
        bar = MIN_CGPA[Category.NPTEL_MOOC]
        full = cgpa is None or cgpa >= bar
        benefit = (
            f"Complete course equivalence in {course} - exemption from its classes and "
            f"evaluation; needs CGPA {bar:.1f}, the undertaking and the exam registration "
            "proof"
            if full
            else (
                f"Partial equivalence in {course}: CA / MTE / ETE / ETP "
                "(no CGPA bar)"
            )
        )
        return Pick(
            category=category,
            seeks_full_course_equivalence=full,
            claimed_course_code=course_code,
            benefit=benefit,
            practice=PRACTICE_LISTED if kind is CredentialKind.LISTED_MOOC else "",
        )
    if category is Category.GRADE_UPGRADATION:
        route, level = route_and_level(document_type, page, profile)
        tier = profile.fee_tier if profile is not None else FeeTier.UNKNOWN
        practice = ""
        if kind is CredentialKind.INDUSTRY_CERTIFICATION and tier is FeeTier.PREMIUM:
            practice = PRACTICE_PREMIUM
        elif kind is CredentialKind.INDUSTRY_CERTIFICATION and tier is FeeTier.PAID:
            practice = PRACTICE_PAID
        elif kind is CredentialKind.PLATFORM_COURSE and tier is FeeTier.PREMIUM:
            practice = PRACTICE_PREMIUM
        return Pick(
            category=category,
            grade_up_route=route,
            grade_up_level=level,
            claimed_course_code=course_code,
            benefit=_grade_up_benefit(route, level),
            practice=practice,
        )
    if category is Category.RECOGNITION_OF_PRIOR_LEARNING:
        return Pick(
            category=category,
            claimed_course_code=course_code,
            benefit=CATEGORY_BENEFITS[category],
            practice=PRACTICE_PLATFORM if kind is CredentialKind.PLATFORM_COURSE else "",
        )
    return Pick(category=category, benefit=CATEGORY_BENEFITS.get(category, ""))


def document_pick(category: Category, document_type: DocumentType, page: str) -> Pick:
    """What the form opens with for anything that is not a certificate."""
    if category is Category.GRADE_UPGRADATION:
        route, level = route_and_level(document_type, page)
        return Pick(
            category=category,
            grade_up_route=route,
            grade_up_level=level,
            benefit=_grade_up_benefit(route, level),
        )
    return Pick(category=category, benefit=CATEGORY_BENEFITS.get(category, ""))


def _fee_fact(fee: Fee, catalogue: Catalogue) -> Fact:
    """The fee as one fact, with the page it was read from and when."""
    value = fee.display()
    if fee.note:
        value = f"{value} - {fee.note}"
    if fee.currency == "USD":
        value = f"{value}; rupees at {catalogue.usd_to_inr:g} per USD, AWS's own voucher rate"
    if fee.url and fee.checked_on:
        where = "issuer's page" if fee.source_kind == "issuer" else "third-party page"
        value = f"{value} ({where}, checked {fee.checked_on})"
    return Fact("Exam fee", value, fee.source, fee.url)


def _missing_fee(resolved: Resolved) -> str:
    """Why no fee is shown, in words that are true at this moment."""
    if resolved.status is ResearchStatus.RESEARCHING:
        return "Being looked up now"
    if resolved.searched:
        return "Not found online"
    if resolved.unnamed:
        return "Not printed on the certificate"
    if resolved.status is ResearchStatus.OFF:
        return "Not printed on the certificate"
    return "Not printed on the certificate, and not looked up yet"


def _certificate_facts(
    extraction: Extraction,
    kind: CredentialKind,
    name: Fact | None,
    resolved: Resolved,
    match: MoocMatch | None,
    mooc_list: MoocList,
    cgpa: float | None,
    catalogue: Catalogue,
) -> list[Fact]:
    """What the finding shows about a certificate, each with its source."""
    profile = resolved.profile
    facts: list[Fact] = [name] if name is not None else []
    if profile is not None and profile.issuer:
        source = FactSource.CATALOGUE if profile.catalogue_id else profile.source
        facts.append(Fact("Issuer", profile.issuer, source))
    elif extraction.value("organization"):
        facts.append(Fact("Issuer", extraction.value("organization") or "", FactSource.DOCUMENT))

    kind_source = (
        FactSource.UMS_LIST
        if kind is CredentialKind.LISTED_MOOC
        else (profile.source if profile is not None else FactSource.DOCUMENT)
    )
    facts.append(Fact("What it is", kind.label, kind_source))

    if match is not None:
        listing = match.listing
        mapped = f"{listing.course_code} {listing.course_title}".strip()
        percent = (
            f", {listing.syllabus_mapping_percent:g}% of the syllabus mapped"
            if listing.syllabus_mapping_percent is not None
            else ""
        )
        facts.append(
            Fact(
                "Counts for",
                f"{mapped}{percent} - matched on {match.matched_on}",
                FactSource.UMS_LIST,
                listing.url,
            )
        )
    elif kind is CredentialKind.UNIVERSITY_MOOC and mooc_list.is_available:
        facts.append(
            Fact(
                "UMS MOOC list",
                f"Not among the {len(mooc_list.listings)} pairs this system holds "
                f"({mooc_list.coverage or 'part of the list'}) - check your UMS Registration tab",
                FactSource.UMS_LIST,
            )
        )

    if profile is not None and profile.proctored is not None:
        facts.append(
            Fact(
                "Exam",
                "Proctored" if profile.proctored else "Not proctored",
                profile.source,
                profile.source_url,
            )
        )
    if profile is not None and profile.fee is not None:
        facts.append(_fee_fact(profile.fee, catalogue))
        facts.append(Fact("Fee tier", profile.fee.tier.label, FactSource.PRACTICE))
    elif kind in FEE_SHOWN:
        looked = resolved.status is ResearchStatus.RESEARCHING or resolved.searched
        facts.append(
            Fact(
                "Exam fee",
                _missing_fee(resolved),
                FactSource.RESEARCHED if looked else FactSource.DOCUMENT,
            )
        )

    if cgpa is not None:
        facts.append(Fact("CGPA", f"{cgpa:g}", FactSource.RECORD))
    return facts


def _name_fact(
    extraction: Extraction,
    profile: CredentialProfile | None,
    match: MoocMatch | None,
    catalogue: Catalogue,
    names: tuple[str, ...],
) -> Fact | None:
    """What the credential is called, and where that name came from."""
    entry = (
        catalogue.get(profile.catalogue_id)
        if profile is not None and profile.catalogue_id
        else None
    )
    printed = profile.credential if profile is not None else ""
    if entry is not None and printed == entry.family:
        printed = ""  # the family's name, not one the page printed
    if printed:
        return Fact("Credential", printed, FactSource.DOCUMENT)
    if match is not None:
        return Fact("Credential", match.listing.mooc_title, FactSource.UMS_LIST, match.listing.url)
    if profile is not None and profile.credential:
        return Fact("Credential", profile.credential, profile.source)
    role = without_names(" ".join((extraction.value("role") or "").split()), names)
    if not role or reads_as_a_label(role):
        return None
    return Fact("Credential", role, FactSource.DOCUMENT)


def _with_paid_fee(
    profile: CredentialProfile | None, paid: Fee, extraction: Extraction
) -> CredentialProfile:
    """The profile with a receipt's amount as its fee.

    A credential nothing had placed keeps its unknown kind: what was paid says what
    it cost, not what it is, so the kind still decides the ranking and the fee only
    moves Grade Upgradation within it (``FEE_BONUS``).
    """
    if profile is not None:
        return replace(profile, fee=paid)
    return CredentialProfile(
        issuer=extraction.value("organization") or "",
        credential=extraction.value("role") or "",
        kind=CredentialKind.UNKNOWN,
        fee=paid,
        source=FactSource.DOCUMENT,
    )


def _receipt_finding(
    extraction: Extraction, text: str, base: SuggestionSet, catalogue: Catalogue
) -> Finding:
    """What a payment receipt shows: the amount paid, and whom it was paid to."""
    paid = amount_paid(text, catalogue.usd_to_inr)
    facts = [Fact("What it is", "Payment receipt", FactSource.DOCUMENT)]
    if paid is not None:
        facts.append(Fact("Amount paid", paid.display(), FactSource.DOCUMENT))
    payee = extraction.value("organization")
    if payee:
        facts.append(Fact("Paid to", payee, FactSource.DOCUMENT))
    raises = (
        ()
        if paid is not None
        else (
            "The amount paid could not be read off this receipt; a clearer copy, or the "
            "one with the total on it, shows it.",
        )
    )
    return Finding(
        document_id=extraction.document_id,
        headline=f"Payment receipt - {paid.display()}" if paid is not None else "Payment receipt",
        kind=DocumentType.PAYMENT_RECEIPT.value,
        kind_label="Payment receipt",
        facts=tuple(facts),
        # Nothing to claim from: a receipt says what a certificate cost. The wording
        # ranking would otherwise offer whatever category its words resemble.
        ranking=SuggestionSet(document_id=extraction.document_id, method=base.method),
        pick=None,
        raises=raises,
        status=ResearchStatus.COMPLETE,
        note=NOTE,
    )


def _takes_part(extraction: Extraction, page: str) -> bool:
    """Whether a certificate is for taking part in an event, by its title or its own words."""
    role = extraction.value("role") or ""
    return role.startswith(TAKING_PART_PREFIX) or is_participation_certificate(page)


# What a certificate of participation would need to count, in the Manual's terms.
PARTICIPATION_RAISE = (
    "Grade Upgradation counts a 1st, 2nd or 3rd position in a competition or hackathon; "
    "a certificate of that position, if there is one, is what it reads."
)


def _printed_facts(extraction: Extraction, subject: bool = True) -> list[Fact]:
    """What the page itself says it was for, who issued it and when.

    For a finding with no credential behind it - a competition's certificate, a
    certificate of taking part - these are the only facts there are, and they were
    read and then not shown: the datathon certificate's panel said "Certificate from a
    competition" and nothing else once its event, issuer and date had been read
    (8 October 2026).
    """
    facts: list[Fact] = []
    role = " ".join((extraction.value("role") or "").split())
    if subject and role and not reads_as_a_label(role):
        facts.append(Fact("For", role, FactSource.DOCUMENT))
    issuer = extraction.value("organization") or extraction.value("issuing_authority")
    if issuer:
        facts.append(Fact("Issuer", issuer, FactSource.DOCUMENT))
    if extraction.value("end_date"):
        facts.append(Fact("Date", extraction.value("end_date") or "", FactSource.DOCUMENT))
    return facts


def _participation_finding(extraction: Extraction, base: SuggestionSet) -> Finding:
    """A certificate for taking part in an event: read, and no category opened for it.

    The credential routes assume a course - Recognition of Prior Learning, NPTEL, a
    certification's grade-up - and opened the form on Recognition of Prior Learning
    for a coding competition's certificate of participation (7 October 2026). The
    page cannot say which benefit taking part earns, if any: the Manual grants no
    grade-up for taking part alone (docs/criteria.md §8), and the author's reading is
    that the 10% Attendance Benefit is for nationally or globally known events, not
    every contest. So nothing is picked and the student chooses; the reviewer decides.
    """
    role = extraction.value("role") or ""
    facts = [Fact("What it is", "Certificate of participation", FactSource.DOCUMENT)]
    if role:
        facts.append(Fact("For", role, FactSource.DOCUMENT))
    facts.extend(_printed_facts(extraction, subject=False))
    event = role.removeprefix(TAKING_PART_PREFIX)
    return Finding(
        document_id=extraction.document_id,
        headline=(
            f"Certificate of participation - {event}" if event else "Certificate of participation"
        ),
        kind=DocumentType.MOOC_CERTIFICATE.value,
        kind_label="Certificate of participation",
        facts=tuple(facts),
        # Nothing to rank: the wording ranking would offer the course categories
        # every certificate resembles.
        ranking=SuggestionSet(document_id=extraction.document_id, method=base.method),
        pick=None,
        raises=(PARTICIPATION_RAISE,),
        status=ResearchStatus.COMPLETE,
        note=NOTE,
    )


def _competition_finding(extraction: Extraction, base: SuggestionSet, page: str) -> Finding:
    """A certificate of a result in a technical competition: Grade Upgradation first.

    The credential routes assume a course, and opened the form on Recognition of Prior
    Learning for a datathon's "Certificate of Achievement" (7 October 2026). The tier
    and position decide the benefit, so neither is guessed: the student chooses the
    level, or types an award the table does not list. Words the Committee has
    accepted before are read off the page itself (route_and_level).
    """
    route, level = route_and_level(DocumentType.MOOC_CERTIFICATE, page)
    pick = Pick(
        category=Category.GRADE_UPGRADATION,
        grade_up_route=route,
        grade_up_level=level,
        benefit=_grade_up_benefit(route, level),
    )
    facts = [Fact("What it is", COMPETITION_LABEL, FactSource.DOCUMENT)]
    printed = _printed_facts(extraction)
    facts.extend(fact for fact in printed if fact.label == "For")
    if level:
        facts.append(Fact("Level", level, FactSource.DOCUMENT))
    facts.extend(fact for fact in printed if fact.label != "For")
    return Finding(
        document_id=extraction.document_id,
        headline=f"{COMPETITION_LABEL} - {level}" if level else COMPETITION_LABEL,
        kind=DocumentType.MOOC_CERTIFICATE.value,
        kind_label=COMPETITION_LABEL,
        facts=tuple(facts),
        ranking=competition_ranking(base),
        pick=pick,
        raises=() if level else (COMPETITION_RAISE,),
        status=ResearchStatus.COMPLETE,
        note=NOTE,
        grade_up_route=route,
        grade_up_level=level,
    )


def _raises(
    pick: Pick | None, kind: CredentialKind, profile: CredentialProfile | None, cgpa: float | None
) -> list[str]:
    """What would strengthen the claim - remediation, never discouragement (rule 7)."""
    if pick is None:
        return []
    lines: list[str] = []
    if pick.category is Category.NPTEL_MOOC:
        bar = MIN_CGPA[Category.NPTEL_MOOC]
        if pick.seeks_full_course_equivalence:
            lines.append(
                "Add the undertaking form and your exam registration proof - full "
                "equivalence asks for both."
            )
        if cgpa is not None and cgpa < bar:
            lines.append(
                f"Raising your CGPA to {bar:.1f} opens complete course equivalence; partial "
                "equivalence is open now."
            )
        if not pick.claimed_course_code:
            lines.append(
                "Name the course it should count for - the Committee decides the course."
            )
    elif pick.category is Category.GRADE_UPGRADATION:
        if kind in (CredentialKind.INDUSTRY_CERTIFICATION, CredentialKind.PLATFORM_COURSE) and (
            profile is None or profile.fee is None
        ):
            lines.append(
                "Uploading the exam payment receipt shows the fee, which is what sets the tier."
            )
        if pick.grade_up_route == GradeUpCategory.PROCTORED_CERTIFICATION.value:
            lines.append("This route asks for B+ or above already held in the mapped course.")
        lines.append("Name the course you want upgraded - the Committee decides the course.")
    elif pick.category is Category.RECOGNITION_OF_PRIOR_LEARNING:
        lines.append(
            "Apply before the term begins or within two weeks of classes starting, and plan "
            "for the RPL exam - B+ or above completes the waiver."
        )
    return lines


def research(
    extraction: Extraction,
    text: str = "",
    *,
    standing: Mapping[str, object] | None = None,
    signed_issuer: str = "",
    signed_course: str = "",
    catalogue: Catalogue | None = None,
    mooc_list: MoocList | None = None,
    names: tuple[str, ...] = (),
    learned: Callable[[str], store.LearnedCredential | None] = _learned,
    begin: Callable[[LookupRequest], bool] = start,
    paid: Fee | None = None,
) -> Finding:
    """Everything the engine can work out about one uploaded document.

    ``names`` are the student's own names from the session: they are taken out of
    anything searched for or kept, whatever a layout pattern read. ``paid`` is
    what a receipt in the same packet says was paid for this certificate; it is
    the fee only where nothing else knows one.
    """
    catalogue = catalogue if catalogue is not None else load_catalogue()
    mooc_list = mooc_list if mooc_list is not None else load_mooc_list()
    cgpa = _cgpa(standing)
    base = suggest(extraction, text)
    page = _page(extraction, text, signed_issuer, signed_course)
    normalised = normalise(page)
    document_type = extraction.document_type

    if document_type is DocumentType.PAYMENT_RECEIPT:
        return _receipt_finding(extraction, text, base, catalogue)
    if (
        document_type is DocumentType.MOOC_CERTIFICATE
        and _takes_part(extraction, page)
        and catalogue.match(page) is None
        and mooc_list.match(page) is None
    ):
        return _participation_finding(extraction, base)
    if (
        document_type is DocumentType.MOOC_CERTIFICATE
        and is_competition(normalised)
        and catalogue.match(page) is None
        and mooc_list.match(page) is None
    ):
        return _competition_finding(extraction, base, normalised)

    is_certificate = document_type is DocumentType.MOOC_CERTIFICATE or (
        document_type is DocumentType.UNRECOGNISED and catalogue.match(page) is not None
    )
    if is_certificate:
        match = mooc_list.match(page)
        names = (*names, extraction.value("holder_name") or "")
        resolved = resolve_profile(
            extraction,
            page,
            signed_issuer=signed_issuer,
            signed_course=signed_course,
            names=names,
            catalogue=catalogue,
            learned=learned,
            begin=begin,
        )
        if paid is not None and (resolved.profile is None or resolved.profile.fee is None):
            resolved = replace(resolved, profile=_with_paid_fee(resolved.profile, paid, extraction))
        profile, status = resolved.profile, resolved.status
        kind = (
            CredentialKind.LISTED_MOOC
            if match is not None
            else (profile.kind if profile is not None else CredentialKind.UNKNOWN)
        )
        ranking = credential_ranking(kind, profile, match, base)
        top = ranking.top
        pick = (
            certificate_pick(top.category, kind, profile, match, cgpa, document_type, normalised)
            if top is not None
            else None
        )
        name = _name_fact(extraction, profile, match, catalogue, names)
        headline = f"{kind.label} - {name.value}" if name is not None else kind.label
        if match is not None:
            headline = f"{headline}, for {match.listing.course_code}"
        facts = _certificate_facts(
            extraction, kind, name, resolved, match, mooc_list, cgpa, catalogue
        )
        read_route, read_level = route_and_level(document_type, normalised, profile)
        return Finding(
            document_id=extraction.document_id,
            headline=headline,
            kind=kind.value,
            kind_label=kind.label,
            facts=tuple(facts),
            ranking=ranking,
            pick=pick,
            raises=tuple(_raises(pick, kind, profile, cgpa)),
            status=status,
            note=NOTE,
            needs_fee=kind in FEE_SHOWN and (profile is None or profile.fee is None),
            grade_up_route=read_route,
            grade_up_level=read_level,
        )

    ranking = with_standing(base, document_type, cgpa)
    top = ranking.top
    pick = document_pick(top.category, document_type, normalised) if top is not None else None
    label = DOCUMENT_LABELS.get(document_type, "Document")
    facts = [Fact("What it is", label, FactSource.DOCUMENT)]
    if pick is not None and pick.grade_up_level:
        facts.append(Fact("Level", pick.grade_up_level, FactSource.DOCUMENT))
    if cgpa is not None and document_type in EXAM_DOCUMENTS:
        facts.append(Fact("CGPA", f"{cgpa:g}", FactSource.RECORD))
    headline = (
        label if pick is None or not pick.grade_up_level else f"{label} - {pick.grade_up_level}"
    )
    read_route, read_level = route_and_level(document_type, normalised)
    return Finding(
        document_id=extraction.document_id,
        headline=headline,
        kind=document_type.value,
        kind_label=label,
        facts=tuple(facts),
        ranking=ranking,
        pick=pick,
        raises=tuple(_raises(pick, CredentialKind.UNKNOWN, None, cgpa)),
        status=ResearchStatus.COMPLETE,
        note=NOTE,
        grade_up_route=read_route,
        grade_up_level=read_level,
    )


__all__ = [
    "CATEGORY_BENEFITS",
    "COMPETITION_ROUTES",
    "CREDENTIAL_ROUTES",
    "FEE_BONUS",
    "PRACTICE_LISTED",
    "PRACTICE_PAID",
    "PRACTICE_PREMIUM",
    "certificate_pick",
    "credential_ranking",
    "document_pick",
    "research",
    "resolve_profile",
    "with_standing",
]
