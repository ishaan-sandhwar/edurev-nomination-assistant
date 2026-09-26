"""Document checklist tests.

Two concerns: conditional documents must resolve correctly against an
achievement, and the provenance labelling must stay honest — an entry the guide
does not publish must never be presented as though it does.
"""

from __future__ import annotations

import pytest

from src.documents.checklist import (
    _GRADE_UP_ROUTE_DOCUMENTS,
    CHECKLISTS,
    ChecklistResult,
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

    def test_nptel_carries_the_published_undertaking_and_registration_proof(self):
        """The Manual names both for NPTEL / Proctored MOOCs (docs/criteria.md §4)."""
        entries = {document.code: document for document in CHECKLISTS[Category.NPTEL_MOOC]}
        for code in ("UNDERTAKING", "EXAM_REGISTRATION_PROOF"):
            assert entries[code].provenance is Provenance.PUBLISHED

    def test_nptel_asks_every_claim_for_the_undertaking_and_registration(self):
        """Manual p.8, eligibility item 5: undertaking, registration and completion.

        Only the examination registration follows complete equivalence (important
        note 1). Until 26 September 2026 the undertaking followed it too.
        """
        full = build_checklist(
            Category.NPTEL_MOOC,
            Achievement(category=Category.NPTEL_MOOC, seeks_full_course_equivalence=True),
        )
        partial = build_checklist(
            Category.NPTEL_MOOC,
            Achievement(category=Category.NPTEL_MOOC, seeks_full_course_equivalence=False),
        )
        assert {"UNDERTAKING", "COURSE_REGISTRATION_PROOF", "EXAM_REGISTRATION_PROOF"} <= (
            codes(full)
        )
        assert {"UNDERTAKING", "COURSE_REGISTRATION_PROOF"} <= codes(partial)
        assert "EXAM_REGISTRATION_PROOF" not in codes(partial)

    def test_duty_leave_asks_each_kind_of_claim_for_its_own_proofs(self):
        """Manual p.33-34: an exam, a national or international event, LPU NEST."""
        exam = codes(
            build_checklist(
                Category.DUTY_LEAVE,
                Achievement(category=Category.DUTY_LEAVE, is_competitive_exam=True),
            )
        )
        event = codes(
            build_checklist(
                Category.DUTY_LEAVE,
                Achievement(category=Category.DUTY_LEAVE, is_competitive_exam=False),
            )
        )
        nest = codes(
            build_checklist(
                Category.DUTY_LEAVE,
                Achievement(category=Category.DUTY_LEAVE, title="LPUNEST 2026 recruitment"),
            )
        )
        assert {"ADMIT_CARD", "SCORECARD", "TRAVEL_PROOF"} <= exam
        assert not {"PARENT_CONSENT", "GEOTAGGED_PHOTOS", "ID_CARD"} & exam
        assert {"PREPARATION_PROOF", "ACHIEVEMENT_CERTIFICATE", "GEOTAGGED_PHOTOS"} <= event
        assert "ADMIT_CARD" not in event
        assert {"PARENT_CONSENT", "UNDERTAKING", "GEOTAGGED_PHOTOS", "ID_CARD"} <= nest

    def test_projects_asks_for_the_project_details_and_no_position(self):
        """The position and the host tier belong to the Grade Upgradation hackathon table."""
        listed = codes(build_checklist(Category.PROJECTS, Achievement(category=Category.PROJECTS)))
        assert "PROJECT_ABSTRACT" in listed
        assert not {"HOST_TIER_EVIDENCE", "ACHIEVEMENT_CERTIFICATE"} & listed

    def test_community_service_asks_for_the_report(self):
        """Manual p.27, important note 1, and Figure 9."""
        listed = codes(
            build_checklist(
                Category.COMMUNITY_SERVICE, Achievement(category=Category.COMMUNITY_SERVICE)
            )
        )
        assert "SERVICE_REPORT" in listed

    def test_duty_leave_has_the_longest_checklist(self):
        """Stated in the guide, so a regression here means an entry went missing.

        Revenue Generation tied it at seven until the invented nomination form was
        removed on 14 September 2026. Duty Leave is maximal, which is what the guide
        claims, whether or not another category ties it.
        """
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


class TestUploadMeter:
    """What the bar on the student's screen counts, and what it must never count.

    The bar used to divide by every applicable requirement, so it could not reach
    100 % in any category: 25 % on NPTEL, 29 % on Revenue, 0 % on Recognition of
    Prior Learning, because most checklist codes have no document type and no
    upload could ever tick them. A bar that cannot be filled reads as "you have
    done nothing", which is the discouragement design rules §2 rule 7 forbids.
    """

    def test_the_bar_counts_only_what_a_file_can_satisfy(self):
        category = Category.RECOGNITION_OF_PRIOR_LEARNING
        result = missing_documents(category, Achievement(category=category))
        counted = codes(result.upload_required)
        # A CGPA is typed into the form and confirmed against UMS, and the RPL
        # examination is sat after acceptance. Neither is a file, so neither is
        # a gap the student can close by uploading anything.
        assert "CGPA_RECORD" not in counted
        assert "PREREQUISITE_SUBJECT_MARKS" not in counted
        assert "RPL_EXAM_RESULT" not in counted
        assert "COURSE_SYLLABUS" in counted

    def test_the_bar_reaches_the_end_when_the_student_supplies_everything(self):
        category = Category.NPTEL_MOOC
        result = missing_documents(
            category,
            Achievement(category=category),
            supplied_codes={"ACHIEVEMENT_CERTIFICATE", "SCORECARD", "UNDERTAKING"},
            stated_codes={
                "COURSE_SYLLABUS",
                "EXAM_REGISTRATION_PROOF",
                "COURSE_REGISTRATION_PROOF",
            },
        )
        assert result.upload_ratio == 1.0
        assert codes(result.upload_supplied) == codes(result.upload_required)

    def test_reading_files_alone_cannot_fill_the_bar(self):
        """Which is the whole reason the student's own mark exists."""
        category = Category.NPTEL_MOOC
        readable = {
            document.code
            for document in build_checklist(category, Achievement(category=category))
            if document.is_machine_readable
        }
        result = missing_documents(
            category, Achievement(category=category), supplied_codes=readable
        )
        assert result.upload_ratio < 1.0
        # And what is left is exactly what no classifier can type.
        assert not any(item.is_machine_readable for item in result.missing)

    def test_a_ticked_requirement_is_counted_the_same_and_reported_apart(self):
        category = Category.NPTEL_MOOC
        result = missing_documents(
            category,
            Achievement(category=category),
            supplied_codes={"ACHIEVEMENT_CERTIFICATE"},
            stated_codes={"COURSE_SYLLABUS"},
        )
        assert codes(result.read) == {"ACHIEVEMENT_CERTIFICATE"}
        assert codes(result.stated) == {"COURSE_SYLLABUS"}
        assert codes(result.read) | codes(result.stated) == codes(result.supplied)
        assert not codes(result.read) & codes(result.stated)

    def test_a_read_document_outranks_the_students_mark(self):
        """The stronger evidence takes the label; the tick is not shown over it."""
        category = Category.NPTEL_MOOC
        result = missing_documents(
            category,
            Achievement(category=category),
            supplied_codes={"SCORECARD"},
            stated_codes={"SCORECARD"},
        )
        assert codes(result.read) == {"SCORECARD"}
        assert not result.stated

    def test_an_on_record_value_is_listed_and_never_moves_the_bar(self):
        category = Category.RECOGNITION_OF_PRIOR_LEARNING
        achievement = Achievement(category=category)
        before = missing_documents(category, achievement)
        assert "CGPA_RECORD" in codes(before.on_record_outstanding)

        after = missing_documents(category, achievement, stated_codes={"CGPA_RECORD"})
        assert after.upload_ratio == before.upload_ratio
        assert "CGPA_RECORD" not in codes(after.on_record_outstanding)

    def test_a_packet_with_no_files_in_it_is_complete_rather_than_empty(self):
        """`upload_ratio` is 1.0 with nothing to upload, never 0.0.

        RPL decided on the record alone is this case. Showing 0 % there would
        report a gap where the student has made no mistake.
        """
        empty = ChecklistResult(category=Category.NPTEL_MOOC)
        assert empty.upload_ratio == 1.0
        assert empty.needs_no_upload


class TestProvenanceHonesty:
    """A provisional entry must never be passed off as a published requirement."""

    def test_provisional_entries_raise_a_flag(self):
        result = missing_documents(
            Category.NPTEL_MOOC, Achievement(category=Category.NPTEL_MOOC)
        )
        assert "PRESCRIBED_FORMS_NOT_RECEIVED" in {flag.code for flag in result.flags}

    def test_no_checklist_asks_for_a_nomination_form(self):
        """No benefit has a nomination form, in the Manual or on the portal.

        A provisional guess sat in nine checklists until the author, who has
        nominated through the portal, reported on 14 September 2026 that no such
        form exists. A requirement the guide does not state is not put back as a
        guess (design rules §13).
        """
        for category, items in CHECKLISTS.items():
            for document in items:
                assert document.code != "NOMINATION_FORM", category
                assert "nomination form" not in document.label.lower(), category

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


class TestRevenueGeneration:
    """The category covers business income, and the checklist has to serve it.

    The criteria define Revenue Generation as income from "entrepreneurial,
    professional, technical, creative or service-based activity", so a student
    running their own venture is in scope and only *family* business income is
    excluded. Two entries exist for that student: the registration papers the
    criteria name among the accepted proofs, and the activity description Stage C
    maps a course from.
    """

    def test_the_published_proof_list_is_encoded(self):
        """docs/criteria.md names a licence and a registration; both must be reachable."""
        assert "BUSINESS_REGISTRATION" in codes(CHECKLISTS[Category.REVENUE_GENERATION])

    def test_business_registration_is_published_not_invented(self):
        entry = next(
            document
            for document in CHECKLISTS[Category.REVENUE_GENERATION]
            if document.code == "BUSINESS_REGISTRATION"
        )
        assert entry.provenance is Provenance.PUBLISHED
        assert entry.necessity is Necessity.CONDITIONAL
        assert entry.condition

    def test_registration_is_listed_when_the_business_form_is_unknown(self):
        """Nothing on the achievement settles it, so the entry stays on the list."""
        achievement = Achievement(category=Category.REVENUE_GENERATION, revenue_amount_inr=80_000)
        assert "BUSINESS_REGISTRATION" in codes(
            build_checklist(Category.REVENUE_GENERATION, achievement)
        )

    def test_revenue_asks_for_an_activity_description_like_internship_does(self):
        """Stage C maps from text. An amount alone retrieves nothing."""
        revenue = CHECKLISTS[Category.REVENUE_GENERATION]
        internship = CHECKLISTS[Category.INTERNSHIP_BEYOND_CURRICULUM]
        assert "REVENUE_ACTIVITY_DESCRIPTION" in codes(revenue)
        assert "WORK_DESCRIPTION" in codes(internship)

        description = next(
            document for document in revenue if document.code == "REVENUE_ACTIVITY_DESCRIPTION"
        )
        assert description.necessity is Necessity.REQUIRED

    def test_the_activity_description_is_always_applicable(self):
        """It is required unconditionally, so no achievement can drop it."""
        for amount in (None, 5_000.0, 1_500_000.0):
            achievement = Achievement(
                category=Category.REVENUE_GENERATION, revenue_amount_inr=amount
            )
            assert "REVENUE_ACTIVITY_DESCRIPTION" in codes(
                build_checklist(Category.REVENUE_GENERATION, achievement)
            )

    def test_a_business_owner_sees_both_new_entries_as_missing_on_an_empty_packet(self):
        result = missing_documents(
            Category.REVENUE_GENERATION,
            Achievement(category=Category.REVENUE_GENERATION, revenue_amount_inr=80_000),
        )
        missing = codes(result.missing)
        assert {"BUSINESS_REGISTRATION", "REVENUE_ACTIVITY_DESCRIPTION"} <= missing


class TestGradeUpgradation:
    """The criteria list nine routes; the checklist has to admit more than two.

    Patents and publications are routes 1 and 2. Certifications, proctored
    certifications, hackathon positions and copyrights are routes 3 to 6, and each
    is evidenced by the achievement document itself. A checklist holding only
    PUBLICATION_PROOF and PATENT_PROOF asked a student with an Oracle certificate
    for two things they did not have and counted the one they attached as nothing.
    """

    def test_an_achievement_certificate_is_admissible(self):
        assert "ACHIEVEMENT_CERTIFICATE" in codes(CHECKLISTS[Category.GRADE_UPGRADATION])

    def test_no_entry_is_unconditionally_demanded_of_every_route(self):
        """A publication has no certificate; a certification has no DOI."""
        route_specific = {"ACHIEVEMENT_CERTIFICATE", "PUBLICATION_PROOF", "PATENT_PROOF"}
        for document in CHECKLISTS[Category.GRADE_UPGRADATION]:
            if document.code in route_specific:
                assert document.necessity is Necessity.CONDITIONAL, document.code

    def test_an_attached_certificate_counts_towards_the_packet(self):
        """The bug this guards: a read certificate left the meter reading 0."""
        achievement = Achievement(category=Category.GRADE_UPGRADATION)
        result = missing_documents(
            Category.GRADE_UPGRADATION, achievement, {"ACHIEVEMENT_CERTIFICATE"}
        )
        assert "ACHIEVEMENT_CERTIFICATE" in codes(result.supplied)
        assert result.completeness_count >= 1
        assert result.completeness_ratio > 0

    def test_stage_a_reading_a_mooc_certificate_closes_the_gap(self):
        """End to end over the seam: doctype -> checklist code -> supplied."""
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES
        from src.extraction.schema import DocumentType

        supplied = DOCUMENT_TYPE_TO_CHECKLIST_CODES[DocumentType.MOOC_CERTIFICATE]
        result = missing_documents(
            Category.GRADE_UPGRADATION,
            Achievement(category=Category.GRADE_UPGRADATION),
            set(supplied),
        )
        assert codes(result.supplied), "a read certificate must land somewhere"

    def test_the_proctored_route_grade_is_stated_not_uploaded(self):
        """Criteria row 6 wants B+ in the mapped course. That is on UMS, not a file."""
        entry = next(
            document
            for document in CHECKLISTS[Category.GRADE_UPGRADATION]
            if document.code == "MAPPED_COURSE_GRADE"
        )
        assert not entry.is_upload
        assert "does not read UMS" in entry.note


class TestGradeUpgradationRouteNarrowsThePacket:
    """A stated route decides what the packet needs; an unstated one still lists all.

    This is the complaint the category started with: a student attaching an Oracle
    certificate was asked for a publication and a patent, because nothing on the
    achievement said which of the nine routes was being claimed and the honest
    answer to an undecidable condition is to list it. The route is an input now.
    """

    def checklist_for(self, route: str) -> set[str]:
        return codes(
            build_checklist(
                Category.GRADE_UPGRADATION,
                Achievement(category=Category.GRADE_UPGRADATION, grade_up_route=route),
            )
        )

    def test_a_certification_claim_is_not_asked_for_a_publication_or_a_patent(self):
        listed = self.checklist_for("proctored_certification")
        assert "ACHIEVEMENT_CERTIFICATE" in listed
        assert "MAPPED_COURSE_GRADE" in listed
        assert "PUBLICATION_PROOF" not in listed
        assert "PATENT_PROOF" not in listed

    def test_a_publication_claim_is_not_asked_for_a_certificate(self):
        listed = self.checklist_for("research_publication")
        assert "PUBLICATION_PROOF" in listed
        assert "ACHIEVEMENT_CERTIFICATE" not in listed

    def test_a_hackathon_claim_carries_no_mapped_course_grade(self):
        """The B+ floor belongs to the proctored-certification row alone."""
        assert "MAPPED_COURSE_GRADE" not in self.checklist_for("hackathon")

    def test_an_unstated_route_still_lists_everything(self):
        """Undecidable stays listed. Dropping it would understate the packet."""
        listed = self.checklist_for("")
        assert {"ACHIEVEMENT_CERTIFICATE", "PUBLICATION_PROOF", "PATENT_PROOF"} <= listed

    def test_the_route_names_match_the_eligibility_matrix(self):
        """This module writes the route values out; they must be the real ones."""
        from src.eligibility.matrices import GradeUpCategory

        known = {route.value for route in GradeUpCategory}
        for code, routes in _GRADE_UP_ROUTE_DOCUMENTS.items():
            assert routes <= known, f"{code} names a route the matrix does not have"


class TestTheManualsLists:
    """Duty Leave, the 10% Attendance Benefit and Revenue, against docs/criteria.md."""

    def test_duty_leave_carries_what_the_manual_added(self):
        """§11 names a result card, proof of preparation and proof of achievement."""
        entries = {item.code: item for item in CHECKLISTS[Category.DUTY_LEAVE]}
        for code in ("SCORECARD", "PREPARATION_PROOF", "ACHIEVEMENT_CERTIFICATE"):
            assert entries[code].provenance is Provenance.PUBLISHED

    def test_no_application_form_is_guessed_at(self):
        """Whether the Manual's "application form" is a form of its own is not known."""
        for items in CHECKLISTS.values():
            for item in items:
                assert "application form" not in item.label.lower()

    def test_attendance_no_longer_says_the_guide_publishes_nothing(self):
        for item in CHECKLISTS[Category.ATTENDANCE_BENEFIT_10_PERCENT]:
            assert "publishes no checklist" not in item.note
            assert item.provenance is Provenance.PUBLISHED

    def test_an_exam_claim_gets_the_exam_list(self):
        exam = codes(
            build_checklist(
                Category.ATTENDANCE_BENEFIT_10_PERCENT,
                Achievement(
                    category=Category.ATTENDANCE_BENEFIT_10_PERCENT, is_competitive_exam=True
                ),
            )
        )
        assert {"ADMIT_CARD", "SCORECARD", "TRAVEL_PROOF", "UNDERTAKING"} <= exam
        assert not {"REGISTRATION_PROOF", "PARENT_CONSENT", "ACHIEVEMENT_CERTIFICATE"} & exam

    def test_an_activity_claim_gets_the_activity_list(self):
        activity = codes(
            build_checklist(
                Category.ATTENDANCE_BENEFIT_10_PERCENT,
                Achievement(
                    category=Category.ATTENDANCE_BENEFIT_10_PERCENT, is_competitive_exam=False
                ),
            )
        )
        assert {"REGISTRATION_PROOF", "ACHIEVEMENT_CERTIFICATE", "PARENT_CONSENT"} <= activity
        assert {"TRAVEL_PROOF", "UNDERTAKING"} <= activity
        assert not {"ADMIT_CARD", "SCORECARD"} & activity

    def test_an_unanswered_claim_lists_both(self):
        both = codes(
            build_checklist(
                Category.ATTENDANCE_BENEFIT_10_PERCENT,
                Achievement(category=Category.ATTENDANCE_BENEFIT_10_PERCENT),
            )
        )
        assert {"ADMIT_CARD", "REGISTRATION_PROOF"} <= both

    def test_revenue_asks_for_the_undertaking_only_for_course_equivalence(self):
        def listed(revenue):
            return "UNDERTAKING" in codes(
                build_checklist(
                    Category.REVENUE_GENERATION,
                    Achievement(
                        category=Category.REVENUE_GENERATION, revenue_amount_inr=revenue
                    ),
                )
            )

        assert listed(150_000)
        assert not listed(60_000)
        assert listed(None)

    def test_the_readable_codes_match_the_classifier(self):
        """The binding the module's comment promises: one list, kept in step."""
        from src.documents.checklist import MACHINE_READABLE_CODES
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES

        mapped = set().union(*DOCUMENT_TYPE_TO_CHECKLIST_CODES.values())
        assert mapped == set(MACHINE_READABLE_CODES)


class TestAReadDocumentAnswersEachRowItIs:
    """Found on 26 Sep: an Infosys course certificate on a Recognition of Prior
    Learning claim was read correctly and left the packet at "0 of 2 files"."""

    @staticmethod
    def read_codes(document_type):
        from src.extraction.pipeline import supplied_document_codes
        from src.extraction.schema import Extraction, ExtractionRoute

        reading = Extraction(
            document_id="doc", route=ExtractionRoute.TEXT_LAYER, document_type=document_type
        )
        return supplied_document_codes([reading])

    def test_a_course_certificate_is_rpl_evidence(self):
        from src.extraction.schema import DocumentType

        category = Category.RECOGNITION_OF_PRIOR_LEARNING
        result = missing_documents(
            category,
            Achievement(category=category),
            supplied_codes=self.read_codes(DocumentType.MOOC_CERTIFICATE),
        )
        assert "PRIOR_LEARNING_EVIDENCE" in {document.code for document in result.read}

    def test_an_exam_application_form_is_registration_proof(self):
        from src.extraction.schema import DocumentType

        category = Category.ATTENDANCE_BENEFIT_10_PERCENT
        result = missing_documents(
            category,
            Achievement(category=category),
            supplied_codes=self.read_codes(DocumentType.APPLICATION_FORM),
        )
        assert "REGISTRATION_PROOF" in {document.code for document in result.read}
