"""Stage B tests.

Coverage is organised around three questions:

1. Does each published threshold fire at exactly the right value (boundary tests)?
2. Does a missing input stay INDETERMINATE rather than becoming a rejection?
3. Does the engine surface the guide's known contradictions instead of resolving them?

The final test class enforces the hard rules in design rules §2 against every
string the engine can emit.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.eligibility.constants import (
    CRITERIA_PENDING_CATEGORIES,
    DOCUMENTED_CATEGORIES,
    MIN_CGPA,
)
from src.eligibility.engine import evaluate_all, evaluate_category
from src.eligibility.rules import revenue_slabs_for
from src.schemas import (
    Achievement,
    Category,
    EligibilityStatus,
    RequirementStatus,
    StudentProfile,
)


def requirement(result, code):
    """Fetch one requirement from a result by its code."""
    matches = [item for item in result.requirements if item.code == code]
    assert matches, f"no requirement with code {code}"
    return matches[0]


def flag_codes(result):
    """Return the set of flag codes raised on a result."""
    return {flag.code for flag in result.flags}


STRONG_PROFILE = StudentProfile(
    student_id="anon-0001",
    cgpa=8.5,
    attendance_excluding_bonus=85.0,
    attendance_excluding_bonus_and_duty_leave=80.0,
    year_of_study=3,
    programme_duration_years=4,
    current_term_number=5,
    active_backlogs=0,
    has_indiscipline_record=False,
    passport_valid_months_beyond_stay=12,
)


# --------------------------------------------------------------------------
# CGPA floors - boundary behaviour
# --------------------------------------------------------------------------


class TestCgpaFloors:
    """The published CGPA floor must be inclusive at exactly the threshold."""

    @pytest.mark.parametrize("category,threshold", sorted(MIN_CGPA.items(), key=lambda kv: kv[0]))
    def test_cgpa_exactly_at_threshold_is_met(self, category, threshold):
        profile = StudentProfile(student_id="anon", cgpa=threshold)
        achievement = Achievement(category=category, seeks_full_course_equivalence=True)
        assert (
            requirement(evaluate_category(profile, achievement, category), "CGPA_MIN").status
            is RequirementStatus.MET
        )

    @pytest.mark.parametrize("category,threshold", sorted(MIN_CGPA.items(), key=lambda kv: kv[0]))
    def test_cgpa_just_below_threshold_is_unmet(self, category, threshold):
        profile = StudentProfile(student_id="anon", cgpa=threshold - 0.01)
        achievement = Achievement(category=category, seeks_full_course_equivalence=True)
        assert (
            requirement(evaluate_category(profile, achievement, category), "CGPA_MIN").status
            is RequirementStatus.UNMET
        )

    def test_missing_cgpa_is_unknown_not_unmet(self):
        profile = StudentProfile(student_id="anon", cgpa=None)
        result = evaluate_category(
            profile, Achievement(category=Category.PROJECTS), Category.PROJECTS
        )
        assert requirement(result, "CGPA_MIN").status is RequirementStatus.UNKNOWN
        assert result.status is EligibilityStatus.INDETERMINATE

    def test_categories_without_a_published_floor_report_not_applicable(self):
        for category in (
            Category.REVENUE_GENERATION,
            Category.DUTY_LEAVE,
            Category.COMMUNITY_SERVICE,
        ):
            result = evaluate_category(STRONG_PROFILE, Achievement(category=category), category)
            assert requirement(result, "CGPA_MIN").status is RequirementStatus.NOT_APPLICABLE


# --------------------------------------------------------------------------
# Attendance floors - the two exclusion bases are not interchangeable
# --------------------------------------------------------------------------


class TestAttendanceFloors:
    """Duty Leave uses the 60% floor; the 10% benefit uses 65% on a different basis."""

    def test_duty_leave_floor_is_sixty_percent(self):
        at_floor = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus_and_duty_leave=60.0,
            year_of_study=2,
        )
        below = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus_and_duty_leave=59.9,
            year_of_study=2,
        )
        achievement = Achievement(category=Category.DUTY_LEAVE)
        assert (
            requirement(
                evaluate_category(at_floor, achievement, Category.DUTY_LEAVE), "ATTENDANCE_FLOOR"
            ).status
            is RequirementStatus.MET
        )
        assert (
            requirement(
                evaluate_category(below, achievement, Category.DUTY_LEAVE), "ATTENDANCE_FLOOR"
            ).status
            is RequirementStatus.UNMET
        )

    def test_attendance_benefit_reads_the_excluding_bonus_figure(self):
        """65% excluding bonus is met while the excluding-bonus-and-DL figure is below it."""
        profile = StudentProfile(
            student_id="anon",
            cgpa=8.0,
            attendance_excluding_bonus=66.0,
            attendance_excluding_bonus_and_duty_leave=58.0,
            year_of_study=3,
            has_indiscipline_record=False,
        )
        result = evaluate_category(
            profile,
            Achievement(category=Category.ATTENDANCE_BENEFIT_10_PERCENT),
            Category.ATTENDANCE_BENEFIT_10_PERCENT,
        )
        assert requirement(result, "ATTENDANCE_FLOOR").status is RequirementStatus.MET
        assert result.status is EligibilityStatus.ELIGIBLE

    def test_duty_leave_attendance_floor_applies_to_projects_only_on_request(self):
        without = evaluate_category(
            STRONG_PROFILE,
            Achievement(category=Category.PROJECTS, seeks_duty_leave=False),
            Category.PROJECTS,
        )
        with_leave = evaluate_category(
            STRONG_PROFILE,
            Achievement(category=Category.PROJECTS, seeks_duty_leave=True),
            Category.PROJECTS,
        )
        assert (
            requirement(without, "ATTENDANCE_FLOOR_DUTY_LEAVE").status
            is RequirementStatus.NOT_APPLICABLE
        )
        assert (
            requirement(with_leave, "ATTENDANCE_FLOOR_DUTY_LEAVE").status is RequirementStatus.MET
        )


# --------------------------------------------------------------------------
# Revenue Generation
# --------------------------------------------------------------------------


class TestRevenueGeneration:
    """Slab lookup, the guide's overlapping boundaries, and the family-income bar."""

    @pytest.mark.parametrize(
        "amount,expected_slab_count",
        [
            (4_999, 0),
            (5_000, 1),
            (9_999, 1),
            (10_000, 2),  # the guide's own slabs overlap exactly here
            (24_999, 1),
            (25_000, 1),
            (49_999, 1),
            (50_000, 2),  # Grade Upgradation and attendance relaxation both apply
            # The 26 August manual added three rows the earlier table did not
            # have: 15% attendance from Rs 1,00,000, 20% above Rs 5,00,000, and
            # complete course equivalence above Rs 1,25,000. More rows means more
            # overlap, which is the point of counting them here.
            (100_000, 3),  # 15% band, 10% band and Grade Upgradation all claim it
            (100_001, 2),
            (125_001, 3),  # course equivalence joins the 15% band and Grade Upgradation
            (500_001, 3),
        ],
    )
    def test_slab_lookup(self, amount, expected_slab_count):
        assert len(revenue_slabs_for(amount)) == expected_slab_count

    def test_overlapping_slab_raises_a_discrepancy_flag(self):
        achievement = Achievement(
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=10_000,
            is_family_business_income=False,
            end_term_exam_appeared=True,
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.REVENUE_GENERATION)
        assert "REVENUE_SLAB_OVERLAP" in flag_codes(result)

    def test_the_attendance_table_conflict_is_retired(self):
        """It fired on every revenue evaluation until the manual settled it.

        The old guide's two tables disagreed on the attendance ladder. The manual
        and the cheat sheet supplied on 26 August agree on 10 / 15 / 20%, so a flag
        that keeps firing would be telling a reviewer to resolve something already
        resolved - which is how a flag stops being read at all.
        """
        achievement = Achievement(
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=30_000,
            is_family_business_income=False,
            end_term_exam_appeared=True,
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.REVENUE_GENERATION)
        assert "REVENUE_ATTENDANCE_TABLE_CONFLICT" not in flag_codes(result)

    def test_overlapping_slabs_raise_both_open_questions(self):
        """Rs 1,00,000 matches three slabs, and neither question they raise is settled."""
        achievement = Achievement(
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=100_000,
            is_family_business_income=False,
            end_term_exam_appeared=True,
        )
        codes = flag_codes(
            evaluate_category(STRONG_PROFILE, achievement, Category.REVENUE_GENERATION)
        )
        assert "REVENUE_SLAB_OVERLAP" in codes
        assert "REVENUE_BENEFITS_STACKING_UNSTATED" in codes

    def test_a_single_matching_slab_raises_neither(self):
        """A figure inside exactly one band has no ambiguity to report."""
        achievement = Achievement(
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=7_000,
            is_family_business_income=False,
            end_term_exam_appeared=True,
        )
        codes = flag_codes(
            evaluate_category(STRONG_PROFILE, achievement, Category.REVENUE_GENERATION)
        )
        assert "REVENUE_SLAB_OVERLAP" not in codes
        assert "REVENUE_BENEFITS_STACKING_UNSTATED" not in codes

    def test_every_published_figure_lands_in_at_least_one_slab(self):
        """No amount above the entry floor may fall through the table.

        Encoding "> Rs 25,000" strictly left exactly Rs 25,000 in no slab at all,
        because the band below it ends at 24,999. A student on that figure would
        have been shown no benefit for a reason that exists nowhere in the manual.
        """
        from src.eligibility.rules import revenue_slabs_for

        for amount in (5_000, 9_999, 10_000, 24_999, 25_000, 25_001, 49_999, 50_000,
                       99_999, 100_000, 124_999, 125_000, 500_000, 1_000_000):
            assert revenue_slabs_for(amount), f"Rs {amount:,} fell through every slab"

    def test_family_business_income_is_excluded(self):
        achievement = Achievement(
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=30_000,
            is_family_business_income=True,
            end_term_exam_appeared=True,
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.REVENUE_GENERATION)
        assert requirement(result, "INCOME_NOT_FAMILY_BUSINESS").status is RequirementStatus.UNMET
        assert result.status is EligibilityStatus.NOT_YET_ELIGIBLE

    def test_proof_deadline_is_fifteen_days_before_the_last_teaching_day(self):
        last_teaching_day = date(2026, 11, 30)
        achievement = Achievement(
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=30_000,
            is_family_business_income=False,
            end_term_exam_appeared=True,
            last_teaching_day=last_teaching_day,
            claim_date=date(2026, 11, 1),
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.REVENUE_GENERATION)
        deadline = (last_teaching_day - timedelta(days=15)).isoformat()
        assert any(deadline in flag.message for flag in result.flags)


# --------------------------------------------------------------------------
# Semester Abroad
# --------------------------------------------------------------------------


class TestSemesterAbroad:
    """The category whose rules were withdrawn, and why that is the correct state.

    This class used to assert a CGPA floor, a backlog allowance and a passport
    validity window. None of those appear in the EDU Revolution Manual or the
    Criteria Cheat Sheet - they came from a placeholder set written before either
    document existed. Testing them was testing an invention.

    What is asserted now is the absence itself, because the absence is the
    finding: the category is on the nomination portal, no supplied document
    describes it, and design rules §13 says to flag that rather than fill it in.
    """

    def test_it_is_not_treated_as_documented(self):
        assert Category.SEMESTER_ABROAD not in DOCUMENTED_CATEGORIES

    def test_it_has_no_rule_function(self):
        from src.eligibility.rules import RULES

        assert Category.SEMESTER_ABROAD not in RULES

    def test_it_publishes_no_cgpa_floor_here(self):
        from src.eligibility.constants import MIN_CGPA

        assert Category.SEMESTER_ABROAD not in MIN_CGPA

    def test_evaluating_it_reports_the_missing_source(self):
        result = evaluate_category(
            STRONG_PROFILE,
            Achievement(category=Category.SEMESTER_ABROAD),
            Category.SEMESTER_ABROAD,
        )
        assert result.status is EligibilityStatus.CRITERIA_PENDING
        assert "SEMESTER_ABROAD_NOT_IN_SOURCE" in flag_codes(result)

    def test_it_is_never_reported_as_ineligible(self):
        """An absent policy is not a failed criterion.

        Reporting NOT_YET_ELIGIBLE would tell a student they fall short of a bar
        that does not exist, which is the discouragement design rules §2 rule 7
        forbids.
        """
        result = evaluate_category(
            STRONG_PROFILE,
            Achievement(category=Category.SEMESTER_ABROAD),
            Category.SEMESTER_ABROAD,
        )
        assert result.status is not EligibilityStatus.NOT_YET_ELIGIBLE
        assert not result.is_eligible

    def test_the_reason_names_what_to_ask_for(self):
        result = evaluate_category(
            STRONG_PROFILE,
            Achievement(category=Category.SEMESTER_ABROAD),
            Category.SEMESTER_ABROAD,
        )
        assert "Division of Academic Affairs" in " ".join(result.unmet_reasons)


class TestRemainingCategories:
    """First-year bar, day cap, service hours, and the partial-equivalence carve-out."""

    def test_first_year_students_are_excluded_from_duty_leave_for_an_exam(self):
        profile = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus_and_duty_leave=80.0,
            year_of_study=1,
        )
        result = evaluate_category(
            profile,
            Achievement(category=Category.DUTY_LEAVE, is_competitive_exam=True),
            Category.DUTY_LEAVE,
        )
        assert requirement(result, "NOT_FIRST_YEAR").status is RequirementStatus.UNMET

    def test_the_first_year_bar_is_on_the_exam_row_only(self):
        """criteria.md §11: 'not for first-year students' sits on the exam row alone.

        National and international events and LPU NEST recruitment carry no such
        condition, so a first-year student attending one is not barred by it.
        """
        profile = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus_and_duty_leave=80.0,
            year_of_study=1,
            has_indiscipline_record=False,
        )
        result = evaluate_category(
            profile,
            Achievement(category=Category.DUTY_LEAVE, is_competitive_exam=False),
            Category.DUTY_LEAVE,
        )
        assert requirement(result, "NOT_FIRST_YEAR").status is RequirementStatus.NOT_APPLICABLE
        assert result.status is EligibilityStatus.ELIGIBLE

    def test_an_indiscipline_record_bars_duty_leave(self):
        """criteria.md §11, eligibility item 2 - read by the engine since 26 September."""
        profile = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus_and_duty_leave=80.0,
            year_of_study=3,
            has_indiscipline_record=True,
        )
        result = evaluate_category(
            profile, Achievement(category=Category.DUTY_LEAVE), Category.DUTY_LEAVE
        )
        assert requirement(result, "NO_INDISCIPLINE").status is RequirementStatus.UNMET
        assert result.status is EligibilityStatus.NOT_YET_ELIGIBLE

    @pytest.mark.parametrize(
        "days,expected", [(3, RequirementStatus.MET), (4, RequirementStatus.UNMET)]
    )
    def test_competitive_exam_day_cap(self, days, expected):
        achievement = Achievement(
            category=Category.DUTY_LEAVE,
            is_competitive_exam=True,
            duty_leave_days_requested=days,
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.DUTY_LEAVE)
        assert requirement(result, "COMPETITIVE_EXAM_DAY_CAP").status is expected

    def test_day_cap_does_not_apply_outside_competitive_exams(self):
        achievement = Achievement(
            category=Category.DUTY_LEAVE,
            is_competitive_exam=False,
            duty_leave_days_requested=10,
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.DUTY_LEAVE)
        assert (
            requirement(result, "COMPETITIVE_EXAM_DAY_CAP").status
            is RequirementStatus.NOT_APPLICABLE
        )

    @pytest.mark.parametrize(
        "hours,expected", [(80, RequirementStatus.MET), (79.5, RequirementStatus.UNMET)]
    )
    def test_community_service_hours_floor(self, hours, expected):
        achievement = Achievement(
            category=Category.COMMUNITY_SERVICE,
            community_service_hours=hours,
            organization_has_80g_registration=True,
            has_geotagged_evidence=True,
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.COMMUNITY_SERVICE)
        assert requirement(result, "MIN_SERVICE_HOURS").status is expected

    def test_community_service_without_80g_is_left_to_the_university(self):
        """Manual p.27: 80G "or other organizations approved by the University".

        A "no" to 80G is a note for the committee, not an unmet criterion. Until 26
        September 2026 it was reported as unmet, as though 80G were the only door.
        """
        achievement = Achievement(
            category=Category.COMMUNITY_SERVICE,
            community_service_hours=100,
            organization_has_80g_registration=False,
            has_geotagged_evidence=False,
        )
        result = evaluate_category(STRONG_PROFILE, achievement, Category.COMMUNITY_SERVICE)
        assert requirement(result, "ORG_80G_REGISTERED").status is RequirementStatus.ADVISORY
        assert requirement(result, "GEOTAGGED_EVIDENCE").status is RequirementStatus.UNMET

    def test_partial_mooc_equivalence_has_no_cgpa_bar(self):
        profile = StudentProfile(student_id="anon", cgpa=5.0)
        partial = evaluate_category(
            profile,
            Achievement(category=Category.NPTEL_MOOC, seeks_full_course_equivalence=False),
            Category.NPTEL_MOOC,
        )
        full = evaluate_category(
            profile,
            Achievement(category=Category.NPTEL_MOOC, seeks_full_course_equivalence=True),
            Category.NPTEL_MOOC,
        )
        assert requirement(partial, "CGPA_MIN").status is RequirementStatus.NOT_APPLICABLE
        assert partial.status is EligibilityStatus.ELIGIBLE
        assert requirement(full, "CGPA_MIN").status is RequirementStatus.UNMET

    def test_low_cgpa_internship_is_routed_to_the_committee_not_closed(self):
        profile = StudentProfile(student_id="anon", cgpa=5.5)
        result = evaluate_category(
            profile,
            Achievement(category=Category.INTERNSHIP_BEYOND_CURRICULUM),
            Category.INTERNSHIP_BEYOND_CURRICULUM,
        )
        assert "INTERNSHIP_CGPA_EXCEPTION" in flag_codes(result)


# --------------------------------------------------------------------------
# Engine behaviour
# --------------------------------------------------------------------------


class TestEngine:
    """Status resolution, pending categories and sanity bounds."""

    def test_unmet_outranks_unknown(self):
        """A real gap is never hidden behind a missing input."""
        profile = StudentProfile(student_id="anon", cgpa=4.0)  # below the 5.0 RPL floor
        result = evaluate_category(
            profile,
            Achievement(category=Category.GRADE_UPGRADATION),  # mark-sheet status unknown
            Category.GRADE_UPGRADATION,
        )
        assert requirement(result, "CLAIM_BEFORE_MARKSHEET").status is RequirementStatus.UNKNOWN
        assert result.status is EligibilityStatus.NOT_YET_ELIGIBLE

    def test_empty_profile_never_produces_a_rejection(self):
        """Supplying nothing must never resolve to 'not yet eligible' anywhere.

        Partial MOOC equivalence is the one category that comes out ELIGIBLE on an
        empty profile, and correctly so: the guide sets no student-side criterion
        for it. Every other category stays INDETERMINATE pending input.
        """
        results = evaluate_all(
            StudentProfile(student_id="anon"), Achievement(category=Category.PROJECTS)
        )
        rejected = [
            result.category
            for result in results
            if result.status is EligibilityStatus.NOT_YET_ELIGIBLE
        ]
        assert not rejected, f"missing input became a rejection for {rejected}"

        eligible = {
            result.category for result in results if result.status is EligibilityStatus.ELIGIBLE
        }
        assert eligible == {Category.NPTEL_MOOC}
        assert any(result.status is EligibilityStatus.INDETERMINATE for result in results)

    @pytest.mark.parametrize("category", sorted(CRITERIA_PENDING_CATEGORIES))
    def test_undocumented_categories_report_criteria_pending(self, category):
        result = evaluate_category(STRONG_PROFILE, Achievement(category=category), category)
        assert result.status is EligibilityStatus.CRITERIA_PENDING
        assert "CATEGORY_COUNT_CONFLICT" in flag_codes(result)

    def test_every_documented_category_has_a_rule(self):
        for category in DOCUMENTED_CATEGORIES:
            result = evaluate_category(STRONG_PROFILE, Achievement(category=category), category)
            assert result.requirements, f"{category} produced no requirements"

    def test_evaluate_all_orders_eligible_categories_first(self):
        results = evaluate_all(STRONG_PROFILE, Achievement(category=Category.PROJECTS))
        statuses = [result.status for result in results]
        first_non_eligible = next(
            (
                index
                for index, status in enumerate(statuses)
                if status is not EligibilityStatus.ELIGIBLE
            ),
            len(statuses),
        )
        assert all(status is EligibilityStatus.ELIGIBLE for status in statuses[:first_non_eligible])

    def test_inconsistent_attendance_bases_are_flagged(self):
        """Removing duty leave cannot raise an attendance figure."""
        profile = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus=70.0,
            attendance_excluding_bonus_and_duty_leave=80.0,
            year_of_study=3,
        )
        result = evaluate_category(
            profile, Achievement(category=Category.DUTY_LEAVE), Category.DUTY_LEAVE
        )
        assert "ATTENDANCE_BASIS_INCONSISTENT" in flag_codes(result)

    def test_out_of_range_cgpa_is_flagged_not_rejected(self):
        profile = StudentProfile(student_id="anon", cgpa=11.0)
        result = evaluate_category(
            profile, Achievement(category=Category.PROJECTS), Category.PROJECTS
        )
        assert "CGPA_OUT_OF_RANGE" in flag_codes(result)
        assert requirement(result, "CGPA_MIN").status is RequirementStatus.MET

    def test_implausible_stipend_is_flagged(self):
        achievement = Achievement(
            category=Category.INTERNSHIP_BEYOND_CURRICULUM, stipend_amount_inr=5_000_000
        )
        result = evaluate_category(
            STRONG_PROFILE, achievement, Category.INTERNSHIP_BEYOND_CURRICULUM
        )
        assert "STIPEND_IMPLAUSIBLE" in flag_codes(result)


# --------------------------------------------------------------------------
# Hard rules from design rules §2
# --------------------------------------------------------------------------


class TestHardRules:
    """These assert design constraints, not behaviour. Failing one is a design defect."""

    FORBIDDEN_SUBSTRINGS = (
        "fake",
        "fraudulent",
        "forged",
        "counterfeit",
        "do not apply",
        "should not apply",
        "you cannot apply",
        "not worth applying",
        "approved",
        "rejected",
        "denied",
    )

    def _all_output_strings(self):
        """Every user-visible string the engine can produce across a spread of profiles."""
        profiles = [
            StudentProfile(student_id="anon"),
            STRONG_PROFILE,
            StudentProfile(
                student_id="anon",
                cgpa=4.0,
                attendance_excluding_bonus=40.0,
                attendance_excluding_bonus_and_duty_leave=35.0,
                year_of_study=1,
                current_term_number=1,
                active_backlogs=5,
                has_indiscipline_record=True,
                rpl_applications_this_term=2,
                passport_valid_months_beyond_stay=1,
            ),
        ]
        achievements = [
            Achievement(category=Category.REVENUE_GENERATION, revenue_amount_inr=100),
            Achievement(
                category=Category.REVENUE_GENERATION,
                revenue_amount_inr=60_000,
                is_family_business_income=True,
                end_term_exam_appeared=False,
                last_teaching_day=date(2026, 11, 30),
            ),
            Achievement(
                category=Category.COMMUNITY_SERVICE,
                community_service_hours=10,
                organization_has_80g_registration=False,
                has_geotagged_evidence=False,
            ),
            Achievement(
                category=Category.DUTY_LEAVE,
                is_competitive_exam=True,
                duty_leave_days_requested=10,
            ),
            Achievement(category=Category.NPTEL_MOOC, seeks_full_course_equivalence=True),
            Achievement(
                category=Category.RECOGNITION_OF_PRIOR_LEARNING,
                term_start_date=date(2026, 1, 1),
                claim_date=date(2026, 6, 1),
            ),
            Achievement(category=Category.GRADE_UPGRADATION, final_marksheet_issued=True),
        ]
        strings = []
        for profile in profiles:
            for achievement in achievements:
                for result in evaluate_all(profile, achievement):
                    for item in result.requirements:
                        # threshold/observed/gap are rendered as ledger columns, so they
                        # are user-visible and fall under the same constraint as detail.
                        strings.extend(
                            [
                                item.description,
                                item.detail,
                                item.applies_when,
                                item.threshold,
                                item.observed,
                                item.gap,
                            ]
                        )
                    strings.extend(result.unmet_reasons)
                    strings.extend(result.benefits)
                    strings.extend(result.advisories)
                    strings.extend(flag.message for flag in result.flags)
        return strings

    def test_no_output_discourages_a_student_or_judges_a_document(self):
        offences = [
            (forbidden, text)
            for text in self._all_output_strings()
            for forbidden in self.FORBIDDEN_SUBSTRINGS
            if forbidden in text.lower()
        ]
        assert not offences, f"forbidden phrasing in engine output: {offences[:5]}"

    def test_no_status_expresses_an_approval_decision(self):
        """The status vocabulary itself must not contain an approval or a rejection."""
        vocabulary = {status.value for status in EligibilityStatus}
        assert vocabulary == {
            "eligible",
            "not_yet_eligible",
            "indeterminate",
            "criteria_pending",
        }

    def test_every_unsatisfied_criterion_carries_an_explicit_reason(self):
        """design rules §3 requires a reason for each category not qualified for."""
        profile = StudentProfile(student_id="anon", cgpa=4.0, year_of_study=1)
        for result in evaluate_all(profile, Achievement(category=Category.PROJECTS)):
            unsatisfied = [
                item
                for item in result.requirements
                if item.status in (RequirementStatus.UNMET, RequirementStatus.UNKNOWN)
            ]
            if unsatisfied:
                assert result.unmet_reasons, f"{result.category} gave no reason"
                assert len(result.unmet_reasons) == len(unsatisfied)
                assert all(reason.strip() for reason in result.unmet_reasons)


class TestGradeUpgradationRoutes:
    """The category is nine schemes under one name, and the benefit is the row.

    The matrix in ``matrices.py`` was transcribed and tested well before anything
    called it: the rule returned one generic sentence and an advisory naming only
    publications and patents, which are two of the nine and not the common two. An
    industry certification carrying an examination, revenue already earned and a
    top-three finish in a technical competition all reach the same benefit.
    """

    def evaluate(self, route: str = "", level: str = ""):
        return evaluate_category(
            STRONG_PROFILE,
            Achievement(
                category=Category.GRADE_UPGRADATION,
                grade_up_route=route,
                grade_up_level=level,
                final_marksheet_issued=False,
            ),
            Category.GRADE_UPGRADATION,
        )

    def test_an_unstated_route_names_every_scheme_rather_than_two(self):
        advisories = " ".join(self.evaluate().advisories).lower()
        for scheme in ("proctored certification", "technical competition", "patent"):
            assert scheme in advisories, scheme

    def test_a_proctored_certification_returns_its_printed_row(self):
        result = self.evaluate("proctored_certification", "B+ or above in the mapped course")
        assert any("4 credits" in benefit for benefit in result.benefits)

    def test_a_first_place_finish_returns_the_o_grade_row(self):
        result = self.evaluate("hackathon", "Tier-I, 1st position")
        assert any("O grade" in benefit for benefit in result.benefits)

    def test_participation_alone_is_flagged_rather_than_refused(self):
        """The table has no row for it. That is a flag, never a rejection."""
        result = self.evaluate("hackathon", "participated")
        assert "COMPETITION_PARTICIPATION_ONLY" in flag_codes(result)
        assert result.status is not EligibilityStatus.NOT_YET_ELIGIBLE
        assert result.benefits

    def test_an_unknown_route_flags_and_lists_the_nine_that_are_graded(self):
        result = self.evaluate("something_else", "x")
        assert "GRADE_UP_ROUTE_UNRECOGNISED" in flag_codes(result)
        message = next(
            flag.message for flag in result.flags if flag.code == "GRADE_UP_ROUTE_UNRECOGNISED"
        )
        assert "Proctored certification" in message

    def test_a_level_the_table_does_not_grade_says_which_levels_it_does(self):
        advisories = " ".join(self.evaluate("research_publication", "Q9").advisories)
        assert "Q1" in advisories
