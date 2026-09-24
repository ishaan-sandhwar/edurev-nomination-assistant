"""The five UMS items, compared rather than asked about.

The tests that matter here are the ones about what the comparison refuses to say.
A match that appears where no record exists is worth more than every tick this
saves, so that case is tested first and from both sides.
"""

from __future__ import annotations

from src.workflow import identity
from src.workflow.identity import StudentIdentity
from src.workflow.record_match import (
    MatchOutcome,
    match_against_record,
    summary,
    to_json,
)

RECORD = identity.example_for("anon-0417")
RECORD_STANDING = identity.example_standing_for("anon-0417")

STATED = StudentIdentity(
    full_name="Ishaan Sandhwar",
    registration_number="12416912",
    programme="B.Tech CSE (AI & ML)",
    school="School of Computer Science and Engineering",
)
STATED_STANDING = {
    "cgpa": 7.6,
    "attendance_excluding_bonus": 78.0,
    "attendance_excluding_bonus_and_duty_leave": 72.0,
}


def outcomes(matches) -> dict[str, MatchOutcome]:
    """Field to outcome, which is what every test below actually asserts on."""
    return {item.field: item.outcome for item in matches}


# --------------------------------------------------------------- no record


def test_no_record_reports_no_record_on_every_field() -> None:
    """The production path today. Nothing is claimed about an unchecked field."""
    matches = match_against_record(
        STATED, STATED_STANDING, StudentIdentity(), {}
    )
    assert set(outcomes(matches).values()) == {MatchOutcome.NO_RECORD}
    assert summary(matches)["no_record_available"] is True
    assert summary(matches)["matched"] == 0


def test_no_record_still_asks_a_person_to_look() -> None:
    """Every field falls back to the manual check rather than disappearing."""
    matches = match_against_record(STATED, STATED_STANDING, StudentIdentity(), {})
    assert all(item.outcome.needs_a_person for item in matches)


# ----------------------------------------------------------------- matching


def test_every_field_matches_when_the_student_typed_the_record() -> None:
    matches = match_against_record(STATED, STATED_STANDING, RECORD, RECORD_STANDING)
    assert set(outcomes(matches).values()) == {MatchOutcome.MATCHED}
    assert summary(matches) == {
        "matched": 5,
        "total": 5,
        "needs_a_person": [],
        "no_record_available": False,
    }


def test_a_name_written_another_way_is_not_a_difference() -> None:
    """The panel is useless the moment it reports one name as two people."""
    for written in ("SANDHWAR ISHAAN", "I. Sandhwar", "Dr. Ishaan Sandhwar", "ishaan  sandhwar"):
        stated = StudentIdentity(
            full_name=written,
            registration_number=STATED.registration_number,
            programme=STATED.programme,
            school=STATED.school,
        )
        matches = match_against_record(stated, STATED_STANDING, RECORD, RECORD_STANDING)
        assert outcomes(matches)["full_name"] is MatchOutcome.MATCHED, written


def test_a_different_person_is_reported_as_a_difference() -> None:
    stated = StudentIdentity(
        full_name="Rahul Verma",
        registration_number=STATED.registration_number,
        programme=STATED.programme,
        school=STATED.school,
    )
    matches = match_against_record(stated, STATED_STANDING, RECORD, RECORD_STANDING)
    name = next(item for item in matches if item.field == "full_name")
    assert name.outcome is MatchOutcome.DIFFERS
    # Rule 8: the finding is about two values, and the wording never suggests
    # anything about the student.
    assert "forg" not in name.note.lower()
    assert "fake" not in name.note.lower()
    assert name.stated == "Rahul Verma"
    assert name.on_record == "Ishaan Sandhwar"


def test_a_figure_within_the_rounding_tolerance_matches() -> None:
    standing = {**STATED_STANDING, "cgpa": 7.604}
    matches = match_against_record(STATED, standing, RECORD, RECORD_STANDING)
    assert outcomes(matches)["cgpa"] is MatchOutcome.MATCHED


def test_a_stale_figure_is_reported_with_both_values() -> None:
    standing = {**STATED_STANDING, "cgpa": 7.2}
    matches = match_against_record(STATED, standing, RECORD, RECORD_STANDING)
    cgpa = next(item for item in matches if item.field == "cgpa")
    assert cgpa.outcome is MatchOutcome.DIFFERS
    assert cgpa.stated == "7.2"
    assert cgpa.on_record == "7.6"


def test_both_attendance_bases_have_to_agree() -> None:
    """criteria.md states two exclusion bases and they are not interchangeable."""
    standing = {**STATED_STANDING, "attendance_excluding_bonus_and_duty_leave": 61.0}
    matches = match_against_record(STATED, standing, RECORD, RECORD_STANDING)
    assert outcomes(matches)["attendance"] is MatchOutcome.DIFFERS


# ------------------------------------------------------------- not stated


def test_a_blank_field_is_not_a_mismatch() -> None:
    """A blank reports as "more information needed" everywhere else too."""
    matches = match_against_record(STATED, {}, RECORD, RECORD_STANDING)
    assert outcomes(matches)["cgpa"] is MatchOutcome.NOT_STATED
    assert outcomes(matches)["attendance"] is MatchOutcome.NOT_STATED
    # And it does not put the field in front of a reviewer as something wrong.
    assert "cgpa" not in summary(matches)["needs_a_person"]


def test_a_non_numeric_figure_does_not_raise() -> None:
    """Payloads arrive as JSON and a figure can reach this as a string or junk."""
    matches = match_against_record(
        STATED, {"cgpa": "not a number"}, RECORD, RECORD_STANDING
    )
    assert outcomes(matches)["cgpa"] is MatchOutcome.NOT_STATED


def test_a_standing_that_is_not_a_mapping_is_survived() -> None:
    matches = match_against_record(STATED, None, RECORD, RECORD_STANDING)  # type: ignore[arg-type]
    assert outcomes(matches)["cgpa"] is MatchOutcome.NOT_STATED


# ------------------------------------------------------------------- json


def test_json_carries_the_source_note_and_never_a_verdict() -> None:
    payload = to_json(match_against_record(STATED, STATED_STANDING, RECORD, RECORD_STANDING))
    assert len(payload["fields"]) == 5
    assert payload["summary"]["matched"] == 5
    # The note says what the comparison rests on, and says what this system does
    # not do (design rules §2, rules 4 and 5).
    assert "never signs in to UMS" in payload["source_note"]
    # Nothing in the serialised form asserts an approval.
    assert "approved" not in str(payload).lower()


def test_json_names_the_demo_record_until_the_seam_reads_ums() -> None:
    """A fixture comparison says so: a badge built on it must not read as UMS."""
    payload = to_json(match_against_record(STATED, STATED_STANDING, RECORD, RECORD_STANDING))
    assert payload["record_source"] == identity.RECORD_SOURCE_DEMO
    assert "sample record" in payload["source_note"]
    assert "not against UMS" in payload["source_note"]


def test_json_names_ums_once_the_seam_reads_it() -> None:
    payload = to_json(
        match_against_record(STATED, STATED_STANDING, RECORD, RECORD_STANDING),
        identity.RECORD_SOURCE_UMS,
    )
    assert payload["record_source"] == identity.RECORD_SOURCE_UMS
    assert "UMS record" in payload["source_note"]
    assert "demo" not in payload["source_note"]


def test_the_seam_says_demo_today() -> None:
    """Flipping this is the Division's decision; a test notices if it flips by accident."""
    assert identity.record_source() == identity.RECORD_SOURCE_DEMO
    assert identity.record_label() == "a sample record (UMS not connected yet)"
