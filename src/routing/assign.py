"""Deciding whose desk a submitted nomination lands on, and moving the queue.

The rules, as the supervising faculty set them (23 September 2026):

1. **An administrative document goes to the student's own Head of Department, and
   only to them.** An admit card, a score card, an application form, a bank
   statement: nothing in them is a subject a domain specialist reads better, and
   they are the department's business. So are the categories that rest on them
   (attendance benefit, duty leave, community service, semester abroad).
2. **Anything else goes by subject domain.** The documents are read for what they
   are about (``classify.py``) and the nomination goes to a Head of Department who
   covers that domain - never to one who does not.
3. **The student's own Head of Department takes it whenever they cover the domain,
   however many forms they already hold.** "Their own HOD, 100%."
4. **Otherwise, the best-matching Head of Department in the domain with room.**
   Best match first: one who teaches a course the claim maps to, or whose own
   benefit sentence it fits; then the one holding fewest open forms. A Head of
   Department holds at most ``PORTAL_HOD_CAPACITY`` (10) open forms; past that the
   next in the domain takes it, and so on.
5. **When everyone in the domain is full, it waits** - seen by nobody on the
   Committee - and moves on its own to the first who has room (``rebalance``).
6. **With nobody for its domain**, it goes to the student's own Head of Department;
   with no allocation either, to the whole Committee as before (the pool).

**Changed on 5 October 2026 by the supervising faculty:** every nomination now goes
first to the student's own Head of Department, whatever it is about. That Head of
Department decides who reads it: they keep it, or send it on to a Head of Department
who covers its subject, chosen from a list this module builds (``forward_options``,
``forward``). The rules above still route the nominations of a student with no
Head of Department allocated, and still say who belongs on that list.

Nothing here decides the claim. It decides who reads it first (design rules §2,
rule 1), and every decision is written down with its reason, for the reviewer and
for the Internal Team.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from src.eligibility.constants import CATEGORY_LABELS
from src.routing.classify import DomainScore, classify, confident
from src.routing.domains import label_for
from src.routing.profiles import HodCard, get_hods
from src.routing.statements import course_codes, match_strength
from src.schemas import Category
from src.workflow.models import Role
from src.workflow.store import Nomination, Store

logger = logging.getLogger(__name__)

CAPACITY_ENV = "PORTAL_HOD_CAPACITY"
# No limit unless one is set (his word, 5 October 2026: "ye limit wala feature
# remove"). With every nomination going to the student's own Head of Department
# first, a cap only got in the way; ``PORTAL_HOD_CAPACITY`` sets one again.
DEFAULT_CAPACITY = 0

# Categories whose evidence is administrative by nature.
ADMIN_CATEGORIES = frozenset(
    {
        Category.ATTENDANCE_BENEFIT_10_PERCENT.value,
        Category.DUTY_LEAVE.value,
        Category.COMMUNITY_SERVICE.value,
        Category.SEMESTER_ABROAD.value,
    }
)
# Documents that say who a student is, what they sat or what they paid - not what
# they know.
ADMIN_DOCUMENTS = frozenset(
    {
        "admit_card",
        "score_card",
        "application_form",
        "undertaking",
        "bank_statement",
        "income_tax_return",
        "geotagged_photo",
        "ngo_certificate",
        "payment_receipt",
    }
)
# What kind of achievement each document is, for matching a Head of Department's
# own sentences ("a certification or a patent in INT395...").
DOCUMENT_KINDS: dict[str, tuple[str, ...]] = {
    "mooc_certificate": ("certification", "mooc"),
    "patent": ("patent",),
    "publication": ("publication",),
    "internship_offer_letter": ("internship",),
    "internship_completion": ("internship",),
    "unrecognised": ("certification", "project", "hackathon"),
}

# Text read from each held page, at most.
PAGE_TEXT_CHARS = 4000
# Waiting forms looked at per rebalance. A queue longer than this moves in turns.
MAX_REBALANCE = 200

_lock = threading.Lock()


def capacity() -> int:
    """How many open forms one Head of Department holds before the next is chosen; 0 is no limit."""
    raw = os.environ.get(CAPACITY_ENV, "").strip()
    try:
        value = int(raw) if raw else DEFAULT_CAPACITY
    except ValueError:
        return DEFAULT_CAPACITY
    return max(0, min(value, 1000))


def is_full(held: int, limit: int) -> bool:
    """Whether a desk holding ``held`` open forms is at the limit. Never, with no limit."""
    return limit > 0 and held >= limit


@dataclass(frozen=True)
class RoutingInput:
    """What routing reads about one nomination."""

    nomination_id: str
    student_id: str
    category: str
    # What the documents say: every value read off the pages, and the pages' own
    # text. The domain is read from this first.
    text: str
    document_types: tuple[str, ...] = ()
    course_codes: tuple[str, ...] = ()
    previous_assignee: str = ""
    # What the student wrote or chose: the title, the note, and the courses their
    # typed claim mapped to. Read for the domain only when the pages name none -
    # otherwise a title stuffed with another field's words would pick the reviewer.
    student_text: str = ""

    @property
    def all_text(self) -> str:
        """Both, for matching a Head of Department's own sentences within a domain."""
        return f"{self.text}\n{self.student_text}"

    @property
    def kinds(self) -> tuple[str, ...]:
        """The kinds of achievement its documents are."""
        found: list[str] = []
        for document_type in self.document_types:
            for kind in DOCUMENT_KINDS.get(document_type, ()):
                if kind not in found:
                    found.append(kind)
        if self.category == Category.PROJECTS.value and "project" not in found:
            found.append("project")
        return tuple(found)

    @property
    def is_administrative(self) -> bool:
        """Rule 1: an administrative category, or nothing but administrative pages."""
        if self.category in ADMIN_CATEGORIES:
            return True
        return bool(self.document_types) and all(
            document in ADMIN_DOCUMENTS for document in self.document_types
        )


@dataclass(frozen=True)
class Decision:
    """Where a nomination goes, and why."""

    state: str
    assigned_to: str = ""
    routing: dict[str, Any] = field(default_factory=dict)


def _stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _best_statement(hod: HodCard, source: RoutingInput) -> tuple[float, dict[str, Any] | None]:
    """How well the claim fits this Head of Department's own sentences, and the best one."""
    best, best_statement = 0.0, None
    for statement in hod.statements:
        strength = match_strength(
            statement.reading, source.all_text, source.course_codes, source.kinds
        )
        if strength > best:
            best = strength
            best_statement = {
                "statement_id": statement.statement_id,
                "summary": statement.reading.summary,
                "english": statement.reading.english,
            }
    return best, best_statement


def _fit(hod: HodCard, source: RoutingInput) -> tuple[float, dict[str, Any] | None, list[str]]:
    """Rule 4's "best match": courses taught, own sentences, continuity."""
    taught = {code for code, _ in hod.courses}
    shared = sorted(taught & set(source.course_codes))
    statement_strength, statement = _best_statement(hod, source)
    strength = 2.0 * len(shared) + statement_strength
    if source.previous_assignee and hod.subject_id == source.previous_assignee:
        strength += 1.0
    return strength, statement, shared


def _read_domains(source: RoutingInput) -> tuple[list[DomainScore], list[DomainScore], str]:
    """What the claim is about: every score, the confident ones, and what they were read from.

    The documents first. When the pages name no field - a scan with little text, a
    certificate that prints only a name - the student's own title and note are the
    next best reading, and ``read_from`` says that is what it rests on.
    """
    scores = classify(source.text)
    strong = confident(scores)
    read_from = "documents"
    if not strong and source.student_text.strip():
        from_student = classify(source.student_text)
        if confident(from_student):
            scores, strong = from_student, confident(from_student)
            read_from = "student"
    return scores, strong, read_from


def decide(
    source: RoutingInput,
    hods: list[HodCard],
    own_hod: str | None,
    open_counts: dict[str, int],
    limit: int,
    scores: list[DomainScore] | None = None,
) -> Decision:
    """The routing decision for one nomination. Pure: no database, no clock but the stamp."""
    active = [hod for hod in hods if hod.active]
    by_id = {hod.subject_id: hod for hod in active}
    own = by_id.get(own_hod or "")
    base: dict[str, Any] = {"decided_at": _stamp(), "capacity": limit}
    category_label = (
        CATEGORY_LABELS[Category(source.category)]
        if source.category in {item.value for item in Category}
        else source.category
    )
    previous = by_id.get(source.previous_assignee) if source.previous_assignee else None

    # Returned and resubmitted: back to the Head of Department who returned it, own or
    # not, full or not. Otherwise a student could resubmit until the claim landed with
    # someone else - shopping for a reviewer.
    if previous is not None:
        return Decision(
            "assigned",
            previous.subject_id,
            {
                **base,
                "kind": "returning",
                "own_hod": own is not None and previous.subject_id == own.subject_id,
                "returning": True,
                "reason": "Sent back to the Head of Department who read it before, since "
                "they returned it.",
            },
        )

    # The student's own Head of Department first, whatever the claim is about (the
    # supervising faculty, 5 October 2026). What it is about is still read and kept,
    # so the reason can say it and the list of who else covers it is ready.
    if own is not None and source.is_administrative:
        what = (
            f"a {category_label} claim"
            if source.category in ADMIN_CATEGORIES
            else "an administrative document (admit card, score card and the like)"
        )
        return Decision(
            "assigned",
            own.subject_id,
            {
                **base,
                "kind": "admin",
                "own_hod": True,
                "reason": f"This is {what}, which only the student's own Head of "
                "Department handles.",
            },
        )
    if own is not None:
        about: dict[str, Any] = {}
        if not source.is_administrative:
            scores, strong, read_from = _read_domains(source)
            if strong:
                about = {
                    "domain": strong[0].key,
                    "domain_label": strong[0].label,
                    "matched": list(strong[0].matched),
                    "scores": [item.to_json() for item in scores[:3]],
                    "course_codes": list(source.course_codes),
                    "read_from": read_from,
                }
        subject = f" It is about {about['domain_label']}." if about else ""
        return Decision(
            "assigned",
            own.subject_id,
            {
                **base,
                **about,
                "kind": "own",
                "own_hod": True,
                "reason": "Every nomination comes first to the student's own Head of "
                f"Department, who keeps it or sends it on.{subject}",
            },
        )

    # From here on the student has no Head of Department allocated: the rules in
    # the module's docstring choose one, or the whole Committee has it.
    if source.is_administrative:
        what = (
            f"a {category_label} claim"
            if source.category in ADMIN_CATEGORIES
            else "an administrative document (admit card, score card and the like)"
        )
        return Decision(
            "pool",
            "",
            {
                **base,
                "kind": "admin",
                "own_hod": False,
                "reason": f"This is {what}, and no Head of Department is allocated to this "
                "student yet, so it is with the whole Standing Committee.",
            },
        )

    if scores is None:
        scores, strong, read_from = _read_domains(source)
    else:
        strong, read_from = confident(scores), "documents"
    base["scores"] = [item.to_json() for item in scores[:3]]
    base["course_codes"] = list(source.course_codes)
    base["read_from"] = read_from

    for domain in strong:
        candidates = [hod for hod in active if domain.key in hod.domains]
        if not candidates:
            continue
        about = domain.label + (f" ({', '.join(domain.matched[:5])})" if domain.matched else "")
        if read_from == "student":
            about += ", read from the student's own title and note as the pages named no field"
        shared_base = {
            **base,
            "kind": "domain",
            "domain": domain.key,
            "domain_label": domain.label,
            "matched": list(domain.matched),
            "candidates": len(candidates),
        }
        ranked = []
        for hod in candidates:
            strength, statement, shared = _fit(hod, source)
            ranked.append((strength, open_counts.get(hod.subject_id, 0), hod, statement, shared))
        # Best fit first, then fewest open forms, then a stable order.
        ranked.sort(key=lambda row: (-row[0], row[1], row[2].login_id))
        for strength, held, hod, statement, shared in ranked:
            if is_full(held, limit):
                continue
            why = []
            if shared:
                why.append(f"teaches {', '.join(shared)}")
            if statement:
                why.append("wrote a benefit this fits")
            fit = f" - best match: {' and '.join(why)}" if why else ""
            return Decision(
                "assigned",
                hod.subject_id,
                {
                    **shared_base,
                    "own_hod": False,
                    "statement": statement,
                    "shared_courses": shared,
                    "fit": strength,
                    "reason": f"About {about}. Routed to a Head of Department who covers it and "
                    + (f"had room ({held} of {limit} open)" if limit else f"holds {held} now")
                    + f"{fit}.",
                },
            )
        return Decision(
            "waiting",
            "",
            {
                **shared_base,
                "own_hod": False,
                "waiting": True,
                "reason": f"About {about}. Every Head of Department covering it already holds "
                f"{limit} open forms; it goes to the first who has room.",
            },
        )

    return Decision(
        "pool",
        "",
        {
            **base,
            "kind": "fallback",
            "own_hod": False,
            "reason": "No Head of Department covers what this is about, and none is allocated "
            "to this student, so it is with the whole Standing Committee.",
        },
    )


# ---------------------------------------------------------------------------
# Reading a nomination, and moving it
# ---------------------------------------------------------------------------


def _field_values(evidence: list[Any]) -> list[str]:
    """Every value read off the student's pages, as saved with the draft."""
    values: list[str] = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        for row in item.get("fields") or []:
            if isinstance(row, dict) and row.get("value"):
                values.append(str(row["value"]))
    return values


def build_input(store: Store, record: Nomination) -> RoutingInput:
    """What routing reads: the title, what was read off each page, the pages' own text,
    the student's note, and the courses the claim maps to."""
    from src.extraction.pipeline import read_pdf_text

    payload = record.payload if isinstance(record.payload, dict) else {}
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), list) else []
    parts: list[str] = _field_values(evidence)
    written: list[str] = [record.title]

    note = payload.get("note")
    if isinstance(note, dict) and note.get("text"):
        written.append(str(note["text"]))

    codes: list[str] = []
    mapping = payload.get("mapping")
    if isinstance(mapping, dict):
        for match in mapping.get("matches") or []:
            if isinstance(match, dict):
                if match.get("course_code"):
                    codes.append(str(match["course_code"]).upper())
                if match.get("title"):
                    # Ranked against what the student typed, so it counts as theirs.
                    written.append(str(match["title"]))

    for held in store.list_evidence(record.id):
        if held.media_type != "application/pdf":
            continue
        page = store.read_evidence(record.id, held.document_id)
        if page is None:
            continue
        try:
            text, _ = read_pdf_text(page.body)
        except Exception:  # noqa: BLE001 - a page that will not parse adds nothing
            continue
        parts.append(text[:PAGE_TEXT_CHARS])

    text = "\n".join(part for part in parts if part)
    student_text = "\n".join(part for part in written if part)
    for code in course_codes(f"{text}\n{student_text}"):
        if code not in codes:
            codes.append(code)
    types = tuple(
        str(item.get("document_type"))
        for item in evidence
        if isinstance(item, dict) and item.get("document_type")
    )
    return RoutingInput(
        nomination_id=record.id,
        student_id=record.student_id,
        category=record.category,
        text=text,
        document_types=types,
        course_codes=tuple(codes),
        previous_assignee=store.previous_assignee(record.id),
        student_text=student_text,
    )


def _apply(store: Store, record: Nomination, decision: Decision) -> Decision:
    """Write a decision and log it."""
    store.set_route(record.id, decision.state, decision.assigned_to, decision.routing)
    logger.info(
        "Routed %s: %s%s (%s).",
        record.id,
        decision.state,
        f" to {decision.assigned_to}" if decision.assigned_to else "",
        decision.routing.get("kind", ""),
    )
    return decision


def route(store: Store, nomination_id: str) -> Decision | None:
    """Route one just-submitted nomination. Never raises: a failure leaves it in the pool."""
    with _lock:
        record = store.get(nomination_id)
        if record is None:
            return None
        try:
            directory = get_hods()
            decision = decide(
                build_input(store, record),
                directory.all_hods(),
                directory.allocation(record.student_id),
                store.open_assignments(),
                capacity(),
            )
            return _apply(store, record, decision)
        except Exception:  # noqa: BLE001 - routing must never lose a submission
            logger.exception("Routing failed for %s; it is with the whole Committee.", record.id)
            fallback = Decision(
                "pool",
                "",
                {
                    "kind": "fallback",
                    "reason": "Routing could not run, so it is with the whole Standing Committee.",
                    "decided_at": _stamp(),
                },
            )
            try:
                return _apply(store, record, fallback)
            except Exception:  # noqa: BLE001 - the pool is the last resort; log and go on
                logger.exception("Could not even return %s to the pool.", record.id)
                return None


def rebalance(store: Store) -> int:
    """Move what can move: waiting forms to a Head of Department with room, and forms
    held by someone who is no longer an active Head of Department back through routing.

    Called after every Committee decision (a form closed is room opened), after a
    profile or an account changes, and after every submission. Returns how many moved.
    """
    moved = 0
    with _lock:
        try:
            directory = get_hods()
            hods = directory.all_hods()
            active = {hod.subject_id for hod in hods if hod.active}
            limit = capacity()
            cards = [hod for hod in hods if hod.active]
            stuck = store.in_route_state("routing")
            # Fair order: the student with the fewest forms already on a desk goes
            # first, then the oldest. A student who submits twenty claims at once
            # does not hold every slot that opens while everyone else waits.
            held_by_student = store.open_by_student()
            # Placing a waiting form reads only what its routing recorded, so none of
            # their payloads is read (a crowd of submissions once made every send
            # parse every assigned and waiting form, 25 October 2026).
            waiting = sorted(
                store.in_route_state("waiting", with_payload=False),
                key=lambda record: (held_by_student.get(record.student_id, 0), record.updated_at),
            )[:MAX_REBALANCE]
            orphaned = store.orphaned_assignments(active)
            for record in waiting:
                placed = _place_waiting(
                    record,
                    cards,
                    directory.allocation(record.student_id),
                    store.open_assignments(),
                    limit,
                )
                if placed is None:
                    # Its domain lost everyone: route it again, from the whole record -
                    # routing reads the payload, which the waiting list left out.
                    stuck.append(store.get(record.id) or record)
                    continue
                if placed.state == "assigned":
                    _apply(store, record, placed)
                    held_by_student[record.student_id] = (
                        held_by_student.get(record.student_id, 0) + 1
                    )
                    moved += 1
            for record in [*stuck, *orphaned]:
                decision = decide(
                    build_input(store, record),
                    hods,
                    directory.allocation(record.student_id),
                    store.open_assignments(),
                    limit,
                )
                unchanged = (
                    decision.state == record.route_state
                    and decision.assigned_to == record.assigned_to
                )
                if unchanged and record.route_state == "waiting":
                    continue
                _apply(store, record, decision)
                moved += 1
        except Exception:  # noqa: BLE001 - a queue that cannot move now moves next time
            logger.exception("The routing queue could not be moved.")
    return moved


def _place_waiting(
    record: Nomination,
    cards: list[HodCard],
    own_hod: str | None,
    open_counts: dict[str, int],
    limit: int,
) -> Decision | None:
    """A waiting form's placement, from the domain its routing already read.

    No page is read again: the domain and the courses were recorded when the form
    was routed, and a flood of waiting forms must not make every Committee decision
    parse every one of their PDFs. None when nobody covers the domain any more, so
    the caller routes it from scratch.
    """
    routing = record.routing if isinstance(record.routing, dict) else {}
    key = routing.get("domain")
    if not key:
        return None
    candidates = [hod for hod in cards if key in hod.domains]
    if not candidates:
        return None
    label = routing.get("domain_label") or label_for(key)
    own = next((hod for hod in candidates if hod.subject_id == own_hod), None)
    if own is not None:
        return Decision(
            "assigned",
            own.subject_id,
            {
                **routing,
                "own_hod": True,
                "waiting": False,
                "decided_at": _stamp(),
                "reason": f"About {label}, which the student's own Head of Department now "
                "covers - so it goes to them.",
            },
        )
    codes = set(routing.get("course_codes") or [])
    ranked = sorted(
        candidates,
        key=lambda hod: (
            -len(codes & {code for code, _ in hod.courses}),
            open_counts.get(hod.subject_id, 0),
            hod.login_id,
        ),
    )
    for hod in ranked:
        held = open_counts.get(hod.subject_id, 0)
        if not is_full(held, limit):
            return Decision(
                "assigned",
                hod.subject_id,
                {
                    **routing,
                    "own_hod": False,
                    "waiting": False,
                    "decided_at": _stamp(),
                    "reason": f"About {label}. It waited while every Head of Department covering "
                    f"it was full, and came to one with room ({held} of {limit} open).",
                },
            )
    return Decision("waiting", "", routing)


class ForwardRefused(ValueError):
    """A send-on that cannot be made, in words for the Head of Department."""


ADMIN_STAYS = (
    "An administrative claim stays with the student's own Head of Department, so there is "
    "nobody to send it to."
)


def forward_options(store: Store, record: Nomination) -> dict[str, Any]:
    """Who the Head of Department holding a nomination may send it to, best fit first.

    Every active Head of Department who covers what the claim is about - read from
    its documents, as routing reads it - except the one holding it; and the student's
    own Head of Department, when someone else holds it, as the way back. Each comes
    with why they are on the list and how many open forms they hold; one at
    ``capacity`` is listed as full and cannot be chosen. Built on the server every
    time: the browser is shown the list, never trusted with it.
    """
    directory = get_hods()
    active = [hod for hod in directory.all_hods() if hod.active]
    own_hod = directory.allocation(record.student_id) or ""
    limit = capacity()
    open_counts = store.open_assignments()
    source = build_input(store, record)

    options: list[dict[str, Any]] = []
    domain_label = ""
    note = ""

    def option(hod: HodCard, why: str, strength: float) -> dict[str, Any]:
        held = open_counts.get(hod.subject_id, 0)
        return {
            "subject_id": hod.subject_id,
            "name": hod.name,
            "department": hod.department,
            "why": why,
            "own_hod": hod.subject_id == own_hod,
            "open": held,
            "capacity": limit,
            "full": is_full(held, limit) and hod.subject_id != own_hod,
            "fit": strength,
        }

    if source.is_administrative:
        note = ADMIN_STAYS
    else:
        _, strong, _ = _read_domains(source)
        domain_label = strong[0].label if strong else ""
        seen: set[str] = set()
        for domain in strong:
            for hod in active:
                if (
                    domain.key not in hod.domains
                    or hod.subject_id == record.assigned_to
                    or hod.subject_id in seen
                ):
                    continue
                strength, statement, shared = _fit(hod, source)
                why = [f"covers {domain.label}"]
                if shared:
                    why.append(f"teaches {', '.join(shared)}")
                if statement:
                    why.append("wrote a benefit this fits")
                options.append(option(hod, ", ".join(why), strength))
                seen.add(hod.subject_id)
        options.sort(key=lambda item: (-item["fit"], item["open"], item["name"]))
        if not options:
            note = (
                f"No other Head of Department covers {domain_label}."
                if domain_label
                else "What this is about could not be read, so no Head of Department is "
                "suggested."
            )

    by_id = {hod.subject_id: hod for hod in active}
    if own_hod and own_hod != record.assigned_to and own_hod in by_id and not any(
        item["subject_id"] == own_hod for item in options
    ):
        options.insert(0, option(by_id[own_hod], "the student's own Head of Department", 0.0))

    return {"domain_label": domain_label, "options": options, "note": note}


def forward(
    store: Store, record: Nomination, to: str, by: str, by_name: str, note: str = ""
) -> Decision:
    """Send a nomination on to a Head of Department chosen from ``forward_options``.

    Only to someone on that list and not full, and only by whoever holds it now;
    the caller checks the second. The reason says who sent it and why, for the
    Head of Department who receives it.
    """
    with _lock:
        fresh = store.get(record.id) or record
        listed = forward_options(store, fresh)
        chosen = next((item for item in listed["options"] if item["subject_id"] == to), None)
        if chosen is None:
            raise ForwardRefused("That Head of Department is not on the list for this nomination.")
        if chosen["full"]:
            raise ForwardRefused(
                f"{chosen['name']} already has {chosen['open']} waiting, the most one Head of "
                f"Department holds ({chosen['capacity']}). Choose someone with room."
            )
        routing = fresh.routing if isinstance(fresh.routing, dict) else {}
        said = f' "{note.strip()}"' if note.strip() else ""
        decision = Decision(
            "assigned",
            to,
            {
                **routing,
                "kind": "forwarded",
                "own_hod": chosen["own_hod"],
                "forwarded_by": by,
                "forwarded_by_name": by_name,
                "forwarded_note": note.strip(),
                "why_chosen": chosen["why"],
                "decided_at": _stamp(),
                "reason": f"Sent to you by {by_name or 'a Head of Department'}, who held it - "
                f"you {chosen['why']}.{said}",
            },
        )
        return _apply(store, fresh, decision)


def summary_for(record: Nomination, viewer: Role) -> dict[str, Any] | None:
    """What a screen shows about where a nomination went.

    A reviewer reads the reason in full. A student reads where it is and nothing
    about who: which member of a desk has their claim is not something their own
    work turns on, and the reviewers' names are the reviewers' to be read by
    colleagues (``portal.NAMED_FOR``).
    """
    routing = record.routing if isinstance(record.routing, dict) else {}
    if not routing and record.route_state == "pool":
        return None
    domain = routing.get("domain_label") or (
        label_for(routing["domain"]) if routing.get("domain") else ""
    )
    if viewer is Role.STUDENT:
        if record.route_state == "waiting":
            note = (
                f"Waiting for a Head of Department in {domain} to have room. It moves on its own."
            )
        elif record.route_state == "assigned" and routing.get("kind") in ("admin", "own"):
            note = "With your Head of Department."
        elif record.route_state == "assigned":
            note = f"With a Head of Department{f' ({domain})' if domain else ''}."
        elif record.route_state == "routing":
            note = "Being passed to the right Head of Department."
        else:
            note = "With the Standing Committee."
        return {"state": record.route_state, "note": note}
    return {
        "state": record.route_state,
        "assigned_to": record.assigned_to,
        "kind": routing.get("kind", ""),
        "domain": routing.get("domain", ""),
        "domain_label": domain,
        "matched": routing.get("matched", []),
        "own_hod": bool(routing.get("own_hod")),
        "reason": routing.get("reason", ""),
        "statement": routing.get("statement"),
        "shared_courses": routing.get("shared_courses", []),
        "decided_at": routing.get("decided_at", ""),
        "forwarded_by_name": routing.get("forwarded_by_name", ""),
    }


__all__ = [
    "ADMIN_CATEGORIES",
    "ADMIN_DOCUMENTS",
    "Decision",
    "ForwardRefused",
    "RoutingInput",
    "build_input",
    "capacity",
    "decide",
    "forward",
    "forward_options",
    "rebalance",
    "route",
    "summary_for",
]
