"""Tests for the committee review worklist.

The generation tests check that every item traces back to something the system
found. ``TestHardRules`` is the one that matters most: it reads every string the
module can emit and fails if any of it approves, rejects, or passes judgement on
whether a document is genuine. It mirrors the same guard in
tests/test_eligibility.py, and for the same reason - the constraint has to be
enforced by a test, not by remembering it.
"""

from __future__ import annotations

import pytest

from src.committee.review import (
    EXTERNALLY_VERIFIABLE,
    SELF_SUPPLIED_ONLY,
    ReviewReason,
    build_review_checklist,
    render_checklist,
)
from src.documents.checklist import build_checklist, missing_documents
from src.eligibility.constants import DOCUMENTED_CATEGORIES
from src.eligibility.engine import evaluate_all, evaluate_category
from src.schemas import Achievement, Category, StudentProfile

COMPLETE_PROFILE = StudentProfile(
    student_id="anon-0417",
    cgpa=8.42,
    attendance_excluding_bonus=88.0,
    attendance_excluding_bonus_and_duty_leave=84.0,
    year_of_study=3,
    current_term_number=6,
    active_backlogs=0,
    has_indiscipline_record=False,
    passport_valid_months_beyond_stay=12,
)

BARE_PROFILE = StudentProfile(student_id="anon-0912")


def checklist_for(
    category: Category,
    profile: StudentProfile = COMPLETE_PROFILE,
    achievement: Achievement | None = None,
    supplied: set[str] | None = None,
):
    """Build a review worklist end to end, the way the API does."""
    achievement = achievement or Achievement(category=category)
    if supplied is None:
        supplied = {document.code for document in build_checklist(category, achievement)}
    results = evaluate_all(profile, achievement)
    packet = missing_documents(category, achievement, supplied)
    return build_review_checklist(category, results, packet)


class TestGeneration:
    def test_every_item_names_what_generated_it(self) -> None:
        review = checklist_for(Category.INTERNSHIP_BEYOND_CURRICULUM, BARE_PROFILE)
        assert review.items
        assert all(item.origin for item in review.items)
        assert all(item.prompt for item in review.items)

    def test_a_missing_document_reaches_the_list(self) -> None:
        review = checklist_for(Category.DUTY_LEAVE, supplied=set())
        missing = review.of_reason(ReviewReason.MISSING_DOCUMENT)
        assert missing
        assert all(item.code.startswith("missing.") for item in missing)

    def test_a_supplied_packet_drops_the_missing_document_items(self) -> None:
        review = checklist_for(Category.DUTY_LEAVE)
        assert review.of_reason(ReviewReason.MISSING_DOCUMENT) == ()

    def test_unsupplied_inputs_become_open_criteria_not_failures(self) -> None:
        review = checklist_for(Category.COMMUNITY_SERVICE, BARE_PROFILE)
        unknowns = review.of_reason(ReviewReason.UNKNOWN_CRITERION)
        assert unknowns
        assert all("open rather than failed" in item.prompt for item in unknowns)

    def test_flags_are_deduplicated_across_categories(self) -> None:
        """The same guide contradiction raised on two categories is one review item."""
        achievement = Achievement(category=Category.REVENUE_GENERATION, revenue_amount_inr=62000.0)
        review = checklist_for(Category.REVENUE_GENERATION, achievement=achievement)
        codes = [item.origin for item in review.of_reason(ReviewReason.FLAG_RAISED)]
        assert len(codes) == len(set(codes))

    def test_flags_sort_above_document_chores(self) -> None:
        review = checklist_for(Category.REVENUE_GENERATION, BARE_PROFILE, supplied=set())
        ranks = [item.rank for item in review.items]
        assert ranks == sorted(ranks)

    def test_counts_are_reported_by_reason(self) -> None:
        review = checklist_for(Category.DUTY_LEAVE, BARE_PROFILE, supplied=set())
        assert sum(review.by_reason.values()) == len(review)

    def test_packet_counts_come_from_the_checklist(self) -> None:
        review = checklist_for(Category.NPTEL_MOOC)
        assert review.documents_supplied == review.documents_applicable
        # Derived, not written as a number: Semester Abroad left this set on
        # 26 August when its rules turned out to have no published source, and
        # a hardcoded count would have failed for the wrong reason.
        assert review.categories_evaluated == len(DOCUMENTED_CATEGORIES)


class TestVerifiability:
    """Section 10: the largest benefits carry the weakest verifiability."""

    @pytest.mark.parametrize("category", sorted(EXTERNALLY_VERIFIABLE, key=lambda c: c.value))
    def test_categories_with_a_public_source_say_where_to_look(self, category: Category) -> None:
        review = checklist_for(category)
        source_items = review.of_reason(ReviewReason.SOURCE_CHECK)
        assert len(source_items) == 1
        assert "can be checked against" in source_items[0].prompt

    @pytest.mark.parametrize("category", sorted(SELF_SUPPLIED_ONLY, key=lambda c: c.value))
    def test_self_supplied_categories_say_no_public_register_exists(
        self, category: Category
    ) -> None:
        review = checklist_for(category)
        items = review.of_reason(ReviewReason.CROSS_DOCUMENT_ONLY)
        assert len(items) == 1
        assert "No public register" in items[0].prompt

    def test_a_category_with_neither_gets_no_verifiability_item(self) -> None:
        review = checklist_for(Category.SEMESTER_ABROAD)
        assert review.of_reason(ReviewReason.SOURCE_CHECK) == ()
        assert review.of_reason(ReviewReason.CROSS_DOCUMENT_ONLY) == ()


class TestProvisionalDocuments:
    def test_an_unpublished_expectation_is_surfaced_as_such(self) -> None:
        """A requirement this system invented must be flagged to the committee as invented."""
        review = checklist_for(Category.NPTEL_MOOC, supplied=set())
        items = review.of_reason(ReviewReason.UNPUBLISHED_EXPECTATION)
        assert items
        assert all("not a published requirement" in item.prompt for item in items)


class TestRendering:
    def test_a_clear_packet_says_so(self) -> None:
        review = checklist_for(Category.PROJECTS)
        text = render_checklist(review)
        if review.is_clear:
            assert "nothing on this packet needs a second look" in text
        else:
            assert "need a person" in text

    def test_the_worklist_ends_by_pointing_at_ums(self) -> None:
        review = checklist_for(Category.REVENUE_GENERATION, BARE_PROFILE, supplied=set())
        assert "Record the decision in UMS" in render_checklist(review)

    def test_every_item_is_numbered_in_the_rendering(self) -> None:
        review = checklist_for(Category.DUTY_LEAVE, BARE_PROFILE, supplied=set())
        text = render_checklist(review)
        assert f"  {len(review)}. [" in text


class TestHardRules:
    """design rules §2. Enforced against every string the module can emit."""

    FORBIDDEN = (
        "approve", "approved", "approval",
        "reject", "rejected", "rejection",
        "fake", "forged", "fraudulent", "fraud",
        "genuine", "authentic", "authenticity",
        "do not apply", "should not apply",
    )

    def every_string(self):
        """Yield every reviewer-facing string this module can produce."""
        categories = [
            Category.NPTEL_MOOC,
            Category.INTERNSHIP_BEYOND_CURRICULUM,
            Category.REVENUE_GENERATION,
            Category.COMMUNITY_SERVICE,
            Category.DUTY_LEAVE,
            Category.GRADE_UPGRADATION,
            Category.PROJECTS,
            Category.SEMESTER_ABROAD,
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            Category.ATTENDANCE_BENEFIT_10_PERCENT,
        ]
        for category in categories:
            for profile in (COMPLETE_PROFILE, BARE_PROFILE):
                for supplied in (set(), None):
                    review = checklist_for(category, profile, supplied=supplied)
                    yield render_checklist(review)
                    for item in review.items:
                        yield item.prompt
                        yield item.where

    def test_no_reviewer_facing_string_approves_rejects_or_judges_authenticity(self) -> None:
        offences = []
        for text in self.every_string():
            lowered = text.lower()
            for word in self.FORBIDDEN:
                if word in lowered:
                    offences.append((word, text))
        assert offences == [], f"forbidden language reached the reviewer: {offences[:3]}"

    def test_the_module_exposes_no_decision_field(self) -> None:
        """There is no approve/reject control, and no place to record one."""
        review = checklist_for(Category.NPTEL_MOOC)
        fields = set(vars(review)) | {name for item in review.items for name in vars(item)}
        assert not fields & {"decision", "approved", "rejected", "verdict", "outcome"}

    def test_evaluate_category_is_never_called_to_decide(self) -> None:
        """The worklist consumes eligibility results; it never re-derives a status."""
        result = evaluate_category(COMPLETE_PROFILE, Achievement(category=Category.PROJECTS),
                                   Category.PROJECTS)
        review = build_review_checklist(
            Category.PROJECTS,
            [result],
            missing_documents(Category.PROJECTS, Achievement(category=Category.PROJECTS), set()),
        )
        assert review.categories_evaluated == 1
