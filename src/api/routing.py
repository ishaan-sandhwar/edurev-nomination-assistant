"""Routes for Heads of Department's routing profiles and students' allocations.

Two doors onto the same profile, as decided on 23 September 2026:

* **The Head of Department's own** (``/api/hod/profile``): a Committee session
  whose account is designated Head of Department maintains its domains, its
  courses and its own benefit sentences. Any other Committee member is refused -
  routing sends work to Heads of Department only.
* **The Internal Team's** (``/api/admin/hods/...``): the same operations on behalf
  of a named Head of Department, plus each student's allocated Head of Department
  (``/api/admin/accounts/{login_id}/allocation``) and a view of the load.

Every change is written to the account's audit history, and moves the routing
queue at once: a Head of Department who adds a domain can take forms that were
waiting for one.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from src.api.security import require
from src.routing.assign import (
    ForwardRefused,
    capacity,
    forward,
    forward_options,
    rebalance,
)
from src.routing.domains import catalogue, label_for
from src.routing.profiles import (
    HodCard,
    NotAHeadOfDepartment,
    ProfileError,
    get_hods,
)
from src.routing.statements import MAX_STATEMENT_CHARS
from src.workflow import security_log
from src.workflow.accounts import get_accounts
from src.workflow.models import Role, Stage
from src.workflow.store import Nomination, Session, get_store

logger = logging.getLogger(__name__)

router = APIRouter()

CommitteeSession = Annotated[Session, Depends(require(Role.COMMITTEE))]
AdminSession = Annotated[Session, Depends(require(Role.ADMIN))]
AnySession = Annotated[
    Session, Depends(require(Role.STUDENT, Role.COMMITTEE, Role.INCHARGE, Role.ADMIN))
]


class DomainsIn(BaseModel):
    """The domains a Head of Department covers, replacing what was there."""

    model_config = ConfigDict(extra="forbid")

    domains: list[str] = Field(default_factory=list, max_length=12)


class CourseIn(BaseModel):
    """One course a Head of Department teaches."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=160)


class StatementIn(BaseModel):
    """One benefit sentence, in the writer's own words."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_STATEMENT_CHARS + 200)


class ForwardIn(BaseModel):
    """Sending a nomination on to another Head of Department, confirmed by the sender."""

    model_config = ConfigDict(extra="forbid")

    to: str = Field(min_length=1, max_length=64)
    note: str = Field(default="", max_length=300)
    confirm: bool = False


class AllocationIn(BaseModel):
    """A student's own Head of Department, or none. Confirmed by the person setting it."""

    model_config = ConfigDict(extra="forbid")

    hod_login_id: str | None = Field(default=None, max_length=64)
    confirm: bool = False


def _refused(error: ProfileError) -> HTTPException:
    """403 for someone who is not a Head of Department; 422 naming the field otherwise."""
    if isinstance(error, NotAHeadOfDepartment):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error))
    return HTTPException(status_code=422, detail={"field": error.field, "message": str(error)})


def _payload(card: HodCard) -> dict[str, Any]:
    """A profile as its screens read it, with the load that goes with it."""
    held = get_store().open_assignments().get(card.subject_id, 0)
    return {
        **card.to_json(),
        "open": held,
        "capacity": capacity(),
        "domain_catalogue": catalogue(),
    }


def _changed(card: HodCard) -> dict[str, Any]:
    """After any profile change: move the queue, then answer with the new profile."""
    rebalance(get_store())
    return {"profile": _payload(card)}


# ---------------------------------------------------------------------------
# Everyone signed in: the list of domains
# ---------------------------------------------------------------------------


@router.get("/api/routing/domains")
def list_domains(_: AnySession) -> dict[str, Any]:
    """The subject domains a Head of Department can cover."""
    return {"domains": catalogue()}


# ---------------------------------------------------------------------------
# A Head of Department's own profile
# ---------------------------------------------------------------------------


@router.get("/api/hod/profile")
def my_profile(session: CommitteeSession) -> dict[str, Any]:
    """This Head of Department's profile and how many forms they hold."""
    try:
        return {"profile": _payload(get_hods().card_for(session.subject_id))}
    except ProfileError as error:
        raise _refused(error) from None


@router.put("/api/hod/profile/domains")
def set_my_domains(session: CommitteeSession, body: DomainsIn) -> dict[str, Any]:
    """Replace the domains this Head of Department covers."""
    try:
        card = get_hods().set_domains(
            session.subject_id, body.domains, Role.COMMITTEE.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.post("/api/hod/profile/courses", status_code=status.HTTP_201_CREATED)
def add_my_course(session: CommitteeSession, body: CourseIn) -> dict[str, Any]:
    """Add a course this Head of Department teaches."""
    try:
        card = get_hods().add_course(
            session.subject_id, body.code, body.name, Role.COMMITTEE.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.delete("/api/hod/profile/courses/{code}")
def remove_my_course(session: CommitteeSession, code: str) -> dict[str, Any]:
    """Remove one course."""
    try:
        card = get_hods().remove_course(
            session.subject_id, code, Role.COMMITTEE.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.post("/api/hod/profile/statements/preview")
def preview_my_statement(session: CommitteeSession, body: StatementIn) -> dict[str, Any]:
    """What the system would read from a sentence. Nothing is kept."""
    try:
        reading = get_hods().preview_statement(session.subject_id, body.text)
    except ProfileError as error:
        raise _refused(error) from None
    return {"reading": reading.to_json()}


@router.post("/api/hod/profile/statements", status_code=status.HTTP_201_CREATED)
def add_my_statement(session: CommitteeSession, body: StatementIn) -> dict[str, Any]:
    """Keep a sentence with the system's reading of it. The reading is made here."""
    try:
        card = get_hods().add_statement(
            session.subject_id, body.text, Role.COMMITTEE.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.delete("/api/hod/profile/statements/{statement_id}")
def remove_my_statement(session: CommitteeSession, statement_id: str) -> dict[str, Any]:
    """Remove one sentence."""
    try:
        card = get_hods().remove_statement(
            session.subject_id, statement_id, Role.COMMITTEE.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


# ---------------------------------------------------------------------------
# The Internal Team: every profile, the load, and students' allocations
# ---------------------------------------------------------------------------


def _hod_subject(login_id: str) -> str:
    """The handle behind a Head of Department's login ID, or a 404/403."""
    try:
        return get_hods().hod_by_login(login_id).subject_id
    except ProfileError as error:
        if get_accounts().get(login_id) is None:
            raise HTTPException(status_code=404, detail="No such account.") from None
        raise _refused(error) from None


@router.get("/api/admin/routing")
def routing_overview(_: AdminSession) -> dict[str, Any]:
    """Every Head of Department with their load, what is waiting, and every allocation.

    Counts and domains only: the Internal Team takes no part in the workflow, so
    it is told how much is where, not whose claims they are.
    """
    store = get_store()
    directory = get_hods()
    held = store.open_assignments()
    waiting = store.in_route_state("waiting", with_payload=False)
    accounts = {account.subject_id: account for account in get_accounts().list_all()}
    allocations = directory.allocations()
    return {
        "capacity": capacity(),
        "domain_catalogue": catalogue(),
        "hods": [
            {**card.to_json(), "open": held.get(card.subject_id, 0)}
            for card in directory.all_hods()
        ],
        "waiting": [
            {
                "domain": record.routing.get("domain", ""),
                "domain_label": label_for(record.routing.get("domain", "")),
                "since": record.updated_at,
            }
            for record in waiting
        ],
        "pool": store.count_in_route_state("pool"),
        "allocations": [
            {
                "student_login_id": accounts[student].login_id,
                "hod_login_id": accounts[hod].login_id if hod in accounts else "",
                "hod_name": accounts[hod].display_name if hod in accounts else "",
            }
            for student, hod in sorted(allocations.items())
            if student in accounts
        ],
    }


@router.put("/api/admin/hods/{login_id}/domains")
def set_domains_for(login_id: str, body: DomainsIn, session: AdminSession) -> dict[str, Any]:
    """Replace the domains a Head of Department covers, for them."""
    try:
        card = get_hods().set_domains(
            _hod_subject(login_id), body.domains, Role.ADMIN.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.post("/api/admin/hods/{login_id}/courses", status_code=status.HTTP_201_CREATED)
def add_course_for(login_id: str, body: CourseIn, session: AdminSession) -> dict[str, Any]:
    """Add a course a Head of Department teaches, for them."""
    try:
        card = get_hods().add_course(
            _hod_subject(login_id), body.code, body.name, Role.ADMIN.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.delete("/api/admin/hods/{login_id}/courses/{code}")
def remove_course_for(login_id: str, code: str, session: AdminSession) -> dict[str, Any]:
    """Remove one course, for them."""
    try:
        card = get_hods().remove_course(
            _hod_subject(login_id), code, Role.ADMIN.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.post("/api/admin/hods/{login_id}/statements/preview")
def preview_statement_for(login_id: str, body: StatementIn, _: AdminSession) -> dict[str, Any]:
    """What the system would read from a sentence, for this Head of Department."""
    try:
        reading = get_hods().preview_statement(_hod_subject(login_id), body.text)
    except ProfileError as error:
        raise _refused(error) from None
    return {"reading": reading.to_json()}


@router.post("/api/admin/hods/{login_id}/statements", status_code=status.HTTP_201_CREATED)
def add_statement_for(login_id: str, body: StatementIn, session: AdminSession) -> dict[str, Any]:
    """Keep a sentence for a Head of Department."""
    try:
        card = get_hods().add_statement(
            _hod_subject(login_id), body.text, Role.ADMIN.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.delete("/api/admin/hods/{login_id}/statements/{statement_id}")
def remove_statement_for(
    login_id: str, statement_id: str, session: AdminSession
) -> dict[str, Any]:
    """Remove one sentence, for them."""
    try:
        card = get_hods().remove_statement(
            _hod_subject(login_id), statement_id, Role.ADMIN.value, session.subject_id
        )
    except ProfileError as error:
        raise _refused(error) from None
    return _changed(card)


@router.put("/api/admin/accounts/{login_id}/allocation")
def set_allocation(login_id: str, body: AllocationIn, session: AdminSession) -> dict[str, Any]:
    """Set, or clear, a student's own Head of Department."""
    if not body.confirm:
        raise HTTPException(
            status_code=400,
            detail="Confirm the allocation: send confirm=true once it has been chosen.",
        )
    try:
        result = get_hods().allocate(login_id, body.hod_login_id, session.subject_id)
    except ProfileError as error:
        raise _refused(error) from None
    rebalance(get_store())
    return {"allocation": result}


__all__ = ["router"]


# ---------------------------------------------------------------------------
# Sending a nomination on (the supervising faculty, 5 October 2026)
# ---------------------------------------------------------------------------

NOT_YOURS_TO_SEND = (
    "Only the Head of Department holding a nomination with the Standing Committee can "
    "send it on."
)


def _held_by(session: Session, nomination_id: str) -> Nomination:
    """The nomination, when this Head of Department holds it now - or a refusal.

    404 for one they cannot see, like every other route; 409 for one they can see
    but do not hold, or that has left the Committee's desk.
    """
    store = get_store()
    record = store.get(nomination_id)
    if record is None or not store.can_see(session.role, session.subject_id, nomination_id):
        raise HTTPException(status_code=404, detail="No such nomination.")
    if (
        record.stage is not Stage.COMMITTEE_REVIEW
        or record.route_state != "assigned"
        or record.assigned_to != session.subject_id
    ):
        raise HTTPException(status_code=409, detail=NOT_YOURS_TO_SEND)
    return record


@router.get("/api/nominations/{nomination_id}/forward-options")
def forward_choices(nomination_id: str, session: CommitteeSession) -> dict[str, Any]:
    """Who this nomination could be sent on to: Heads of Department covering its subject."""
    return forward_options(get_store(), _held_by(session, nomination_id))


@router.post("/api/nominations/{nomination_id}/forward")
def forward_nomination(
    nomination_id: str, body: ForwardIn, session: CommitteeSession
) -> dict[str, Any]:
    """Send a nomination on to a Head of Department from its list. Confirmed, and logged.

    It moves who reads the nomination and nothing else: no stage changes, nothing
    is decided (design rules §2, rule 1), and the sender's name goes with it.
    """
    if not body.confirm:
        raise HTTPException(
            status_code=400, detail="Confirm sending it before it is sent."
        )
    record = _held_by(session, nomination_id)
    account = get_accounts().by_subject(session.subject_id, Role.COMMITTEE)
    sender = account.display_name if account is not None else ""
    try:
        decision = forward(get_store(), record, body.to, session.subject_id, sender, body.note)
    except ForwardRefused as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    receiver = get_accounts().by_subject(decision.assigned_to, Role.COMMITTEE)
    receiver_name = receiver.display_name if receiver is not None else "another Head of Department"
    security_log.record(
        "nomination_forwarded",
        severity=security_log.INFO,
        client="",
        subject=f"committee:{session.subject_id}",
        detail=f"sent a nomination on to {decision.assigned_to}",
    )
    logger.info("%s sent %s on to %s.", session.subject_id, nomination_id, decision.assigned_to)
    return {
        "nomination_id": nomination_id,
        "assigned_to": decision.assigned_to,
        "outcome": f"Sent to {receiver_name}. It is in their queue now.",
    }
