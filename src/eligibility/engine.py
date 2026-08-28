"""Stage B orchestrator: run the published criteria and report the outcome.

The engine decides nothing. It reports which published criteria a profile meets,
which it does not, and which cannot be checked because an input is missing. It
never approves, rejects, or recommends against applying (design rules §2).

Status resolution, in order:

* CRITERIA_PENDING - the category has no published criteria to check.
* NOT_YET_ELIGIBLE - at least one criterion is UNMET.
* INDETERMINATE    - nothing is UNMET but at least one input is missing.
* ELIGIBLE         - every gating criterion is satisfied.

Note the ordering: a missing input can never turn into a rejection, and an UNMET
criterion is never hidden behind a missing one.
"""

from __future__ import annotations

from src.eligibility.constants import (
    ATTENDANCE_MAX_POSSIBLE,
    ATTENDANCE_MIN_POSSIBLE,
    CATEGORY_COUNT_CONFLICT,
    CATEGORY_LABELS,
    CGPA_MAX_POSSIBLE,
    CGPA_MIN_POSSIBLE,
    CRITERIA_NOT_IN_SOURCE_CATEGORIES,
    CRITERIA_PENDING_CATEGORIES,
    DOCUMENTED_CATEGORIES,
    MAX_PLAUSIBLE_COMMUNITY_SERVICE_HOURS,
    MAX_PLAUSIBLE_DURATION_MONTHS,
    MAX_PLAUSIBLE_REVENUE_INR,
    MAX_PLAUSIBLE_STIPEND_INR,
    SEMESTER_ABROAD_NOT_IN_SOURCE,
)
from src.eligibility.rules import RULES
from src.schemas import (
    Achievement,
    Category,
    EligibilityResult,
    EligibilityStatus,
    Flag,
    FlagKind,
    Requirement,
    RequirementStatus,
    StudentProfile,
)


def _bound_flag(code: str, message: str) -> Flag:
    """Build a sanity-bound flag routed to a human reviewer."""
    return Flag(kind=FlagKind.SANITY_BOUND, code=code, message=message, source="sanity bounds")


def check_sanity_bounds(profile: StudentProfile, achievement: Achievement) -> list[Flag]:
    """Flag values outside a plausible range, without altering or rejecting them.

    These bounds exist because Stage A extracts values from user-supplied
    documents. An out-of-range value is surfaced for human review, never
    silently corrected (design rules §5).
    """
    flags: list[Flag] = []

    if profile.cgpa is not None and not (CGPA_MIN_POSSIBLE <= profile.cgpa <= CGPA_MAX_POSSIBLE):
        flags.append(
            _bound_flag(
                "CGPA_OUT_OF_RANGE",
                f"CGPA {profile.cgpa} lies outside the {CGPA_MIN_POSSIBLE:.0f}-"
                f"{CGPA_MAX_POSSIBLE:.0f} scale.",
            )
        )

    attendance_fields = (
        ("attendance excluding bonus", profile.attendance_excluding_bonus),
        (
            "attendance excluding bonus and duty leave",
            profile.attendance_excluding_bonus_and_duty_leave,
        ),
    )
    for label, value in attendance_fields:
        if value is not None and not (ATTENDANCE_MIN_POSSIBLE <= value <= ATTENDANCE_MAX_POSSIBLE):
            flags.append(
                _bound_flag(
                    "ATTENDANCE_OUT_OF_RANGE",
                    f"Recorded {label} of {value} lies outside "
                    f"{ATTENDANCE_MIN_POSSIBLE:.0f}-{ATTENDANCE_MAX_POSSIBLE:.0f}%.",
                )
            )

    excl_bonus = profile.attendance_excluding_bonus
    excl_both = profile.attendance_excluding_bonus_and_duty_leave
    if excl_bonus is not None and excl_both is not None and excl_both > excl_bonus:
        flags.append(
            _bound_flag(
                "ATTENDANCE_BASIS_INCONSISTENT",
                f"Attendance excluding bonus and duty leave ({excl_both}%) exceeds attendance "
                f"excluding bonus only ({excl_bonus}%). Removing duty leave cannot raise the "
                "figure, so one of the two values needs checking.",
            )
        )

    numeric_bounds = (
        (
            "STIPEND_IMPLAUSIBLE",
            "Stipend",
            achievement.stipend_amount_inr,
            MAX_PLAUSIBLE_STIPEND_INR,
        ),
        (
            "REVENUE_IMPLAUSIBLE",
            "Revenue",
            achievement.revenue_amount_inr,
            MAX_PLAUSIBLE_REVENUE_INR,
        ),
    )
    for code, label, value, ceiling in numeric_bounds:
        if value is not None and value > ceiling:
            flags.append(
                _bound_flag(
                    code,
                    f"{label} of Rs {value:,.0f} exceeds the review threshold of Rs {ceiling:,}.",
                )
            )
        if value is not None and value < 0:
            flags.append(_bound_flag(code, f"{label} of Rs {value:,.0f} is negative."))

    if (
        achievement.community_service_hours is not None
        and achievement.community_service_hours > MAX_PLAUSIBLE_COMMUNITY_SERVICE_HOURS
    ):
        flags.append(
            _bound_flag(
                "SERVICE_HOURS_IMPLAUSIBLE",
                f"{achievement.community_service_hours:.0f} service hours exceeds the review "
                f"threshold of {MAX_PLAUSIBLE_COMMUNITY_SERVICE_HOURS:.0f}.",
            )
        )

    if (
        achievement.duration_months is not None
        and achievement.duration_months > MAX_PLAUSIBLE_DURATION_MONTHS
    ):
        flags.append(
            _bound_flag(
                "DURATION_IMPLAUSIBLE",
                f"A duration of {achievement.duration_months:.0f} months exceeds the review "
                f"threshold of {MAX_PLAUSIBLE_DURATION_MONTHS:.0f} months.",
            )
        )

    return flags


def _pending_result(category: Category) -> EligibilityResult:
    """Report a portal category whose criteria the guide does not publish."""
    label = CATEGORY_LABELS[category]
    return EligibilityResult(
        category=category,
        status=EligibilityStatus.CRITERIA_PENDING,
        requirements=[
            Requirement(
                code="CRITERIA_PUBLISHED",
                description="Published criteria available to check against",
                status=RequirementStatus.UNKNOWN,
                detail=(
                    f"The guide publishes no criteria for {label}. Nothing is assumed here; "
                    "the criteria sheet has been requested from the Division of Academic Affairs."
                ),
            )
        ],
        unmet_reasons=[
            f"{label} appears on the nomination portal but its criteria are not published, so "
            "eligibility cannot be determined."
        ],
        flags=[CATEGORY_COUNT_CONFLICT],
    )



def _not_in_source_result(category: Category) -> EligibilityResult:
    """Report a category this system used to hold rules for, and no longer does.

    Distinct from ``_pending_result`` on purpose. A pending category never had
    published criteria; this one had criteria *encoded here* that turned out to
    have no published source once the manual arrived. The honest report is not
    "criteria not yet published" but "we were asserting something we could not
    cite, and have stopped" (design rules §13).
    """
    label = CATEGORY_LABELS[category]
    return EligibilityResult(
        category=category,
        status=EligibilityStatus.CRITERIA_PENDING,
        requirements=[
            Requirement(
                code="CRITERIA_IN_SOURCE",
                description="Criteria traceable to a published document",
                status=RequirementStatus.UNKNOWN,
                detail=(
                    f"{label} appears on the nomination portal, but neither the EDU "
                    "Revolution Manual nor the Criteria Cheat Sheet mentions it. This "
                    "system previously held criteria for it that no supplied document "
                    "contains; those have been withdrawn rather than left asserting "
                    "a rule with no source."
                ),
            )
        ],
        unmet_reasons=[
            f"{label} cannot be assessed here until a policy document for it is supplied. "
            "Ask the Division of Academic Affairs whether it falls under EDU Revolution "
            "at all, or under a separate scheme."
        ],
        flags=[SEMESTER_ABROAD_NOT_IN_SOURCE],
    )


def _resolve_status(requirements: list[Requirement]) -> EligibilityStatus:
    """Map a set of evaluated criteria to one overall status."""
    statuses = {requirement.status for requirement in requirements}
    if RequirementStatus.UNMET in statuses:
        return EligibilityStatus.NOT_YET_ELIGIBLE
    if RequirementStatus.UNKNOWN in statuses:
        return EligibilityStatus.INDETERMINATE
    return EligibilityStatus.ELIGIBLE


def _reasons(requirements: list[Requirement]) -> list[str]:
    """Give an explicit reason for every criterion that is not satisfied."""
    reasons = []
    for requirement in requirements:
        if requirement.status is RequirementStatus.UNMET:
            reasons.append(f"{requirement.description}: {requirement.detail}")
        elif requirement.status is RequirementStatus.UNKNOWN:
            reasons.append(f"Information needed - {requirement.description}: {requirement.detail}")
    return reasons


def evaluate_category(
    profile: StudentProfile, achievement: Achievement, category: Category
) -> EligibilityResult:
    """Evaluate one category's published criteria against a profile and achievement."""
    if category in CRITERIA_NOT_IN_SOURCE_CATEGORIES:
        return _not_in_source_result(category)
    if category in CRITERIA_PENDING_CATEGORIES:
        return _pending_result(category)

    rule = RULES[category]
    requirements, benefits, advisories, flags = rule(profile, achievement)
    status = _resolve_status(requirements)

    # Benefits are reported whatever the status: a student who does not yet meet a
    # criterion still needs to see what closing the gap unlocks (design rules §2,
    # rule 7). The status field, not a silent omission, carries the eligibility answer.
    return EligibilityResult(
        category=category,
        status=status,
        requirements=requirements,
        unmet_reasons=_reasons(requirements),
        benefits=benefits,
        advisories=advisories,
        flags=flags + check_sanity_bounds(profile, achievement),
    )


def evaluate_all(
    profile: StudentProfile,
    achievement: Achievement,
    categories: list[Category] | None = None,
) -> list[EligibilityResult]:
    """Evaluate every documented category, eligible ones first.

    Passing ``categories`` narrows the run; the default covers all ten documented
    categories so the student sees the full picture, including benefits they did
    not think to ask about.
    """
    targets = categories if categories is not None else list(DOCUMENTED_CATEGORIES)
    results = [evaluate_category(profile, achievement, category) for category in targets]

    status_order = {
        EligibilityStatus.ELIGIBLE: 0,
        EligibilityStatus.INDETERMINATE: 1,
        EligibilityStatus.NOT_YET_ELIGIBLE: 2,
        EligibilityStatus.CRITERIA_PENDING: 3,
    }
    return sorted(results, key=lambda result: status_order[result.status])
