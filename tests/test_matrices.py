"""Tests for the two published benefit tables.

``TestTranscription`` is the one that matters most and looks the least clever. It
checks the matrix is complete and that a handful of cells read exactly as the
manual prints them. A transcription bug is invisible - the code runs, the student
is told a benefit, and nobody notices it came from the wrong row - so the shape
of the table and its corners are asserted rather than trusted.

``TestBoundaries`` covers the values that sit on a published edge, because those
are where a table quietly disagrees with itself.

``TestNothingIsInvented`` asserts design rules §13: a stipend above the table, a
duration outside it, and a competition with no placing must all produce a flag
rather than an extrapolated answer.
"""

from __future__ import annotations

import pytest

from src.eligibility.matrices import (
    DURATION_BAND_BOUNDS,
    GRADE_UPGRADATION_MATRIX,
    INTERNSHIP_MATRIX,
    STIPEND_BAND_BOUNDS,
    BenefitKind,
    DurationBand,
    GradeUpCategory,
    OrganisationKind,
    StipendBand,
    duration_band_for,
    grade_up_benefit,
    grade_up_rows,
    internship_benefit,
    internship_row,
    stipend_band_for,
)


class TestTranscription:
    """The table is complete, and its corners read as printed."""

    def test_every_band_pair_has_exactly_one_row(self) -> None:
        seen = [(row.stipend, row.duration) for row in INTERNSHIP_MATRIX]
        expected = [
            (stipend, duration) for stipend in StipendBand for duration in DurationBand
        ]
        assert sorted(seen, key=str) == sorted(expected, key=str)
        assert len(INTERNSHIP_MATRIX) == 24

    def test_no_cell_is_empty(self) -> None:
        for row in INTERNSHIP_MATRIX:
            for kind in OrganisationKind:
                assert row.column(kind).strip(), f"empty cell at {row.stipend}/{row.duration}"

    def test_top_left_cell(self) -> None:
        row = internship_row(StipendBand.NONE, DurationBand.MONTHS_1_TO_2)
        assert row.local_startup_ngo == "Full marks in 1 CA"

    def test_bottom_right_cell(self) -> None:
        # The manual's last cell, and the only 8-credit award in the table.
        row = internship_row(StipendBand.FROM_50000_TO_100000, DurationBand.MONTHS_5_TO_6)
        assert row.premier_institute == "1 grade upgradation in an 8-credit course"

    def test_the_table_is_not_monotonic(self) -> None:
        # Guards against anyone later "simplifying" the transcription into a
        # formula. At 5,001-10,000 for 4 months a State agency gives 2 grades on a
        # 2-credit course while a Premier institute gives 1 grade on a 3-credit
        # course - the columns cross over. No formula reproduces this.
        row = internship_row(StipendBand.FROM_5001_TO_10000, DurationBand.MONTHS_4)
        assert row.state_national_agency == "2 grades upgradation in a 2-credit course"
        assert row.premier_institute == "1 grade upgradation in a 3-credit course"

    def test_bands_are_contiguous(self) -> None:
        bounds = list(STIPEND_BAND_BOUNDS.values())
        for (_, previous_high), (next_low, _) in zip(bounds, bounds[1:], strict=False):
            assert next_low == previous_high + 1

    def test_grade_matrix_has_a_row_for_every_category(self) -> None:
        for category in GradeUpCategory:
            assert grade_up_rows(category), f"no published row for {category}"

    def test_grade_matrix_row_count(self) -> None:
        assert len(GRADE_UPGRADATION_MATRIX) == 22

    def test_hackathon_has_nine_rows(self) -> None:
        # Three tiers by three placings. A missing one would silently deny a benefit.
        assert len(grade_up_rows(GradeUpCategory.HACKATHON)) == 9


class TestInternshipLookup:
    """Reading one cell out of the matrix."""

    def test_a_known_combination(self) -> None:
        result = internship_benefit(30_000, 5, OrganisationKind.PREMIER_INSTITUTE)
        assert result is not None
        assert result.description == "2 grades upgradation in a 6-credit course"
        assert "Rs 25,000 - 49,999" in result.cited_row

    def test_no_stipend_is_its_own_band(self) -> None:
        result = internship_benefit(0, 2, OrganisationKind.LOCAL_STARTUP_NGO)
        assert result is not None
        assert result.stipend_band is StipendBand.NONE
        assert result.description == "Full marks in 1 CA"

    @pytest.mark.parametrize("missing", [(None, 3.0), (10_000.0, None), (None, None)])
    def test_a_missing_input_is_not_a_denial(self, missing: tuple) -> None:
        # docs/data_gaps.md §5: an absent input never blocks a student. The caller
        # reports it as unknown; this function must not answer at all.
        stipend, duration = missing
        assert internship_benefit(stipend, duration, OrganisationKind.PREMIER_INSTITUTE) is None

    def test_the_cited_row_names_all_three_inputs(self) -> None:
        result = internship_benefit(7_000, 3, OrganisationKind.STATE_NATIONAL_AGENCY)
        assert result is not None
        for fragment in ("Rs 5,001 - 10,000", "3 months", "State / National Agency"):
            assert fragment in result.cited_row


class TestBoundaries:
    """Values sitting exactly on a published edge."""

    @pytest.mark.parametrize(
        ("amount", "expected"),
        [
            (5_000, StipendBand.UPTO_5000),
            (5_001, StipendBand.FROM_5001_TO_10000),
            (10_000, StipendBand.FROM_5001_TO_10000),
            (10_001, StipendBand.FROM_10001_TO_24999),
            (24_999, StipendBand.FROM_10001_TO_24999),
            (25_000, StipendBand.FROM_25000_TO_49999),
            (100_000, StipendBand.FROM_50000_TO_100000),
        ],
    )
    def test_stipend_edges(self, amount: int, expected: StipendBand) -> None:
        band, _ = stipend_band_for(amount)
        assert band is expected

    @pytest.mark.parametrize(
        ("months", "expected"),
        [
            (1.0, DurationBand.MONTHS_1_TO_2),
            (2.0, DurationBand.MONTHS_1_TO_2),
            (3.0, DurationBand.MONTHS_3),
            (4.0, DurationBand.MONTHS_4),
            (6.0, DurationBand.MONTHS_5_TO_6),
        ],
    )
    def test_duration_edges(self, months: float, expected: DurationBand) -> None:
        band, _ = duration_band_for(months)
        assert band is expected

    def test_every_duration_in_range_lands_somewhere(self) -> None:
        # Stepped finely on purpose. An internship of 61 days is 2.005 months, and
        # an earlier version of the bands left exactly that sliver unmatched, which
        # returned no benefit at all rather than a wrong one.
        low = min(bounds[0] for bounds in DURATION_BAND_BOUNDS.values())
        high = max(bounds[1] for bounds in DURATION_BAND_BOUNDS.values())
        months = low
        while months <= high:
            band, flags = duration_band_for(months)
            assert band is not None
            assert not flags, f"{months} months should be inside the table"
            months = round(months + 0.005, 3)


class TestNothingIsInvented:
    """design rules §13: flag the gap rather than extend the table."""

    def test_a_stipend_above_the_table_is_flagged_not_extrapolated(self) -> None:
        result = internship_benefit(250_000, 6, OrganisationKind.PREMIER_INSTITUTE)
        assert result is not None
        assert result.stipend_band is StipendBand.FROM_50000_TO_100000
        codes = {flag.code for flag in result.flags}
        assert "INTERNSHIP_STIPEND_ABOVE_TABLE" in codes

    def test_a_duration_beyond_the_table_is_flagged(self) -> None:
        result = internship_benefit(30_000, 11, OrganisationKind.LOCAL_STARTUP_NGO)
        assert result is not None
        codes = {flag.code for flag in result.flags}
        assert "INTERNSHIP_DURATION_OUTSIDE_TABLE" in codes

    def test_any_paid_internship_carries_the_stipend_basis_conflict(self) -> None:
        # criteria.md §12.1 is unresolved, so it travels with every paid answer
        # rather than being decided quietly in one direction.
        result = internship_benefit(20_000, 4, OrganisationKind.PREMIER_INSTITUTE)
        assert result is not None
        assert "INTERNSHIP_STIPEND_BASIS_CONFLICT" in {flag.code for flag in result.flags}

    def test_an_unpaid_internship_does_not_raise_the_stipend_conflict(self) -> None:
        result = internship_benefit(0, 4, OrganisationKind.PREMIER_INSTITUTE)
        assert result is not None
        assert "INTERNSHIP_STIPEND_BASIS_CONFLICT" not in {flag.code for flag in result.flags}

    def test_unpaid_at_a_small_organisation_is_the_committees_call(self) -> None:
        result = internship_benefit(
            0, 3, OrganisationKind.LOCAL_STARTUP_NGO, organisation_requires_stipend=True
        )
        assert result is not None
        assert "UNPAID_INTERNSHIP_SMALL_ORGANISATION" in {flag.code for flag in result.flags}

    def test_participation_without_a_placing_earns_no_row(self) -> None:
        row, flags = grade_up_benefit(GradeUpCategory.HACKATHON, "Participated")
        assert row is None
        assert "COMPETITION_PARTICIPATION_ONLY" in {flag.code for flag in flags}


class TestGradeUpgradation:
    """Reading one row out of the Grade Upgradation matrix."""

    @pytest.mark.parametrize(
        ("level", "expected_grades_up", "expected_o"),
        [
            ("Granted", 0, True),
            ("Published", 2, False),
            ("Filed", 1, False),
        ],
    )
    def test_patent_levels(self, level: str, expected_grades_up: int, expected_o: bool) -> None:
        row, _ = grade_up_benefit(GradeUpCategory.PATENT, level)
        assert row is not None
        assert row.grades_up == expected_grades_up
        assert row.awards_o_grade is expected_o

    def test_q1_publication_awards_an_absolute_grade(self) -> None:
        row, _ = grade_up_benefit(GradeUpCategory.RESEARCH_PUBLICATION, "Q1")
        assert row is not None
        assert row.awards_o_grade
        assert row.max_credits == 4

    def test_tier_three_third_place_is_restricted_to_a_non_core_course(self) -> None:
        row, _ = grade_up_benefit(GradeUpCategory.HACKATHON, "Tier-III, 3rd position")
        assert row is not None
        assert row.course_note == "non-core course only"
        assert row.max_credits == 2

    def test_partial_level_text_still_finds_the_row(self) -> None:
        row, _ = grade_up_benefit(GradeUpCategory.HACKATHON, "tier-i, 1st")
        assert row is not None
        assert row.awards_o_grade

    def test_placement_service_rows_say_they_are_handled_elsewhere(self) -> None:
        for category in (
            GradeUpCategory.RECRUITMENT_EXAM,
            GradeUpCategory.FULL_TERM_INTERNSHIP,
            GradeUpCategory.INDUSTRY_ASSESSMENT,
        ):
            row, flags = grade_up_benefit(category, grade_up_rows(category)[0].level)
            assert row is not None
            assert row.kind is BenefitKind.PLACEMENT_SERVICES_ROUTE
            assert "HANDLED_BY_PLACEMENT_SERVICES" in {flag.code for flag in flags}

    def test_school_discretion_rows_promise_nothing_specific(self) -> None:
        row, _ = grade_up_benefit(GradeUpCategory.CERTIFICATION, "International, completed")
        assert row is not None
        assert row.kind is BenefitKind.SCHOOL_DISCRETION
        assert row.grades_up == 0


class TestHardRules:
    """design rules §2, rule 1. A table row is a recommendation, never a grant."""

    FORBIDDEN = ("approved", "granted to you", "you will receive", "guaranteed", "entitled")

    def every_string(self):
        """Every reader-facing string these tables can produce."""
        for row in INTERNSHIP_MATRIX:
            for kind in OrganisationKind:
                yield row.column(kind)
        for row in GRADE_UPGRADATION_MATRIX:
            yield row.benefit
            yield row.course_note
        for stipend in StipendBand:
            for duration in DurationBand:
                result = internship_benefit(
                    STIPEND_BAND_BOUNDS[stipend][1], DURATION_BAND_BOUNDS[duration][1],
                    OrganisationKind.PREMIER_INSTITUTE,
                )
                if result is not None:
                    yield result.description
                    yield result.cited_row
                    for flag in result.flags:
                        yield flag.message

    def test_no_row_promises_an_outcome(self) -> None:
        offences = [
            (word, text)
            for text in self.every_string()
            for word in self.FORBIDDEN
            if word in (text or "").lower()
        ]
        assert not offences, f"A benefit table promised an outcome: {offences}"
