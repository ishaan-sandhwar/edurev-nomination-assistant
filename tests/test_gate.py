"""The eligibility check that stops a nomination before it reaches a reviewer.

Asked for by the supervising faculty on 26 September 2026: Heads of Department were
receiving nominations from students who miss a published bar - a CGPA of 3.5 on a
category that needs 5.0. A nomination that misses one now cannot be saved or sent,
and the student is told which bar, their own figure, and what the bar needs.

What these pin, beyond "a low CGPA is stopped":

* only published bars stop anything, and where the Manual leaves room - an
  internship of outstanding quality, attendance still to be made up by the end of
  term, an organisation the University approved - the student is warned instead;
* a blank figure in the student's own profile stops the nomination (leaving the
  CGPA empty is not a way past the bar), but a claim figure no document gave does not;
* the server refuses the send on its own reading of the sealed draft, whatever the
  browser did, and an empty payload is judged on the standing it carries - none.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from src.api.hardening import bucket_for
from src.api.main import app
from src.eligibility.engine import evaluate_category
from src.eligibility.gate import BARS, check, check_standing, check_stored
from src.eligibility.rules import lowest_revenue_slab
from src.schemas import Achievement, Category, StudentProfile
from src.workflow.store import Store, get_store, set_store
from tests.ready import READY_IDENTITY, ready_to_send
from tests.sealing import student_headers

NOTE = "I completed this in the January 2026 session with the certificate attached."

# The case the faculty described: a CGPA of 3.5, everything else in order.
LOW_CGPA = StudentProfile(
    student_id="anon",
    cgpa=3.5,
    attendance_excluding_bonus=78.0,
    attendance_excluding_bonus_and_duty_leave=72.0,
    year_of_study=3,
    has_indiscipline_record=False,
)
STRONG = StudentProfile(
    student_id="anon",
    cgpa=8.4,
    attendance_excluding_bonus=88.0,
    attendance_excluding_bonus_and_duty_leave=84.0,
    year_of_study=4,
    has_indiscipline_record=False,
)
BLANK = StudentProfile(student_id="anon")


def gate_for(profile: StudentProfile, **claim):
    """The gate for one claim, evaluated the way /api/prepare evaluates it."""
    achievement = Achievement(**claim)
    result = evaluate_category(profile, achievement, achievement.category)
    return check(
        achievement.category, result.requirements, profile, [flag.code for flag in result.flags]
    )


def caution_codes(gate) -> set[str]:
    return {caution.code for caution in gate.cautions}


def codes(gate) -> set[str]:
    return {reason.code for reason in gate.reasons}


class TestTheFacultysCase:
    """A CGPA of 3.5 is stopped where the Manual sets a CGPA bar, and only there."""

    @pytest.mark.parametrize(
        "category,floor",
        [
            (Category.GRADE_UPGRADATION, "5.0"),
            (Category.RECOGNITION_OF_PRIOR_LEARNING, "5.0"),
            (Category.PROJECTS, "6.0"),
            (Category.ATTENDANCE_BENEFIT_10_PERCENT, "7.5"),
        ],
    )
    def test_a_category_with_a_cgpa_bar_is_closed(self, category, floor) -> None:
        gate = check_standing(category, LOW_CGPA)
        assert not gate.can_apply
        assert gate.is_closed
        reason = gate.reasons[0]
        assert reason.code == "CGPA_MIN"
        assert floor in reason.text and "3.50" in reason.text
        assert floor in reason.short and "3.50" in reason.short
        assert reason.where == "profile"

    @pytest.mark.parametrize(
        "category",
        [
            # The Manual: "No minimum CGPA" for Revenue Generation.
            Category.REVENUE_GENERATION,
            # Partial equivalence has no CGPA bar, and it is open on any certificate.
            Category.NPTEL_MOOC,
            Category.COMMUNITY_SERVICE,
            Category.DUTY_LEAVE,
            # Below 6.0 is the committee's call for an outstanding internship.
            Category.INTERNSHIP_BEYOND_CURRICULUM,
        ],
    )
    def test_a_category_without_one_stays_open(self, category) -> None:
        assert check_standing(category, LOW_CGPA).can_apply

    def test_categories_with_no_published_criteria_are_never_closed(self) -> None:
        for category in (
            Category.PENDING_SOCIAL_MEDIA_PRESENCE,
            Category.PENDING_CO_CURRICULAR,
            Category.PENDING_EARN_EXTRA_CREDITS,
            Category.SEMESTER_ABROAD,
        ):
            assert category not in BARS
            assert check_standing(category, BLANK).can_apply


class TestBlankFigures:
    def test_a_blank_cgpa_stops_the_nomination_without_closing_the_category(self) -> None:
        """Blank is not a way past the bar, but it is not a miss either."""
        gate = check_standing(Category.GRADE_UPGRADATION, BLANK)
        assert not gate.can_apply
        assert not gate.is_closed
        assert gate.reasons[0].missing
        assert "Add your CGPA" in gate.reasons[0].text

    def test_a_blank_claim_figure_stops_nothing(self) -> None:
        """A revenue amount no document gave stays 'more information needed'."""
        gate = gate_for(STRONG, category=Category.REVENUE_GENERATION)
        assert gate.can_apply

    def test_the_attendance_benefit_asks_for_each_blank_it_reads(self) -> None:
        gate = check_standing(Category.ATTENDANCE_BENEFIT_10_PERCENT, BLANK)
        assert codes(gate) == {"CGPA_MIN", "SENIOR_YEAR_ONLY", "NO_INDISCIPLINE"}
        assert all(reason.missing and reason.where == "profile" for reason in gate.reasons)


class TestWhereTheManualLeavesRoom:
    def test_an_internship_below_six_is_a_caution_not_a_stop(self) -> None:
        gate = gate_for(
            StudentProfile(student_id="anon", cgpa=5.5),
            category=Category.INTERNSHIP_BEYOND_CURRICULUM,
        )
        assert gate.can_apply
        assert "outstanding quality" in gate.cautions[0].text

    def test_attendance_for_the_ten_percent_benefit_can_still_rise(self) -> None:
        profile = StudentProfile(
            student_id="anon",
            cgpa=8.0,
            attendance_excluding_bonus=60.0,
            year_of_study=4,
            has_indiscipline_record=False,
        )
        gate = gate_for(profile, category=Category.ATTENDANCE_BENEFIT_10_PERCENT)
        assert gate.can_apply
        assert "end of the term" in gate.cautions[0].text
        assert "60.0%" in gate.cautions[0].text

    def test_revenue_below_sixty_percent_keeps_its_other_benefits(self) -> None:
        profile = StudentProfile(student_id="anon", attendance_excluding_bonus_and_duty_leave=50.0)
        gate = gate_for(
            profile,
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=30_000,
            is_family_business_income=False,
            end_term_exam_appeared=True,
        )
        assert gate.can_apply
        assert "still open" in gate.cautions[0].text

    def test_an_organisation_without_80g_may_be_university_approved(self) -> None:
        gate = gate_for(
            STRONG,
            category=Category.COMMUNITY_SERVICE,
            community_service_hours=90,
            organization_has_80g_registration=False,
            has_geotagged_evidence=True,
        )
        assert gate.can_apply
        assert "University has recognised" in gate.cautions[0].text

    def test_more_than_three_days_is_a_cap_not_a_bar(self) -> None:
        gate = gate_for(
            STRONG,
            category=Category.DUTY_LEAVE,
            is_competitive_exam=True,
            duty_leave_days_requested=5,
        )
        assert gate.can_apply
        assert "At most 3 days" in gate.cautions[0].text


class TestPublishedBars:
    def test_complete_equivalence_needs_seven_and_partial_is_offered(self) -> None:
        profile = StudentProfile(student_id="anon", cgpa=6.5)
        full = gate_for(profile, category=Category.NPTEL_MOOC, seeks_full_course_equivalence=True)
        assert not full.can_apply
        assert "Partial equivalence" in full.reasons[0].text
        partial = gate_for(profile, category=Category.NPTEL_MOOC)
        assert partial.can_apply

    def test_duty_leave_stops_on_attendance_and_conduct(self) -> None:
        profile = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus_and_duty_leave=55.0,
            year_of_study=3,
            has_indiscipline_record=True,
        )
        gate = gate_for(profile, category=Category.DUTY_LEAVE)
        assert codes(gate) == {"ATTENDANCE_FLOOR", "NO_INDISCIPLINE"}
        assert "55.0%" in next(r.text for r in gate.reasons if r.code == "ATTENDANCE_FLOOR")

    def test_a_first_year_student_is_stopped_for_an_exam_only(self) -> None:
        first_year = StudentProfile(
            student_id="anon",
            attendance_excluding_bonus_and_duty_leave=80.0,
            year_of_study=1,
            has_indiscipline_record=False,
        )
        exam = gate_for(first_year, category=Category.DUTY_LEAVE, is_competitive_exam=True)
        assert codes(exam) == {"NOT_FIRST_YEAR"}
        event = gate_for(first_year, category=Category.DUTY_LEAVE, is_competitive_exam=False)
        assert event.can_apply

    def test_duty_leave_inside_a_project_can_be_dropped_to_apply(self) -> None:
        profile = StudentProfile(
            student_id="anon", cgpa=7.0, attendance_excluding_bonus_and_duty_leave=58.0
        )
        asked = gate_for(profile, category=Category.PROJECTS, seeks_duty_leave=True)
        assert codes(asked) == {"ATTENDANCE_FLOOR_DUTY_LEAVE"}
        assert "Answer No to duty leave" in asked.reasons[0].text
        assert gate_for(profile, category=Category.PROJECTS).can_apply

    def test_family_business_revenue_is_the_one_revenue_bar(self) -> None:
        """Manual p.5: of the five eligibility items only this one is readable here."""
        family = gate_for(
            STRONG,
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=60_000,
            is_family_business_income=True,
        )
        assert codes(family) == {"INCOME_NOT_FAMILY_BUSINESS"}

    def test_revenue_under_the_lowest_slab_is_a_caution(self) -> None:
        """The slabs are read on verified revenue, proven after an ongoing venture registers."""
        small = gate_for(STRONG, category=Category.REVENUE_GENERATION, revenue_amount_inr=3_000)
        assert small.can_apply
        caution = next(item for item in small.cautions if item.code == "REVENUE_SLAB")
        assert "Rs 5,000" in caution.text and "Rs 3,000" in caution.text

    def test_the_end_term_exam_is_an_obligation_not_a_bar(self) -> None:
        """Manual p.5, important note 1: 'irrespective of the benefit claimed'."""
        no_exam = gate_for(
            STRONG,
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=60_000,
            end_term_exam_appeared=False,
        )
        assert no_exam.can_apply
        assert "END_TERM_EXAM_APPEARED" in caution_codes(no_exam)

    def test_revenue_grade_upgradation_below_five_is_left_to_the_committee(self) -> None:
        """Revenue: no minimum CGPA. Its Grade Upgradation: 'as per' a sheet that asks 5.0."""
        gate = gate_for(
            StudentProfile(student_id="anon", cgpa=3.5),
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=30_000,
        )
        assert gate.can_apply
        assert "REVENUE_GRADE_UP_CGPA_UNSTATED" in caution_codes(gate)
        small = gate_for(
            StudentProfile(student_id="anon", cgpa=3.5),
            category=Category.REVENUE_GENERATION,
            revenue_amount_inr=12_000,
        )
        assert "REVENUE_GRADE_UP_CGPA_UNSTATED" not in caution_codes(small)

    def test_a_first_year_student_has_a_cgpa_free_route_to_a_cpe_course(self) -> None:
        """Manual p.19, additional eligibility for CPE courses (PES, PEL, PEV, PEA)."""
        first_year = StudentProfile(student_id="anon", cgpa=3.5, year_of_study=1)
        cpe = gate_for(
            first_year,
            category=Category.RECOGNITION_OF_PRIOR_LEARNING,
            claimed_course_code="PES318",
        )
        assert cpe.can_apply
        assert "80%" in next(item.text for item in cpe.cautions if item.code == "CGPA_MIN")
        other = gate_for(
            first_year,
            category=Category.RECOGNITION_OF_PRIOR_LEARNING,
            claimed_course_code="CSE310",
        )
        assert codes(other) == {"CGPA_MIN"}
        later = gate_for(
            StudentProfile(student_id="anon", cgpa=3.5, year_of_study=2),
            category=Category.RECOGNITION_OF_PRIOR_LEARNING,
            claimed_course_code="PES318",
        )
        assert codes(later) == {"CGPA_MIN"}

    def test_the_rpl_tile_stays_open_for_a_first_year_student(self) -> None:
        """No course is chosen on the tile, and a CPE course may still be claimed."""
        gate = check_standing(
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            StudentProfile(student_id="anon", cgpa=3.5, year_of_study=1),
        )
        assert gate.can_apply and not gate.is_closed
        assert any("CPE" in caution.text for caution in gate.cautions)

    def test_hackathon_participation_is_a_caution(self) -> None:
        """Manual p.24: no Grade Upgradation for participation - said, not stopped."""
        gate = gate_for(
            STRONG,
            category=Category.GRADE_UPGRADATION,
            grade_up_route="hackathon",
            grade_up_level="participated",
        )
        assert gate.can_apply
        assert "COMPETITION_PARTICIPATION_ONLY" in caution_codes(gate)

    def test_community_service_below_eighty_hours(self) -> None:
        gate = gate_for(STRONG, category=Category.COMMUNITY_SERVICE, community_service_hours=60)
        assert codes(gate) == {"MIN_SERVICE_HOURS"}
        assert "60 hours" in gate.reasons[0].text

    def test_placement_services_routes_are_applied_for_in_ums(self) -> None:
        """Manual p.25, rows 7-9 - stopped here with the way on, as decided 26 September."""
        for route in ("recruitment_exam", "full_term_internship", "industry_assessment"):
            gate = gate_for(STRONG, category=Category.GRADE_UPGRADATION, grade_up_route=route)
            assert codes(gate) == {"HANDLED_BY_PLACEMENT_SERVICES"}, route
            assert "Placement Services" in gate.reasons[0].text

    def test_grade_upgradation_after_the_final_mark_sheet(self) -> None:
        gate = gate_for(
            STRONG, category=Category.GRADE_UPGRADATION, final_marksheet_issued=True
        )
        assert codes(gate) == {"CLAIM_BEFORE_MARKSHEET"}

    def test_the_rpl_limits(self) -> None:
        used = StudentProfile(student_id="anon", cgpa=7.0, rpl_applications_this_term=2)
        assert "RPL_APPLICATION_CAP" in codes(
            gate_for(used, category=Category.RECOGNITION_OF_PRIOR_LEARNING)
        )
        late = gate_for(
            STRONG,
            category=Category.RECOGNITION_OF_PRIOR_LEARNING,
            term_start_date=date(2026, 1, 5),
            claim_date=date(2026, 3, 1),
        )
        assert codes(late) == {"RPL_APPLICATION_WINDOW"}
        assert "19 January 2026" in late.reasons[0].text


class TestFixesTheGateDependsOn:
    def test_revenue_starts_at_the_smallest_slab(self) -> None:
        """REVENUE_SLABS is printed largest first; row 0 is not where it starts."""
        floor, _, _ = lowest_revenue_slab()
        assert floor == 5_000
        result = evaluate_category(
            STRONG,
            Achievement(category=Category.REVENUE_GENERATION, revenue_amount_inr=3_000),
            Category.REVENUE_GENERATION,
        )
        slab = next(item for item in result.requirements if item.code == "REVENUE_SLAB")
        assert slab.threshold == "Rs 5,000"
        assert "1,25,001" not in slab.detail and "125,001" not in slab.detail

    def test_a_three_year_programme_opens_in_the_final_year_only(self) -> None:
        """criteria.md §10: pre-final or final year only beyond three years."""
        second = StudentProfile(
            student_id="anon",
            cgpa=8.0,
            year_of_study=2,
            programme_duration_years=3,
            has_indiscipline_record=False,
        )
        gate = check_standing(Category.ATTENDANCE_BENEFIT_10_PERCENT, second)
        assert codes(gate) == {"SENIOR_YEAR_ONLY"}
        assert "year 3 of a 3-year" in gate.reasons[0].text
        final = StudentProfile(
            student_id="anon",
            cgpa=8.0,
            year_of_study=3,
            programme_duration_years=4,
            has_indiscipline_record=False,
        )
        assert check_standing(Category.ATTENDANCE_BENEFIT_10_PERCENT, final).can_apply


class TestWording:
    """Rules 2 and 8 still hold where the student is stopped."""

    FORBIDDEN = (
        "fake",
        "fraud",
        "forged",
        "rejected",
        "denied",
        "not worth",
        "ineligible",
        "approv",
        "anon",
    )

    def _every_sentence(self) -> list[str]:
        profiles = [
            LOW_CGPA,
            BLANK,
            StudentProfile(
                student_id="anon",
                cgpa=4.0,
                attendance_excluding_bonus=40.0,
                attendance_excluding_bonus_and_duty_leave=35.0,
                year_of_study=1,
                has_indiscipline_record=True,
                rpl_applications_this_term=2,
            ),
        ]
        claims = [
            {"revenue_amount_inr": 100, "is_family_business_income": True,
             "end_term_exam_appeared": False},
            {"community_service_hours": 10, "organization_has_80g_registration": False,
             "has_geotagged_evidence": False},
            {"is_competitive_exam": True, "duty_leave_days_requested": 10},
            {"seeks_full_course_equivalence": True, "seeks_duty_leave": True},
            {"final_marksheet_issued": True, "term_start_date": date(2026, 1, 1),
             "claim_date": date(2026, 6, 1)},
        ]
        sentences: list[str] = []
        for profile in profiles:
            for category in BARS:
                for claim in claims:
                    gate = gate_for(profile, category=category, **claim)
                    for reason in (*gate.reasons, *gate.cautions):
                        sentences.extend([reason.text, reason.short])
        return sentences

    def test_no_sentence_judges_a_document_or_a_person(self) -> None:
        offences = [
            (word, text)
            for text in self._every_sentence()
            for word in self.FORBIDDEN
            if word in text.lower()
        ]
        assert not offences, offences[:5]

    def test_every_tile_line_fits_a_tile(self) -> None:
        for category in BARS:
            for profile in (LOW_CGPA, BLANK):
                for reason in check_standing(category, profile).reasons:
                    assert reason.short and len(reason.short) <= 64, reason.short


class TestStoredDrafts:
    def test_an_empty_payload_is_judged_on_no_standing(self) -> None:
        gate = check_stored("grade_upgradation", {})
        assert not gate.can_apply
        assert gate.reasons[0].missing

    def test_an_unknown_category_is_left_to_the_routes_that_know_it(self) -> None:
        assert check_stored("no_such_category", {}).can_apply

    def test_a_standing_value_of_the_wrong_type_counts_as_blank(self) -> None:
        gate = check_stored("grade_upgradation", {"standing": {"cgpa": "9.9"}})
        assert gate.reasons[0].missing


# --------------------------------------------------------------------------
# Over HTTP
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def own_database(tmp_path):
    previous = get_store()
    store = Store(tmp_path / "gate.sqlite")
    set_store(store)
    yield store
    store.close()
    set_store(previous)


def prepared(client: TestClient, headers: dict[str, str], cgpa: float | None) -> dict:
    """A real /api/prepare for Grade Upgradation, sealed for this student."""
    profile = {"year_of_study": 3, "has_indiscipline_record": False}
    if cgpa is not None:
        profile["cgpa"] = cgpa
    response = client.post(
        "/api/prepare",
        headers=headers,
        json={
            "profile": profile,
            "achievement": {"category": "grade_upgradation", "title": "Hackathon win"},
            "include_mapping": False,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def saved(client: TestClient, headers: dict[str, str], payload: dict) -> str:
    response = client.post(
        "/api/nominations",
        headers=headers,
        json={
            "category": "grade_upgradation",
            "title": "Hackathon win",
            "payload": payload,
            "student_note": NOTE,
            "student_note_english": NOTE,
            "note_confirmed": True,
            "identity": READY_IDENTITY,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def submit(client: TestClient, headers: dict[str, str], nomination: str):
    ready_to_send(client, headers, nomination)
    return client.post(
        f"/api/nominations/{nomination}/actions",
        headers=headers,
        json={"action": "submit", "reason": "", "confirm": True},
    )


class TestOverHttp:
    def test_prepare_carries_the_gate(self, client: TestClient) -> None:
        headers = student_headers(client, "anon-gate-1")
        body = prepared(client, headers, 3.5)
        assert body["gate"]["can_apply"] is False
        assert body["gate"]["is_closed"] is True
        assert "5.0" in body["gate"]["reasons"][0]["text"]

    def test_open_categories_reads_the_standing(self, client: TestClient) -> None:
        headers = student_headers(client, "anon-gate-2")
        response = client.post("/api/categories/open", headers=headers, json={"cgpa": 3.5})
        assert response.status_code == 200, response.text
        categories = response.json()["categories"]
        assert categories["grade_upgradation"]["is_closed"] is True
        assert categories["revenue_generation"]["can_apply"] is True
        assert categories["pending_co_curricular"]["can_apply"] is True

    def test_open_categories_is_for_students_only(self, client: TestClient) -> None:
        assert client.post("/api/categories/open", json={}).status_code == 401
        committee = client.post(
            "/api/session", json={"role": "committee", "subject_id": "hod-gate"}
        )
        headers = {"X-Session-Token": committee.json()["token"]}
        assert client.post("/api/categories/open", headers=headers, json={}).status_code == 403

    def test_open_categories_refuses_a_figure_off_the_scale(self, client: TestClient) -> None:
        headers = student_headers(client, "anon-gate-3")
        response = client.post("/api/categories/open", headers=headers, json={"cgpa": 44})
        assert response.status_code == 422

    def test_open_categories_draws_on_the_prepare_bucket(self) -> None:
        assert bucket_for("POST", "/api/categories/open").name == "prepare"

    def test_a_draft_below_the_bar_is_not_sent(self, client: TestClient, own_database) -> None:
        headers = student_headers(client, "anon-gate-4")
        nomination = saved(client, headers, prepared(client, headers, 3.5))
        refused = submit(client, headers, nomination)
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["needs"] == "eligibility"
        assert "3.50" in detail["reasons"][0]["text"]
        assert own_database.get(nomination).stage.value == "draft"

    def test_a_draft_that_clears_the_bar_is_sent(self, client: TestClient, own_database) -> None:
        headers = student_headers(client, "anon-gate-5")
        nomination = saved(client, headers, prepared(client, headers, 7.0))
        sent = submit(client, headers, nomination)
        assert sent.status_code == 200, sent.text
        assert sent.json()["stage"] == "committee_review"

    def test_an_empty_payload_is_not_a_way_past_the_bar(
        self, client: TestClient, own_database
    ) -> None:
        headers = student_headers(client, "anon-gate-6")
        nomination = saved(client, headers, {})
        refused = submit(client, headers, nomination)
        assert refused.status_code == 409
        assert refused.json()["detail"]["reasons"][0]["missing"] is True
