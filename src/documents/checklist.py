"""What a nomination packet must contain, per category.

The guide publishes document lists unevenly. Duty Leave's list is written out in
full; most categories are covered only by the general description of a merged
evidence packet, and the prescribed forms and templates have been requested but
not received (see docs/data_gaps.md).

Rather than invent the gaps away, every entry carries its provenance:

* PUBLISHED   - named in the guide.
* DERIVED     - follows necessarily from an eligibility criterion that is
                published. The 80G certificate is DERIVED, because Stage B
                already checks for 80G registration.
* PROVISIONAL - a reasonable expectation that the guide does not state. These
                are surfaced with a flag and must not be presented to a student
                as a firm requirement.

design rules §13: if a rule is not in the guide, flag the gap rather than
filling it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from src.eligibility.constants import CATEGORY_LABELS, GUIDE
from src.schemas import Achievement, Category, Flag, FlagKind


class Necessity(str, Enum):
    """How firmly a document is needed."""

    REQUIRED = "required"
    CONDITIONAL = "conditional"  # required only when its condition holds
    RECOMMENDED = "recommended"


class Provenance(str, Enum):
    """Where the requirement for this document comes from."""

    PUBLISHED = "published"
    DERIVED = "derived"
    PROVISIONAL = "provisional"


class EvidenceKind(str, Enum):
    """What kind of thing satisfies a requirement.

    Not every requirement is a file. Recognition of Prior Learning turns on values
    the University already holds, and a portal that demands an upload for those is
    asking the student to prove something the University told it. Three kinds:

    * ``UPLOAD`` - a document the student attaches. Read by Stage A.
    * ``ACADEMIC_RECORD`` - a value already on record. The student states it and
      the Standing Committee confirms it against UMS. This system never reads UMS
      and never claims the value is verified (design rules §2, rules 4 and 5).
    * ``FUTURE_EVENT`` - a condition that cannot exist yet, such as the result of
      an RPL examination sat after acceptance. Never counted as a missing
      document, because a student cannot supply it and should not see a gap where
      they have made no mistake.
    """

    UPLOAD = "upload"
    ACADEMIC_RECORD = "academic_record"
    FUTURE_EVENT = "future_event"


@dataclass(frozen=True)
class DocumentRequirement:
    """One document a nomination packet may need."""

    code: str
    label: str
    necessity: Necessity
    provenance: Provenance
    condition: str = ""  # set when necessity is CONDITIONAL
    serves_requirement: str = ""  # eligibility requirement code this evidences
    note: str = ""
    evidence_kind: EvidenceKind = EvidenceKind.UPLOAD

    @property
    def is_authoritative(self) -> bool:
        """True when the guide or an encoded criterion backs this document."""
        return self.provenance is not Provenance.PROVISIONAL

    @property
    def is_upload(self) -> bool:
        """True when a file satisfies this. Drives whether the portal offers one."""
        return self.evidence_kind is EvidenceKind.UPLOAD

    @property
    def is_supplyable_now(self) -> bool:
        """False for a condition that cannot exist yet, so it is never a gap."""
        return self.evidence_kind is not EvidenceKind.FUTURE_EVENT


@dataclass(frozen=True)
class ChecklistResult:
    """The packet status for one category."""

    category: Category
    required: list[DocumentRequirement] = field(default_factory=list)
    supplied: list[DocumentRequirement] = field(default_factory=list)
    missing: list[DocumentRequirement] = field(default_factory=list)
    not_applicable: list[DocumentRequirement] = field(default_factory=list)
    # Conditions that cannot be met yet. Held apart from `missing` so a student is
    # never shown a gap for something nobody could have supplied.
    pending: list[DocumentRequirement] = field(default_factory=list)
    flags: list[Flag] = field(default_factory=list)

    @property
    def stated_on_record(self) -> list[DocumentRequirement]:
        """Requirements the student states and a reviewer confirms against UMS."""
        return [
            item
            for item in self.required
            if item.evidence_kind is EvidenceKind.ACADEMIC_RECORD
        ]

    @property
    def needs_no_upload(self) -> bool:
        """True when nothing in this packet is a file. RPL on record alone is this."""
        return not any(item.is_upload for item in self.required)

    @property
    def completeness_count(self) -> int:
        """Number of applicable documents supplied. A Stage D tabular feature."""
        return len(self.supplied)

    @property
    def completeness_ratio(self) -> float:
        """Fraction of applicable documents supplied, 0.0 when none apply."""
        applicable = len(self.supplied) + len(self.missing)
        return len(self.supplied) / applicable if applicable else 0.0


# --------------------------------------------------------------------------
# Shared entries
# --------------------------------------------------------------------------

NOMINATION_FORM = DocumentRequirement(
    code="NOMINATION_FORM",
    label="Completed nomination form",
    necessity=Necessity.REQUIRED,
    provenance=Provenance.PROVISIONAL,
    note="The prescribed forms have been requested from the Division of Academic Affairs "
    "but not received. Confirm the current form before submitting.",
)

UNDERTAKING = DocumentRequirement(
    code="UNDERTAKING",
    label="Signed undertaking",
    necessity=Necessity.REQUIRED,
    provenance=Provenance.PUBLISHED,
    note="Undertaking forms are named among the packet contents in the guide.",
)


def _certificate(label: str, note: str = "") -> DocumentRequirement:
    """Build the achievement certificate entry for a category."""
    return DocumentRequirement(
        code="ACHIEVEMENT_CERTIFICATE",
        label=label,
        necessity=Necessity.REQUIRED,
        provenance=Provenance.PUBLISHED,
        note=note,
    )


# --------------------------------------------------------------------------
# Per-category checklists
# --------------------------------------------------------------------------

CHECKLISTS: dict[Category, tuple[DocumentRequirement, ...]] = {
    # The only checklist the guide writes out in full (design rules §10).
    Category.DUTY_LEAVE: (
        DocumentRequirement(
            code="ADMIT_CARD",
            label="Admit card for the event or examination",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        DocumentRequirement(
            code="TRAVEL_PROOF",
            label="Travel proof (tickets or booking confirmation)",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        DocumentRequirement(
            code="PARENT_CONSENT",
            label="Parent or guardian consent letter",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        UNDERTAKING,
        DocumentRequirement(
            code="GEOTAGGED_PHOTOS",
            label="Geo-tagged photographs from the event",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        DocumentRequirement(
            code="ID_CARD",
            label="Student identity card",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        DocumentRequirement(
            code="EXAM_SCHEDULE",
            label="Examination schedule showing the dates claimed",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.DERIVED,
            condition="the duty leave is for a competitive examination",
            serves_requirement="COMPETITIVE_EXAM_DAY_CAP",
            note="Evidences the number of days claimed against the 3-day cap.",
        ),
    ),
    Category.COMMUNITY_SERVICE: (
        _certificate("Service completion certificate from the organisation"),
        DocumentRequirement(
            code="ORG_80G_CERTIFICATE",
            label="80G registration certificate of the organisation",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            serves_requirement="ORG_80G_REGISTERED",
            note="Verifiable against the income tax exemption registry.",
        ),
        DocumentRequirement(
            code="HOURS_RECORD",
            label="Record of hours served, totalling at least 80",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            serves_requirement="MIN_SERVICE_HOURS",
        ),
        DocumentRequirement(
            code="GEOTAGGED_PHOTOS",
            label="Geo-tagged photographs of the service activity",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            serves_requirement="GEOTAGGED_EVIDENCE",
        ),
        NOMINATION_FORM,
    ),
    Category.REVENUE_GENERATION: (
        DocumentRequirement(
            code="BANK_STATEMENT",
            label="Bank statement showing the revenue credited",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            serves_requirement="REVENUE_SLAB",
            note="Either a bank statement or an ITR establishes the slab.",
        ),
        DocumentRequirement(
            code="ITR",
            label="Income tax return",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="a bank statement alone does not establish the amount",
            serves_requirement="REVENUE_SLAB",
        ),
        DocumentRequirement(
            code="FAMILY_BUSINESS_DECLARATION",
            label="Declaration that the revenue is not family business income",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            serves_requirement="INCOME_NOT_FAMILY_BUSINESS",
        ),
        DocumentRequirement(
            code="CLIENT_INVOICES",
            label="Client invoices or contracts",
            necessity=Necessity.RECOMMENDED,
            provenance=Provenance.PROVISIONAL,
            note="No public verification exists for this category, so cross-document "
            "consistency is the only available signal. Additional independent evidence "
            "strengthens the packet.",
        ),
        NOMINATION_FORM,
    ),
    Category.INTERNSHIP_BEYOND_CURRICULUM: (
        DocumentRequirement(
            code="OFFER_LETTER",
            label="Internship offer letter",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        _certificate("Internship completion certificate"),
        DocumentRequirement(
            code="STIPEND_PROOF",
            label="Stipend proof (payslips or bank credits)",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="a stipend is claimed",
            note="A stipend above Rs 1,00,000 may support a full course waiver, so the "
            "amount must be evidenced rather than stated.",
        ),
        DocumentRequirement(
            code="ORG_TIER_EVIDENCE",
            label="Evidence of the organisation's tier (turnover band, or level for "
            "government bodies)",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            note="The benefit depends on stipend, duration and organisation tier together.",
        ),
        DocumentRequirement(
            code="WORK_DESCRIPTION",
            label="Description of work performed",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            note="Stage C maps the internship to a course from this text.",
        ),
        NOMINATION_FORM,
    ),
    Category.NPTEL_MOOC: (
        _certificate(
            "Course certificate carrying its verification identifier",
            note="The identifier can be checked against the issuing platform, so this is "
            "one of the few categories with strong source verification.",
        ),
        DocumentRequirement(
            code="SCORECARD",
            label="Score card or grade statement",
            necessity=Necessity.RECOMMENDED,
            provenance=Provenance.PROVISIONAL,
            note="No minimum score is published for this category. The NPTEL / Proctored "
            "MOOC Policy has been requested and may set one, so the score card is worth "
            "including without being a stated requirement.",
        ),
        DocumentRequirement(
            code="COURSE_SYLLABUS",
            label="Published course syllabus",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            note="Stage C maps the certification to a course from its syllabus units.",
        ),
        NOMINATION_FORM,
    ),
    Category.PROJECTS: (
        _certificate("Certificate showing the position secured"),
        DocumentRequirement(
            code="HOST_TIER_EVIDENCE",
            label="Evidence of the host institution's tier (I / II / III)",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            note="Participation alone attracts no benefit; position and tier both matter.",
        ),
        DocumentRequirement(
            code="PROJECT_ABSTRACT",
            label="Project abstract or technical report",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            note="Stage C maps the project to a course from this text.",
        ),
        DocumentRequirement(
            code="GEOTAGGED_PHOTOS",
            label="Geo-tagged photographs from the event",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.DERIVED,
            condition="duty leave is sought alongside this nomination",
            note="Carried over from the Duty Leave checklist, which the guide publishes in "
            "full and which requires geo-tagged photographs.",
        ),
        NOMINATION_FORM,
    ),
    Category.GRADE_UPGRADATION: (
        DocumentRequirement(
            code="PUBLICATION_PROOF",
            label="Publication record showing the Scopus quartile (Q1-Q4)",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the claim rests on a publication",
            note="Verifiable by DOI.",
        ),
        DocumentRequirement(
            code="PATENT_PROOF",
            label="Patent document showing status (filed / published / granted)",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the claim rests on a patent",
            note="Verifiable against the patent office record.",
        ),
        NOMINATION_FORM,
    ),
    # Recognition of Prior Learning is the category where the packet is mostly not
    # documents. An exemption decided on the academic record needs no upload at
    # all, so both file entries below are conditional on the claim reaching outside
    # that record, and the two record entries are stated rather than attached.
    Category.RECOGNITION_OF_PRIOR_LEARNING: (
        DocumentRequirement(
            code="CGPA_RECORD",
            label="CGPA on record",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            evidence_kind=EvidenceKind.ACADEMIC_RECORD,
            serves_requirement="CGPA_MINIMUM",
            note="Already held by the University. State it and the Standing Committee "
            "confirms it against UMS. This system does not read UMS.",
        ),
        DocumentRequirement(
            code="PREREQUISITE_SUBJECT_MARKS",
            label="Marks in the subjects this exemption depends on",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PROVISIONAL,
            evidence_kind=EvidenceKind.ACADEMIC_RECORD,
            condition="Applies where the criteria sheet names prerequisite subjects for "
            "the course claimed.",
            note="Which subjects gate which course is set by the RPL criteria sheet. It "
            "has been requested from the Division of Academic Affairs and not received, "
            "so no subject list is stated here rather than one being guessed.",
        ),
        DocumentRequirement(
            code="PRIOR_LEARNING_EVIDENCE",
            label="Evidence of prior learning held outside the University record",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="Applies when the claim rests on a certificate, employment or "
            "training the University does not already hold. A claim resting on the "
            "academic record alone needs no file.",
        ),
        DocumentRequirement(
            code="COURSE_SYLLABUS",
            label="Syllabus of the prior learning, for mapping",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.DERIVED,
            condition="Applies with the prior-learning evidence: Stage C maps a "
            "syllabus, and a claim on the academic record has none to map.",
            note="Not named in the guide. Derived from the rule that the exemption is "
            "granted in a mapped course: identifying candidate courses needs the "
            "syllabus of what was learned.",
        ),
        DocumentRequirement(
            code="RPL_EXAM_RESULT",
            label="RPL examination result, B+ or better",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            evidence_kind=EvidenceKind.FUTURE_EVENT,
            serves_requirement="RPL_EXAM_GRADE",
            note="Sat after the nomination is accepted, so it cannot be supplied now and "
            "is not counted against the packet. The exemption still depends on it.",
        ),
        NOMINATION_FORM,
    ),
    Category.SEMESTER_ABROAD: (
        DocumentRequirement(
            code="PASSPORT",
            label="Passport, valid at least 6 months beyond the stay",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            serves_requirement="PASSPORT_VALIDITY",
        ),
        DocumentRequirement(
            code="HOST_ACCEPTANCE",
            label="Acceptance letter from the host institution",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            note="Establishes the stay dates that the passport validity criterion is "
            "measured against.",
        ),
        DocumentRequirement(
            code="ACADEMIC_TRANSCRIPT",
            label="Academic transcript showing backlog status",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            serves_requirement="NO_BACKLOGS",
        ),
        NOMINATION_FORM,
    ),
    Category.ATTENDANCE_BENEFIT_10_PERCENT: (
        DocumentRequirement(
            code="ACHIEVEMENT_EVIDENCE",
            label="Evidence of the achievement the benefit is claimed against",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            note="The guide publishes no checklist for this category. The relaxation is "
            "granted against an achievement, so evidence of that achievement is the one "
            "document it necessarily needs.",
        ),
        NOMINATION_FORM,
    ),
}

CHECKLIST_NOT_PUBLISHED_FLAG = Flag(
    kind=FlagKind.MISSING_INPUT,
    code="PRESCRIBED_FORMS_NOT_RECEIVED",
    message=(
        "The prescribed forms and templates have been requested from the Division of "
        "Academic Affairs but not received. Entries marked provisional are expectations, "
        "not published requirements, and should be confirmed before submission."
    ),
    source=f"{GUIDE}, prescribed forms not included",
)


# --------------------------------------------------------------------------
# Condition resolution
# --------------------------------------------------------------------------


def _condition_holds(document: DocumentRequirement, achievement: Achievement) -> bool | None:
    """Decide whether a conditional document applies to this achievement.

    Returns None when the achievement does not carry enough information to tell,
    in which case the document is listed as needed rather than dismissed.
    """
    if document.code == "EXAM_SCHEDULE":
        return bool(achievement.is_competitive_exam)
    if document.code == "STIPEND_PROOF":
        return achievement.stipend_amount_inr is None or achievement.stipend_amount_inr > 0
    if document.code == "GEOTAGGED_PHOTOS":
        return achievement.seeks_duty_leave
    if document.code == "ITR":
        return None  # depends on what the bank statement shows
    if document.code in ("PUBLICATION_PROOF", "PATENT_PROOF"):
        return None  # depends on which claim the student is making
    if document.code in ("PRIOR_LEARNING_EVIDENCE", "COURSE_SYLLABUS"):
        # A claim resting wholly on the academic record has no document behind it
        # and no syllabus to map. Asking for either would invent a requirement.
        return not achievement.rests_on_academic_record
    if document.code == "PREREQUISITE_SUBJECT_MARKS":
        return None  # the criteria sheet naming the subjects has not been received
    return None


def build_checklist(category: Category, achievement: Achievement) -> list[DocumentRequirement]:
    """Return the documents that apply to this category and achievement.

    Conditional documents whose condition cannot be decided from the achievement
    are kept in the list. Dropping them would understate what the packet needs.
    """
    documents = CHECKLISTS.get(category, ())
    applicable = []
    for document in documents:
        if document.necessity is not Necessity.CONDITIONAL:
            applicable.append(document)
            continue
        if _condition_holds(document, achievement) is not False:
            applicable.append(document)
    return applicable


def missing_documents(
    category: Category,
    achievement: Achievement,
    supplied_codes: set[str] | None = None,
) -> ChecklistResult:
    """Compare the packet against the checklist for this category.

    ``supplied_codes`` holds the document codes already present in the packet;
    in the assembled system these come from Stage A's classification of each
    uploaded file.
    """
    supplied_codes = supplied_codes or set()
    all_documents = CHECKLISTS.get(category, ())
    applicable = build_checklist(category, achievement)
    applicable_codes = {document.code for document in applicable}

    supplied = [
        document
        for document in applicable
        if document.code in supplied_codes and document.is_supplyable_now
    ]
    missing = [
        document
        for document in applicable
        if document.code not in supplied_codes and document.is_supplyable_now
    ]
    # A condition nobody could have met yet is reported, not counted as a gap.
    pending = [document for document in applicable if not document.is_supplyable_now]
    not_applicable = [
        document for document in all_documents if document.code not in applicable_codes
    ]

    flags: list[Flag] = []
    if any(not document.is_authoritative for document in applicable):
        flags.append(CHECKLIST_NOT_PUBLISHED_FLAG)
    if not all_documents:
        flags.append(
            Flag(
                kind=FlagKind.MISSING_INPUT,
                code="CHECKLIST_NOT_PUBLISHED",
                message=(
                    f"No document checklist is published for "
                    f"{CATEGORY_LABELS.get(category, category.value)}. The criteria sheet "
                    "has been requested."
                ),
                source=f"{GUIDE}",
            )
        )

    return ChecklistResult(
        category=category,
        required=applicable,
        supplied=supplied,
        missing=missing,
        not_applicable=not_applicable,
        pending=pending,
        flags=flags,
    )
