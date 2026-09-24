"""The deterministic route: what kind of document this is, and what that admits.

This is the baseline the learned routes have to beat, and on most real uploads it
is also the right answer. An NPTEL certificate is a MOOC certificate; a MOOC
certificate can support NPTEL/MOOC equivalence, Recognition of Prior Learning, or
the certification row of Grade Upgradation. That is not a guess - it is a reading
of ``criteria.md``, and every entry below cites the section it came from.

The same argument Stage A makes about certificate layouts applies here. Where a
document's type is known, a lookup is more accurate than anything learned, because
there is no variation to generalise over. The learned routes exist for the case
this file cannot serve: a document whose type came back UNRECOGNISED, which is
where a resemblance is the only signal available.

**One category may map from several document types and one document type to
several categories.** A completion letter genuinely supports three different
nominations with three different benefits, and collapsing that to one would make
the choice for the student.
"""

from __future__ import annotations

from typing import Final

from src.extraction.schema import DocumentType, Extraction
from src.schemas import Category
from src.suggest.schema import CategorySuggestion, Evidence, Reason, SuggestionSet

# How much each kind of support is worth. A document type is the strongest signal
# available offline; a field is nearly as good; wording is weakest. The absolute
# values matter only in ordering, and the gaps are wide on purpose so that no
# amount of text matching outranks a known document type.
WEIGHT_DOCUMENT_TYPE: Final[float] = 1.0
WEIGHT_SECONDARY_TYPE: Final[float] = 0.55
# A route the criteria admit only once a further condition holds - a school's
# recommendation, a proctored examination, a grade already on record - none of
# which a document type can confirm on its own. Ranked below a secondary reading
# rather than dropped, because the condition may well hold and closing the route
# would decide against the student on a fact nobody has checked yet.
WEIGHT_CONDITIONED_TYPE: Final[float] = 0.40
WEIGHT_FIELD: Final[float] = 0.7
WEIGHT_TEXT: Final[float] = 0.3


# (category, weight, why). The first entry for a type is its primary reading.
DOCUMENT_TYPE_ROUTES: Final[dict[DocumentType, tuple[tuple[Category, float, str], ...]]] = {
    DocumentType.MOOC_CERTIFICATE: (
        (
            Category.NPTEL_MOOC,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §4
            "A completed MOOC or certification is what NPTEL / MOOC is for",
        ),
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            WEIGHT_SECONDARY_TYPE,
            # criteria.md §7
            "NPTEL, SWAYAM and industry certifications count as prior learning",
        ),
        (
            Category.GRADE_UPGRADATION,
            WEIGHT_CONDITIONED_TYPE,
            # criteria.md §8 rows 5 and 6
            "A certification can upgrade a grade, but only as the school recommends, "
            "or when it is proctored and you already hold B+ in the mapped course. An "
            "ordinary course completion shows neither, so this ranks below prior "
            "learning",
        ),
    ),
    DocumentType.INTERNSHIP_OFFER_LETTER: (
        (
            Category.INTERNSHIP_BEYOND_CURRICULUM,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §6
            "An offer letter is the first document an internship claim needs",
        ),
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            WEIGHT_SECONDARY_TYPE,
            # criteria.md §7
            "Corporate internships and industrial training count as prior learning",
        ),
    ),
    DocumentType.INTERNSHIP_COMPLETION: (
        (
            Category.INTERNSHIP_BEYOND_CURRICULUM,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §6
            "Every internship benefit needs the completion certificate",
        ),
        (
            Category.GRADE_UPGRADATION,
            WEIGHT_SECONDARY_TYPE,
            # criteria.md §8 row 8
            "A full-term paid internship can upgrade a grade, through Placement "
            "Services rather than a nomination",
        ),
        (
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            WEIGHT_SECONDARY_TYPE,
            # criteria.md §7
            "Corporate internships count as prior learning",
        ),
    ),
    DocumentType.BANK_STATEMENT: (
        (
            Category.REVENUE_GENERATION,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §3
            "Bank statements are accepted as proof of revenue",
        ),
    ),
    DocumentType.INCOME_TAX_RETURN: (
        (
            Category.REVENUE_GENERATION,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §3
            "An income tax return is accepted as proof of revenue",
        ),
    ),
    DocumentType.NGO_CERTIFICATE: (
        (
            Category.COMMUNITY_SERVICE,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §9
            "Community Service needs an NGO certificate stating the duration and "
            "nature of the service",
        ),
    ),
    DocumentType.GEOTAGGED_PHOTO: (
        (
            Category.COMMUNITY_SERVICE,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §9
            "Community Service needs geo-tagged photographs of the activity",
        ),
        (
            Category.DUTY_LEAVE,
            WEIGHT_SECONDARY_TYPE,
            # criteria.md §11
            "Duty Leave also asks for geo-tagged photographs",
        ),
    ),
    DocumentType.PUBLICATION: (
        (
            Category.GRADE_UPGRADATION,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §8 row 2
            "A Scopus publication upgrades a grade according to its quartile",
        ),
    ),
    DocumentType.PATENT: (
        (
            Category.GRADE_UPGRADATION,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §8 row 1
            "A patent upgrades a grade according to whether it is filed, published "
            "or granted",
        ),
    ),
    DocumentType.ADMIT_CARD: (
        (
            Category.ATTENDANCE_BENEFIT_10_PERCENT,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §10
            "The 10% Attendance Benefit needs the admit card for a competitive exam",
        ),
        (
            Category.DUTY_LEAVE,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §11
            "Duty leave on an exam day needs the admit card",
        ),
    ),
    # The exam's application form: criteria.md §10 and §11 both name it among the
    # exam documents. It points at the same two categories as the admit card; the admit
    # card and the result card follow once the exam has been taken.
    DocumentType.APPLICATION_FORM: (
        (
            Category.ATTENDANCE_BENEFIT_10_PERCENT,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §10
            "The 10% Attendance Benefit lists the application form among its exam "
            "documents",
        ),
        (
            Category.DUTY_LEAVE,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §11
            "Duty Leave lists the application form among its exam documents",
        ),
    ),
    DocumentType.SCORE_CARD: (
        (
            Category.ATTENDANCE_BENEFIT_10_PERCENT,
            WEIGHT_DOCUMENT_TYPE,
            # criteria.md §10
            "The 10% Attendance Benefit needs the result card for a competitive exam",
        ),
        (
            Category.DUTY_LEAVE,
            WEIGHT_SECONDARY_TYPE,
            # criteria.md §11
            "Duty Leave lists the result card among its documents",
        ),
        (
            Category.GRADE_UPGRADATION,
            WEIGHT_SECONDARY_TYPE,
            # criteria.md §8 row 7
            "Qualifying a national recruitment exam can upgrade a grade",
        ),
    ),
    # An undertaking supports a nomination but never identifies one: every
    # category asks for the same form. Returning nothing here is the honest answer.
    DocumentType.UNDERTAKING: (),
    # The same for a receipt: it says what a certificate cost, not what to claim.
    DocumentType.PAYMENT_RECEIPT: (),
    DocumentType.UNRECOGNISED: (),
}


# (field name, category, why, only_if_already_supported).
#
# The last flag is the difference between a signal and a coincidence. A stipend
# genuinely implies a paid engagement wherever it appears, so it stands alone. A
# duration does not: an NPTEL certificate reads "12 week course", and treating that
# as an internship's length put Internship Beyond Curriculum second on a MOOC
# certificate. A duration only sharpens a reading something else already supports.
FieldRoute = tuple[str, Category, str, bool]

FIELD_ROUTES: Final[tuple[FieldRoute, ...]] = (
    (
        "stipend_amount_inr",
        Category.INTERNSHIP_BEYOND_CURRICULUM,
        # criteria.md §6
        "The document states a stipend, which decides the internship benefit",
        False,
    ),
    (
        "duration_months",
        Category.INTERNSHIP_BEYOND_CURRICULUM,
        # criteria.md §6
        "The document states a duration, which also shapes the internship benefit",
        True,
    ),
)


def _add(
    into: dict[Category, list[Reason]],
    category: Category,
    evidence: Evidence,
    detail: str,
    weight: float,
) -> None:
    """Record one piece of support for one category."""
    into.setdefault(category, []).append(Reason(evidence=evidence, detail=detail, weight=weight))


def suggest_from_extraction(extraction: Extraction) -> SuggestionSet:
    """Rank the categories one document could support, from its type and fields.

    No network, no model, no text analysis. Where the document type is known this
    is the whole answer; where it is not, the ranking comes back empty and the
    caller falls through to a text route (design rules §4, method selection).
    """
    collected: dict[Category, list[Reason]] = {}

    for category, weight, why in DOCUMENT_TYPE_ROUTES.get(extraction.document_type, ()):
        _add(collected, category, Evidence.DOCUMENT_TYPE, why, weight)

    for field_name, category, why, needs_support in FIELD_ROUTES:
        if needs_support and category not in collected:
            continue
        found = extraction.get(field_name)
        if found is not None and found.is_present:
            # A field read at low confidence still points somewhere, but it points
            # less firmly, so its weight carries the confidence it was read at.
            weight = WEIGHT_FIELD * found.confidence
            _add(collected, category, Evidence.EXTRACTED_FIELD, why, weight)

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

    notes: list[str] = []
    if not suggestions:
        notes.append(
            "The kind of this document was not recognised, so nothing can be read "
            "from its type. Choosing a category yourself works exactly as well - "
            "nothing here restricts what you may nominate under."
        )

    return SuggestionSet(
        document_id=extraction.document_id,
        suggestions=suggestions,
        method="rules",
        notes=tuple(notes),
    )


def suggest_from_packet(extractions: list[Extraction]) -> SuggestionSet:
    """Rank categories across every document in one packet.

    Support accumulates: an offer letter and a stipend statement together point at
    Internship more firmly than either alone, which is the same reasoning a
    committee applies when it reads a packet rather than a page.
    """
    collected: dict[Category, list[Reason]] = {}
    for extraction in extractions:
        for suggestion in suggest_from_extraction(extraction).suggestions:
            collected.setdefault(suggestion.category, []).extend(suggestion.reasons)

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
    return SuggestionSet(
        document_id=f"packet-of-{len(extractions)}",
        suggestions=suggestions,
        method="rules",
    )
