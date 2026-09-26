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

import re
from dataclasses import dataclass, field
from enum import Enum

from src.eligibility.constants import (
    CATEGORY_LABELS,
    GUIDE,
    REVENUE_COURSE_EQUIVALENCE_MIN_INR,
)
from src.schemas import Achievement, Category, Flag, FlagKind

# The checklist codes some trained document type can answer, and so the codes an
# upload can tick off by itself.
#
# Written out as strings rather than derived from the classifier's own map,
# because importing anything under src.extraction from here closes an import
# cycle: src/extraction/__init__.py loads the pipeline, and the pipeline reads
# this module's codes. So the two lists are bound by a test instead -
# ``test_the_readable_codes_match_the_classifier`` in tests/test_checklist.py
# fails the build if a document type is mapped and this set is not updated.
#
# The gap this leaves is the point of ``is_machine_readable`` below. Most codes in
# CHECKLISTS have no document type at all - a syllabus, an hours record, a business
# registration - and no upload can ever tick them off.
MACHINE_READABLE_CODES: frozenset[str] = frozenset(
    {
        "ACHIEVEMENT_CERTIFICATE",
        "SCORECARD",
        "EXAM_REGISTRATION_PROOF",
        "OFFER_LETTER",
        "BANK_STATEMENT",
        "STIPEND_PROOF",
        "ITR",
        "ORG_80G_CERTIFICATE",
        "UNDERTAKING",
        "ADMIT_CARD",
        "GEOTAGGED_PHOTOS",
        "PUBLICATION_PROOF",
        "PATENT_PROOF",
        "PRIOR_LEARNING_EVIDENCE",
        "REGISTRATION_PROOF",
    }
)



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
    def is_machine_readable(self) -> bool:
        """True when Stage A can recognise a file as satisfying this requirement.

        The distinction the packet meter turns on. A student who uploads an offer
        letter has it read and ticked off; a student who uploads the course syllabus
        has it held for the reviewer and nothing else, because no classifier types a
        syllabus. Both are uploads. Only the first can be
        confirmed by machine, and a meter that does not know the difference tells
        the second student they have supplied nothing.
        """
        return self.is_upload and self.code in MACHINE_READABLE_CODES

    @property
    def is_supplyable_now(self) -> bool:
        """False for a condition that cannot exist yet, so it is never a gap."""
        return self.evidence_kind is not EvidenceKind.FUTURE_EVENT


@dataclass(frozen=True)
class ChecklistResult:
    """The packet status for one category.

    ``supplied`` is everything present, however that was established. ``read`` and
    ``stated`` say which of the two ways it was: a document Stage A recognised, or
    a file the student uploaded against a requirement no classifier can type. They
    are kept apart because they are not the same evidence - one is the system's
    reading, the other is the student saying which row a file answers - and an
    interface that renders them identically is overstating the second. Nothing
    here treats the student's assignment as verified.
    """

    category: Category
    required: list[DocumentRequirement] = field(default_factory=list)
    supplied: list[DocumentRequirement] = field(default_factory=list)
    # A document Stage A classified as answering this requirement.
    read: list[DocumentRequirement] = field(default_factory=list)
    # A requirement the student uploaded a file against. Their assignment, not a reading.
    stated: list[DocumentRequirement] = field(default_factory=list)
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

    # -- the upload meter --------------------------------------------------
    #
    # What the bar on the student's screen counts, and it is deliberately not
    # everything above. A CGPA is not uploaded - it is typed into the form and
    # confirmed against UMS by the Committee - and an RPL examination sat after
    # acceptance cannot exist yet. Counting either against a student produces a
    # bar that cannot reach the end however much they do, which reads as "you
    # have done nothing" and is the opposite of what design rules §2 rule 7 asks
    # this interface to say.

    @property
    def upload_required(self) -> list[DocumentRequirement]:
        """The applicable requirements a file can actually satisfy."""
        return [
            item for item in self.required if item.is_upload and item.is_supplyable_now
        ]

    @property
    def upload_supplied(self) -> list[DocumentRequirement]:
        """Those of them that are present."""
        codes = {item.code for item in self.supplied}
        return [item for item in self.upload_required if item.code in codes]

    @property
    def upload_ratio(self) -> float:
        """Fraction of the upload requirements present. Reaches 1.0, by design."""
        needed = len(self.upload_required)
        return len(self.upload_supplied) / needed if needed else 1.0

    @property
    def on_record_outstanding(self) -> list[DocumentRequirement]:
        """Academic-record values not yet stated. Listed, never in the bar."""
        codes = {item.code for item in self.supplied}
        return [item for item in self.stated_on_record if item.code not in codes]


# --------------------------------------------------------------------------
# Shared entries
# --------------------------------------------------------------------------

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
    # The Manual's Duty Leave table (p.33-34) gives each kind of claim its own proofs:
    # a recruitment or competitive exam, a national or international event, and LPU
    # NEST recruitment. Until 26 September 2026 this list was their union, so a GATE
    # candidate was asked for parent consent and geo-tagged photographs of an event.
    # Which kind a claim is comes from ``_duty_leave_kind``; until it can be told, every
    # row is listed with its condition shown.
    Category.DUTY_LEAVE: (
        DocumentRequirement(
            code="ADMIT_CARD",
            label="Admit card for the examination",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for a recruitment or competitive examination",
        ),
        DocumentRequirement(
            code="TRAVEL_PROOF",
            label="Travel proof (tickets or booking confirmation)",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for an examination (as per its schedule) or for "
            "a national or international event you travelled to",
        ),
        DocumentRequirement(
            code="PARENT_CONSENT",
            label="Parent or guardian consent form",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for a national or international event, or for "
            "LPU NEST recruitment",
        ),
        DocumentRequirement(
            code="UNDERTAKING",
            label="Signed undertaking",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for a national or international event, or for "
            "LPU NEST recruitment",
        ),
        DocumentRequirement(
            code="GEOTAGGED_PHOTOS",
            label="Geo-tagged photographs of the event attended",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for a national or international event, or for "
            "LPU NEST recruitment",
        ),
        DocumentRequirement(
            code="ID_CARD",
            label="University ID card",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for LPU NEST recruitment",
            note="The Manual also asks for formal attire with the University ID card at "
            "the event.",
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
        # Named in the Manual's Duty Leave list (docs/criteria.md §11) and missing
        # here until 23 September 2026. The list's "application form" is not
        # encoded: whether it is a form of its own or the UMS application is an
        # open question, and a guess at a form was removed once already.
        DocumentRequirement(
            code="SCORECARD",
            label="Result card or answer key, as and when declared",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for a recruitment or competitive examination",
        ),
        DocumentRequirement(
            code="PREPARATION_PROOF",
            label="Proof of preparation or registration",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for a national or international event",
        ),
        DocumentRequirement(
            code="ACHIEVEMENT_CERTIFICATE",
            label="Proof of achievement or participation",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the duty leave is for a national or international event",
        ),
    ),
    Category.COMMUNITY_SERVICE: (
        _certificate(
            "Certificate from the organisation stating the duration and nature of service"
        ),
        # Named in the Manual (p.27, important note 1, and Figure 9): the report
        # carries the activity details, and the records of activities, beneficiaries
        # and outcomes the student is told to keep. Missing until 26 September 2026.
        DocumentRequirement(
            code="SERVICE_REPORT",
            label="Report of the service: activities, beneficiaries and outcomes",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        DocumentRequirement(
            code="ORG_80G_CERTIFICATE",
            label="80G registration certificate, or the University's recognition of the "
            "organisation",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            serves_requirement="ORG_80G_REGISTERED",
            note="The Manual accepts an organisation eligible under Section 80G or one "
            "recognised by the University. An 80G registration can be checked against the "
            "income tax exemption registry.",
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
            code="BUSINESS_REGISTRATION",
            label="Business licence or registration (GST, Udyam, firm or trade registration)",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the revenue was earned through a registered business rather than "
            "individual freelance or professional work",
            serves_requirement="INCOME_NOT_FAMILY_BUSINESS",
            note="The criteria name a licence and a registration among the accepted proofs. "
            "A registration in the student's own name is also the document that separates "
            "their venture from the family business the criteria exclude.",
        ),
        DocumentRequirement(
            code="FAMILY_BUSINESS_DECLARATION",
            label="Declaration that the revenue is not family business income",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            serves_requirement="INCOME_NOT_FAMILY_BUSINESS",
        ),
        DocumentRequirement(
            code="REVENUE_ACTIVITY_DESCRIPTION",
            label="Description of the revenue-generating activity",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.DERIVED,
            note="Your course is matched from this text. The amount sets the benefit "
            "and says nothing about which course fits, so without the activity "
            "described there is nothing to match.",
        ),
        DocumentRequirement(
            code="UNDERTAKING",
            label="Signed undertaking form",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="complete course equivalence is claimed (revenue above Rs 1,25,000)",
            note="The Manual requires the prescribed Undertaking Form for course "
            "equivalence (docs/criteria.md §3).",
        ),
        # Figure 3 of the Manual names the proofs sent to the Division: bank statement,
        # client conversation, licence, registration, ITR and salary slips. Which of
        # them a claim has depends on how the money was earned, so the last two are
        # listed as worth adding rather than required of everyone.
        DocumentRequirement(
            code="CLIENT_INVOICES",
            label="Client conversation, invoices or contracts",
            necessity=Necessity.RECOMMENDED,
            provenance=Provenance.PUBLISHED,
            note="Named among the revenue proofs in the Manual (Figure 3). Add it where "
            "the revenue came from clients.",
        ),
        DocumentRequirement(
            code="SALARY_SLIPS",
            label="Salary slips",
            necessity=Necessity.RECOMMENDED,
            provenance=Provenance.PUBLISHED,
            note="Named among the revenue proofs in the Manual (Figure 3). Add them "
            "where the revenue was paid as a salary.",
        ),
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
            label="Internship report or work summary",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the internship has a report or a work summary",
            note="Named in the Manual (Figure 6) as 'if applicable'. Your course is "
            "matched from what the internship covered.",
        ),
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
            note="Your course is matched from the units of this syllabus.",
        ),
        # The Manual's eligibility item 5 (p.8) asks every claim for "the prescribed
        # undertaking form along with proof of registration and completion of the
        # course"; the certificate is the completion. Until 26 September 2026 the
        # undertaking was asked only for complete equivalence, which is the one case
        # important note 1 names again - with the examination registration below.
        DocumentRequirement(
            code="UNDERTAKING",
            label="Signed undertaking form",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            note="Named in the Manual's NPTEL / Proctored MOOC eligibility with proof of "
            "registration and completion of the course.",
        ),
        DocumentRequirement(
            code="COURSE_REGISTRATION_PROOF",
            label="Proof of registration for the course",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            note="Enrolment on the platform - separate from registering for its "
            "proctored examination.",
        ),
        DocumentRequirement(
            code="EXAM_REGISTRATION_PROOF",
            label="Proof of registration for the proctored examination",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="complete course equivalence is claimed",
            note="Required with the undertaking for complete course equivalence.",
        ),
    ),
    # The Manual's Projects section (p.10-11) names no document list: benefits follow
    # "complete documentation", and Figure 5 has the student upload the project's
    # details. A position certificate and a host tier (I / II / III) sat here as
    # "published" until 26 September 2026; both came from the Grade Upgradation
    # hackathon table, which is a different category, and neither is in this one.
    Category.PROJECTS: (
        DocumentRequirement(
            code="PROJECT_ABSTRACT",
            label="Project details: report, abstract or technical documentation",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
            note="The Manual has the student upload the project's details (Figure 5). "
            "Your course is matched from them.",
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
    ),
    # The criteria list nine routes to a grade upgradation, and only two of them
    # are a publication or a patent. Certifications, proctored certifications,
    # hackathon positions and copyrights are evidenced by the achievement document
    # itself, so a checklist holding only PUBLICATION_PROOF and PATENT_PROOF asks a
    # student with an Oracle certificate for two things they do not have and counts
    # the certificate they did attach as nothing. Routes 7-9 - recruitment exam,
    # full-term placement, industry grade assessment - are reached through UMS
    # Placement Services rather than through this nomination, so no document is
    # listed for them here.
    Category.GRADE_UPGRADATION: (
        DocumentRequirement(
            code="ACHIEVEMENT_CERTIFICATE",
            label="Certificate of the achievement claimed",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the claim rests on a certification, a hackathon position, a "
            "copyright or a design rather than on a publication or a patent",
            note="For a certification, the level (international or national). For a "
            "hackathon, the position: the criteria grant nothing for participation "
            "alone, only 1st, 2nd or 3rd. For a copyright or design, that it is "
            "published.",
        ),
        DocumentRequirement(
            code="MAPPED_COURSE_GRADE",
            label="Grade already held in the course to be upgraded",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the claim rests on a proctored certification",
            evidence_kind=EvidenceKind.ACADEMIC_RECORD,
            note="That route requires at least B+ in the mapped course. The grade is "
            "already held by the University: state it and the Standing Committee "
            "confirms it against UMS. This system does not read UMS.",
        ),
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
            condition="the criteria sheet names prerequisite subjects for the course "
            "claimed",
            note="Which subjects gate which course is set by the RPL criteria sheet. It "
            "has been requested from the Division of Academic Affairs and not received, "
            "so no subject list is stated here rather than one being guessed.",
        ),
        DocumentRequirement(
            code="PRIOR_LEARNING_EVIDENCE",
            label="Evidence of prior learning held outside the University record",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the claim rests on a certificate, employment or training the "
            "University does not already hold; a claim resting on the academic "
            "record alone needs no file",
        ),
        DocumentRequirement(
            code="COURSE_SYLLABUS",
            label="Syllabus of the prior learning, for mapping",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.DERIVED,
            condition="you give evidence of prior learning - your course is matched "
            "from its syllabus; a claim on your academic record needs none",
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
    ),
    # Two lists, one per kind of claim (docs/criteria.md §10); which applies is
    # the student's answer to "for a competitive exam?", and until it is given
    # both are listed with their conditions (``_BY_KIND_OF_CLAIM``). The exam
    # list's "application form" is not encoded, for the reason given under Duty
    # Leave.
    Category.ATTENDANCE_BENEFIT_10_PERCENT: (
        DocumentRequirement(
            code="ADMIT_CARD",
            label="Admit card for the examination",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the benefit is claimed for a recruitment or competitive examination",
        ),
        DocumentRequirement(
            code="SCORECARD",
            label="Result card or answer key",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the benefit is claimed for a recruitment or competitive examination",
        ),
        DocumentRequirement(
            code="REGISTRATION_PROOF",
            label="Registration proof for the activity",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the benefit is claimed for an activity other than an examination",
        ),
        DocumentRequirement(
            code="ACHIEVEMENT_CERTIFICATE",
            label="Participation certificate",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the benefit is claimed for an activity other than an examination",
        ),
        DocumentRequirement(
            code="PARENT_CONSENT",
            label="Parent or guardian consent form",
            necessity=Necessity.CONDITIONAL,
            provenance=Provenance.PUBLISHED,
            condition="the benefit is claimed for an activity other than an examination",
        ),
        DocumentRequirement(
            code="TRAVEL_PROOF",
            label="Travel proof (tickets or booking confirmation)",
            necessity=Necessity.REQUIRED,
            provenance=Provenance.PUBLISHED,
        ),
        UNDERTAKING,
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


# Which Grade Upgradation routes each route-specific document belongs to. The route
# values are GradeUpCategory members; they are written out rather than imported so
# this module keeps no dependency on the eligibility matrices, and
# tests/test_checklist.py asserts the two stay in step.
_GRADE_UP_ROUTE_DOCUMENTS: dict[str, frozenset[str]] = {
    "PUBLICATION_PROOF": frozenset({"research_publication"}),
    "PATENT_PROOF": frozenset({"patent"}),
    "ACHIEVEMENT_CERTIFICATE": frozenset(
        {"certification", "proctored_certification", "hackathon", "copyright_design"}
    ),
    "MAPPED_COURSE_GRADE": frozenset({"proctored_certification"}),
}


# Documents that belong to one of a category's two kinds of claim. The 10%
# Attendance Benefit publishes one list for a recruitment or competitive
# examination and another for any other activity (docs/criteria.md §10).
# Keyed by category as well as code, because the same code means another thing
# elsewhere: an achievement certificate in Grade Upgradation follows the route.
EXAM = "exam"
ACTIVITY = "activity"
_BY_KIND_OF_CLAIM: dict[tuple[Category, str], str] = {
    (Category.ATTENDANCE_BENEFIT_10_PERCENT, "ADMIT_CARD"): EXAM,
    (Category.ATTENDANCE_BENEFIT_10_PERCENT, "SCORECARD"): EXAM,
    (Category.ATTENDANCE_BENEFIT_10_PERCENT, "REGISTRATION_PROOF"): ACTIVITY,
    (Category.ATTENDANCE_BENEFIT_10_PERCENT, "ACHIEVEMENT_CERTIFICATE"): ACTIVITY,
    (Category.ATTENDANCE_BENEFIT_10_PERCENT, "PARENT_CONSENT"): ACTIVITY,
}


# Duty Leave's three kinds of claim and the proofs the Manual's table gives each
# (p.33-34). A code appears under every kind it is listed for.
EVENT = "event"
NEST = "nest"
_DUTY_LEAVE_PROOFS: dict[str, frozenset[str]] = {
    "ADMIT_CARD": frozenset({EXAM}),
    "SCORECARD": frozenset({EXAM}),
    "TRAVEL_PROOF": frozenset({EXAM, EVENT}),
    "PREPARATION_PROOF": frozenset({EVENT}),
    "ACHIEVEMENT_CERTIFICATE": frozenset({EVENT}),
    "PARENT_CONSENT": frozenset({EVENT, NEST}),
    "UNDERTAKING": frozenset({EVENT, NEST}),
    "GEOTAGGED_PHOTOS": frozenset({EVENT, NEST}),
    "ID_CARD": frozenset({NEST}),
}
# LPU NEST recruitment has its own row; nothing on the claim marks it but its name.
_LPU_NEST = re.compile(r"\bLPU\s*-?\s*NEST\b", re.IGNORECASE)


def _duty_leave_kind(achievement: Achievement) -> str | None:
    """Which of Duty Leave's three kinds this claim is, or None while it cannot be told."""
    if _LPU_NEST.search(f"{achievement.title} {achievement.description}"):
        return NEST
    if achievement.is_competitive_exam is None:
        return None
    return EXAM if achievement.is_competitive_exam else EVENT


def _condition_holds(document: DocumentRequirement, achievement: Achievement) -> bool | None:
    """Decide whether a conditional document applies to this achievement.

    Returns None when the achievement does not carry enough information to tell,
    in which case the document is listed as needed rather than dismissed.
    """
    if achievement.category is Category.DUTY_LEAVE and document.code in _DUTY_LEAVE_PROOFS:
        kind = _duty_leave_kind(achievement)
        return None if kind is None else kind in _DUTY_LEAVE_PROOFS[document.code]
    kind = _BY_KIND_OF_CLAIM.get((achievement.category, document.code))
    if kind is not None:
        if achievement.is_competitive_exam is None:
            return None
        return achievement.is_competitive_exam is (kind == EXAM)
    if achievement.category is Category.REVENUE_GENERATION and document.code == "UNDERTAKING":
        # Course equivalence is the benefit above Rs 1,25,000, and the amount is on
        # the claim; with no amount stated the undertaking stays listed.
        revenue = achievement.revenue_amount_inr
        return None if revenue is None else revenue >= REVENUE_COURSE_EQUIVALENCE_MIN_INR
    if document.code == "EXAM_SCHEDULE":
        return bool(achievement.is_competitive_exam)
    if document.code == "STIPEND_PROOF":
        return achievement.stipend_amount_inr is None or achievement.stipend_amount_inr > 0
    if document.code == "GEOTAGGED_PHOTOS":
        return achievement.seeks_duty_leave
    if document.code == "ITR":
        return None  # depends on what the bank statement shows
    if document.code == "BUSINESS_REGISTRATION":
        # Nothing on the achievement says whether the revenue came from a registered
        # business or from freelance work, and inventing a field to guess with would
        # be worse than listing the document. A freelancer sees it with its condition
        # attached; a business owner sees the proof their packet actually needs.
        return None
    if document.code in _GRADE_UP_ROUTE_DOCUMENTS:
        # These four were undecidable while nothing on the achievement said which
        # of the nine tabled routes was being claimed, so all four were listed and
        # a student with a certificate was asked for a publication and a patent.
        # The route is an input now. Where it is stated the answer is exact; where
        # it is not, the old behaviour stands - listed, with its condition shown.
        stated = achievement.grade_up_route.strip().lower()
        if not stated:
            return None
        return stated in _GRADE_UP_ROUTE_DOCUMENTS[document.code]
    if document.code in ("PRIOR_LEARNING_EVIDENCE", "COURSE_SYLLABUS"):
        # A claim resting wholly on the academic record has no document behind it
        # and no syllabus to map. Asking for either would invent a requirement.
        return not achievement.rests_on_academic_record
    if document.code == "PREREQUISITE_SUBJECT_MARKS":
        return None  # the criteria sheet naming the subjects has not been received
    if document.code == "EXAM_REGISTRATION_PROOF":
        # The Manual ties the examination registration to complete course
        # equivalence, and the achievement says whether that is what is sought.
        return achievement.seeks_full_course_equivalence
    if document.code == "WORK_DESCRIPTION":
        return None  # "if applicable": only the student knows whether one exists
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
    stated_codes: set[str] | None = None,
) -> ChecklistResult:
    """Compare the packet against the checklist for this category.

    ``supplied_codes`` holds the document codes Stage A read out of the uploaded
    files. ``stated_codes`` holds the requirements the student uploaded a file
    against by hand - the syllabus, a business registration, a record of hours
    served: files no classifier can type, so the row they were attached to is the
    only thing that says what they are.

    The two are counted the same and reported apart. Counted the same because a
    requirement the student holds is met whether or not this system can read it,
    and a meter that ignored them could never reach its end. Reported apart
    because they are not equally established, and the reviewer is entitled to see
    which is which. Nothing here calls a student's mark verified.
    """
    supplied_codes = supplied_codes or set()
    stated_codes = stated_codes or set()
    # A code claimed both ways is a read document: the stronger evidence wins the
    # label, and the student is not shown their own tick where a file was read.
    stated_codes = stated_codes - supplied_codes
    present = supplied_codes | stated_codes
    all_documents = CHECKLISTS.get(category, ())
    applicable = build_checklist(category, achievement)
    applicable_codes = {document.code for document in applicable}

    supplied = [
        document
        for document in applicable
        if document.code in present and document.is_supplyable_now
    ]
    read = [document for document in supplied if document.code in supplied_codes]
    stated = [document for document in supplied if document.code in stated_codes]
    missing = [
        document
        for document in applicable
        if document.code not in present and document.is_supplyable_now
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
        read=read,
        stated=stated,
        missing=missing,
        not_applicable=not_applicable,
        pending=pending,
        flags=flags,
    )
