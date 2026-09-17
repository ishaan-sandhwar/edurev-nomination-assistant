"""Shared data contracts for every stage of the nomination assistant.

All types are frozen dataclasses so a profile cannot be mutated mid-evaluation.
Optional fields default to ``None`` meaning "not supplied" - which the rule
engine reports as INDETERMINATE, never as ineligible (design rules §2, rule 7).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class Category(str, Enum):
    """Nomination categories offered by EDU Revolution.

    The ten documented categories carry encoded criteria (design rules §9).
    The three PENDING_* categories appear on the portal with no published
    criteria; the engine reports them as CRITERIA_PENDING and never invents rules.
    """

    REVENUE_GENERATION = "revenue_generation"
    RECOGNITION_OF_PRIOR_LEARNING = "recognition_of_prior_learning"
    GRADE_UPGRADATION = "grade_upgradation"
    PROJECTS = "projects"
    INTERNSHIP_BEYOND_CURRICULUM = "internship_beyond_curriculum"
    NPTEL_MOOC = "nptel_mooc"
    SEMESTER_ABROAD = "semester_abroad"
    ATTENDANCE_BENEFIT_10_PERCENT = "attendance_benefit_10_percent"
    DUTY_LEAVE = "duty_leave"
    COMMUNITY_SERVICE = "community_service"

    PENDING_SOCIAL_MEDIA_PRESENCE = "pending_social_media_presence"
    PENDING_CO_CURRICULAR = "pending_co_curricular"
    PENDING_EARN_EXTRA_CREDITS = "pending_earn_extra_credits"


class RequirementStatus(str, Enum):
    """Outcome of a single criterion check."""

    MET = "met"
    UNMET = "unmet"
    UNKNOWN = "unknown"  # required input not supplied - never treated as failure
    NOT_APPLICABLE = "not_applicable"
    ADVISORY = "advisory"  # informational; does not gate eligibility


class EligibilityStatus(str, Enum):
    """Overall outcome for one category. Never an approval - see design rules §2, rule 1."""

    ELIGIBLE = "eligible"
    NOT_YET_ELIGIBLE = "not_yet_eligible"  # phrasing is deliberate: remediation, not rejection
    INDETERMINATE = "indeterminate"
    CRITERIA_PENDING = "criteria_pending"


class FlagKind(str, Enum):
    """Why a human needs to look at this evaluation."""

    GUIDE_DISCREPANCY = "guide_discrepancy"  # the source guide contradicts itself
    MISSING_INPUT = "missing_input"
    SANITY_BOUND = "sanity_bound"  # value outside a plausible range
    DEADLINE = "deadline"
    POLICY_CAVEAT = "policy_caveat"
    # Something about the file itself rather than the claim it carries: text
    # addressed to whoever reads it, characters that do not render, an action the
    # file asks a viewer to perform. Held apart from SANITY_BOUND because a value
    # outside a plausible range is a statement about a number, and these are
    # statements about a document - a reviewer triages them differently.
    #
    # It is still never a verdict. A document carrying an embedded file has not
    # been found false, and nothing in this system says it has
    # (design rules §2, rule 2).
    DOCUMENT_INTEGRITY = "document_integrity"


@dataclass(frozen=True)
class Flag:
    """A note routed to a human reviewer. Attaches to a document or claim, never to a person."""

    kind: FlagKind
    code: str
    message: str
    source: str = ""  # where in the guide the conflict or rule lives


@dataclass(frozen=True)
class Requirement:
    """One published criterion, evaluated against the supplied profile.

    ``threshold``, ``observed`` and ``gap`` carry the same comparison as ``detail``
    in three separate pieces, so a caller can lay them out in columns instead of
    parsing a sentence. They are strings rather than numbers because the columns
    hold heterogeneous things - ``7.00``, ``65%``, ``Rs 5,000``, ``year 3-4`` -
    and the unit belongs with the value.

    ``gap`` is deliberately produced here rather than in a UI. It must always read
    as a distance to close ("0.60 short") and never as a refusal, which is a policy
    constraint (design rules §2, rule 7), not a formatting preference. Keeping
    it in the domain puts it inside the reach of the hard-rule tests.
    """

    code: str
    description: str
    status: RequirementStatus
    detail: str = ""
    applies_when: str = ""  # non-empty when the criterion is conditional
    threshold: str = ""  # the published bar, with its unit
    observed: str = ""  # the value checked against it, with its unit
    gap: str = ""  # the distance between them, always a quantity

    @property
    def gates_eligibility(self) -> bool:
        """True when failing this criterion blocks the category."""
        return self.status in (RequirementStatus.UNMET, RequirementStatus.UNKNOWN)


@dataclass(frozen=True)
class StudentProfile:
    """Academic standing of one student.

    CGPA and attendance are carried as exact values here because Stage B needs
    them to compare against published thresholds. Anything persisted or sent to
    a third-party API must be banded first (design rules §5).
    """

    student_id: str  # pseudonymous identifier - never a registration number
    cgpa: float | None = None
    attendance_excluding_bonus: float | None = None
    attendance_excluding_bonus_and_duty_leave: float | None = None
    year_of_study: int | None = None
    programme_duration_years: int = 4
    current_term_number: int | None = None
    active_backlogs: int | None = None
    has_indiscipline_record: bool | None = None
    rpl_applications_this_term: int = 0
    passport_valid_months_beyond_stay: int | None = None


@dataclass(frozen=True)
class Achievement:
    """One claimed achievement plus whatever evidence has been supplied for it.

    Every category-specific field is optional; the rule engine asks only for the
    fields its category needs and reports the rest as UNKNOWN.
    """

    category: Category
    title: str = ""
    description: str = ""

    # What the documents cannot say. Where the work happened, which minute of a
    # recording matters, which credit belongs to which client - a student knows
    # these and no certificate prints them. Read by src/committee/note.py, which
    # lays it out for a reviewer and never rewrites a word of it.
    student_note: str = ""

    # Revenue Generation
    revenue_amount_inr: float | None = None
    is_family_business_income: bool | None = None
    end_term_exam_appeared: bool | None = None

    # Internship / Projects
    stipend_amount_inr: float | None = None
    duration_months: float | None = None
    organization_tier: str | None = None
    seeks_duty_leave: bool = False

    # NPTEL / MOOC
    seeks_full_course_equivalence: bool = False

    # Grade Upgradation. The published table grades nine different achievements on
    # nine different scales, so "which one" and "at what level" are the whole of
    # the question - a patent is read as filed / published / granted, a hackathon
    # by tier and position, a proctored certification by the grade already held.
    # Both are strings rather than enums because they cross the API boundary and an
    # unrecognised value has to arrive as a flag, not a 422.
    grade_up_route: str = ""  # a GradeUpCategory value
    grade_up_level: str = ""  # the level as the manual prints it

    # Community Service
    community_service_hours: float | None = None
    organization_has_80g_registration: bool | None = None
    has_geotagged_evidence: bool | None = None

    # Recognition of Prior Learning.
    # Some RPL exemptions are decided on the academic record alone - CGPA, or CGPA
    # with the marks in named prerequisite subjects. When that is the whole of the
    # claim there is no document to upload, and the checklist must not invent one.
    rests_on_academic_record: bool = False
    claimed_course_code: str = ""

    # Duty Leave
    duty_leave_days_requested: float | None = None
    is_competitive_exam: bool | None = None

    # Semester Abroad
    stay_duration_months: float | None = None

    # Dates used for deadline advisories
    claim_date: date | None = None
    term_start_date: date | None = None
    last_teaching_day: date | None = None
    final_marksheet_issued: bool | None = None


@dataclass(frozen=True)
class EligibilityResult:
    """Stage B output for one category.

    ``unmet_reasons`` exists because the guide requires an explicit reason for
    every category a student does not qualify for (design rules §3, Stage B).
    """

    category: Category
    status: EligibilityStatus
    requirements: list[Requirement] = field(default_factory=list)
    unmet_reasons: list[str] = field(default_factory=list)
    benefits: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)
    flags: list[Flag] = field(default_factory=list)

    @property
    def is_eligible(self) -> bool:
        """True only when every gating criterion is satisfied."""
        return self.status is EligibilityStatus.ELIGIBLE
