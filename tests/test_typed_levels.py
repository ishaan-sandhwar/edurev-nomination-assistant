"""A level, or a whole achievement, typed in where the University's table has none.

Asked for on 7 October 2026: a datathon certificate for "Best Pipeline Position" is
no row of the Grade Upgradation table. The student types it, the Committee decides,
and the decision teaches the portal - behind two guards, so that what one student
typed is never shown to another and is never a published benefit.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.models import AchievementIn
from src.eligibility.gate import TYPED_LEVEL, check
from src.eligibility.matrices import (
    MAX_TYPED_CHARS,
    GradeUpCategory,
    clean_typed,
    grade_up_benefit,
    typed_grade_up,
)
from src.eligibility.rules import rule_grade_upgradation
from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.learning.typed_levels import MIN_STUDENTS_TO_OFFER, get_typed_levels, level_key
from src.research.engine import research, route_and_level
from src.schemas import Achievement, Category, StudentProfile
from src.workflow.identity import StudentIdentity
from src.workflow.models import Action, Role
from src.workflow.store import get_store

DATATHON_PAGE = (
    "certificate of achievement this certificate is proudly presented to a student "
    "for securing best pipeline position in the agentiq datathon"
)
STANDING = StudentProfile(student_id="anon-typed", cgpa=8.2, attendance_excluding_bonus=90)


@pytest.fixture(autouse=True)
def no_earlier_words():
    """Each test starts with nothing learned; the session shares one database."""
    with get_store().connection() as connection:
        get_typed_levels()
        connection.execute("DELETE FROM typed_levels")
    yield


def claim(route: str, level: str) -> Achievement:
    return Achievement(
        category=Category.GRADE_UPGRADATION,
        title="AgentIQ Datathon",
        grade_up_route=route,
        grade_up_level=level,
        final_marksheet_issued=False,
    )


class TestTheTableIsNotGuessedFromAStrayLetter:
    def test_one_letter_does_not_find_the_top_row(self) -> None:
        # Before levels could be typed, "i" would have matched "Tier-I, 1st position".
        row, flags = grade_up_benefit(GradeUpCategory.HACKATHON, "i")
        assert row is None
        assert "GRADE_UP_LEVEL_NOT_IN_TABLE" in {flag.code for flag in flags}

    def test_words_in_several_rows_find_none_of_them(self) -> None:
        row, _ = grade_up_benefit(GradeUpCategory.HACKATHON, "1st position")
        assert row is None

    def test_a_printed_level_still_finds_its_row_in_any_case(self) -> None:
        row, _ = grade_up_benefit(GradeUpCategory.HACKATHON, "  TIER-II,   2nd position ")
        assert row is not None and row.level == "Tier-II, 2nd position"


class TestATypedLevel:
    def test_a_special_award_is_the_committees_call_not_participation(self) -> None:
        row, flags = grade_up_benefit(GradeUpCategory.HACKATHON, "Best Pipeline Position")
        codes = {flag.code for flag in flags}
        assert row is None
        assert codes == {"GRADE_UP_LEVEL_NOT_IN_TABLE"}

    def test_taking_part_is_still_read_as_taking_part(self) -> None:
        _, flags = grade_up_benefit(GradeUpCategory.HACKATHON, "Participated in the finals")
        assert {flag.code for flag in flags} == {"COMPETITION_PARTICIPATION_ONLY"}

    def test_the_rule_names_the_words_and_says_the_committee_decides(self) -> None:
        _, benefits, advisories, flags = rule_grade_upgradation(
            STANDING, claim("hackathon", "Best Pipeline Position")
        )
        assert benefits == ["Grade upgradation in a mapped course"]
        assert '"Best Pipeline Position"' in advisories[0]
        assert "Committee decides" in advisories[0]
        assert "GRADE_UP_LEVEL_NOT_IN_TABLE" in {flag.code for flag in flags}

    def test_it_warns_and_never_stops_the_send(self) -> None:
        requirements, _, _, flags = rule_grade_upgradation(
            STANDING, claim("hackathon", "Best Pipeline Position")
        )
        gate = check(
            Category.GRADE_UPGRADATION, requirements, STANDING, [flag.code for flag in flags]
        )
        assert gate.can_apply
        assert TYPED_LEVEL in {reason.code for reason in gate.cautions}

    def test_no_word_of_it_refuses(self) -> None:
        _, _, advisories, flags = rule_grade_upgradation(
            STANDING, claim("hackathon", "Best Pipeline Position")
        )
        said = " ".join([*advisories, *(flag.message for flag in flags)]).lower()
        for word in ("not eligible", "do not apply", "rejected", "earns nothing"):
            assert word not in said


class TestAnAchievementNoneOfTheNineFits:
    def test_it_is_described_and_left_to_the_committee(self) -> None:
        _, benefits, advisories, flags = rule_grade_upgradation(
            STANDING, claim("other", "Maintainer of an open-source library")
        )
        assert benefits == ["Grade upgradation in a mapped course"]
        assert '"Maintainer of an open-source library"' in advisories[0]
        assert {flag.code for flag in flags} == {"GRADE_UP_ACHIEVEMENT_NOT_IN_TABLE"}

    def test_it_is_not_reported_as_an_unknown_route(self) -> None:
        _, _, _, flags = rule_grade_upgradation(STANDING, claim("other", "Anything"))
        assert "GRADE_UP_ROUTE_UNRECOGNISED" not in {flag.code for flag in flags}


class TestWhatIsKept:
    def test_typing_is_cleaned_at_the_door(self) -> None:
        typed = AchievementIn(
            category=Category.GRADE_UPGRADATION,
            grade_up_route="hackathon",
            grade_up_level="  Best\tPipeline\u0000 Position\n",
        )
        assert typed.grade_up_level == "Best Pipeline Position"

    def test_typing_is_capped(self) -> None:
        assert len(clean_typed("x" * 120)) == MAX_TYPED_CHARS

    def test_only_typed_words_are_carried_for_learning(self) -> None:
        assert typed_grade_up("hackathon", "Tier-I, 1st position") is None
        assert typed_grade_up("hackathon", "") is None
        assert typed_grade_up("not-a-route", "Best Pipeline Position") is None
        assert typed_grade_up("hackathon", "Best Pipeline Position") == {
            "route": "hackathon",
            "level": "Best Pipeline Position",
        }
        assert typed_grade_up("other", "Open-source maintainer") == {
            "route": "other",
            "level": "Open-source maintainer",
        }


def decide(student: str, level: str, *, accept: bool, route: str = "hackathon") -> str:
    """One Grade Upgradation nomination with a typed level, taken to a decision."""
    store = get_store()
    record = store.create(
        student_id=student,
        category="grade_upgradation",
        title="AgentIQ Datathon",
        payload={"typed_grade_up": typed_grade_up(route, level)},
        identity=StudentIdentity(full_name="Test Student", registration_number="12400000"),
    )
    store.apply(record.id, Role.STUDENT, student, Action.SUBMIT)
    store.set_route(record.id, "assigned", "hod-typed", {})
    if accept:
        store.apply(record.id, Role.COMMITTEE, "hod-typed", Action.APPROVE)
        store.apply(record.id, Role.INCHARGE, "incharge-typed", Action.APPROVE)
    else:
        store.apply(record.id, Role.COMMITTEE, "hod-typed", Action.REJECT, reason="Not this term.")
    return record.id


class TestTheDecisionTeaches:
    def test_a_decision_keeps_the_words_with_it(self) -> None:
        decide("anon-one", "Best Pipeline Position", accept=True)
        rows = (
            get_store()
            .connection()
            .execute("SELECT route, level, outcome FROM typed_levels")
            .fetchall()
        )
        assert [tuple(row) for row in rows] == [("hackathon", "Best Pipeline Position", "accepted")]

    def test_one_students_words_are_not_offered_to_everyone(self) -> None:
        decide("anon-one", "Best Pipeline Position", accept=True)
        assert get_typed_levels().offered("hackathon") == []

    def test_words_two_students_used_and_the_committee_accepted_are_offered(self) -> None:
        decide("anon-one", "Best Pipeline Position", accept=True)
        decide("anon-two", "best pipeline position", accept=False)
        offered = get_typed_levels().offered("hackathon")
        assert MIN_STUDENTS_TO_OFFER == 2
        assert [item.level for item in offered] == ["Best Pipeline Position"]

    def test_words_the_committee_never_accepted_are_never_offered(self) -> None:
        decide("anon-one", "Most Creative Team", accept=False)
        decide("anon-two", "Most Creative Team", accept=False)
        assert get_typed_levels().offered("hackathon") == []

    def test_the_next_page_that_prints_accepted_words_has_its_level_filled(self) -> None:
        decide("anon-one", "Best Pipeline Position", accept=True)
        route, level = route_and_level(DocumentType.MOOC_CERTIFICATE, DATATHON_PAGE)
        assert (route, level) == ("hackathon", "Best Pipeline Position")

    def test_a_page_that_does_not_print_them_is_left_to_the_student(self) -> None:
        decide("anon-one", "Best Pipeline Position", accept=True)
        route, level = route_and_level(
            DocumentType.MOOC_CERTIFICATE, "certificate for the agentiq datathon"
        )
        assert (route, level) == ("hackathon", "")

    def test_a_single_word_is_too_common_to_read_off_a_page(self) -> None:
        decide("anon-one", "Winner", accept=True)
        route, level = route_and_level(
            DocumentType.MOOC_CERTIFICATE, "winner of the agentiq datathon"
        )
        assert level == ""

    def test_words_are_compared_without_case_or_punctuation(self) -> None:
        assert level_key("Best-Pipeline  POSITION!") == "best pipeline position"


class TestTheLearnedListIsForSignedInStudents:
    def test_it_is_refused_without_a_session(self) -> None:
        response = TestClient(app).get("/api/grade-upgradation/learned")
        assert response.status_code in (401, 403)


# ------------------------------------------------- a competition's certificate
# Found while building the above: the datathon certificate opened the form on
# Recognition of Prior Learning, so the Grade Upgradation panel kept saying "upload a
# document" under the one just uploaded.

DATATHON_TEXT = (
    "Certificate of Achievement This Certificate is Proudly Presented to Test Student "
    "for securing Best Pipeline Position in the AgentIQ DATATHON In recognition of "
    "their contribution, collaboration, creativity, and problem-solving in the competition."
)


def competition_certificate() -> Extraction:
    """The datathon certificate as Stage A reads it: a certificate, nothing placed."""
    return Extraction(
        document_id="0123456789ab",
        route=ExtractionRoute.OCR,
        document_type=DocumentType.MOOC_CERTIFICATE,
        fields=merge_fields(empty_fields(), {}),
    )


def researched(text: str):
    """Research one page with no learned issuers and no lookup."""
    return research(
        competition_certificate(), text, learned=lambda key: None, begin=lambda request: False
    )


class TestACompetitionResult:
    def test_it_opens_on_grade_upgradation_as_a_competition(self) -> None:
        finding = researched(DATATHON_TEXT)
        assert finding.pick is not None
        assert finding.pick.category is Category.GRADE_UPGRADATION
        assert finding.pick.grade_up_route == "hackathon"
        assert finding.pick.grade_up_level == ""
        assert finding.kind_label == "Certificate from a competition"

    def test_projects_stays_open_below_it(self) -> None:
        order = [item.category for item in researched(DATATHON_TEXT).ranking.suggestions]
        assert order[:2] == [Category.GRADE_UPGRADATION, Category.PROJECTS]

    def test_it_asks_for_the_level_and_offers_typing_it(self) -> None:
        raises = researched(DATATHON_TEXT).raises
        assert any("typed in" in line for line in raises)

    def test_a_level_the_committee_accepted_is_read_off_it(self) -> None:
        decide("anon-one", "Best Pipeline Position", accept=True)
        finding = researched(DATATHON_TEXT)
        assert finding.pick is not None
        assert finding.pick.grade_up_level == "Best Pipeline Position"

    def test_taking_part_in_one_is_still_participation(self) -> None:
        finding = researched("Certificate of Participation in the AgentIQ DATATHON")
        assert finding.pick is None

    def test_what_the_page_says_is_shown_once_it_is_read(self) -> None:
        """The panel said "Certificate from a competition" and nothing else (8 October 2026)."""
        read = Extraction(
            document_id="0123456789ab",
            route=ExtractionRoute.TEXT_LAYER,
            document_type=DocumentType.MOOC_CERTIFICATE,
            fields=merge_fields(
                empty_fields(),
                {
                    "role": ("Best Pipeline Position in the AgentIQ DATATHON", 0.78, "model"),
                    "organization": ("Example Analytics", 0.78, "model"),
                    "end_date": ("24 Sep 2026", 0.78, "model"),
                },
            ),
        )
        finding = research(
            read, DATATHON_TEXT, learned=lambda key: None, begin=lambda request: False
        )
        shown = {fact.label: fact.value for fact in finding.facts}
        assert shown["What it is"] == "Certificate from a competition"
        assert shown["For"] == "Best Pipeline Position in the AgentIQ DATATHON"
        assert shown["Issuer"] == "Example Analytics"
        assert shown["Date"] == "24 Sep 2026"

    def test_a_certificate_of_taking_part_shows_its_issuer_and_date_too(self) -> None:
        read = Extraction(
            document_id="0123456789ab",
            route=ExtractionRoute.TEXT_LAYER,
            document_type=DocumentType.MOOC_CERTIFICATE,
            fields=merge_fields(
                empty_fields(),
                {
                    "role": ("Participation in Example Hackathon", 0.8, "rules"),
                    "organization": ("Example Corp", 0.78, "model"),
                    "end_date": ("9 August 2026", 0.78, "model"),
                },
            ),
        )
        finding = research(
            read,
            "Certificate of Participation in the Example Hackathon",
            learned=lambda key: None,
            begin=lambda request: False,
        )
        shown = {fact.label: fact.value for fact in finding.facts}
        assert shown["For"] == "Participation in Example Hackathon"
        assert shown["Issuer"] == "Example Corp"
        assert shown["Date"] == "9 August 2026"

    def test_a_course_certificate_still_carries_its_grade_up_reading(self) -> None:
        finding = researched("Certificate of completion for Programming Using C++")
        assert finding.grade_up_route == "certification"
