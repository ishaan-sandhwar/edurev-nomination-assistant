"""Compare what the student stated against the record, field by field.

This module exists to remove a tick. ``VERIFY_IN_UMS`` names five things a
reviewer is told to confirm by opening UMS and reading a value off it - a
registration number, a name, a programme, a CGPA, an attendance figure. Every one
of them is a comparison of two values, and a comparison is not work a person
should be doing by hand once both values are in front of the system.

**Nothing here is learned and nothing here is guessed.** Five string and number
comparisons against whatever record ``identity.example_for`` and
``identity.example_standing_for`` return. That seam is the single place a student
record enters this system, so the day the Division grants a read on UMS these
comparisons run against UMS with no change in this file.

Three properties hold whatever the source turns out to be.

**No record means no claim.** A handle the seam knows nothing about produces
``NO_RECORD`` on every field, and the reviewer's manual prompt stands exactly as
it did before. Reporting an unchecked field as matched would be the one failure
mode worth more than every tick this saves, so the empty case is the default and
the match is the exception.

**A match is a comparison, never an approval** (design rules §2, rule 1). Five
matched fields say the student typed what the record holds. They say nothing
about whether the nomination deserves a benefit, and this module has no opinion
on that question and no field in which to express one.

**A difference is a difference, not a finding about a person** (rule 8). Names
that disagree are reported through ``names.compare``, which already knows that
``ISHAAN SANDHWAR``, ``Ishaan Sandhwar`` and ``I. Sandhwar`` are one name written
three ways. What survives that normalisation is shown as two values side by side
with the ordinary reason it happens, and the reviewer decides what it means.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from src.committee import names
from src.workflow import identity
from src.workflow.identity import StudentIdentity

# How close two figures have to be to count as the same figure. A CGPA is
# published to two decimals and a percentage to one, so these are rounding
# tolerances and nothing more - they are not a margin of acceptance.
CGPA_TOLERANCE: float = 0.005
PERCENTAGE_TOLERANCE: float = 0.05


class MatchOutcome(str, Enum):
    """What the comparison found, or why it could not be made."""

    MATCHED = "matched"
    DIFFERS = "differs"
    # The student left the field blank. Not a fault and not a mismatch: the
    # eligibility engine already reports a blank as "more information needed".
    NOT_STATED = "not_stated"
    # No record reached this system for this handle. The manual check stands.
    NO_RECORD = "no_record"

    @property
    def needs_a_person(self) -> bool:
        """True where a reviewer still has to open the record themselves."""
        return self in (MatchOutcome.DIFFERS, MatchOutcome.NO_RECORD)


@dataclass(frozen=True)
class FieldMatch:
    """One field, what the student stated, what the record holds, and the verdict.

    ``verdict`` is deliberately the wrong word for what this is and the right word
    for how narrow it is: the outcome of comparing two strings or two numbers.
    """

    field: str
    label: str
    stated: str
    on_record: str
    outcome: MatchOutcome
    note: str = ""

    def to_json(self) -> dict[str, Any]:
        """The shape the reviewer portal renders."""
        return {
            "field": self.field,
            "label": self.label,
            "stated": self.stated,
            "on_record": self.on_record,
            "outcome": self.outcome.value,
            "needs_a_person": self.outcome.needs_a_person,
            "note": self.note,
        }


def _figure(value: Any) -> float | None:
    """A number from whatever the payload happens to carry, or None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _shown(value: Any) -> str:
    """A figure as a reviewer should read it, with no trailing noise."""
    number = _figure(value)
    if number is None:
        return ""
    return f"{number:g}"


def _text_match(
    field: str,
    label: str,
    stated: str,
    on_record: str,
    *,
    case_sensitive: bool = False,
) -> FieldMatch:
    """Compare two plain strings, normalising whitespace and usually case."""
    stated_clean = " ".join(stated.split())
    record_clean = " ".join(on_record.split())

    if not record_clean:
        return FieldMatch(field, label, stated_clean, "", MatchOutcome.NO_RECORD)
    if not stated_clean:
        return FieldMatch(field, label, "", record_clean, MatchOutcome.NOT_STATED)

    left = stated_clean if case_sensitive else stated_clean.casefold()
    right = record_clean if case_sensitive else record_clean.casefold()
    if left == right:
        return FieldMatch(field, label, stated_clean, record_clean, MatchOutcome.MATCHED)
    return FieldMatch(
        field,
        label,
        stated_clean,
        record_clean,
        MatchOutcome.DIFFERS,
        "The two values are shown side by side. Which is current is a question "
        "for the record, not for this system.",
    )


def _name_match(stated: str, on_record: str) -> FieldMatch:
    """Compare two names through the normalisation the packet cross-match uses.

    Reusing ``names.compare`` rather than comparing strings is the whole point.
    A reviewer who is shown "Ishaan Sandhwar differs from I. Sandhwar" learns to
    ignore this panel, and a panel a reviewer ignores verifies nothing.
    """
    field, label = "full_name", "Name"
    stated_clean = " ".join(stated.split())
    record_clean = " ".join(on_record.split())

    if not record_clean:
        return FieldMatch(field, label, stated_clean, "", MatchOutcome.NO_RECORD)
    if not stated_clean:
        return FieldMatch(field, label, "", record_clean, MatchOutcome.NOT_STATED)

    # ``compare`` takes normalised names - that is its documented contract and
    # what ``cross_match`` feeds it. Passing printed forms silently reduces it to
    # a case-sensitive token comparison, which reports "SANDHWAR ISHAAN" against
    # "Ishaan Sandhwar" as a different person.
    agreement = names.compare(names.normalise(stated_clean), names.normalise(record_clean))
    if agreement.is_consistent:
        return FieldMatch(
            field,
            label,
            stated_clean,
            record_clean,
            MatchOutcome.MATCHED,
            "" if agreement is names.Agreement.SAME else names.ORDINARY_REASONS[agreement],
        )
    return FieldMatch(
        field,
        label,
        stated_clean,
        record_clean,
        MatchOutcome.DIFFERS,
        names.ORDINARY_REASONS[names.Agreement.DIFFERENT],
    )


def _figure_match(
    field: str,
    label: str,
    stated: Any,
    on_record: Any,
    tolerance: float,
) -> FieldMatch:
    """Compare two figures within a rounding tolerance."""
    stated_number = _figure(stated)
    record_number = _figure(on_record)

    if record_number is None:
        return FieldMatch(field, label, _shown(stated), "", MatchOutcome.NO_RECORD)
    if stated_number is None:
        return FieldMatch(field, label, "", _shown(on_record), MatchOutcome.NOT_STATED)

    if abs(stated_number - record_number) <= tolerance:
        return FieldMatch(
            field, label, _shown(stated), _shown(on_record), MatchOutcome.MATCHED
        )
    return FieldMatch(
        field,
        label,
        _shown(stated),
        _shown(on_record),
        MatchOutcome.DIFFERS,
        "A figure moves between terms. The record is the one the criteria are "
        "read against.",
    )


def _attendance_match(stated: dict[str, Any], on_record: dict[str, Any]) -> FieldMatch:
    """Both attendance bases at once, reported as the single item a reviewer ticks.

    The guide states two exclusion bases and they are not interchangeable
    (``criteria.md`` §3 against §10), so both are compared. They collapse to one
    item because ``VERIFY_IN_UMS`` has one, and because a reviewer opening the
    record reads both figures off the same screen.
    """
    bases = (
        ("attendance_excluding_bonus", "excluding bonus"),
        ("attendance_excluding_bonus_and_duty_leave", "excluding bonus and duty leave"),
    )
    parts = [
        _figure_match(key, caption, stated.get(key), on_record.get(key), PERCENTAGE_TOLERANCE)
        for key, caption in bases
    ]
    comparable = [part for part in parts if part.outcome is not MatchOutcome.NO_RECORD]

    field, label = "attendance", "Attendance"
    if not comparable:
        return FieldMatch(field, label, "", "", MatchOutcome.NO_RECORD)

    stated_text = ", ".join(
        f"{part.stated}% {part.label}" for part in comparable if part.stated
    )
    record_text = ", ".join(
        f"{part.on_record}% {part.label}" for part in comparable if part.on_record
    )

    if any(part.outcome is MatchOutcome.DIFFERS for part in comparable):
        return FieldMatch(
            field,
            label,
            stated_text,
            record_text,
            MatchOutcome.DIFFERS,
            "A figure moves between terms. The record is the one the criteria are "
            "read against.",
        )
    if all(part.outcome is MatchOutcome.NOT_STATED for part in comparable):
        return FieldMatch(field, label, "", record_text, MatchOutcome.NOT_STATED)
    return FieldMatch(field, label, stated_text, record_text, MatchOutcome.MATCHED)


def match_against_record(
    stated_identity: StudentIdentity,
    stated_standing: dict[str, Any],
    record_identity: StudentIdentity,
    record_standing: dict[str, Any],
) -> tuple[FieldMatch, ...]:
    """The five ``VERIFY_IN_UMS`` items, compared rather than asked about.

    Ordered as ``VERIFY_IN_UMS`` orders them, which is the order a reviewer works:
    establish who this is, then the figures the rule turns on.
    """
    stated_standing = stated_standing if isinstance(stated_standing, dict) else {}
    record_standing = record_standing if isinstance(record_standing, dict) else {}

    programme_stated = " ".join(
        part for part in (stated_identity.programme, stated_identity.school) if part.strip()
    )
    programme_record = " ".join(
        part for part in (record_identity.programme, record_identity.school) if part.strip()
    )

    return (
        _text_match(
            "registration_number",
            "Registration number",
            stated_identity.registration_number,
            record_identity.registration_number,
        ),
        _name_match(stated_identity.full_name, record_identity.full_name),
        _text_match("programme", "Programme and school", programme_stated, programme_record),
        _figure_match(
            "cgpa",
            "CGPA",
            stated_standing.get("cgpa"),
            record_standing.get("cgpa"),
            CGPA_TOLERANCE,
        ),
        _attendance_match(stated_standing, record_standing),
    )


def summary(matches: tuple[FieldMatch, ...]) -> dict[str, Any]:
    """What the reviewer's panel says above the list.

    Counted rather than concluded. "Four of five matched the record" is a fact
    about five comparisons; "identity verified" would be a claim about a person
    that five string comparisons do not support.
    """
    matched = sum(1 for item in matches if item.outcome is MatchOutcome.MATCHED)
    outstanding = [item for item in matches if item.outcome.needs_a_person]
    no_record = all(item.outcome is MatchOutcome.NO_RECORD for item in matches)
    return {
        "matched": matched,
        "total": len(matches),
        "needs_a_person": [item.field for item in outstanding],
        # The production path today: no read on any institutional system has been
        # granted, so the portal shows the manual prompts it always showed.
        "no_record_available": no_record,
    }


SOURCE_NOTES: dict[str, str] = {
    identity.RECORD_SOURCE_DEMO: (
        "Compared against the demo record this prototype holds for this handle, "
        "not against UMS. When the Division grants a read on UMS, the same "
        "comparison runs against it with no change here. This system never signs "
        "in to UMS and never stores a credential (design rules §2, rules 4 and 5). "
        "A reviewer can open the record and override any line below."
    ),
    identity.RECORD_SOURCE_UMS: (
        "Compared against the student's UMS record, read-only. This system never "
        "stores a credential (design rules §2, rule 5). A reviewer can open the "
        "record and override any line below."
    ),
}


def to_json(
    matches: tuple[FieldMatch, ...],
    source: str = identity.RECORD_SOURCE_DEMO,
) -> dict[str, Any]:
    """The whole comparison, as the reviewer portal reads it.

    ``record_source`` travels with it so that every badge built on this says which
    record it compared against. "Matches record" on a fixture comparison would
    tell a reviewer UMS had been read, and a reviewer who trusts that tick skips
    the check it replaced.
    """
    return {
        "fields": [item.to_json() for item in matches],
        "summary": summary(matches),
        "record_source": source,
        "source_note": SOURCE_NOTES.get(source, SOURCE_NOTES[identity.RECORD_SOURCE_DEMO]),
    }
