"""The figures on the analytics page, each counted from one snapshot.

Every function here takes a ``Snapshot`` (``facts.py``), already narrowed to the
reader's reach and filters, and returns plain data: the page draws it, the reports
write it, and the assistant quotes it. One set of functions for all three, so a
number on the screen and the same number in a downloaded file cannot disagree.

Two rules run through the file:

* **A rate is only given with what it is a rate of.** An acceptance rate is
  accepted over *decided* (accepted plus rejected); a nomination still in review
  or returned is neither, and counting it would read as a refusal.
* **Names beside outcomes only for the school-wide desks** (``Viewer``). Where a
  Head of Department's page lists people, it lists how many nominations each
  made, and nothing about what was decided.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any

from src.analytics.facts import (
    NO_DOCUMENT,
    OUTCOME_LABELS,
    OUTCOMES,
    NominationFact,
    Snapshot,
    days_between,
    to_ist,
)
from src.analytics.reasons import Reason, count_themes, count_words, name_patterns, redact
from src.analytics.scope import NOT_ALLOCATED, Reach
from src.routing.assign import capacity as routing_capacity
from src.workflow.models import Action, Role, Stage

# A nomination waiting on one desk longer than this is shown as needing attention.
LONG_WAIT_DAYS = 7
# How the page groups nominations by how long they have waited.
AGE_BANDS: tuple[tuple[str, float, float], ...] = (
    ("Under 3 days", 0.0, 3.0),
    ("3 to 7 days", 3.0, 7.0),
    ("1 to 2 weeks", 7.0, 14.0),
    ("Over 2 weeks", 14.0, math.inf),
)
# Rows in a "most" list on the page. Reports carry every row.
TOP = 10
TOP_PER_CATEGORY = 5
# Past this many buckets a timeline is unreadable; the unit grows instead.
MAX_BUCKETS = 60


def rate(part: int, whole: int) -> float | None:
    """A share between 0 and 1, or None when there is nothing to divide."""
    return round(part / whole, 4) if whole else None


def middle(values: Iterable[float | None]) -> float | None:
    """The median of the values present, to one decimal, or None."""
    present = [value for value in values if value is not None]
    return round(median(present), 1) if present else None


def ninetieth(values: Iterable[float | None]) -> float | None:
    """The 90th percentile by nearest rank, to one decimal, or None."""
    present = sorted(value for value in values if value is not None)
    if not present:
        return None
    rank = max(1, math.ceil(0.9 * len(present)))
    return round(present[rank - 1], 1)


def submitted(snapshot: Snapshot) -> list[NominationFact]:
    """Every nomination that ever left the student's hands."""
    return [fact for fact in snapshot.nominations if fact.submitted]


def outcome_counts(facts: Iterable[NominationFact]) -> dict[str, int]:
    """How many stand at each outcome, every outcome present."""
    counted = Counter(fact.outcome for fact in facts)
    return {outcome: counted.get(outcome, 0) for outcome in OUTCOMES}


def _row(facts: Sequence[NominationFact]) -> dict[str, Any]:
    """The counts every breakdown row carries."""
    counts = outcome_counts(facts)
    decided = counts["accepted"] + counts["rejected"]
    return {
        "submitted": len(facts),
        **counts,
        "acceptance_rate": rate(counts["accepted"], decided),
        "median_days": middle(fact.days_to_decision for fact in facts),
    }


# ---------------------------------------------------------------------------
# Headline, funnel and breakdowns
# ---------------------------------------------------------------------------


def headline(snapshot: Snapshot) -> dict[str, Any]:
    """The figures across the top of the page."""
    sent = submitted(snapshot)
    counts = outcome_counts(sent)
    decided = counts["accepted"] + counts["rejected"]
    return {
        "school_registered": snapshot.school_registered,
        "registered": snapshot.reach_registered,
        "applied": len({fact.student_id for fact in sent}),
        "submitted": len(sent),
        **counts,
        "decided": decided,
        "acceptance_rate": rate(counts["accepted"], decided),
        "median_days_to_decision": middle(fact.days_to_decision for fact in sent),
        "waiting_over_a_week": sum(
            1
            for fact in sent
            if fact.outcome == "in_review" and (fact.days_waiting or 0.0) > LONG_WAIT_DAYS
        ),
        # Counted, never listed: a draft is the student's until they submit it.
        "drafts": sum(1 for fact in snapshot.nominations if not fact.submitted),
        "samples": sum(1 for fact in snapshot.nominations if fact.sample),
    }


def funnel(snapshot: Snapshot) -> list[dict[str, Any]]:
    """How far students get: registered, started, submitted, decided, accepted."""
    started = {fact.student_id for fact in snapshot.nominations}
    sent = {fact.student_id for fact in snapshot.nominations if fact.submitted}
    decided = {fact.student_id for fact in snapshot.nominations if fact.decided}
    accepted = {fact.student_id for fact in snapshot.nominations if fact.outcome == "accepted"}
    return [
        {"step": "Registered on EDU Revolution", "students": snapshot.reach_registered},
        {"step": "Started a nomination", "students": len(started)},
        {"step": "Submitted one", "students": len(sent)},
        {"step": "Had one decided", "students": len(decided)},
        {"step": "Had one accepted", "students": len(accepted)},
    ]


def by_category(snapshot: Snapshot) -> list[dict[str, Any]]:
    """Every category anything was submitted in, busiest first."""
    grouped: dict[str, list[NominationFact]] = defaultdict(list)
    for fact in submitted(snapshot):
        grouped[fact.category].append(fact)
    rows = [
        {"category": category, "label": facts[0].category_label, **_row(facts)}
        for category, facts in grouped.items()
    ]
    return sorted(rows, key=lambda row: (-row["submitted"], row["label"]))


def by_department(snapshot: Snapshot) -> list[dict[str, Any]]:
    """Every department in reach, with its registered students and its outcomes."""
    grouped: dict[str, list[NominationFact]] = defaultdict(list)
    for fact in submitted(snapshot):
        grouped[fact.department].append(fact)
    registered = Counter(item.department for item in snapshot.students if item.registered)
    labels = set(grouped) | set(registered)
    if snapshot.viewer.reach is Reach.SCHOOL and not snapshot.filters.departments:
        labels |= {label for label in snapshot.departments if label != NOT_ALLOCATED}
    rows = [
        {
            "department": label,
            "registered": registered.get(label, 0),
            "applied": len({fact.student_id for fact in grouped.get(label, [])}),
            **_row(grouped.get(label, [])),
        }
        for label in labels
    ]
    # The unallocated go last whatever their size: they are a to-do, not a department.
    return sorted(
        rows,
        key=lambda row: (row["department"] == NOT_ALLOCATED, -row["submitted"], row["department"]),
    )


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------


def _unit_for(first: date, last: date) -> str:
    """Days for a month or so, weeks for half a year, months beyond."""
    span = (last - first).days + 1
    if span <= 45:
        return "day"
    if span <= 26 * 7:
        return "week"
    return "month"


def _bucket_start(day: date, unit: str) -> date:
    """The first day of the bucket a day falls in. Weeks start on Monday."""
    if unit == "day":
        return day
    if unit == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1)


def _next_bucket(start: date, unit: str) -> date:
    """The first day of the bucket after this one."""
    if unit == "day":
        return start + timedelta(days=1)
    if unit == "week":
        return start + timedelta(days=7)
    return (start.replace(day=28) + timedelta(days=4)).replace(day=1)


def _bucket_label(start: date, unit: str) -> str:
    """How a bucket is named on the axis."""
    if unit == "day":
        return start.strftime("%d %b").lstrip("0")
    if unit == "week":
        return "Week of " + start.strftime("%d %b").lstrip("0")
    return start.strftime("%b %Y")


def timeline(snapshot: Snapshot, unit: str | None = None) -> dict[str, Any]:
    """Submissions and decisions over time, bucketed so the line stays readable.

    A submission is counted on the day of its *first* submission, so a nomination
    returned and sent again is one claim, not two. Decisions are counted on the
    day of the move: accepted, rejected, returned.
    """
    filters = snapshot.filters
    moments: list[tuple[date, str]] = []
    submitted_before: set[str] = set()
    # Every event is walked, not only those inside the period: a nomination first
    # submitted before the period and sent again inside it is a resubmission there.
    for event in snapshot.events:
        first = False
        if event.action is Action.SUBMIT:
            first = event.nomination_id not in submitted_before
            submitted_before.add(event.nomination_id)
        if not filters.in_period(event.at):
            continue
        day = to_ist(event.at).date()  # type: ignore[union-attr]
        if event.action is Action.SUBMIT:
            moments.append((day, "submitted" if first else "resubmitted"))
        elif event.destination is Stage.ACCEPTED:
            moments.append((day, "accepted"))
        elif event.destination is Stage.REJECTED:
            moments.append((day, "rejected"))
        elif event.destination is Stage.RETURNED:
            moments.append((day, "returned"))
        elif event.action is Action.HOLD:
            moments.append((day, "held"))
    series = ("submitted", "accepted", "rejected", "returned", "held")
    if not moments:
        return {"unit": unit or "day", "buckets": [], "series": list(series)}

    first = filters.start or min(day for day, _ in moments)
    last = filters.end or max(day for day, _ in moments)
    chosen = unit or _unit_for(first, last)
    starts: list[date] = []
    cursor = _bucket_start(first, chosen)
    while cursor <= last and len(starts) < MAX_BUCKETS * 3:
        starts.append(cursor)
        cursor = _next_bucket(cursor, chosen)
    if len(starts) > MAX_BUCKETS and chosen != "month":
        return timeline(snapshot, "week" if chosen == "day" else "month")

    counts: dict[date, Counter[str]] = {start: Counter() for start in starts}
    for day, kind in moments:
        start = _bucket_start(day, chosen)
        if start in counts:
            counts[start][kind] += 1
    return {
        "unit": chosen,
        "series": list(series),
        "buckets": [
            {
                "start": start.isoformat(),
                "label": _bucket_label(start, chosen),
                **{kind: counts[start].get(kind, 0) for kind in (*series, "resubmitted")},
            }
            for start in starts
        ],
    }


def turnaround(snapshot: Snapshot) -> list[dict[str, Any]]:
    """How long each desk takes, from reaching it to acting on it."""
    by_nomination: dict[str, list] = defaultdict(list)
    for event in snapshot.events:
        by_nomination[event.nomination_id].append(event)
    committee: list[float] = []
    incharge: list[float] = []
    for events in by_nomination.values():
        arrived_committee = None
        arrived_incharge = None
        for event in events:
            if event.action is Action.SUBMIT:
                arrived_committee = event.at
            elif event.actor_role is Role.COMMITTEE and arrived_committee is not None:
                if snapshot.filters.in_period(event.at):
                    committee.append(days_between(arrived_committee, event.at) or 0.0)
                if event.action is Action.APPROVE:
                    arrived_incharge = event.at
                arrived_committee = None
            elif event.actor_role is Role.INCHARGE and arrived_incharge is not None:
                if snapshot.filters.in_period(event.at):
                    incharge.append(days_between(arrived_incharge, event.at) or 0.0)
                arrived_incharge = None
    overall = [fact.days_to_decision for fact in submitted(snapshot)]
    return [
        {"stage": "Head of Department", "decisions": len(committee),
         "median_days": middle(committee), "p90_days": ninetieth(committee)},
        {"stage": "Category Incharge", "decisions": len(incharge),
         "median_days": middle(incharge), "p90_days": ninetieth(incharge)},
        {"stage": "Submission to final decision",
         "decisions": sum(1 for value in overall if value is not None),
         "median_days": middle(overall), "p90_days": ninetieth(overall)},
    ]


def aging(snapshot: Snapshot) -> dict[str, Any]:
    """What is in review now: how long it has waited, and where."""
    open_now = [fact for fact in submitted(snapshot) if fact.outcome == "in_review"]
    bands = [
        {
            "band": label,
            "count": sum(1 for fact in open_now if low <= (fact.days_waiting or 0.0) < high),
        }
        for label, low, high in AGE_BANDS
    ]
    where = Counter(fact.where_now for fact in open_now)
    held = [fact for fact in submitted(snapshot) if fact.outcome == "on_hold"]
    now = snapshot.generated_at
    return {
        "open": len(open_now),
        "bands": bands,
        "where": [{"where": key, "count": value} for key, value in where.most_common()],
        "on_hold": len(held),
        "hold_ended": sum(
            1 for fact in held if fact.hold_until is not None and fact.hold_until < now
        ),
    }


# ---------------------------------------------------------------------------
# What gets accepted, and why claims are not
# ---------------------------------------------------------------------------


def _issuer_key(name: str) -> str:
    """An issuer's name folded for counting: "NPTEL" and "nptel " are one issuer."""
    return " ".join(name.split()).casefold()


def _ranked(
    facts: Sequence[NominationFact], keys_of: Callable[[NominationFact], set[str]], limit: int
) -> list[dict[str, Any]]:
    """Rows for "what gets accepted": each key's nominations and how they stood."""
    rows: dict[str, dict[str, Any]] = {}
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for fact in facts:
        for key in keys_of(fact):
            folded = _issuer_key(key)
            spellings[folded][key] += 1
            row = rows.setdefault(folded, {"submitted": 0, **dict.fromkeys(OUTCOMES, 0)})
            row["submitted"] += 1
            row[fact.outcome] += 1
    ranked = []
    for folded, row in rows.items():
        decided = row["accepted"] + row["rejected"]
        ranked.append(
            {
                "name": spellings[folded].most_common(1)[0][0],
                **row,
                "acceptance_rate": rate(row["accepted"], decided),
            }
        )
    ranked.sort(key=lambda row: (-row["accepted"], -row["submitted"], row["name"].casefold()))
    return ranked[:limit] if limit else ranked


def _issuers(fact: NominationFact) -> set[str]:
    """The issuers printed on a nomination's documents, once each."""
    return {document.issuer for document in fact.documents if document.issuer} or (
        set() if fact.documents else {NO_DOCUMENT}
    )


def _kinds(fact: NominationFact) -> set[str]:
    """The kinds of document in a nomination, once each."""
    return {document.kind for document in fact.documents} or {NO_DOCUMENT}


def accepted_most(snapshot: Snapshot, limit: int = TOP_PER_CATEGORY) -> dict[str, Any]:
    """What gets accepted, in every category: issuers, and kinds of document.

    Not only certificates: an internship's company, a community-service NGO, a
    journal, a patent office and a bank are each the issuer printed on the page,
    and each category lists its own.
    """
    sent = submitted(snapshot)
    grouped: dict[str, list[NominationFact]] = defaultdict(list)
    for fact in sent:
        grouped[fact.category].append(fact)
    categories = []
    for category, facts in grouped.items():
        categories.append(
            {
                "category": category,
                "label": facts[0].category_label,
                "submitted": len(facts),
                "accepted": sum(1 for fact in facts if fact.outcome == "accepted"),
                "issuers": _ranked(facts, _issuers, limit),
                "kinds": _ranked(facts, _kinds, limit),
            }
        )
    categories.sort(key=lambda row: (-row["accepted"], -row["submitted"], row["label"]))
    return {
        "overall_issuers": _ranked(sent, _issuers, TOP),
        "categories": categories,
    }


def student_names(snapshot: Snapshot):
    """One pattern matching every student's name in reach, for redaction."""
    return name_patterns(item.name for item in snapshot.students)


def reasons_of(snapshot: Snapshot) -> list[Reason]:
    """Every standing rejection and return reason in reach, redacted, newest first."""
    names = student_names(snapshot)
    found = [
        (
            fact.decided_at or fact.committee_at or fact.incharge_at or fact.created_at,
            Reason(
                text=redact(fact.reason, names),
                category_label=fact.category_label,
                outcome=fact.outcome,
                desk=fact.reason_desk,
            ),
        )
        for fact in submitted(snapshot)
        if fact.outcome in ("rejected", "returned", "on_hold") and fact.reason.strip()
    ]
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [reason for _, reason in found]


def reasons(snapshot: Snapshot) -> dict[str, Any]:
    """Why claims were rejected or returned: kinds of reason, by category and by desk."""
    collected = reasons_of(snapshot)
    by_category: dict[str, list[Reason]] = defaultdict(list)
    for reason in collected:
        by_category[reason.category_label].append(reason)
    desks = Counter(
        reason.desk or "Not recorded" for reason in collected if reason.outcome == "rejected"
    )
    return {
        "rejected": sum(1 for reason in collected if reason.outcome == "rejected"),
        "returned": sum(1 for reason in collected if reason.outcome == "returned"),
        "on_hold": sum(1 for reason in collected if reason.outcome == "on_hold"),
        "themes": [theme.to_json() for theme in count_themes(collected)],
        # The words of the word cloud: redacted, once per reason, two reasons or more.
        "words": count_words(collected),
        "by_category": [
            {
                "label": label,
                "count": len(items),
                "themes": [theme.to_json() for theme in count_themes(items)[:3]],
            }
            for label, items in sorted(by_category.items(), key=lambda pair: -len(pair[1]))
        ],
        "rejected_at": [{"desk": desk, "count": count} for desk, count in desks.most_common()],
        # Came back after a return and went on to be accepted: remediation working.
        "resubmitted_then_accepted": sum(
            1 for fact in submitted(snapshot) if fact.returned_count and fact.outcome == "accepted"
        ),
    }


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------


def applicants(snapshot: Snapshot, limit: int = TOP) -> list[dict[str, Any]]:
    """Who applied most. For a Head of Department: names and counts, nothing decided.

    A Head of Department's list ignores any outcome filter, so it can never become
    a list of who was rejected most (``Snapshot.without_outcomes``).
    """
    if not snapshot.viewer.sees_names_beside_outcomes:
        snapshot = snapshot.without_outcomes()
    grouped: dict[str, list[NominationFact]] = defaultdict(list)
    for fact in submitted(snapshot):
        grouped[fact.student_id].append(fact)
    students = {item.student_id: item for item in snapshot.students}
    rows = []
    for student_id, facts in grouped.items():
        student = students.get(student_id)
        row: dict[str, Any] = {
            "name": (student.name if student else "") or "Name not stated",
            "registration_number": student.registration_number if student else "",
            "programme": student.programme if student else "",
            "submitted": len(facts),
            "categories": len({fact.category for fact in facts}),
        }
        if snapshot.viewer.sees_names_beside_outcomes:
            row.update(outcome_counts(facts))
            row["department"] = student.department if student else NOT_ALLOCATED
        rows.append(row)
    rows.sort(key=lambda row: (-row["submitted"], -row["categories"], row["name"].casefold()))
    return rows[:limit] if limit else rows


def students(snapshot: Snapshot) -> list[dict[str, Any]]:
    """Every student in reach with what was decided about them. School-wide desks only."""
    if not snapshot.viewer.sees_names_beside_outcomes:
        return []
    grouped: dict[str, list[NominationFact]] = defaultdict(list)
    for fact in submitted(snapshot):
        grouped[fact.student_id].append(fact)
    rows = []
    for item in snapshot.students:
        facts = grouped.get(item.student_id, [])
        if (
            snapshot.filters.categories or snapshot.filters.outcomes or snapshot.filters.start
            or snapshot.filters.end
        ) and not facts:
            continue
        moments = [
            moment
            for fact in facts
            for moment in (fact.decided_at, fact.last_submitted_at, fact.submitted_at)
            if moment is not None
        ]
        rows.append(
            {
                "registration_number": item.registration_number,
                "name": item.name or "Name not stated",
                "programme": item.programme,
                "department": item.department,
                "allocated_hod": item.allocated_hod,
                "registered": item.registered,
                "submitted": len(facts),
                **outcome_counts(facts),
                "categories": sorted({fact.category_label for fact in facts}),
                "last_activity": max(moments).isoformat() if moments else None,
            }
        )
    rows.sort(key=lambda row: (-row["submitted"], row["name"].casefold()))
    return rows


def student_record(snapshot: Snapshot, registration_number: str) -> dict[str, Any] | None:
    """One student's nominations, for the school-wide desks' drill-down."""
    if not snapshot.viewer.sees_names_beside_outcomes:
        return None
    wanted = registration_number.strip()
    student = next(
        (item for item in snapshot.students if item.registration_number == wanted), None
    )
    if student is None:
        return None
    facts = [
        fact
        for fact in snapshot.nominations
        if fact.student_id == student.student_id and fact.submitted
    ]
    facts.sort(key=lambda fact: fact.submitted_at or fact.created_at, reverse=True)
    return {
        "registration_number": student.registration_number,
        "name": student.name or "Name not stated",
        "programme": student.programme,
        "department": student.department,
        "allocated_hod": student.allocated_hod,
        "registered": student.registered,
        "nominations": [
            {
                "title": fact.title,
                "category": fact.category_label,
                "outcome": OUTCOME_LABELS[fact.outcome],
                "where_now": fact.where_now,
                "submitted_at": fact.submitted_at.isoformat() if fact.submitted_at else None,
                "decided_at": fact.decided_at.isoformat() if fact.decided_at else None,
                "reason": fact.reason,
                "documents": [
                    {"kind": document.kind, "issuer": document.issuer}
                    for document in fact.documents
                ],
            }
            for fact in facts
        ],
    }


def staff(snapshot: Snapshot) -> list[dict[str, Any]]:
    """Every reviewer's work: what is on their desk, what they decided, how fast.

    The school-wide desks see every Head of Department, Committee member and
    Category Incharge. A Head of Department sees their own desk only, which
    ``Snapshot.own_desk`` already holds.
    """
    if snapshot.viewer.reach is not Reach.SCHOOL:
        return []
    by_nomination: dict[str, list] = defaultdict(list)
    for event in snapshot.events:
        by_nomination[event.nomination_id].append(event)
    acted: dict[str, Counter[str]] = defaultdict(Counter)
    took: dict[str, list[float]] = defaultdict(list)
    for events in by_nomination.values():
        arrived_committee = None
        arrived_incharge = None
        for event in events:
            if event.action is Action.SUBMIT:
                arrived_committee = event.at
                continue
            if event.actor_role is Role.COMMITTEE:
                start, arrived_committee = arrived_committee, None
                if event.action is Action.APPROVE:
                    arrived_incharge = event.at
                if event.action is Action.EXTEND:
                    # Moving a deadline is not a decision, and takes no time to count.
                    start = None
            elif event.actor_role is Role.INCHARGE:
                start, arrived_incharge = arrived_incharge, None
            else:
                continue
            if not snapshot.filters.in_period(event.at):
                continue
            acted[event.actor_id][event.action.value] += 1
            if start is not None:
                took[event.actor_id].append(days_between(start, event.at) or 0.0)

    open_by: dict[str, list[float]] = defaultdict(list)
    for fact in snapshot.nominations:
        if fact.stage is Stage.COMMITTEE_REVIEW and fact.desk_holder:
            open_by[fact.desk_holder].append(fact.days_waiting or 0.0)
    open_by_category: dict[str, list[float]] = defaultdict(list)
    for fact in snapshot.nominations:
        if fact.stage is Stage.INCHARGE_REVIEW:
            open_by_category[fact.category].append(fact.days_waiting or 0.0)

    capacity = routing_capacity()
    rows = []
    handles = set(snapshot.reviewers) | set(acted)
    for handle in handles:
        reviewer = snapshot.reviewers.get(handle)
        role = reviewer.role if reviewer else None
        is_incharge = role is Role.INCHARGE
        waiting = (
            open_by_category.get(reviewer.category, [])
            if is_incharge and reviewer
            else open_by.get(handle, [])
        )
        counts = acted.get(handle, Counter())
        decided = sum(counts.values())
        if reviewer is None and not decided:
            continue
        rows.append(
            {
                "name": snapshot.reviewer_name(handle),
                "desk": (
                    "Category Incharge" if is_incharge
                    else (reviewer.designation if reviewer else "Standing Committee")
                ),
                "department": (
                    reviewer.category_label if is_incharge and reviewer
                    else (reviewer.department if reviewer else "")
                ),
                "open_now": len(waiting),
                "oldest_open_days": round(max(waiting), 1) if waiting else None,
                "passed_on": counts.get("approve", 0) if not is_incharge else 0,
                "accepted": counts.get("approve", 0) if is_incharge else 0,
                "returned": counts.get("return", 0),
                "rejected": counts.get("reject", 0),
                "held": counts.get("hold", 0),
                "decided": decided - counts.get("hold", 0) - counts.get("extend", 0),
                "median_days": middle(took.get(handle, [])),
                "capacity": capacity if reviewer is not None and reviewer.is_hod else None,
            }
        )
    rows.sort(key=lambda row: (-row["decided"], -row["open_now"], row["name"].casefold()))
    return rows


# ---------------------------------------------------------------------------
# Courses, checks, reuse, and what needs attention
# ---------------------------------------------------------------------------


def courses(snapshot: Snapshot, limit: int = TOP) -> list[dict[str, Any]]:
    """The courses claims were matched to. The Head of School decides the mapping."""
    grouped: dict[str, list[NominationFact]] = defaultdict(list)
    for fact in submitted(snapshot):
        if fact.course:
            grouped[fact.course].append(fact)
    rows = [
        {
            "course": course,
            "submitted": len(facts),
            "accepted": sum(1 for fact in facts if fact.outcome == "accepted"),
        }
        for course, facts in grouped.items()
    ]
    rows.sort(key=lambda row: (-row["submitted"], row["course"]))
    return rows[:limit] if limit else rows


def checks(snapshot: Snapshot) -> dict[str, Any]:
    """How much of the reading the issuers' own pages settled, and how much reuse there was."""
    sent = submitted(snapshot)
    documents = [document for fact in sent for document in fact.documents]
    confirmed = sum(1 for document in documents if document.confirmed_by_issuer)
    return {
        "documents": len(documents),
        "confirmed_by_issuer": confirmed,
        "confirmed_share": rate(confirmed, len(documents)),
        "nominations_fully_confirmed": sum(
            1
            for fact in sent
            if fact.documents and all(document.confirmed_by_issuer for document in fact.documents)
        ),
        # A document whose bytes or certificate ID appear in another nomination.
        # Counted only: it is a fact about a document, never about a person.
        "documents_used_before": sum(1 for fact in sent if fact.reused_document),
    }


def attention(snapshot: Snapshot, limit: int = TOP) -> dict[str, Any]:
    """What has waited longest, and which desks are full.

    The school-wide desks see whose and which; a Head of Department sees the
    category, the desk and the wait, with no name or title beside it.
    """
    open_now = [
        fact
        for fact in submitted(snapshot)
        if fact.outcome == "in_review"
    ]
    open_now.sort(key=lambda fact: -(fact.days_waiting or 0.0))
    names = snapshot.viewer.sees_names_beside_outcomes
    oldest = []
    for fact in (open_now[:limit] if limit else open_now):
        row: dict[str, Any] = {
            "category": fact.category_label,
            "where_now": fact.where_now,
            "days_waiting": round(fact.days_waiting or 0.0, 1),
        }
        if names:
            row.update(
                {
                    "student": fact.student_name or "Name not stated",
                    "registration_number": fact.registration_number,
                    "title": fact.title,
                    "desk": snapshot.reviewer_name(fact.desk_holder) if fact.desk_holder else "",
                }
            )
        oldest.append(row)
    full_desks = []
    if names:
        capacity = routing_capacity()
        held = Counter(
            fact.desk_holder for fact in snapshot.nominations
            if fact.stage is Stage.COMMITTEE_REVIEW and fact.desk_holder
        )
        full_desks = [
            {"name": snapshot.reviewer_name(handle), "open_now": count, "capacity": capacity}
            for handle, count in held.most_common()
            if capacity and count >= capacity
        ]
    now = snapshot.generated_at
    return {
        "holds_past_deadline": sum(
            1
            for fact in submitted(snapshot)
            if fact.outcome == "on_hold" and fact.hold_until is not None and fact.hold_until < now
        ),
        "over_a_week": sum(1 for fact in open_now if (fact.days_waiting or 0.0) > LONG_WAIT_DAYS),
        "waiting_for_a_head": sum(
            1 for fact in open_now if fact.where_now == "Waiting for a Head of Department with room"
        ),
        "oldest": oldest,
        "full_desks": full_desks,
    }


def overview(snapshot: Snapshot) -> dict[str, Any]:
    """Every section of the page, from one snapshot."""
    school = snapshot.viewer.reach is Reach.SCHOOL
    return {
        "viewer": snapshot.viewer.to_json(),
        "filters": snapshot.filters.describe(),
        "generated_at": to_ist(snapshot.generated_at).isoformat(timespec="minutes"),  # type: ignore[union-attr]
        "departments": list(snapshot.departments),
        "headline": headline(snapshot),
        "funnel": funnel(snapshot),
        "by_category": by_category(snapshot),
        "by_department": by_department(snapshot) if school else [],
        "timeline": timeline(snapshot),
        "turnaround": turnaround(snapshot),
        "aging": aging(snapshot),
        "accepted_most": accepted_most(snapshot),
        "reasons": reasons(snapshot),
        "applicants": applicants(snapshot),
        "staff": staff(snapshot),
        "own_desk": snapshot.own_desk,
        "courses": courses(snapshot),
        "checks": checks(snapshot),
        "attention": attention(snapshot),
    }


def label_of(moment: datetime | None) -> str:
    """A moment as a reader writes it: 25 Sep 2026, 14:05 IST."""
    local = to_ist(moment)
    return local.strftime("%d %b %Y, %H:%M").lstrip("0") if local else ""


__all__ = [
    "AGE_BANDS",
    "LONG_WAIT_DAYS",
    "accepted_most",
    "aging",
    "applicants",
    "attention",
    "by_category",
    "by_department",
    "checks",
    "courses",
    "funnel",
    "headline",
    "label_of",
    "middle",
    "ninetieth",
    "outcome_counts",
    "overview",
    "rate",
    "reasons",
    "reasons_of",
    "staff",
    "student_names",
    "student_record",
    "students",
    "submitted",
    "timeline",
    "turnaround",
]
