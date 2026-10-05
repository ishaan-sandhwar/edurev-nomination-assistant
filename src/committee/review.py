"""What a reviewer needs to look at on one prepared packet.

The committee's problem is not that decisions are hard. It is that finding the
information takes longer than making the decision - every nomination arrives as a
merged PDF that has to be read end to end before anything can be judged
(design rules §1).

So this module does not hand a reviewer a standard list. It generates one from
what the system actually found: every flag raised, every criterion left
indeterminate, every document missing or resting on an unpublished expectation.
A clean packet produces a short list. A messy one produces a long list with each
item pointing at what caused it. That is the workload claim in section 11 made
concrete - the reviewer's time moves from locating information to judging it.

**There is no approve, reject, or decision field in this module, and there will
not be one.** A review item is a place to look, and every prompt is phrased as a
comparison against a source the reviewer already trusts. Nothing here asserts
that a document is false; that verdict is not the system's to issue
(design rules §2, rules 1 and 2). The reviewer's own tick state is UI state -
this module generates the list and holds no record of what was done with it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from src.documents.checklist import ChecklistResult, Necessity, Provenance
from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import Category, EligibilityResult, RequirementStatus

# Where a public source exists to check a claim against, and where none does.
# design rules §10: the categories carrying the largest benefits have the
# weakest verifiability, so cross-document consistency is the only signal there.
EXTERNALLY_VERIFIABLE: dict[Category, str] = {
    Category.NPTEL_MOOC: "the NPTEL or provider verification portal",
    Category.GRADE_UPGRADATION: "the DOI record or the patent office register",
    Category.COMMUNITY_SERVICE: "the 80G registration register",
}

SELF_SUPPLIED_ONLY: dict[Category, str] = {
    Category.INTERNSHIP_BEYOND_CURRICULUM: (
        "No public register covers internships. The offer letter, the completion "
        "certificate and the stipend credits are the only cross-checks available."
    ),
    Category.REVENUE_GENERATION: (
        "No public register covers this income. The ITR figure and the bank credits "
        "are the only cross-checks available."
    ),
}


class ReviewReason(str, Enum):
    """Why an item reached the reviewer's list."""

    FLAG_RAISED = "flag_raised"  # the engine flagged something on this packet
    UNKNOWN_CRITERION = "unknown_criterion"  # a gating input was never supplied
    MISSING_DOCUMENT = "missing_document"
    UNPUBLISHED_EXPECTATION = "unpublished_expectation"  # packet rests on a provisional entry
    SOURCE_CHECK = "source_check"  # a public source exists and is worth using
    CROSS_DOCUMENT_ONLY = "cross_document_only"  # no public source exists for this category


# How prominently each reason should sit in the list. Flags first: they are the
# points where the packet disagrees with itself or with the guide.
REASON_ORDER: dict[ReviewReason, int] = {
    ReviewReason.FLAG_RAISED: 0,
    ReviewReason.UNKNOWN_CRITERION: 1,
    ReviewReason.CROSS_DOCUMENT_ONLY: 2,
    ReviewReason.SOURCE_CHECK: 3,
    ReviewReason.MISSING_DOCUMENT: 4,
    ReviewReason.UNPUBLISHED_EXPECTATION: 5,
}


@dataclass(frozen=True)
class ReviewItem:
    """One place for a reviewer to look, and what put it there."""

    code: str
    prompt: str  # what to check, phrased as a comparison against a trusted source
    reason: ReviewReason
    origin: str  # the flag code, requirement code or document code that generated it
    where: str = ""  # pointer into the packet, when one is known

    @property
    def rank(self) -> int:
        """Sort key so the points that need judgement sit at the top."""
        return REASON_ORDER[self.reason]


@dataclass(frozen=True)
class ReviewChecklist:
    """The generated worklist for one prepared packet."""

    category: Category
    items: tuple[ReviewItem, ...] = ()
    documents_supplied: int = 0
    documents_applicable: int = 0
    categories_evaluated: int = 0
    by_reason: dict[str, int] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.items)

    @property
    def needs_a_person(self) -> int:
        """How many points on this packet a reviewer has to settle."""
        return len(self.items)

    @property
    def is_clear(self) -> bool:
        """True when nothing on this packet needs a second look."""
        return not self.items

    def of_reason(self, reason: ReviewReason) -> tuple[ReviewItem, ...]:
        """Items that reached the list for one reason."""
        return tuple(item for item in self.items if item.reason is reason)


def _flag_items(results: list[EligibilityResult]) -> list[ReviewItem]:
    """One item per flag, deduplicated by flag code across categories."""
    items: list[ReviewItem] = []
    seen: set[str] = set()
    for result in results:
        for flag in result.flags:
            if flag.code in seen:
                continue
            seen.add(flag.code)
            items.append(
                ReviewItem(
                    code=f"flag.{flag.code.lower()}",
                    prompt=flag.message,
                    reason=ReviewReason.FLAG_RAISED,
                    origin=flag.code,
                    where=flag.source,
                )
            )
    return items


def _unknown_items(results: list[EligibilityResult], claimed: Category) -> list[ReviewItem]:
    """One item per gating input the student never supplied, for the claimed category."""
    claimed_result = next((result for result in results if result.category is claimed), None)
    if claimed_result is None:
        return []

    return [
        ReviewItem(
            code=f"unknown.{requirement.code.lower()}",
            prompt=(
                f"Not supplied: {requirement.description}. The criterion is open rather "
                f"than failed - ask the student, or read the value off the record."
            ),
            reason=ReviewReason.UNKNOWN_CRITERION,
            origin=requirement.code,
            where=requirement.detail,
        )
        for requirement in claimed_result.requirements
        if requirement.status is RequirementStatus.UNKNOWN
    ]


def _document_items(packet: ChecklistResult) -> list[ReviewItem]:
    """Items for documents that are missing, or that rest on an unpublished expectation."""
    items: list[ReviewItem] = []

    for document in packet.missing:
        if document.necessity is Necessity.RECOMMENDED:
            continue
        items.append(
            ReviewItem(
                code=f"missing.{document.code.lower()}",
                prompt=(
                    f"{document.label} is not in the packet. Decide whether to ask for it "
                    f"or to proceed without it."
                ),
                reason=ReviewReason.MISSING_DOCUMENT,
                origin=document.code,
                where=document.condition,
            )
        )

    for document in (*packet.supplied, *packet.missing):
        if document.provenance is not Provenance.PROVISIONAL:
            continue
        items.append(
            ReviewItem(
                code=f"provisional.{document.code.lower()}",
                prompt=(
                    f"{document.label} is not a published requirement - it is an expectation "
                    f"this system added. Confirm whether the committee requires it."
                ),
                reason=ReviewReason.UNPUBLISHED_EXPECTATION,
                origin=document.code,
                where=document.note,
            )
        )

    return items


def _verifiability_item(category: Category) -> list[ReviewItem]:
    """One item recording whether a public source exists for this category at all."""
    if category in EXTERNALLY_VERIFIABLE:
        return [
            ReviewItem(
                code="source.available",
                prompt=(
                    f"The claim on this packet can be checked against "
                    f"{EXTERNALLY_VERIFIABLE[category]}."
                ),
                reason=ReviewReason.SOURCE_CHECK,
                origin="verifiability",
            )
        ]

    if category in SELF_SUPPLIED_ONLY:
        return [
            ReviewItem(
                code="source.absent",
                prompt=SELF_SUPPLIED_ONLY[category],
                reason=ReviewReason.CROSS_DOCUMENT_ONLY,
                origin="verifiability",
            )
        ]

    return []


def build_review_checklist(
    category: Category,
    results: list[EligibilityResult],
    packet: ChecklistResult,
) -> ReviewChecklist:
    """Generate the worklist for one prepared packet.

    Everything on the returned list was put there by something the system found.
    A packet with no flags, no missing documents and every input supplied comes
    back clear - which is the outcome worth aiming at, because it means the
    reviewer can go straight to the decision.
    """
    items = [
        *_flag_items(results),
        *_unknown_items(results, category),
        *_verifiability_item(category),
        *_document_items(packet),
    ]
    items.sort(key=lambda item: (item.rank, item.code))

    counts: dict[str, int] = {}
    for item in items:
        counts[item.reason.value] = counts.get(item.reason.value, 0) + 1

    return ReviewChecklist(
        category=category,
        items=tuple(items),
        documents_supplied=packet.completeness_count,
        documents_applicable=len(packet.supplied) + len(packet.missing),
        categories_evaluated=len(results),
        by_reason=counts,
    )


def render_checklist(checklist: ReviewChecklist) -> str:
    """Plain-text worklist, for the console and the report."""
    label = CATEGORY_LABELS[checklist.category]

    if checklist.is_clear:
        return (
            f"{label}: nothing on this packet needs a second look.\n"
            f"  {checklist.documents_supplied} of {checklist.documents_applicable} documents "
            f"supplied; {checklist.categories_evaluated} categories evaluated."
        )

    lines = [
        f"{label}: {checklist.needs_a_person} point(s) need a person.",
        f"  {checklist.documents_supplied} of {checklist.documents_applicable} documents "
        f"supplied; {checklist.categories_evaluated} categories evaluated.",
        "",
    ]
    for index, item in enumerate(checklist.items, start=1):
        lines.append(f"  {index}. [{item.reason.value}] {item.prompt}")
        if item.where:
            lines.append(f"     {item.where}")

    lines.append("")
    lines.append("  Record the decision in UMS. This list is a place to look, not a verdict.")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Verification points
#
# ``build_review_checklist`` above answers "what is worth a second look on this
# packet" and is thorough about it. That is the right list to read once. It is the
# wrong list to work through at a desk with sixty nominations behind it, because
# most of its length is documents the student has not attached yet - which the
# packet meter already shows, and which is the student's problem rather than a
# thing a reviewer confirms.
#
# These are the points a reviewer actually ticks: a stated figure against the
# record, a credential against its issuer, and anything the engine flagged. Short
# labels, because they are read in a column beside the evidence rather than in
# prose, and a stable ``code`` because the tick is stored against it.
# --------------------------------------------------------------------------

# Identity fields a reviewer confirms in UMS before anything else. A benefit is
# granted to a person on a transcript, so the wrong person is the one error
# nothing downstream catches.
IDENTITY_POINTS: tuple[tuple[str, str], ...] = (
    ("registration_number", "Registration number matches the student on record"),
    ("full_name", "Name matches that registration number"),
)


@dataclass(frozen=True)
class CheckPoint:
    """One thing a reviewer confirms, and where they confirm it.

    ``against`` names the source rather than describing it, because the whole
    point is that the reviewer is checking a value against something they already
    trust and not against this system's opinion (design rules §2, rule 2).
    """

    code: str
    label: str
    against: str
    value: str = ""  # what this packet states, where there is a figure to compare

    def to_json(self) -> dict[str, str]:
        return {
            "code": self.code,
            "label": self.label,
            "against": self.against,
            "value": self.value,
        }


def build_verification_points(
    claimed: Category,
    results: list[EligibilityResult],
    identity_supplied: bool = False,
) -> list[CheckPoint]:
    """The short list a reviewer works through on one nomination.

    Three sources, in the order a reviewer uses them:

    1. **Identity**, always. Two points, and only when the student stated one -
       an empty identity is already reported as incomplete elsewhere and does not
       need a tick that can never be ticked.
    2. **Every stated figure the claimed category actually gates on.** This is
       what makes the list category-specific without a table of special cases: RPL
       gates on CGPA and on named subject marks, Duty Leave gates on attendance,
       and each one appears only where the rule engine says it decides something.
       A criterion the engine marked not-applicable never reaches the reviewer.
    3. **Every flag on the claimed category.** A flag is by definition a point the
       system could not settle.

    Documents are deliberately absent. Whether a certificate is attached is a
    completeness question the packet meter answers; whether it says what it claims
    is checked at the issuer, and that point is added by the caller which knows
    what was actually uploaded.
    """
    points: list[CheckPoint] = []

    if identity_supplied:
        points.extend(
            CheckPoint(code=f"identity:{field}", label=prompt, against="UMS")
            for field, prompt in IDENTITY_POINTS
        )

    claimed_result = next((r for r in results if r.category is claimed), None)
    if claimed_result is None:
        return points

    for requirement in claimed_result.requirements:
        # A criterion with nothing observed has no figure to confirm, and one the
        # engine settled as not-applicable is not part of this claim at all.
        if requirement.status is RequirementStatus.NOT_APPLICABLE:
            continue
        if not requirement.observed.strip() or requirement.observed.strip() == "—":
            continue
        points.append(
            CheckPoint(
                code=f"record:{requirement.code}",
                label=requirement.description,
                against="UMS",
                value=requirement.observed,
            )
        )

    points.extend(
        CheckPoint(
            code=f"flag:{flag.code}",
            label=flag.message,
            against="the packet",
        )
        for flag in claimed_result.flags
    )
    return points


def name_point(compared: int, is_consistent: bool) -> list[CheckPoint]:
    """The one point for the packet's holder names, when there are any to compare.

    A single point rather than one per document: the reviewer is settling whether
    the packet is about one person, which is a question about the packet. It is
    offered whenever two or more names were read, agreeing or not - confirming
    that they agree is work the Committee does today and a tick it should be able
    to record, and only offering it on a disagreement would turn the point's
    presence into the accusation the point itself is careful not to make.
    """
    if compared < 2:
        return []
    label = (
        "Confirm the names printed on these documents are the same person"
        if is_consistent
        else "The names printed on these documents are not all the same - confirm whose this is"
    )
    return [CheckPoint(code="names:packet", label=label, against="the documents")]


def issuer_points(documents: list[dict]) -> list[CheckPoint]:
    """One point per supplied credential that an issuer can be asked about.

    Built from the verification stage's own output rather than from the document
    list, so a certificate whose identifier was damaged in the read does not
    produce a point telling a reviewer to look up characters nobody trusts - the
    verification stage already declined that lookup, and this list follows it.
    """
    points: list[CheckPoint] = []
    for document in documents:
        issuer = str(document.get("issuer") or "").strip()
        url = str(document.get("url") or "").strip()
        if not issuer or not url:
            continue
        points.append(
            CheckPoint(
                code=f"issuer:{document.get('document_id') or issuer}",
                label=f"Open {issuer} and confirm this credential",
                against=issuer,
                value=str(document.get("identifier") or ""),
            )
        )
    return points
