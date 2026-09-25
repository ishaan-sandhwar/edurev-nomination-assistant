"""The analytics written to files: CSV, and Excel either plain or designed.

Every report is a list of ``Table``s built from the same ``metrics`` functions the
page draws, so a figure in a file and the same figure on the screen cannot differ.
A particular report is one or two tables; the master report is all of them.

What a file may hold follows the reader's reach (``scope.py``), not the report's
name: a Head of Department's nominations sheet has no student names, registration
numbers or claim titles in it, and their master report has no student sheet at all.

Three things the writers are careful about:

* **Nothing typed by a person becomes a formula.** A claim title or a reason that
  starts with "=" is written as text (OWASP: CSV and formula injection), the same
  guard the decision sheet uses (``src/workflow/export.py``).
* **Times are India's.** Every moment is written in IST, and Excel gets real dates
  it can sort, not strings.
* **Built in memory.** No report is written to the server's disk, so no copy of
  named student data is left in a directory afterwards (design rules §5).
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.analytics import metrics
from src.analytics.facts import OUTCOME_LABELS, Snapshot, to_ist
from src.analytics.reasons import FOR_A_NAME, redact
from src.analytics.scope import Reach

# What a spreadsheet reads as the start of a formula.
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")

# Colours, from the portal's own tokens (frontend/src/styles/tokens.css).
BRAND = "EA580C"
BRAND_DEEP = "C2410C"
INK = "0F172A"
INK_SOFT = "334155"
RULE = "E2E8F0"
BAND = "F8FAFC"
WASH = "FFF7ED"
OUTCOME_COLOURS: dict[str, str] = {
    "accepted": "059669",
    "rejected": "DC2626",
    "returned": "D97706",
    "on_hold": "7C3AED",
    "in_review": "64748B",
    "submitted": BRAND,
    "held": "7C3AED",
    "resubmitted": "0EA5E9",
    "registered": "94A3B8",
    "applied": "0EA5E9",
}

# Excel's own limits on a sheet's name.
MAX_SHEET_NAME = 31
FORBIDDEN_IN_SHEET = set(r"/\?*[]:")
# Widths, in characters. Long text wraps inside the widest.
MIN_WIDTH = 8
MAX_WIDTH = 48
WIDE_TEXT = 56


@dataclass(frozen=True)
class Column:
    """One column: its key in the rows, its heading, and what kind of value it holds."""

    key: str
    title: str
    # text, int, days, rate, datetime, yesno, list, outcome
    kind: str = "text"
    wide: bool = False


@dataclass(frozen=True)
class Chart:
    """A chart drawn from a table's own columns."""

    kind: str  # "bar" (horizontal), "column", "line"
    title: str
    label: str  # the column naming each bar or point
    series: tuple[str, ...]
    stacked: bool = False


@dataclass(frozen=True)
class Table:
    """One sheet of a report, or one CSV file."""

    key: str
    title: str
    columns: tuple[Column, ...]
    rows: tuple[dict[str, Any], ...]
    note: str = ""
    chart: Chart | None = None


# ---------------------------------------------------------------------------
# The tables
# ---------------------------------------------------------------------------


def _outcome_columns() -> tuple[Column, ...]:
    """Accepted, rejected, returned, on hold and in review, as count columns."""
    return (
        Column("accepted", "Accepted", "int"),
        Column("rejected", "Rejected", "int"),
        Column("returned", "Returned for changes", "int"),
        Column("on_hold", "On hold", "int"),
        Column("in_review", "In review", "int"),
    )


def summary_table(snapshot: Snapshot) -> Table:
    """The headline figures, one per row."""
    top = metrics.headline(snapshot)
    checks = metrics.checks(snapshot)
    attention = metrics.attention(snapshot)
    school = snapshot.viewer.reach is Reach.SCHOOL
    rows: list[tuple[str, Any, str]] = [
        ("Registered on EDU Revolution, whole school", top["school_registered"], "int"),
        (
            (
                "Registered, all departments"
                if school
                else f"Registered, {snapshot.viewer.department}"
            ),
            top["registered"],
            "int",
        ),
        ("Students who submitted a nomination", top["applied"], "int"),
        ("Nominations submitted", top["submitted"], "int"),
        ("Accepted", top["accepted"], "int"),
        ("Rejected", top["rejected"], "int"),
        ("Returned for changes", top["returned"], "int"),
        ("On hold for something missing", top["on_hold"], "int"),
        ("In review now", top["in_review"], "int"),
        ("Acceptance rate (accepted out of decided)", top["acceptance_rate"], "rate"),
        ("Median days from submission to decision", top["median_days_to_decision"], "days"),
        ("In review for over a week", top["waiting_over_a_week"], "int"),
        (
            "Holds past their deadline, waiting for the reviewer",
            attention["holds_past_deadline"],
            "int",
        ),
        ("Drafts not yet submitted (counted, never listed)", top["drafts"], "int"),
        ("Documents confirmed on the issuer's own page", checks["confirmed_share"], "rate"),
        ("Documents also used in another nomination", checks["documents_used_before"], "int"),
    ]
    if top["samples"]:
        rows.append(("Sample nominations included (demonstration data)", top["samples"], "int"))
    return Table(
        key="summary",
        title="Key figures",
        columns=(Column("measure", "Measure", wide=True), Column("value", "Value", "mixed")),
        rows=tuple({"measure": name, "value": value, "_kind": kind} for name, value, kind in rows),
        note=(
            "An acceptance rate counts decided nominations only: "
            "accepted out of accepted plus rejected."
        ),
    )


def _joined(values: Sequence[str]) -> str:
    """Several values in one cell, each once, in order."""
    return "; ".join(dict.fromkeys(value for value in values if value))


def nominations_table(snapshot: Snapshot) -> Table:
    """One row per submitted nomination.

    For a Head of Department the student's name, registration number, programme
    and the claim's own title are left out - a title such as "Rahul's hackathon win"
    names a student as surely as the name does - and the reason has names removed.
    """
    names = snapshot.viewer.sees_names_beside_outcomes
    patterns = None if names else metrics.student_names(snapshot)
    columns: list[Column] = []
    if names:
        columns += [
            Column("registration_number", "Registration number"),
            Column("student", "Student"),
            Column("programme", "Programme"),
        ]
    columns += [
        Column("department", "Department"),
        Column("category", "Category"),
    ]
    if names:
        columns.append(Column("claim", "Claim", wide=True))
    columns += [
        Column("outcome", "Outcome", "outcome"),
        Column("where_now", "Where it is now"),
        Column("submitted_at", "Submitted on", "datetime"),
        Column("decided_at", "Decided on", "datetime"),
        Column("days_to_decision", "Days to decision", "days"),
        Column("days_waiting", "Days waiting now", "days"),
        Column("returned_count", "Times returned", "int"),
        Column("held_count", "Times put on hold", "int"),
        Column("hold_until", "Hold deadline", "datetime"),
        Column("committee_by", "Head of Department"),
        Column("committee_action", "Head of Department's move"),
        Column("incharge_by", "Category Incharge"),
        Column("incharge_action", "Category Incharge's move"),
        Column("reason", "Reason given" if names else "Reason given (names removed)", wide=True),
        Column("documents", "Documents", wide=True),
        Column("issuers", "Issuers", wide=True),
        Column("course", "Course matched (suggested)"),
        Column("reused", "A document was used before", "yesno"),
    ]
    facts = sorted(
        metrics.submitted(snapshot), key=lambda fact: fact.submitted_at or fact.created_at
    )
    if any(fact.sample for fact in facts):
        columns.append(Column("sample", "Sample data", "yesno"))
    moves = {
        "approve": "Passed on",
        "return": "Returned",
        "reject": "Rejected",
        "hold": "Put on hold",
        "extend": "Extended a hold",
    }
    incharge_moves = {**moves, "approve": "Accepted"}
    rows = []
    for fact in facts:
        # A Head of Department's rows never hold the name, the number, the programme
        # or the title at all - not merely left out of the columns - so nothing that
        # walks the rows later can write them.
        private = (
            {
                "registration_number": fact.registration_number,
                "student": fact.student_name or "Name not stated",
                "programme": fact.programme,
                "claim": fact.title,
            }
            if names
            else {}
        )
        rows.append(
            {
                **private,
                "department": fact.department,
                "category": fact.category_label,
                "outcome": fact.outcome,
                "where_now": fact.where_now,
                "submitted_at": fact.submitted_at,
                "decided_at": fact.decided_at,
                "days_to_decision": fact.days_to_decision,
                "days_waiting": fact.days_waiting,
                "returned_count": fact.returned_count,
                "held_count": fact.held_count,
                "hold_until": fact.hold_until,
                "committee_by": (
                    snapshot.reviewer_name(fact.committee_by) if fact.committee_by else ""
                ),
                "committee_action": moves.get(fact.committee_action, ""),
                "incharge_by": snapshot.reviewer_name(fact.incharge_by) if fact.incharge_by else "",
                "incharge_action": incharge_moves.get(fact.incharge_action, ""),
                "reason": fact.reason if names else redact(fact.reason, patterns),
                "documents": _joined([document.kind for document in fact.documents]),
                "issuers": _joined([document.issuer for document in fact.documents]),
                "course": fact.course,
                "reused": fact.reused_document,
                "sample": fact.sample,
            }
        )
    note = (
        "Every submitted nomination in reach. Drafts a student has not submitted are not listed."
        if names
        else "Every submitted nomination of your department's students. Names, registration "
        f"numbers and claim titles are not shown on a Head of Department's report; in reasons "
        f"a name reads \"{FOR_A_NAME}\"."
    )
    return Table("nominations", "Nominations", tuple(columns), tuple(rows), note)


def students_table(snapshot: Snapshot) -> Table | None:
    """Every student in reach and what was decided. The school-wide desks only."""
    if not snapshot.viewer.sees_names_beside_outcomes:
        return None
    rows = metrics.students(snapshot)
    for row in rows:
        row["categories"] = _joined(row["categories"])
        last_activity = row["last_activity"]
        row["last_activity"] = datetime.fromisoformat(last_activity) if last_activity else None
    return Table(
        "students",
        "Students",
        (
            Column("registration_number", "Registration number"),
            Column("name", "Name"),
            Column("programme", "Programme"),
            Column("department", "Department"),
            Column("allocated_hod", "Head of Department"),
            Column("registered", "Registered here", "yesno"),
            Column("submitted", "Submitted", "int"),
            *_outcome_columns(),
            Column("categories", "Categories", wide=True),
            Column("last_activity", "Last activity", "datetime"),
        ),
        tuple(rows),
        "Every student in reach, including those registered who have not submitted anything.",
    )


def applicants_table(snapshot: Snapshot) -> Table:
    """Who submitted most. A Head of Department's copy carries counts only."""
    rows = metrics.applicants(snapshot, limit=0)
    columns = [
        Column("name", "Name"),
        Column("registration_number", "Registration number"),
        Column("programme", "Programme"),
        Column("submitted", "Nominations submitted", "int"),
        Column("categories", "Categories claimed in", "int"),
    ]
    if snapshot.viewer.sees_names_beside_outcomes:
        columns.insert(3, Column("department", "Department"))
        columns += list(_outcome_columns())
    return Table(
        "applicants",
        "Most active students",
        tuple(columns),
        tuple(rows),
        "Ranked by how many nominations each student submitted."
        + (
            ""
            if snapshot.viewer.sees_names_beside_outcomes
            else " Outcomes are not shown beside names here."
        ),
    )


def staff_table(snapshot: Snapshot) -> Table:
    """Each reviewer's work. A Head of Department's copy is their own desk."""
    if snapshot.viewer.reach is not Reach.SCHOOL:
        desk = snapshot.own_desk or {}
        return Table(
            "staff",
            "Your desk",
            (
                Column("measure", "Measure", wide=True),
                Column("value", "Value", "mixed"),
            ),
            tuple(
                {"measure": name, "value": desk.get(key), "_kind": kind}
                for name, key, kind in (
                    ("On your desk now", "open_now", "int"),
                    ("Oldest waiting on your desk (days)", "oldest_open_days", "days"),
                    ("Passed on to the Category Incharge", "passed_on", "int"),
                    ("Returned for changes", "returned", "int"),
                    ("Rejected", "rejected", "int"),
                    ("Median days you took to decide", "median_days", "days"),
                )
            ),
            "Everything on your desk, including claims routed to you from other departments.",
        )
    return Table(
        "staff",
        "Reviewers",
        (
            Column("name", "Name"),
            Column("desk", "Desk"),
            Column("department", "Department or category"),
            Column("open_now", "On desk now", "int"),
            Column("oldest_open_days", "Oldest waiting (days)", "days"),
            Column("passed_on", "Passed on", "int"),
            Column("accepted", "Accepted", "int"),
            Column("returned", "Returned", "int"),
            Column("rejected", "Rejected", "int"),
            Column("held", "Put on hold", "int"),
            Column("decided", "Decisions", "int"),
            Column("median_days", "Median days to decide", "days"),
            Column("capacity", "Desk limit", "int"),
        ),
        tuple(metrics.staff(snapshot)),
        "Every Head of Department, Committee member and Category Incharge, with the moves "
        "they made in the period. A Faculty Member works from the shared pool, so nothing "
        "is counted as on their desk.",
        Chart(
            "bar",
            "Decisions by reviewer",
            "name",
            ("passed_on", "accepted", "returned", "rejected"),
            True,
        ),
    )


def categories_table(snapshot: Snapshot) -> Table:
    """Outcomes by category."""
    return Table(
        "categories",
        "Categories",
        (
            Column("label", "Category"),
            Column("submitted", "Submitted", "int"),
            *_outcome_columns(),
            Column("acceptance_rate", "Acceptance rate", "rate"),
            Column("median_days", "Median days to decision", "days"),
        ),
        tuple(metrics.by_category(snapshot)),
        "Acceptance rate is accepted out of decided (accepted plus rejected).",
        Chart("bar", "Outcomes by category", "label",
              ("accepted", "rejected", "returned", "on_hold", "in_review"), True),
    )


def departments_table(snapshot: Snapshot) -> Table | None:
    """Outcomes by department. The school-wide desks only."""
    if snapshot.viewer.reach is not Reach.SCHOOL:
        return None
    return Table(
        "departments",
        "Departments",
        (
            Column("department", "Department"),
            Column("registered", "Registered", "int"),
            Column("applied", "Students who applied", "int"),
            Column("submitted", "Submitted", "int"),
            *_outcome_columns(),
            Column("acceptance_rate", "Acceptance rate", "rate"),
            Column("median_days", "Median days to decision", "days"),
        ),
        tuple(metrics.by_department(snapshot)),
        "A student's department is the one their Head of Department is allocated to by the "
        "Internal Team.",
        Chart("column", "Registered, applied and accepted by department", "department",
              ("registered", "applied", "accepted")),
    )


def timeline_table(snapshot: Snapshot) -> Table:
    """Submissions and decisions over time."""
    line = metrics.timeline(snapshot)
    unit = {"day": "Day", "week": "Week", "month": "Month"}.get(line["unit"], "Period")
    return Table(
        "timeline",
        "Timeline",
        (
            Column("label", unit),
            Column("submitted", "Submitted", "int"),
            Column("accepted", "Accepted", "int"),
            Column("rejected", "Rejected", "int"),
            Column("returned", "Returned", "int"),
            Column("held", "Put on hold", "int"),
            Column("resubmitted", "Sent again", "int"),
        ),
        tuple(line["buckets"]),
        "A nomination is counted as submitted once, on the day it was first submitted; "
        "sending it again after a return or a hold is counted as sent again.",
        Chart("line", "Submissions and decisions over time", "label",
              ("submitted", "accepted", "rejected", "returned")),
    )


def reasons_table(snapshot: Snapshot) -> Table:
    """Kinds of reason for rejections, returns and holds, with examples."""
    summary = metrics.reasons(snapshot)
    rows = [
        {
            "label": theme["label"],
            "count": theme["count"],
            "rejected": theme["rejected"],
            "returned": theme["returned"],
            "examples": " | ".join(theme["examples"]),
        }
        for theme in summary["themes"]
    ]
    return Table(
        "reasons",
        "Why not accepted",
        (
            Column("label", "Kind of reason", wide=True),
            Column("count", "Times it came up", "int"),
            Column("rejected", "In rejections", "int"),
            Column("returned", "In returns and holds", "int"),
            Column("examples", "Examples (names removed)", wide=True),
        ),
        tuple(rows),
        "Kinds are counted by keyword, so one reason can count under more than one kind. "
        "Names, registration numbers, e-mail addresses and phone numbers are removed.",
        Chart("bar", "Why nominations were not accepted", "label", ("rejected", "returned"), True),
    )


def accepted_table(snapshot: Snapshot) -> Table:
    """What gets accepted, in every category: the issuers on the documents."""
    found = metrics.accepted_most(snapshot, limit=0)
    rows = [
        {
            "category": category["label"],
            "name": issuer["name"],
            "submitted": issuer["submitted"],
            "accepted": issuer["accepted"],
            "rejected": issuer["rejected"],
            "acceptance_rate": issuer["acceptance_rate"],
        }
        for category in found["categories"]
        for issuer in category["issuers"]
    ]
    return Table(
        "accepted",
        "What gets accepted",
        (
            Column("category", "Category"),
            Column("name", "Issuer on the document", wide=True),
            Column("submitted", "Nominations", "int"),
            Column("accepted", "Accepted", "int"),
            Column("rejected", "Rejected", "int"),
            Column("acceptance_rate", "Acceptance rate", "rate"),
        ),
        tuple(rows),
        "Every category, not only certificates: a company for an internship, an NGO for "
        "community service, a journal, a patent office. The issuer is as printed on the page.",
    )


def kinds_table(snapshot: Snapshot) -> Table:
    """What kinds of document back the claims in each category."""
    found = metrics.accepted_most(snapshot, limit=0)
    rows = [
        {
            "category": category["label"],
            "name": kind["name"],
            "submitted": kind["submitted"],
            "accepted": kind["accepted"],
            "rejected": kind["rejected"],
            "acceptance_rate": kind["acceptance_rate"],
        }
        for category in found["categories"]
        for kind in category["kinds"]
    ]
    return Table(
        "kinds",
        "Kinds of document",
        (
            Column("category", "Category"),
            Column("name", "Kind of document"),
            Column("submitted", "Nominations", "int"),
            Column("accepted", "Accepted", "int"),
            Column("rejected", "Rejected", "int"),
            Column("acceptance_rate", "Acceptance rate", "rate"),
        ),
        tuple(rows),
    )


def turnaround_table(snapshot: Snapshot) -> Table:
    """How long each desk takes."""
    return Table(
        "turnaround",
        "Time to decide",
        (
            Column("stage", "Desk"),
            Column("decisions", "Decisions", "int"),
            Column("median_days", "Median days", "days"),
            Column("p90_days", "9 in 10 within (days)", "days"),
        ),
        tuple(metrics.turnaround(snapshot)),
        "From the moment a nomination reached the desk to the move made on it.",
    )


def attention_table(snapshot: Snapshot) -> Table:
    """What has waited longest."""
    found = metrics.attention(snapshot, limit=0)
    names = snapshot.viewer.sees_names_beside_outcomes
    columns = []
    if names:
        columns += [
            Column("student", "Student"),
            Column("registration_number", "Registration number"),
            Column("title", "Claim", wide=True),
        ]
    columns += [
        Column("category", "Category"),
        Column("where_now", "Where it is"),
    ]
    if names:
        columns.append(Column("desk", "On the desk of"))
    columns.append(Column("days_waiting", "Days waiting", "days"))
    return Table(
        "attention",
        "Waiting longest",
        tuple(columns),
        tuple(found["oldest"]),
        f"In review now, longest wait first. {found['over_a_week']} have waited over a week.",
    )


def courses_table(snapshot: Snapshot) -> Table:
    """The courses claims were matched to."""
    return Table(
        "courses",
        "Courses matched",
        (
            Column("course", "Course", wide=True),
            Column("submitted", "Nominations", "int"),
            Column("accepted", "Accepted", "int"),
        ),
        tuple(metrics.courses(snapshot, limit=0)),
        "The course the portal suggested for each claim. The Head of School decides the "
        "actual mapping.",
    )


@dataclass(frozen=True)
class ReportKind:
    """One report a desk can download."""

    key: str
    title: str
    description: str
    build: Callable[[Snapshot], list[Table | None]]
    school_only: bool = False


def _all_tables(snapshot: Snapshot) -> list[Table | None]:
    """Every table this reader may have, in the order the master report lists them."""
    return [
        summary_table(snapshot),
        nominations_table(snapshot),
        students_table(snapshot),
        applicants_table(snapshot),
        categories_table(snapshot),
        departments_table(snapshot),
        timeline_table(snapshot),
        turnaround_table(snapshot),
        reasons_table(snapshot),
        accepted_table(snapshot),
        kinds_table(snapshot),
        staff_table(snapshot),
        attention_table(snapshot),
        courses_table(snapshot),
    ]


REPORTS: tuple[ReportKind, ...] = (
    ReportKind("master", "Master report", "Every sheet below, in one workbook.", _all_tables),
    ReportKind("summary", "Key figures", "The headline numbers.", lambda s: [summary_table(s)]),
    ReportKind("nominations", "Nominations", "One row per submitted nomination.",
               lambda s: [nominations_table(s)]),
    ReportKind("students", "Students", "Every student with their outcomes.",
               lambda s: [students_table(s)], school_only=True),
    ReportKind("applicants", "Most active students", "Who submitted most.",
               lambda s: [applicants_table(s)]),
    ReportKind("categories", "Categories", "Outcomes in each category.",
               lambda s: [categories_table(s)]),
    ReportKind("departments", "Departments", "Outcomes in each department.",
               lambda s: [departments_table(s)], school_only=True),
    ReportKind("timeline", "Timeline", "Submissions and decisions over time.",
               lambda s: [timeline_table(s), turnaround_table(s)]),
    ReportKind("reasons", "Why not accepted", "Kinds of reason, with examples.",
               lambda s: [reasons_table(s)]),
    ReportKind("accepted", "What gets accepted", "Issuers and kinds of document, every category.",
               lambda s: [accepted_table(s), kinds_table(s)]),
    ReportKind("staff", "Reviewers", "Each reviewer's work and speed.", lambda s: [staff_table(s)]),
    ReportKind("attention", "Waiting longest", "What has waited longest in review.",
               lambda s: [attention_table(s)]),
    ReportKind("courses", "Courses matched", "The courses claims were matched to.",
               lambda s: [courses_table(s)]),
)
BY_KEY: dict[str, ReportKind] = {kind.key: kind for kind in REPORTS}


def available(snapshot_or_reach: Snapshot | Reach) -> list[dict[str, str]]:
    """The reports this reader may download, for the page's list."""
    reach = (
        snapshot_or_reach.viewer.reach
        if isinstance(snapshot_or_reach, Snapshot)
        else snapshot_or_reach
    )
    return [
        {"key": kind.key, "title": kind.title, "description": kind.description}
        for kind in REPORTS
        if reach is Reach.SCHOOL or not kind.school_only
    ]


class UnknownReport(LookupError):
    """A report this reader may not have, or that does not exist."""


def tables_for(key: str, snapshot: Snapshot) -> list[Table]:
    """The tables of one report, for this reader."""
    kind = BY_KEY.get(key)
    if kind is None or (kind.school_only and snapshot.viewer.reach is not Reach.SCHOOL):
        raise UnknownReport(key)
    return [table for table in kind.build(snapshot) if table is not None]


# ---------------------------------------------------------------------------
# Writing values
# ---------------------------------------------------------------------------


def _kind_of(column: Column, row: dict[str, Any]) -> str:
    """A cell's kind: the column's, or the row's own for a mixed column."""
    return str(row.get("_kind", "text")) if column.kind == "mixed" else column.kind


def _as_text(value: Any, kind: str) -> str:
    """A value as a CSV cell, or the words a person reads it as."""
    if value is None or value == "":
        return ""
    if kind == "rate":
        return f"{round(float(value) * 100)}%"
    if kind == "days":
        return f"{float(value):.1f}"
    if kind == "yesno":
        return "Yes" if value else "No"
    if kind == "outcome":
        return OUTCOME_LABELS.get(str(value), str(value))
    if isinstance(value, datetime):
        local = to_ist(value)
        return local.strftime("%d %b %Y %H:%M") if local else ""
    if isinstance(value, (list, tuple)):
        return _joined([str(item) for item in value])
    return str(value)


def _guarded(text: str) -> str:
    """Text that no spreadsheet will run as a formula."""
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def to_csv(table: Table) -> bytes:
    """One table as a CSV file Excel opens cleanly: UTF-8 with its marker, CRLF lines."""
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow([column.title.strip() for column in table.columns])
    for row in table.rows:
        writer.writerow(
            [
                _guarded(_as_text(row.get(column.key), _kind_of(column, row)))
                for column in table.columns
            ]
        )
    return ("﻿" + stream.getvalue()).encode("utf-8")


def to_zip(tables: Sequence[Table]) -> bytes:
    """Several tables as a ZIP of CSV files: the master report in CSV."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, table in enumerate(tables, start=1):
            archive.writestr(f"{index:02d}-{table.key}.csv", to_csv(table))
    return stream.getvalue()


@dataclass(frozen=True)
class Cover:
    """What the first sheet of a workbook says about it."""

    title: str
    scope: str
    filters: str
    prepared_for: str
    prepared_on: datetime
    notes: tuple[str, ...] = field(default_factory=tuple)


def _sheet_names(tables: Sequence[Table], reserved: Sequence[str] = ()) -> list[str]:
    """A unique, Excel-legal sheet name for each table."""
    taken = {name.casefold() for name in reserved}
    names = []
    for table in tables:
        base = "".join(" " if char in FORBIDDEN_IN_SHEET else char for char in table.title)
        base = " ".join(base.split())[:MAX_SHEET_NAME] or "Sheet"
        name, counter = base, 2
        while name.casefold() in taken:
            suffix = f" {counter}"
            name = base[: MAX_SHEET_NAME - len(suffix)] + suffix
            counter += 1
        taken.add(name.casefold())
        names.append(name)
    return names


def _excel_value(value: Any, kind: str) -> Any:
    """A value as Excel should hold it: a number, a date, or text."""
    if value is None:
        return None
    if isinstance(value, datetime):
        local = to_ist(value)
        return local.replace(tzinfo=None) if local else None
    if kind == "yesno":
        return "Yes" if value else "No"
    if kind == "outcome":
        return OUTCOME_LABELS.get(str(value), str(value))
    if kind in ("int",) and isinstance(value, (int, float)):
        return value
    if kind in ("rate", "days") and isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (list, tuple)):
        return _joined([str(item) for item in value])
    return value


NUMBER_FORMATS = {
    "int": "0",
    "days": "0.0",
    "rate": "0%",
    "datetime": "dd mmm yyyy hh:mm",
}


def _write_cell(sheet, row: int, column: int, value: Any, kind: str):
    """Write one cell, guarding text and formatting numbers."""
    cell = sheet.cell(row=row, column=column, value=_excel_value(value, kind))
    if isinstance(cell.value, str) and cell.value.startswith(FORMULA_STARTS):
        cell.data_type = "s"
        cell.quotePrefix = True
    number_format = NUMBER_FORMATS.get(kind)
    if number_format and cell.value is not None and not isinstance(cell.value, str):
        cell.number_format = number_format
    return cell


def _widths(table: Table) -> list[int]:
    """Each column's width: its longest cell, within bounds."""
    widths = []
    for column in table.columns:
        longest = len(column.title)
        for row in table.rows[:500]:
            longest = max(longest, len(_as_text(row.get(column.key), _kind_of(column, row))))
        limit = WIDE_TEXT if column.wide else MAX_WIDTH
        widths.append(max(MIN_WIDTH, min(limit, longest + 2)))
    return widths


def to_xlsx(tables: Sequence[Table], cover: Cover, designed: bool = True) -> bytes:
    """The tables as one workbook. Designed: a cover, styled sheets and charts."""
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.properties.title = cover.title
    workbook.properties.creator = "EDU Revolution"
    workbook.properties.subject = cover.scope
    first = workbook.active
    if designed:
        first.title = "Overview"
        names = _sheet_names(tables, reserved=("Overview",))
        for table, name in zip(tables, names, strict=True):
            _designed_sheet(workbook.create_sheet(name), table)
        _cover_sheet(first, cover, tables, names, workbook)
    else:
        names = _sheet_names(tables)
        for index, (table, name) in enumerate(zip(tables, names, strict=True)):
            sheet = first if index == 0 else workbook.create_sheet(name)
            sheet.title = name
            _plain_sheet(sheet, table)
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def _plain_sheet(sheet, table: Table) -> None:
    """A table with a bold header and nothing else."""
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    for index, column in enumerate(table.columns, start=1):
        sheet.cell(row=1, column=index, value=column.title.strip()).font = Font(bold=True)
    for offset, row in enumerate(table.rows, start=2):
        for index, column in enumerate(table.columns, start=1):
            _write_cell(sheet, offset, index, row.get(column.key), _kind_of(column, row))
    for index, width in enumerate(_widths(table), start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    if table.rows:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(table.columns))}{len(table.rows) + 1}"


# Where a designed sheet's table starts: a title band, a note, a gap, the header.
HEADER_ROW = 4


def _designed_sheet(sheet, table: Table) -> None:
    """A table with a title band, a styled header, banded rows and its chart."""
    from openpyxl.formatting.rule import DataBarRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties

    width = max(1, len(table.columns))
    last_letter = get_column_letter(width)
    thin = Side(style="thin", color=RULE)

    sheet.sheet_properties.tabColor = BRAND
    sheet.merge_cells(f"A1:{last_letter}1")
    title = sheet["A1"]
    title.value = table.title
    title.font = Font(bold=True, size=15, color="FFFFFF")
    title.fill = PatternFill("solid", fgColor=INK)
    title.alignment = Alignment(vertical="center", indent=1)
    sheet.row_dimensions[1].height = 28
    if table.note:
        sheet.merge_cells(f"A2:{last_letter}2")
        note = sheet["A2"]
        note.value = table.note
        note.font = Font(italic=True, size=9, color=INK_SOFT)
        note.alignment = Alignment(wrap_text=True, vertical="top", indent=1)
        sheet.row_dimensions[2].height = 30 if len(table.note) > 90 else 18

    header_fill = PatternFill("solid", fgColor=BRAND)
    for index, column in enumerate(table.columns, start=1):
        cell = sheet.cell(row=HEADER_ROW, column=index, value=column.title.strip())
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        horizontal = "left" if column.kind in ("text", "mixed", "outcome") else "center"
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal=horizontal)
        cell.border = Border(bottom=Side(style="medium", color=BRAND_DEEP))
    sheet.row_dimensions[HEADER_ROW].height = 32

    band = PatternFill("solid", fgColor=BAND)
    for offset, row in enumerate(table.rows):
        line = HEADER_ROW + 1 + offset
        for index, column in enumerate(table.columns, start=1):
            kind = _kind_of(column, row)
            cell = _write_cell(sheet, line, index, row.get(column.key), kind)
            cell.border = Border(bottom=thin)
            cell.alignment = Alignment(wrap_text=column.wide, vertical="top")
            if offset % 2:
                cell.fill = band
            if kind == "outcome":
                colour = OUTCOME_COLOURS.get(str(row.get(column.key)), INK_SOFT)
                cell.font = Font(bold=True, color=colour)

    for index, cell_width in enumerate(_widths(table), start=1):
        sheet.column_dimensions[get_column_letter(index)].width = cell_width
    last_row = HEADER_ROW + len(table.rows)
    sheet.freeze_panes = sheet.cell(row=HEADER_ROW + 1, column=1)
    if table.rows:
        sheet.auto_filter.ref = f"A{HEADER_ROW}:{last_letter}{last_row}"
        # A bar inside each count cell of the first count column, so the biggest
        # rows stand out without a chart.
        for index, column in enumerate(table.columns, start=1):
            if column.kind == "int":
                letter = get_column_letter(index)
                sheet.conditional_formatting.add(
                    f"{letter}{HEADER_ROW + 1}:{letter}{last_row}",
                    DataBarRule(start_type="num", start_value=0, end_type="max", color="FDBA74"),
                )
                break
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.print_title_rows = f"{HEADER_ROW}:{HEADER_ROW}"

    if table.chart is not None and len(table.rows) >= 1:
        chart = _chart(sheet, table, table.chart, last_row)
        if chart is not None:
            sheet.add_chart(chart, f"{get_column_letter(width + 2)}{HEADER_ROW}")


def _chart(sheet, table: Table, spec: Chart, last_row: int):
    """An Excel chart over the table's own cells, in the portal's colours."""
    from openpyxl.chart import BarChart, LineChart, Reference

    keys = [column.key for column in table.columns]
    if spec.label not in keys or not all(key in keys for key in spec.series):
        return None
    rows = min(last_row, HEADER_ROW + 40)  # past forty bars a chart is not read
    if spec.kind == "line":
        chart = LineChart()
    else:
        chart = BarChart()
        chart.type = "bar" if spec.kind == "bar" else "col"
        if spec.stacked:
            chart.grouping = "stacked"
            chart.overlap = 100
        chart.gapWidth = 60
    chart.title = spec.title
    chart.style = 10
    chart.height = (
        max(7.5, min(18.0, 0.55 * (rows - HEADER_ROW) + 4)) if spec.kind == "bar" else 8.5
    )
    chart.width = 20
    for key in spec.series:
        column = keys.index(key) + 1
        data = Reference(sheet, min_col=column, min_row=HEADER_ROW, max_row=rows)
        chart.add_data(data, titles_from_data=True)
    labels = Reference(
        sheet, min_col=keys.index(spec.label) + 1, min_row=HEADER_ROW + 1, max_row=rows
    )
    chart.set_categories(labels)
    for key, series in zip(spec.series, chart.series, strict=False):
        colour = OUTCOME_COLOURS.get(key, BRAND)
        series.graphicalProperties.line.solidFill = colour
        if spec.kind == "line":
            series.graphicalProperties.line.width = 28_000
            series.smooth = False
        else:
            series.graphicalProperties.solidFill = colour
    # Recent Excel hides an axis openpyxl leaves unset.
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    if spec.kind == "bar":
        chart.x_axis.scaling.orientation = "maxMin"  # first row at the top, as in the table
    chart.legend.position = "b"
    return chart


def _cover_sheet(
    sheet, cover: Cover, tables: Sequence[Table], names: Sequence[str], workbook
) -> None:
    """The first sheet: what this is, for whom, the key figures, and links to the rest."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    thin = Side(style="thin", color=RULE)
    sheet.sheet_properties.tabColor = INK
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width = 3
    sheet.column_dimensions["B"].width = 44
    sheet.column_dimensions["C"].width = 26
    for letter in "DEFGHIJ":
        sheet.column_dimensions[letter].width = 13

    sheet.merge_cells("B2:J2")
    sheet["B2"].value = f"EDU Revolution · {cover.title}"
    sheet["B2"].font = Font(bold=True, size=20, color="FFFFFF")
    sheet["B2"].fill = PatternFill("solid", fgColor=BRAND)
    sheet["B2"].alignment = Alignment(vertical="center", indent=1)
    sheet.row_dimensions[2].height = 40
    sheet.merge_cells("B3:J3")
    sheet["B3"].value = "Lovely Professional University · Division of Academic Affairs"
    sheet["B3"].font = Font(size=11, color="FFFFFF")
    sheet["B3"].fill = PatternFill("solid", fgColor=INK)
    sheet["B3"].alignment = Alignment(vertical="center", indent=1)
    sheet.row_dimensions[3].height = 22

    facts = (
        ("Scope", cover.scope),
        ("Period and filters", cover.filters),
        ("Prepared for", cover.prepared_for),
        (
            "Prepared on",
            (to_ist(cover.prepared_on) or cover.prepared_on).strftime("%d %b %Y, %H:%M IST"),
        ),
    )
    line = 5
    for label, value in facts:
        sheet.cell(row=line, column=2, value=label).font = Font(bold=True, color=INK_SOFT)
        cell = sheet.cell(row=line, column=3, value=value)
        cell.font = Font(color=INK)
        sheet.merge_cells(start_row=line, start_column=3, end_row=line, end_column=10)
        line += 1

    line += 1
    summary = next((table for table in tables if table.key == "summary"), None)
    if summary is not None:
        heading = sheet.cell(row=line, column=2, value="Key figures")
        heading.font = Font(bold=True, size=13, color=BRAND_DEEP)
        line += 1
        for offset, row in enumerate(summary.rows):
            label = sheet.cell(row=line, column=2, value=row["measure"])
            value = _write_cell(sheet, line, 3, row["value"], str(row.get("_kind", "text")))
            value.font = Font(bold=True, size=12, color=INK)
            value.alignment = Alignment(horizontal="right")
            for cell in (label, value):
                cell.border = Border(bottom=thin)
                if offset % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor=WASH)
            line += 1

    line += 1
    sheet.cell(row=line, column=2, value="Sheets in this report").font = Font(
        bold=True, size=13, color=BRAND_DEEP
    )
    line += 1
    for table, name in zip(tables, names, strict=True):
        link = sheet.cell(row=line, column=2, value=table.title)
        link.hyperlink = f"#'{name}'!A1"
        link.font = Font(color="1D4ED8", underline="single")
        note = sheet.cell(row=line, column=3, value=table.note[:140] if table.note else "")
        note.font = Font(size=9, color=INK_SOFT)
        sheet.merge_cells(start_row=line, start_column=3, end_row=line, end_column=10)
        line += 1

    line += 1
    for text in cover.notes:
        cell = sheet.cell(row=line, column=2, value=text)
        cell.font = Font(italic=True, size=9, color=INK_SOFT)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.merge_cells(start_row=line, start_column=2, end_row=line, end_column=10)
        sheet.row_dimensions[line].height = 26
        line += 1

    # The two charts a reader wants first, drawn again on the cover from their sheets.
    anchor_row = 5
    for key in ("categories", "timeline"):
        if key not in {table.key for table in tables}:
            continue
        index = [table.key for table in tables].index(key)
        source = workbook[names[index]]
        table = tables[index]
        if table.chart is None or not table.rows:
            continue
        chart = _chart(source, table, table.chart, HEADER_ROW + len(table.rows))
        if chart is not None:
            chart.width = 17
            chart.height = 8
            sheet.add_chart(chart, f"L{anchor_row}")
            anchor_row += 17


def filename_for(key: str, extension: str, scope: str, day: datetime, detail: str = "") -> str:
    """A file name that says what the file is: edurev-master-all-departments-2026-09-25.xlsx.

    ``detail`` names a narrowing ("cse nptel rejected"), which then stands in for the
    scope: it says more about a filtered file than "all departments" does.
    """
    words = re.sub(r"[^a-z0-9]+", " ", (detail or scope).casefold()).split()
    slug = ""
    for word in words:  # whole words only, up to forty characters
        if len(slug) + len(word) + 1 > 40:
            break
        slug = f"{slug}-{word}" if slug else word
    slug = slug or "report"
    stamp = (to_ist(day) or day).strftime("%Y-%m-%d")
    return f"edurev-{key}-{slug}-{stamp}.{extension}"


def cover_for(snapshot: Snapshot, key: str) -> Cover:
    """The cover of one reader's report."""
    viewer = snapshot.viewer
    notes = [
        "Every figure counts what reviewers recorded in the portal. Nothing in this file "
        "is a decision, and nothing here was written to any University system.",
    ]
    if not viewer.sees_names_beside_outcomes:
        notes.append(
            "On a Head of Department's report, names are not shown beside outcomes: you "
            "review these students' next nominations."
        )
    if any(fact.sample for fact in snapshot.nominations):
        notes.append(
            "Includes sample nominations written for demonstrations; "
            "the Sample data column marks them."
        )
    return Cover(
        title=BY_KEY[key].title if key in BY_KEY else "Report",
        scope=viewer.scope_label,
        filters=snapshot.filters.describe(),
        prepared_for=f"{viewer.name}, {viewer.designation}",
        prepared_on=snapshot.generated_at,
        notes=tuple(notes),
    )


@dataclass(frozen=True)
class ReportFile:
    """One built file, ready to send."""

    filename: str
    media_type: str
    body: bytes
    rows: int


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV = "text/csv; charset=utf-8"
ZIP = "application/zip"


def build(
    key: str, snapshot: Snapshot, output: str = "xlsx", designed: bool = True, detail: str = ""
) -> ReportFile:
    """One report for this reader, as a file."""
    tables = tables_for(key, snapshot)
    rows = sum(len(table.rows) for table in tables)
    scope = snapshot.viewer.scope_label
    stamp = snapshot.generated_at
    if output == "csv":
        if len(tables) == 1:
            return ReportFile(
                filename_for(key, "csv", scope, stamp, detail), CSV, to_csv(tables[0]), rows
            )
        return ReportFile(filename_for(key, "zip", scope, stamp, detail), ZIP, to_zip(tables), rows)
    body = to_xlsx(tables, cover_for(snapshot, key), designed=designed)
    return ReportFile(filename_for(key, "xlsx", scope, stamp, detail), XLSX, body, rows)


__all__ = [
    "BY_KEY",
    "CSV",
    "REPORTS",
    "XLSX",
    "ZIP",
    "Chart",
    "Column",
    "Cover",
    "ReportFile",
    "ReportKind",
    "Table",
    "UnknownReport",
    "available",
    "build",
    "cover_for",
    "filename_for",
    "tables_for",
    "to_csv",
    "to_xlsx",
    "to_zip",
]
