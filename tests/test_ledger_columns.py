"""Tests for the threshold / observed / gap columns on Requirement.

These three fields exist so a caller can lay a criterion out in columns instead of
parsing ``detail`` as prose. That makes them a domain contract, not a display
detail, and the gap wording in particular is a policy constraint: it must always
read as a distance to close, never as a refusal (design rules §2, rule 7).

``TestGapIsNeverAVerdict`` is the guard. It sweeps a wide spread of profiles and
achievements and fails if the gap column ever reads like a judgement.
"""

from __future__ import annotations

from datetime import date

import pytest

from src.eligibility.engine import evaluate_all, evaluate_category
from src.eligibility.rules import (
    COLUMN_ABSENT,
    GAP_ENTER_TO_CHECK,
    GAP_NOT_APPLICABLE,
    GAP_SATISFIED,
    clear_by,
    short_by,
)
from src.schemas import Achievement, Category, RequirementStatus, StudentProfile

STRONG = StudentProfile(
    student_id="anon-strong",
    cgpa=8.42,
    attendance_excluding_bonus=88.0,
    attendance_excluding_bonus_and_duty_leave=84.0,
    year_of_study=3,
    current_term_number=6,
    active_backlogs=0,
    has_indiscipline_record=False,
    passport_valid_months_beyond_stay=12,
)

WEAK = StudentProfile(
    student_id="anon-weak",
    cgpa=5.10,
    attendance_excluding_bonus=52.0,
    attendance_excluding_bonus_and_duty_leave=48.0,
    year_of_study=1,
    current_term_number=1,
    active_backlogs=4,
    has_indiscipline_record=True,
    rpl_applications_this_term=2,
    passport_valid_months_beyond_stay=1,
)

BLANK = StudentProfile(student_id="anon-blank")


def requirement(profile: StudentProfile, category: Category, code: str, **achievement_fields):
    """Pull one criterion out of one category's evaluation."""
    achievement = Achievement(category=category, **achievement_fields)
    result = evaluate_category(profile, achievement, category)
    return next(item for item in result.requirements if item.code == code)


class TestPhrasingHelpers:
    def test_a_surplus_reads_as_a_margin(self) -> None:
        assert clear_by(1.42) == "+1.42 clear"

    def test_a_shortfall_reads_as_a_distance(self) -> None:
        assert short_by(0.6) == "0.60 short"

    def test_the_sign_of_the_input_does_not_change_the_wording(self) -> None:
        """A caller passing the difference the other way round must not flip the phrasing."""
        assert short_by(-0.6) == short_by(0.6)
        assert clear_by(-1.42) == clear_by(1.42)

    def test_the_format_carries_the_unit(self) -> None:
        assert short_by(3000, "Rs {:,.0f}") == "Rs 3,000 short"
        assert clear_by(11, "{:.1f}") == "+11.0 clear"


class TestColumnsAreFilled:
    def test_a_met_cgpa_floor_shows_the_margin(self) -> None:
        item = requirement(STRONG, Category.ATTENDANCE_BENEFIT_10_PERCENT, "CGPA_MIN")
        assert item.status is RequirementStatus.MET
        assert item.threshold == "7.50"
        assert item.observed == "8.42"
        assert item.gap == "+0.92 clear"

    def test_an_unmet_cgpa_floor_shows_the_distance(self) -> None:
        profile = StudentProfile(student_id="anon", cgpa=6.90, attendance_excluding_bonus=76.0)
        item = requirement(profile, Category.ATTENDANCE_BENEFIT_10_PERCENT, "CGPA_MIN")
        assert item.threshold == "7.50"
        assert item.observed == "6.90"
        assert item.gap == "0.60 short"

    def test_attendance_carries_its_unit(self) -> None:
        item = requirement(STRONG, Category.ATTENDANCE_BENEFIT_10_PERCENT, "ATTENDANCE_FLOOR")
        assert item.threshold.endswith("%")
        assert item.observed.endswith("%")

    def test_a_missing_input_still_shows_the_bar_it_would_be_checked_against(self) -> None:
        """The student should see the threshold before deciding whether to supply the value."""
        item = requirement(BLANK, Category.ATTENDANCE_BENEFIT_10_PERCENT, "CGPA_MIN")
        assert item.status is RequirementStatus.UNKNOWN
        assert item.threshold == "7.50"
        assert item.observed == COLUMN_ABSENT
        assert item.gap == GAP_ENTER_TO_CHECK

    def test_a_not_applicable_criterion_says_so_in_the_gap_column(self) -> None:
        item = requirement(
            STRONG, Category.NPTEL_MOOC, "CGPA_MIN", seeks_full_course_equivalence=False
        )
        assert item.status is RequirementStatus.NOT_APPLICABLE
        assert item.gap == GAP_NOT_APPLICABLE

    def test_a_boolean_criterion_resolves_to_satisfied(self) -> None:
        item = requirement(STRONG, Category.ATTENDANCE_BENEFIT_10_PERCENT, "NO_INDISCIPLINE")
        assert item.gap == GAP_SATISFIED

    def test_service_hours_carry_their_unit(self) -> None:
        item = requirement(
            STRONG, Category.COMMUNITY_SERVICE, "MIN_SERVICE_HOURS", community_service_hours=90.0
        )
        assert item.threshold == "80 h"
        assert item.observed == "90 h"
        assert item.gap == "+10 h clear"

    def test_revenue_columns_carry_rupees(self) -> None:
        item = requirement(
            STRONG, Category.REVENUE_GENERATION, "REVENUE_SLAB", revenue_amount_inr=62000.0
        )
        assert item.observed == "Rs 62,000"
        assert "slab" in item.gap

    def test_gating_criteria_are_never_left_without_a_threshold(self) -> None:
        """An advisory may have no bar. A criterion that gates eligibility always does."""
        blanks = [
            (result.category.value, item.code)
            for profile in (STRONG, WEAK, BLANK)
            for result in evaluate_all(profile, Achievement(category=Category.NPTEL_MOOC))
            for item in result.requirements
            if item.gates_eligibility and not item.threshold
        ]
        assert blanks == []


class TestGapIsNeverAVerdict:
    """The gap column names a distance. It never passes judgement."""

    FORBIDDEN = (
        "fail", "failed", "ineligible", "rejected", "denied", "approved",
        "impossible", "cannot", "never", "disqualified", "invalid",
    )

    def gap_strings(self):
        """Every gap value the engine can produce across a wide spread of inputs."""
        achievements = [
            Achievement(category=Category.REVENUE_GENERATION, revenue_amount_inr=100),
            Achievement(category=Category.REVENUE_GENERATION, revenue_amount_inr=62_000),
            Achievement(
                category=Category.COMMUNITY_SERVICE,
                community_service_hours=12.0,
                organization_has_80g_registration=False,
                has_geotagged_evidence=False,
            ),
            Achievement(
                category=Category.DUTY_LEAVE,
                is_competitive_exam=True,
                duty_leave_days_requested=10,
            ),
            Achievement(category=Category.NPTEL_MOOC, seeks_full_course_equivalence=True),
            Achievement(category=Category.SEMESTER_ABROAD, stay_duration_months=5.0),
            Achievement(
                category=Category.RECOGNITION_OF_PRIOR_LEARNING,
                term_start_date=date(2026, 1, 1),
                claim_date=date(2026, 6, 1),
            ),
            Achievement(category=Category.GRADE_UPGRADATION, final_marksheet_issued=True),
        ]
        for profile in (STRONG, WEAK, BLANK):
            for achievement in achievements:
                for result in evaluate_all(profile, achievement):
                    for item in result.requirements:
                        yield item.gap

    def test_no_gap_string_reads_as_a_judgement(self) -> None:
        offences = [
            (word, gap)
            for gap in self.gap_strings()
            for word in self.FORBIDDEN
            if word in gap.lower()
        ]
        assert offences == [], f"the gap column passed judgement: {offences[:3]}"

    def test_the_sweep_actually_covers_something(self) -> None:
        """Guards the test above from passing because it examined nothing."""
        gaps = [gap for gap in self.gap_strings() if gap]
        assert len(gaps) > 200
        assert len(set(gaps)) > 10

    @pytest.mark.parametrize("profile", [STRONG, WEAK, BLANK])
    def test_every_unmet_criterion_quantifies_what_closes_it(self, profile) -> None:
        for result in evaluate_all(profile, Achievement(category=Category.NPTEL_MOOC)):
            for item in result.requirements:
                if item.status is RequirementStatus.UNMET:
                    assert item.gap, f"{item.code} is unmet with an empty gap column"
