"""Document checklist tests.

Two concerns: conditional documents must resolve correctly against an
achievement, and the provenance labelling must stay honest — an entry the guide
does not publish must never be presented as though it does.
"""

from __future__ import annotations

import pytest

from src.documents.checklist import (
    CHECKLISTS,
    Necessity,
    Provenance,
    build_checklist,
    missing_documents,
)
from src.eligibility.constants import CRITERIA_PENDING_CATEGORIES, DOCUMENTED_CATEGORIES
from src.schemas import Achievement, Category


def codes(documents) -> set[str]:
    """Collect the document codes from a checklist."""
    return {document.code for document in documents}


class TestCoverage:
    """Every documented category needs a checklist; pending ones must not get one."""

    @pytest.mark.parametrize("category", sorted(DOCUMENTED_CATEGORIES))
    def test_documented_categories_have_a_checklist(self, category):
        assert CHECKLISTS.get(category), f"{category} has no checklist"

    @pytest.mark.parametrize("category", sorted(CRITERIA_PENDING_CATEGORIES))
    def test_undocumented_categories_have_no_invented_checklist(self, category):
        result = missing_documents(category, Achievement(category=category))
        assert not result.required
        assert "CHECKLIST_NOT_PUBLISHED" in {flag.code for flag in result.flags}

    def test_duty_leave_carries_the_full_published_list(self):
        """design rules §10 writes this list out; all six must be present."""
        published = {
            "ADMIT_CARD",
            "TRAVEL_PROOF",
            "PARENT_CONSENT",
            "UNDERTAKING",
            "GEOTAGGED_PHOTOS",
            "ID_CARD",
        }
        assert published <= codes(CHECKLISTS[Category.DUTY_LEAVE])

    def test_duty_leave_has_the_longest_checklist(self):
        """Stated in the guide, so a regression here means an entry went missing."""
        lengths = {category: len(items) for category, items in CHECKLISTS.items()}
        assert lengths[Category.DUTY_LEAVE] == max(lengths.values())


class TestConditionalDocuments:
    """Conditional entries appear only when their condition holds or is undecidable."""

    def test_exam_schedule_appears_only_for_competitive_exams(self):
        competitive = build_checklist(
            Category.DUTY_LEAVE,
            Achievement(category=Category.DUTY_LEAVE, is_competitive_exam=True),
        )
        other = build_checklist(
            Category.DUTY_LEAVE,
            Achievement(category=Category.DUTY_LEAVE, is_competitive_exam=False),
        )
        assert "EXAM_SCHEDULE" in codes(competitive)
        assert "EXAM_SCHEDULE" not in codes(other)

    def test_geotagged_photos_for_projects_track_the_duty_leave_request(self):
        with_leave = build_checklist(
            Category.PROJECTS, Achievement(category=Category.PROJECTS, seeks_duty_leave=True)
        )
        without = build_checklist(
            Category.PROJECTS, Achievement(category=Category.PROJECTS, seeks_duty_leave=False)
        )
        assert "GEOTAGGED_PHOTOS" in codes(with_leave)
        assert "GEOTAGGED_PHOTOS" not in codes(without)

    def test_undecidable_conditions_keep_the_document_listed(self):
        """Dropping a document because the condition is unknown understates the packet."""
        checklist = build_checklist(
            Category.GRADE_UPGRADATION, Achievement(category=Category.GRADE_UPGRADATION)
        )
        assert {"PUBLICATION_PROOF", "PATENT_PROOF"} <= codes(checklist)


class TestPacketStatus:
    """Supplied/missing arithmetic and the completeness feature Stage D consumes."""

    def test_supplied_and_missing_partition_the_checklist(self):
        achievement = Achievement(category=Category.NPTEL_MOOC)
        result = missing_documents(
            Category.NPTEL_MOOC, achievement, supplied_codes={"ACHIEVEMENT_CERTIFICATE"}
        )
        assert codes(result.supplied) == {"ACHIEVEMENT_CERTIFICATE"}
        assert "ACHIEVEMENT_CERTIFICATE" not in codes(result.missing)
        assert len(result.supplied) + len(result.missing) == len(result.required)

    def test_completeness_count_and_ratio(self):
        achievement = Achievement(category=Category.NPTEL_MOOC)
        applicable = len(build_checklist(Category.NPTEL_MOOC, achievement))
        result = missing_documents(
            Category.NPTEL_MOOC,
            achievement,
            supplied_codes={"ACHIEVEMENT_CERTIFICATE", "SCORECARD"},
        )
        assert result.completeness_count == 2
        assert result.completeness_ratio == pytest.approx(2 / applicable)

    def test_empty_packet_is_zero_complete_without_error(self):
        result = missing_documents(Category.PROJECTS, Achievement(category=Category.PROJECTS))
        assert result.completeness_count == 0
        assert result.completeness_ratio == 0.0
        assert result.missing


class TestProvenanceHonesty:
    """A provisional entry must never be passed off as a published requirement."""

    def test_provisional_entries_raise_a_flag(self):
        result = missing_documents(
            Category.REVENUE_GENERATION, Achievement(category=Category.REVENUE_GENERATION)
        )
        assert "PRESCRIBED_FORMS_NOT_RECEIVED" in {flag.code for flag in result.flags}

    def test_nomination_form_is_marked_provisional_everywhere(self):
        """The prescribed forms have not been received, so the form entry cannot be firm."""
        for items in CHECKLISTS.values():
            for document in items:
                if document.code == "NOMINATION_FORM":
                    assert document.provenance is Provenance.PROVISIONAL

    def test_every_document_declares_a_provenance_and_a_note_when_provisional(self):
        for category, items in CHECKLISTS.items():
            for document in items:
                assert isinstance(document.provenance, Provenance), f"{category}/{document.code}"
                if document.provenance is Provenance.PROVISIONAL:
                    assert document.note, f"{category}/{document.code} needs a caveat"

    def test_conditional_documents_state_their_condition(self):
        for category, items in CHECKLISTS.items():
            for document in items:
                if document.necessity is Necessity.CONDITIONAL:
                    assert document.condition, f"{category}/{document.code} has no condition"

    def test_derived_documents_trace_back_or_explain_themselves(self):
        """A DERIVED entry must name the criterion it evidences, or say why it exists."""
        for category, items in CHECKLISTS.items():
            for document in items:
                if document.provenance is Provenance.DERIVED:
                    assert document.serves_requirement or document.note, (
                        f"{category}/{document.code} claims to be derived but cites nothing"
                    )
