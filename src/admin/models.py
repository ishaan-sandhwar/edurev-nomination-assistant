"""What a benefit record is, and the rules a change to one has to satisfy.

A row here describes one benefit the Division offers under one category - "1 CA
equivalence for revenue between Rs 5,000 and Rs 10,000", "10% attendance
relaxation" - so the internal team can maintain the catalogue without a developer
and a redeploy.

Two properties are carried deliberately, and both come from rules the rest of the
project already follows.

**Provenance, on every row.** `PUBLISHED` means transcribed from the Manual or
the Criteria Cheat Sheet; `ADMIN_ENTERED` means the internal team added it here.
the project notes §4 says the Guide is the source of truth and a rule that is not in it
must be flagged rather than invented. An admin panel is exactly where an invented
rule would enter, so a row that did not come from the published documents says so,
on screen and in the API, and a student-facing surface can tell the two apart.

**Retirement, not erasure.** `retire` clears a benefit from the active catalogue
and keeps the row. A nomination submitted last month was submitted against the
catalogue as it stood last month; hard-deleting the row would leave that
nomination pointing at nothing and would erase the record of what the University
offered at the time. The panel's Delete does this, the row leaves every default
listing, and "show retired" brings it back - which is what a catalogue for an
approval process needs and what a DELETE that dropped the row could not undo.

Nothing here decides anything about a student. A benefit record is a description
of what is on offer; whether a particular student qualifies is Stage B's rule
engine, which reads the published criteria (design rules §2, rule 1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum

from src.schemas import Category
from src.workflow.models import Role

# A title has to fit a heading and a description has to fit a card. Both are
# checked rather than trusted, because this is a free-text surface reachable over
# the network and an unbounded string in a catalogue becomes an unbounded string
# on every screen that renders it.
MAX_TITLE = 160
MAX_DESCRIPTION = 2_000
MAX_CRITERIA = 2_000
MAX_REASON = 500


class BenefitProvenance(str, Enum):
    """Where a benefit record came from.

    The same vocabulary as the checklist, corpus and label provenance elsewhere:
    a reader who has understood one should not have to learn another.
    """

    PUBLISHED = "published"  # transcribed from the Manual or the Cheat Sheet
    ADMIN_ENTERED = "admin_entered"  # added through this panel by the internal team

    @property
    def is_published(self) -> bool:
        """True when the row is backed by a published document."""
        return self is BenefitProvenance.PUBLISHED


class BenefitAction(str, Enum):
    """What happened to a benefit row. One per audit entry."""

    CREATED = "created"
    UPDATED = "updated"
    RETIRED = "retired"
    RESTORED = "restored"


class BenefitValidationError(ValueError):
    """Raised once, listing every problem with a submitted benefit."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        detail = "; ".join(problems)
        super().__init__(f"{len(problems)} problem(s): {detail}")


@dataclass(frozen=True)
class Benefit:
    """One benefit offered under one category."""

    benefit_id: str
    category: Category
    title: str
    description: str = ""
    criteria_summary: str = ""  # what a student has to meet, in the team's words
    provenance: BenefitProvenance = BenefitProvenance.ADMIN_ENTERED
    source_reference: str = ""  # e.g. "Manual §6, internship benefit matrix"
    is_active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def needs_source(self) -> bool:
        """True when a row claims to be published but names no document.

        Not an error - the panel accepts it - but it is surfaced, because a row
        asserting the Manual says something without saying where is the shape a
        mistake takes here.
        """
        return self.provenance.is_published and not self.source_reference.strip()

    def to_json(self) -> dict[str, object]:
        """The API representation. No field the record does not hold."""
        return {
            "benefit_id": self.benefit_id,
            "category": self.category.value,
            "title": self.title,
            "description": self.description,
            "criteria_summary": self.criteria_summary,
            "provenance": self.provenance.value,
            "source_reference": self.source_reference,
            "is_active": self.is_active,
            "needs_source": self.needs_source,
            "created_at": self.created_at.isoformat(timespec="seconds"),
            "updated_at": self.updated_at.isoformat(timespec="seconds"),
        }


@dataclass(frozen=True)
class BenefitAudit:
    """One recorded change to one benefit.

    Attributed to a role and a pseudonymous handle, never to a named person -
    the same discipline the nomination event log follows (design rules §2, rule 8).
    """

    audit_id: int
    benefit_id: str
    action: BenefitAction
    actor_role: Role
    actor_id: str
    at: datetime
    field_changed: str = ""
    before: str = ""
    after: str = ""
    reason: str = ""

    def to_json(self) -> dict[str, object]:
        """The API representation."""
        return {
            "audit_id": self.audit_id,
            "benefit_id": self.benefit_id,
            "action": self.action.value,
            "actor_role": self.actor_role.value,
            "actor_id": self.actor_id,
            "at": self.at.isoformat(timespec="seconds"),
            "field_changed": self.field_changed,
            "before": self.before,
            "after": self.after,
            "reason": self.reason,
        }

    def describe(self) -> str:
        """One line for the history list."""
        if self.field_changed:
            return f"{self.action.value} {self.field_changed}: {self.before!r} -> {self.after!r}"
        return self.action.value


def validate_benefit(
    category: str,
    title: str,
    description: str = "",
    criteria_summary: str = "",
    provenance: str = BenefitProvenance.ADMIN_ENTERED.value,
    source_reference: str = "",
) -> tuple[Category, BenefitProvenance]:
    """Check a submitted benefit, returning the parsed category and provenance.

    Every problem is collected and raised at once. A form that rejects one field,
    is corrected, and then rejects the next is the interaction this avoids - and
    the reviewer using this panel is doing data entry, where that pattern is worst.
    """
    problems: list[str] = []

    parsed_category: Category | None = None
    try:
        parsed_category = Category(category)
    except ValueError:
        allowed = ", ".join(sorted(item.value for item in Category))
        problems.append(f"category {category!r} is not one of: {allowed}")

    parsed_provenance: BenefitProvenance | None = None
    try:
        parsed_provenance = BenefitProvenance(provenance)
    except ValueError:
        allowed = ", ".join(item.value for item in BenefitProvenance)
        problems.append(f"provenance {provenance!r} is not one of: {allowed}")

    if not title.strip():
        problems.append("title is required")
    elif len(title) > MAX_TITLE:
        problems.append(f"title is {len(title)} characters; the limit is {MAX_TITLE}")

    if len(description) > MAX_DESCRIPTION:
        problems.append(
            f"description is {len(description)} characters; the limit is {MAX_DESCRIPTION}"
        )
    if len(criteria_summary) > MAX_CRITERIA:
        problems.append(
            f"criteria summary is {len(criteria_summary)} characters; "
            f"the limit is {MAX_CRITERIA}"
        )

    if problems:
        raise BenefitValidationError(problems)

    assert parsed_category is not None and parsed_provenance is not None  # noqa: S101
    return parsed_category, parsed_provenance


__all__ = [
    "MAX_CRITERIA",
    "MAX_DESCRIPTION",
    "MAX_REASON",
    "MAX_TITLE",
    "Benefit",
    "BenefitAction",
    "BenefitAudit",
    "BenefitProvenance",
    "BenefitValidationError",
    "validate_benefit",
]
