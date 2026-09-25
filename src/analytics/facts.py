"""The facts every analytics figure is counted from, built once per request.

One row per nomination, one per student and one per reviewer, joined from the
store, the accounts and the Internal Team's allocations. Built for the reader's
reach only (``scope.py``): a Head of Department's snapshot holds their department's
students and nothing else, so no later filter can leak a row it never had.

Three things these rows are careful about:

* **A decision's time is the event's time.** When something was submitted,
  returned or accepted is read from the append-only history, never from
  ``updated_at``, which any later move overwrites.
* **What a document was is what Stage A read off it** - the kind of document and
  the issuer printed on it, saved with the draft. The pages themselves are purged
  at a decision (design rules §5) and nothing here needs them.
* **Nothing here is a verdict.** "Used before" means a document's bytes or its
  certificate ID appear in another nomination, which the claim ledger already
  records (``src/workflow/ledger.py``); it is counted, never attached to a name.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from src.analytics.scope import (
    NOT_ALLOCATED,
    Reach,
    Viewer,
    department_key,
    department_of,
)
from src.eligibility.constants import CATEGORY_LABELS
from src.extraction.schema import document_label
from src.routing.profiles import get_hods, is_head_of_department
from src.schemas import Category
from src.workflow.accounts import Account, get_accounts
from src.workflow.models import ROLE_LABELS, Action, Event, Role, Stage
from src.workflow.store import Nomination, Store, get_store

# India Standard Time. A fixed offset rather than a zone name: India keeps no
# daylight saving, and Windows ships no zone database for ``zoneinfo`` to read.
IST = timezone(timedelta(hours=5, minutes=30), "IST")

SECONDS_PER_DAY = 86_400

# The four ways a submitted nomination can stand, in the order every table lists them.
OUTCOMES: tuple[str, ...] = ("accepted", "rejected", "returned", "on_hold", "in_review")
OUTCOME_LABELS: dict[str, str] = {
    "accepted": "Accepted",
    "rejected": "Rejected",
    "returned": "Returned for changes",
    "on_hold": "On hold (incomplete)",
    "in_review": "In review",
    "draft": "Draft",
}

# What a nomination with no document behind it counts under in "what gets
# accepted": an RPL claim resting on the academic record, or a statement alone.
NO_DOCUMENT = "No document (academic record or statement)"
# How long an issuer's name may be before it is cut. A printed organisation name
# longer than this is a line of body text read as a name.
MAX_ISSUER = 80
# Documents read per nomination. A packet holds at most 20 (store.MAX_EVIDENCE_FILES).
MAX_DOCUMENTS = 20

# The desk a reason came from, as a reader of the analytics says it.
DESK_OF_ROLE: dict[Role, str] = {
    Role.COMMITTEE: "Head of Department",
    Role.INCHARGE: "Category Incharge",
}


def outcome_of(stage: Stage) -> str:
    """Which of the four outcomes a stage counts as, or "draft"."""
    if stage is Stage.DRAFT:
        return "draft"
    if stage in (Stage.COMMITTEE_REVIEW, Stage.INCHARGE_REVIEW):
        return "in_review"
    if stage is Stage.ON_HOLD:
        return "on_hold"
    return stage.value


def where_now(record: Nomination, was_submitted: bool = False) -> str:
    """Where a nomination is, in the words a reader of the analytics uses."""
    if record.stage is Stage.DRAFT:
        # A returned nomination the student reopened is a draft again, and is
        # counted as returned: it was sent back, and it is being changed.
        if was_submitted:
            return "With the student, being changed after a return"
        return "With the student, not submitted"
    if record.stage is Stage.COMMITTEE_REVIEW:
        return {
            "assigned": "With a Head of Department",
            "waiting": "Waiting for a Head of Department with room",
            "routing": "Being sent to a Head of Department",
        }.get(record.route_state, "With the Standing Committee")
    if record.stage is Stage.INCHARGE_REVIEW:
        return "With the Category Incharge"
    if record.stage is Stage.ON_HOLD:
        if record.hold_has_ended():
            return "On hold, deadline passed: the reviewer decides"
        return "On hold: the student is adding what was asked"
    return OUTCOME_LABELS[outcome_of(record.stage)]


def days_between(start: datetime | None, end: datetime | None) -> float | None:
    """Whole and part days from one moment to a later one, or None."""
    if start is None or end is None:
        return None
    return max(0.0, (end - start).total_seconds() / SECONDS_PER_DAY)


def to_ist(moment: datetime | None) -> datetime | None:
    """A stored UTC moment as India Standard Time."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(IST)


def _parse(stamp: str) -> datetime | None:
    """A stored ISO timestamp, or None when it is empty or unreadable."""
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def category_label(value: str) -> str:
    """A category's name on the page, from its stored value."""
    try:
        return CATEGORY_LABELS[Category(value)]
    except (ValueError, KeyError):
        return value.replace("_", " ").capitalize()


def _clean(value: object, limit: int = MAX_ISSUER) -> str:
    """One line of printed text: spaces collapsed, ends trimmed, bounded."""
    text = " ".join(str(value or "").split()).strip(" .,;:-")
    return text[:limit]


@dataclass(frozen=True)
class DocumentFact:
    """One page of a nomination, as Stage A read it."""

    kind: str
    # As printed, spaces collapsed. Empty when no issuer was read.
    issuer: str
    # The issuer's own page answered for this document and the answer was read.
    confirmed_by_issuer: bool


@dataclass(frozen=True)
class NominationFact:
    """One nomination, with everything the analytics count about it."""

    nomination_id: str
    student_id: str
    registration_number: str
    student_name: str
    programme: str
    department: str
    category: str
    category_label: str
    title: str
    stage: Stage
    outcome: str
    where_now: str
    created_at: datetime
    # The first submission, which is when a claim was made. None for a draft.
    submitted_at: datetime | None
    last_submitted_at: datetime | None
    # The move that settled it: accepted or rejected. None while open.
    decided_at: datetime | None
    # The reason on the last return or rejection, when it stands returned or rejected.
    reason: str
    reason_desk: str
    returned_count: int
    committee_by: str
    committee_action: str
    committee_at: datetime | None
    incharge_by: str
    incharge_action: str
    incharge_at: datetime | None
    # The Head of Department it is assigned to now, while it is with one.
    desk_holder: str
    days_to_decision: float | None
    # While in review or on hold: days since it reached where it is.
    days_waiting: float | None
    documents: tuple[DocumentFact, ...]
    # The course the system matched the claim to. The Head of School decides the
    # actual mapping; this is what was suggested.
    course: str
    reused_document: bool
    # Written by scripts/seed_demo_*.py, so a demonstration can say what it shows.
    sample: bool
    # While on hold: when the student's time ends. None otherwise.
    hold_until: datetime | None = None
    # How many times a reviewer has put it on hold.
    held_count: int = 0

    @property
    def submitted(self) -> bool:
        """Whether it ever left the student's hands."""
        return self.submitted_at is not None

    @property
    def decided(self) -> bool:
        """Accepted or rejected."""
        return self.outcome in ("accepted", "rejected")


@dataclass(frozen=True)
class StudentFact:
    """One student in reach: registered here, or known from a nomination."""

    student_id: str
    registration_number: str
    name: str
    programme: str
    department: str
    allocated_hod: str
    registered: bool
    registered_at: datetime | None


@dataclass(frozen=True)
class ReviewerFact:
    """One person who decides at a desk, as other desks may be shown them."""

    subject_id: str
    role: Role
    name: str
    designation: str
    department: str
    # The category a Category Incharge holds, and its name. Empty for the Committee.
    category: str
    category_label: str
    is_hod: bool


@dataclass(frozen=True)
class Filters:
    """What a reader narrowed the page to. Every field empty means everything."""

    start: date | None = None
    end: date | None = None  # inclusive
    categories: frozenset[str] = frozenset()
    departments: frozenset[str] = frozenset()  # folded with department_key
    outcomes: frozenset[str] = frozenset()
    period_label: str = "All time"

    def in_period(self, moment: datetime | None) -> bool:
        """Whether a moment falls inside the chosen dates, read in India's time."""
        if self.start is None and self.end is None:
            return True
        if moment is None:
            return False
        day = to_ist(moment).date()  # type: ignore[union-attr]
        if self.start is not None and day < self.start:
            return False
        return not (self.end is not None and day > self.end)

    def admits(self, fact: NominationFact) -> bool:
        """Whether a nomination is inside every narrowing chosen."""
        if self.categories and fact.category not in self.categories:
            return False
        if self.departments and department_key(fact.department) not in self.departments:
            return False
        if self.outcomes and fact.outcome not in self.outcomes:
            return False
        return self.in_period(fact.submitted_at or fact.created_at)

    def describe(self) -> str:
        """The narrowing in words, for a report's cover and the assistant's answer."""
        parts = [self.period_label]
        if self.categories:
            parts.append(", ".join(sorted(category_label(value) for value in self.categories)))
        if self.outcomes:
            chosen = (OUTCOME_LABELS[value] for value in OUTCOMES if value in self.outcomes)
            parts.append(", ".join(chosen))
        return " · ".join(parts)


@dataclass(frozen=True)
class Snapshot:
    """Everything one reader may count, as of one moment."""

    viewer: Viewer
    nominations: tuple[NominationFact, ...]
    students: tuple[StudentFact, ...]
    reviewers: dict[str, ReviewerFact]
    # The history of the nominations above, oldest first.
    events: tuple[Event, ...]
    # Active student accounts in the whole portal, and in this reader's reach.
    school_registered: int
    reach_registered: int
    departments: tuple[str, ...]
    generated_at: datetime
    # A Head of Department's own desk, which holds claims from other departments
    # too (routing by domain). Counts only; empty for the school-wide desks.
    own_desk: dict[str, Any] = field(default_factory=dict)
    filters: Filters = field(default_factory=Filters)
    # The whole snapshot this one was narrowed from; None for a whole one.
    base: Snapshot | None = None

    def whole(self) -> Snapshot:
        """The snapshot before any narrowing."""
        return self.base if self.base is not None else self

    def without_outcomes(self) -> Snapshot:
        """The same narrowing with any outcome filter taken off.

        Where a page lists people without what was decided about them, an outcome
        filter would turn "who submitted most" into "who was rejected most" - the
        named tally a Head of Department's page must not hold (design rules §2,
        rule 8). Those lists are counted from this instead.
        """
        if not self.filters.outcomes:
            return self
        return self.whole().narrowed(replace(self.filters, outcomes=frozenset()))

    def narrowed(self, filters: Filters) -> Snapshot:
        """The same snapshot holding only what the filters admit."""
        source = self.whole()
        kept = tuple(fact for fact in source.nominations if filters.admits(fact))
        ids = {fact.nomination_id for fact in kept}
        students = source.students
        registered = source.reach_registered
        if filters.departments:
            students = tuple(
                item for item in source.students
                if department_key(item.department) in filters.departments
            )
            registered = sum(1 for item in students if item.registered)
        whole = self.whole()
        return replace(
            whole,
            nominations=kept,
            students=students,
            events=tuple(event for event in whole.events if event.nomination_id in ids),
            reach_registered=registered,
            filters=filters,
            base=whole,
        )

    def reviewer_name(self, subject_id: str, role: Role | None = None) -> str:
        """Who a handle in the history is, as another desk may be shown."""
        reviewer = self.reviewers.get(subject_id)
        if reviewer is not None:
            return reviewer.name
        return ROLE_LABELS[role] if role is not None else "A reviewer"


def _field(item: dict[str, Any], name: str) -> str:
    """One field's value from a saved reading, or empty."""
    for entry in item.get("fields") or []:
        if isinstance(entry, dict) and entry.get("name") == name:
            return _clean(entry.get("value"))
    return ""


def documents_of(payload: dict[str, Any]) -> tuple[DocumentFact, ...]:
    """What Stage A read off each page, from the reading saved with the draft."""
    items = payload.get("evidence")
    if not isinstance(items, list):
        return ()
    found: list[DocumentFact] = []
    for item in items[:MAX_DOCUMENTS]:
        if not isinstance(item, dict):
            continue
        verification = item.get("verification")
        if not isinstance(verification, dict):
            verification = {}
        issuer = (
            _field(item, "organization")
            or _field(item, "issuing_authority")
            or _clean(verification.get("issuer"))
        )
        found.append(
            DocumentFact(
                kind=document_label(item.get("document_type")),
                issuer=issuer if len(issuer) >= 2 else "",
                confirmed_by_issuer=verification.get("outcome") == "confirmed",
            )
        )
    return tuple(found)


def course_of(payload: dict[str, Any]) -> str:
    """The course the system matched a claim to, when the match was reportable."""
    mapping = payload.get("mapping")
    if not isinstance(mapping, dict) or not mapping.get("reportable"):
        return ""
    matches = mapping.get("matches")
    if not isinstance(matches, list) or not matches or not isinstance(matches[0], dict):
        return ""
    top = matches[0]
    return _clean(f"{top.get('course_code', '')} {top.get('title', '')}", limit=120)


def _reused(ledger: list[dict[str, str]]) -> set[str]:
    """Nominations holding a document that another nomination also holds."""
    by_hash: dict[str, set[str]] = defaultdict(set)
    by_credential: dict[str, set[str]] = defaultdict(set)
    for row in ledger:
        by_hash[row["content_hash"]].add(row["nomination_id"])
        if row["credential_id"]:
            by_credential[row["credential_id"]].add(row["nomination_id"])
    reused: set[str] = set()
    for holders in (*by_hash.values(), *by_credential.values()):
        if len(holders) > 1:
            reused |= holders
    return reused


@dataclass
class _History:
    """The moves one nomination has been through, sorted into what the facts need."""

    submits: list[Event] = field(default_factory=list)
    committee: list[Event] = field(default_factory=list)
    incharge: list[Event] = field(default_factory=list)
    all: list[Event] = field(default_factory=list)


def _histories(events: list[Event]) -> dict[str, _History]:
    """Every nomination's history, oldest move first."""
    grouped: dict[str, _History] = defaultdict(_History)
    for event in events:
        history = grouped[event.nomination_id]
        history.all.append(event)
        if event.action is Action.SUBMIT:
            history.submits.append(event)
        elif event.actor_role is Role.COMMITTEE:
            history.committee.append(event)
        elif event.actor_role is Role.INCHARGE:
            history.incharge.append(event)
    return grouped


def _reviewers(accounts: list[Account]) -> dict[str, ReviewerFact]:
    """Every Committee member and Category Incharge, by handle."""
    found: dict[str, ReviewerFact] = {}
    for account in accounts:
        if account.role not in (Role.COMMITTEE, Role.INCHARGE):
            continue
        found[account.subject_id] = ReviewerFact(
            subject_id=account.subject_id,
            role=account.role,
            name=account.display_name,
            designation=account.designation,
            department=(
                department_of(account)
                if is_head_of_department(account)
                else account.department
            ),
            category=account.category.value if account.category else "",
            category_label=CATEGORY_LABELS[account.category] if account.category else "",
            is_hod=is_head_of_department(account),
        )
    return found


def _own_desk(
    viewer: Viewer,
    records: list[Nomination],
    histories: dict[str, _History],
    now: datetime,
) -> dict[str, Any]:
    """A Head of Department's own desk: what is on it, and what they decided. Counts only."""
    if viewer.reach is not Reach.DEPARTMENT:
        return {}
    open_days: list[float] = []
    for record in records:
        if (
            record.stage is Stage.COMMITTEE_REVIEW
            and record.route_state == "assigned"
            and record.assigned_to == viewer.subject_id
        ):
            history = histories.get(record.id, _History())
            arrived = history.all[-1].at if history.all else _parse(record.updated_at)
            open_days.append(days_between(arrived, now) or 0.0)
    decided = {"approve": 0, "return": 0, "reject": 0}
    took: list[float] = []
    for history in histories.values():
        for event in history.committee:
            if event.actor_id != viewer.subject_id:
                continue
            decided[event.action.value] = decided.get(event.action.value, 0) + 1
            before = [item for item in history.submits if item.at <= event.at]
            if before:
                took.append(days_between(before[-1].at, event.at) or 0.0)
    took.sort()
    return {
        "open_now": len(open_days),
        "oldest_open_days": round(max(open_days), 1) if open_days else None,
        "passed_on": decided["approve"],
        "returned": decided["return"],
        "rejected": decided["reject"],
        "median_days": round(took[len(took) // 2], 1) if took else None,
    }


def build_snapshot(
    viewer: Viewer, store: Store | None = None, now: datetime | None = None
) -> Snapshot:
    """Everything this reader may count, joined once."""
    store = store or get_store()
    now = now or datetime.now(UTC)
    records, events, ledger = store.analytics_read()
    accounts = get_accounts().list_all()
    allocations = get_hods().allocations()

    by_handle = {account.subject_id: account for account in accounts}
    students_by_handle = {
        account.subject_id: account for account in accounts if account.role is Role.STUDENT
    }
    departments_by_hod = {
        account.subject_id: department_of(account)
        for account in accounts
        if is_head_of_department(account)
    }

    def department_for(student_id: str) -> str:
        hod = allocations.get(student_id)
        return departments_by_hod.get(hod or "", NOT_ALLOCATED)

    def in_reach(student_id: str) -> bool:
        if viewer.reach is Reach.SCHOOL:
            return True
        return allocations.get(student_id, "") in viewer.department_hods

    histories = _histories(events)
    reused = _reused(ledger)

    # Who each student is, from the latest nomination that says: a student's own
    # account may hold no name, and the nomination's stated identity usually does.
    latest_identity: dict[str, Nomination] = {}
    for record in sorted(records, key=lambda item: item.updated_at):
        if record.identity.is_supplied:
            latest_identity[record.student_id] = record

    def student_fact(student_id: str) -> StudentFact:
        account = students_by_handle.get(student_id)
        stated = latest_identity.get(student_id)
        identity = stated.identity if stated is not None else None
        hod = by_handle.get(allocations.get(student_id, ""))
        return StudentFact(
            student_id=student_id,
            registration_number=(
                account.login_id
                if account is not None
                else (identity.registration_number.strip() if identity else "")
            ),
            name=(
                (identity.full_name.strip() if identity else "")
                or (account.display_name if account is not None else "")
            ),
            programme=identity.programme.strip() if identity else "",
            department=department_for(student_id),
            allocated_hod=hod.display_name if hod is not None else "",
            registered=account is not None and account.is_active,
            registered_at=_parse(account.created_at) if account is not None else None,
        )

    handles = {
        *(handle for handle, account in students_by_handle.items() if account.is_active),
        *(record.student_id for record in records),
    }
    students = {handle: student_fact(handle) for handle in sorted(handles) if in_reach(handle)}

    facts: list[NominationFact] = []
    for record in records:
        if record.student_id not in students:
            continue
        student = students[record.student_id]
        history = histories.get(record.id, _History())
        first_submit = history.submits[0].at if history.submits else None
        last_submit = history.submits[-1].at if history.submits else None
        settled = (Stage.ACCEPTED, Stage.REJECTED)
        settling = [event for event in history.all if event.destination in settled]
        decided_at = settling[-1].at if settling and record.stage in settled else None
        reason, reason_desk = "", ""
        # A reopened draft stands returned, so its reason is the return's. Otherwise
        # the nomination's own reason is the one standing: the event of a hold also
        # carries its deadline, which is not part of what was asked.
        closing_stage = Stage.RETURNED if record.stage is Stage.DRAFT else record.stage
        if closing_stage in (Stage.REJECTED, Stage.RETURNED, Stage.ON_HOLD):
            closing = [event for event in history.all if event.destination is closing_stage]
            if closing:
                reason = record.reason if record.stage is closing_stage else closing[-1].reason
                reason_desk = DESK_OF_ROLE.get(closing[-1].actor_role, "")
        committee = history.committee[-1] if history.committee else None
        incharge = history.incharge[-1] if history.incharge else None
        waiting = None
        if record.stage in (Stage.COMMITTEE_REVIEW, Stage.INCHARGE_REVIEW, Stage.ON_HOLD):
            arrived = history.all[-1].at if history.all else _parse(record.updated_at)
            waiting = days_between(arrived, now)
        outcome = outcome_of(record.stage)
        if outcome == "draft" and first_submit is not None:
            outcome = "returned"
        facts.append(
            NominationFact(
                nomination_id=record.id,
                student_id=record.student_id,
                registration_number=student.registration_number,
                student_name=student.name,
                programme=student.programme,
                department=student.department,
                category=record.category,
                category_label=category_label(record.category),
                title=_clean(record.title, limit=300),
                stage=record.stage,
                outcome=outcome,
                where_now=where_now(record, was_submitted=first_submit is not None),
                created_at=_parse(record.created_at) or now,
                submitted_at=first_submit,
                last_submitted_at=last_submit,
                decided_at=decided_at,
                reason=reason,
                reason_desk=reason_desk,
                returned_count=sum(
                    1 for event in history.all if event.destination is Stage.RETURNED
                ),
                committee_by=committee.actor_id if committee else "",
                committee_action=committee.action.value if committee else "",
                committee_at=committee.at if committee else None,
                incharge_by=incharge.actor_id if incharge else "",
                incharge_action=incharge.action.value if incharge else "",
                incharge_at=incharge.at if incharge else None,
                desk_holder=record.assigned_to if record.route_state == "assigned" else "",
                days_to_decision=days_between(first_submit, decided_at),
                days_waiting=waiting,
                documents=documents_of(record.payload or {}),
                course=course_of(record.payload or {}),
                reused_document=record.id in reused,
                sample=bool((record.payload or {}).get("demo_seed")),
                hold_until=_parse(record.hold_until) if record.hold_until else None,
                held_count=sum(1 for event in history.all if event.action is Action.HOLD),
            )
        )

    kept = {fact.nomination_id for fact in facts}
    if viewer.reach is Reach.SCHOOL:
        departments = tuple(sorted({*departments_by_hod.values(), NOT_ALLOCATED}, key=str.casefold))
    else:
        departments = (viewer.department,)

    return Snapshot(
        viewer=viewer,
        nominations=tuple(facts),
        students=tuple(students.values()),
        reviewers=_reviewers(accounts),
        events=tuple(event for event in events if event.nomination_id in kept),
        school_registered=sum(1 for account in students_by_handle.values() if account.is_active),
        reach_registered=sum(1 for item in students.values() if item.registered),
        departments=departments,
        generated_at=now,
        own_desk=_own_desk(viewer, records, histories, now),
    )


__all__ = [
    "IST",
    "NO_DOCUMENT",
    "OUTCOMES",
    "OUTCOME_LABELS",
    "DocumentFact",
    "Filters",
    "NominationFact",
    "ReviewerFact",
    "Snapshot",
    "StudentFact",
    "build_snapshot",
    "category_label",
    "course_of",
    "days_between",
    "documents_of",
    "outcome_of",
    "to_ist",
    "where_now",
]
