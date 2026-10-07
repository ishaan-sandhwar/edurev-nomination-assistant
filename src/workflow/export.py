"""The decision sheet a Category Incharge hands to the departments that act on it.

An approval is not the end of the work. The Examination department updates marks
for a grade upgradation or a course equivalence; the Attendance department applies
an attendance benefit. Neither reads this portal, so the Incharge needs the
decisions in their own category as one file they can send on.

What this is and is not:

* **It records decisions people made.** Every row is the outcome of a human
  action already in the audit trail. Nothing here decides anything, and building
  the sheet cannot change a stage (design rules §2, rule 1).
* **It carries no document flag.** An extraction warning attaches to a document
  and never travels beside a named student (design rules §2, rule 8), so the
  sheet holds the decision, its author and its stated reason - not what any
  check thought of the evidence behind it.
* **It is scoped to one category.** An Incharge holds one category, and the file
  they download holds that category, because the file is the queue they can see
  written to disk rather than a second, wider query.

Only settled work appears: accepted and rejected. A returned nomination is back
with the student and is not a decision anyone downstream can act on, so putting
it in a departmental handover would misrepresent it.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import Category
from src.workflow import grant as grant_rules
from src.workflow.models import ROLE_LABELS, STAGE_LABELS, Event, Role, Stage

if TYPE_CHECKING:  # pragma: no cover - import cycle at runtime, fine for typing
    from src.workflow.store import Nomination, Store

# The stages that represent a settled decision, in the order they are exported.
SETTLED: tuple[Stage, ...] = (Stage.ACCEPTED, Stage.REJECTED)

# Which department acts on an accepted nomination, where the guide actually says
# so. Grade Upgradation changes a grade, which is the Examination department's
# record; the attendance benefit changes an attendance percentage, which is the
# Attendance department's. Every other category is left blank rather than guessed:
# the acting department follows from the benefit granted, not from the category
# alone, and the guide does not publish that mapping (docs/data_gaps.md).
DEPARTMENT: dict[Category, str] = {
    Category.GRADE_UPGRADATION: "Examination",
    Category.ATTENDANCE_BENEFIT_10_PERCENT: "Attendance",
}

NOT_ESTABLISHED = "Not published - confirm with the Division"

COLUMNS: tuple[str, ...] = (
    "Nomination ID",
    "Registration number",
    "Student name",
    "Programme",
    "School",
    "Category",
    "Claim",
    "Decision",
    "Decided by",
    "Decided on",
    "Stated reason",
    "Reached the Incharge on",
    "Acting department",
    "Course",
    "Exempted",
)


@dataclass(frozen=True)
class DecisionRow:
    """One settled nomination, as the departments need to read it."""

    nomination_id: str
    registration_number: str
    student_name: str
    programme: str
    school: str
    category_label: str
    claim: str
    decision: str
    decided_by: str
    decided_on: str
    reason: str
    reached_incharge_on: str
    department: str
    # What the Committee granted on passing it on (src/workflow/grant.py): filled
    # for an accepted nomination only, because a rejected one granted nothing.
    course: str = ""
    exempted: str = ""

    def as_cells(self) -> tuple[str, ...]:
        """The row in COLUMNS order, so the header and the body cannot drift."""
        return (
            self.nomination_id,
            self.registration_number,
            self.student_name,
            self.programme,
            self.school,
            self.category_label,
            self.claim,
            self.decision,
            self.decided_by,
            self.decided_on,
            self.reason,
            self.reached_incharge_on,
            self.department,
            self.course,
            self.exempted,
        )


def _stamp(event: Event | None) -> str:
    """A timestamp a spreadsheet can sort, or empty when the move never happened."""
    return event.at.isoformat(timespec="seconds") if event else ""


def _settling_event(history: list[Event]) -> Event | None:
    """The move that settled this nomination, or None if none did.

    The last one is taken rather than the first: a nomination returned, resubmitted
    and then accepted has more than one candidate, and the one that stands is the
    one that happened most recently.
    """
    settled = [item for item in history if item.destination in SETTLED]
    return settled[-1] if settled else None


def _arrival_event(history: list[Event]) -> Event | None:
    """When the Committee passed this on, which is when the Incharge became able
    to see it."""
    arrivals = [item for item in history if item.destination is Stage.INCHARGE_REVIEW]
    return arrivals[-1] if arrivals else None


def decision_rows(store: Store, category: Category) -> list[DecisionRow]:
    """Every settled nomination in one category, oldest decision first.

    Read through ``visible_to`` for the Incharge role, so the sheet can never hold
    a nomination the screen would not show. One visibility rule, used twice.
    """
    records: list[Nomination] = store.visible_to(
        Role.INCHARGE, subject_id="", category=category
    )
    rows: list[tuple[str, DecisionRow]] = []

    for record in records:
        if record.stage not in SETTLED:
            continue
        history = store.history(record.id)
        settled = _settling_event(history)
        arrived = _arrival_event(history)
        decided_on = _stamp(settled)
        granted = grant_rules.from_json(record.granted) if record.stage is Stage.ACCEPTED else None
        rows.append(
            (
                decided_on,
                DecisionRow(
                    nomination_id=record.id,
                    registration_number=record.identity.registration_number,
                    student_name=record.identity.display_name,
                    programme=record.identity.programme,
                    school=record.identity.school,
                    category_label=CATEGORY_LABELS[Category(record.category)],
                    claim=record.title,
                    decision=STAGE_LABELS[record.stage],
                    decided_by=ROLE_LABELS[settled.actor_role] if settled else "",
                    decided_on=decided_on,
                    # The reason a reviewer wrote, carried verbatim. A rejection
                    # with no reason cannot be created, so an empty cell here is
                    # an acceptance rather than a decision missing its grounds.
                    reason=settled.reason if settled else "",
                    reached_incharge_on=_stamp(arrived),
                    department=DEPARTMENT.get(
                        Category(record.category), NOT_ESTABLISHED
                    ),
                    course=granted.course if granted else "",
                    exempted=granted.how_much() if granted else "",
                ),
            )
        )

    rows.sort(key=lambda pair: pair[0])
    return [row for _, row in rows]


# Characters Excel will not accept in a sheet name. "NPTEL / Proctored MOOC" is a
# real category label and contains one of them, so this is not hypothetical.
FORBIDDEN_IN_TITLE = set(r"/\?*[]:")

# Excel's own cap on the length of a sheet name.
MAX_TITLE = 31


def _sheet_title(category: Category) -> str:
    """The category label, reduced to something Excel will accept as a tab name."""
    cleaned = "".join(
        " " if character in FORBIDDEN_IN_TITLE else character
        for character in CATEGORY_LABELS[category]
    )
    # Collapsing the runs that replacing a character leaves behind, so a label
    # does not arrive as "NPTEL   Proctored MOOC".
    return " ".join(cleaned.split())[:MAX_TITLE]


# What a spreadsheet reads as the start of a formula. A cell beginning with one of
# these, typed by a student into a title or a name, would otherwise be written as a
# live formula - =HYPERLINK(...) that sends the row somewhere when the Examination
# department opens the sheet, or worse (OWASP: CSV/formula injection).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")


def _as_text(cells) -> None:
    """Store every text cell in a row as text, never as a formula."""
    for cell in cells:
        value = cell.value
        if isinstance(value, str) and value.startswith(FORMULA_STARTS):
            # Written as a plain string, and marked so Excel shows it as typed and
            # does not re-read it as a formula when someone edits the cell.
            cell.value = value
            cell.data_type = "s"
            cell.quotePrefix = True


def to_xlsx(rows: list[DecisionRow], category: Category) -> bytes:
    """The rows as a single-sheet workbook, ready to be sent as a file.

    Built in memory: nothing about a departmental handover needs a file on the
    server, and not writing one means there is no copy of named student data
    sitting in a directory afterwards (design rules §5).
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = _sheet_title(category)

    sheet.append(list(COLUMNS))
    header = Font(bold=True)
    for cell in sheet[1]:
        cell.font = header
        cell.alignment = Alignment(vertical="top", wrap_text=True)

    for row in rows:
        sheet.append(list(row.as_cells()))
        _as_text(sheet[sheet.max_row])

    # A reader opening this in Excel should not have to widen a column to find the
    # registration number. Width follows the longest cell, capped so that one long
    # rejection reason does not push every other column off the screen.
    for index, name in enumerate(COLUMNS, start=1):
        longest = max(
            [len(name)] + [len(str(row.as_cells()[index - 1])) for row in rows]
        )
        sheet.column_dimensions[get_column_letter(index)].width = min(longest + 2, 44)

    sheet.freeze_panes = "A2"

    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def filename_for(category: Category) -> str:
    """A filename that says what the file is without anyone opening it."""
    slug = category.value.replace("_", "-")
    return f"edurev-decisions-{slug}.xlsx"
