"""The admin panel's routes: the internal team's benefit catalogue, the discovery
agent's candidates, and who may sign in (people and access codes).

One tab listing every category, and add / update / delete against it. Delete
retires rather than drops - see `src/admin/models.py` for why a catalogue that
nominations were submitted against cannot lose rows.

**Authorisation is here, not on the screen.** Every route below depends on
`require(Role.ADMIN)`, so a student who guesses the URL gets a 403 from the route
rather than a blank page from React. design rules §5 asks for exactly that split,
and it is the reason the panel is safe to demonstrate with several roles signed in
at once.

**What this panel is not.** It maintains this system's own description of the
scheme. It writes nothing to UMS and reads nothing from it (design rules §2, rule
4), it grants no benefit to any student, and a row here is a description of what
is on offer - never a decision about a person. Whether a student qualifies stays
with Stage B's rule engine and the committee.

**Provenance is enforced at the edge.** A row created here defaults to
`admin_entered`. Marking something `published` is allowed - the team may be
transcribing a criteria sheet this repository has not seen - but the response
carries `needs_source` when nothing names the document, so a claim that the Manual
says something is visibly unsupported rather than silently taken.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from src.admin.models import (
    MAX_CRITERIA,
    MAX_DESCRIPTION,
    MAX_REASON,
    MAX_TITLE,
    BenefitProvenance,
    BenefitValidationError,
    validate_benefit,
)
from src.admin.seeds import UNSEEDED_REASONS
from src.admin.store import EDITABLE_FIELDS, BenefitNotFound, get_catalogue
from src.api.security import require
from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import Category
from src.workflow.accounts import (
    COMMITTEE_DESIGNATIONS,
    Account,
    AccountNotFound,
    AccountValidationError,
    get_accounts,
)
from src.workflow.accounts import MAX_DEPARTMENT as MAX_ACCOUNT_DEPARTMENT
from src.workflow.accounts import MAX_NAME as MAX_ACCOUNT_NAME
from src.workflow.models import Role
from src.workflow.security_log import get_security_log
from src.workflow.store import Session

logger = logging.getLogger(__name__)

router = APIRouter()

AdminSession = Annotated[Session, Depends(require(Role.ADMIN))]


def _move_the_queue() -> None:
    """An account that became, or stopped being, an active Head of Department changes
    who can take routed forms - so the routing queue moves now (src/routing/assign.py)."""
    from src.routing.assign import rebalance
    from src.workflow.store import get_store

    rebalance(get_store())


class BenefitIn(BaseModel):
    """A new benefit, as the panel submits it."""

    category: str
    title: str = Field(min_length=1, max_length=MAX_TITLE)
    description: str = Field(default="", max_length=MAX_DESCRIPTION)
    criteria_summary: str = Field(default="", max_length=MAX_CRITERIA)
    provenance: str = BenefitProvenance.ADMIN_ENTERED.value
    source_reference: str = Field(default="", max_length=MAX_TITLE)


class BenefitPatch(BaseModel):
    """An edit. Every field optional - only what changed is sent.

    `reason` is carried into the audit row. It is optional because a typo fix
    needs no justification, and prompted for in the UI because a criteria change
    does.
    """

    category: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=MAX_TITLE)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)
    criteria_summary: str | None = Field(default=None, max_length=MAX_CRITERIA)
    source_reference: str | None = Field(default=None, max_length=MAX_TITLE)
    reason: str = Field(default="", max_length=MAX_REASON)


class RetireIn(BaseModel):
    """Why a benefit is being taken out of the catalogue."""

    reason: str = Field(default="", max_length=MAX_REASON)


def _not_found(benefit_id: str) -> HTTPException:
    """404 naming the identifier, so a stale tab says which row went."""
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"No benefit {benefit_id}. It may have been removed by another session.",
    )


@router.get("/api/admin/categories")
def list_categories(_: AdminSession) -> dict[str, Any]:
    """Every category, with how many benefits it holds. This is the 'all' tab.

    Categories with nothing seeded are returned with their reason rather than
    omitted. A category missing from the list because it happens to be empty is a
    category nobody remembers to fill in, and three of these are empty precisely
    because their criteria have never been published - which is a finding, not an
    oversight (docs/data_gaps.md §2).
    """
    catalogue = get_catalogue()
    active = catalogue.counts_by_category(include_retired=False)
    everything = catalogue.counts_by_category(include_retired=True)

    return {
        "categories": [
            {
                "category": item.value,
                "label": CATEGORY_LABELS[item],
                "active_count": active[item.value],
                "total_count": everything[item.value],
                "retired_count": everything[item.value] - active[item.value],
                "note": UNSEEDED_REASONS.get(item, ""),
            }
            for item in Category
        ],
        "total_active": sum(active.values()),
        "total_retired": sum(everything.values()) - sum(active.values()),
    }


@router.get("/api/admin/benefits")
def list_benefits(
    _: AdminSession,
    category: str | None = Query(default=None),
    include_retired: bool = Query(default=False),
) -> dict[str, Any]:
    """Benefits, optionally for one category, active only unless asked otherwise."""
    parsed: Category | None = None
    if category:
        try:
            parsed = Category(category)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No such category: {category}",
            ) from error

    benefits = get_catalogue().list(category=parsed, include_retired=include_retired)
    return {
        "benefits": [item.to_json() for item in benefits],
        "count": len(benefits),
        "category": parsed.value if parsed else None,
        "note": UNSEEDED_REASONS.get(parsed, "") if parsed else "",
    }


@router.post("/api/admin/benefits", status_code=status.HTTP_201_CREATED)
def create_benefit(body: BenefitIn, session: AdminSession) -> dict[str, Any]:
    """Add a benefit to the catalogue."""
    try:
        category, provenance = validate_benefit(
            category=body.category,
            title=body.title,
            description=body.description,
            criteria_summary=body.criteria_summary,
            provenance=body.provenance,
            source_reference=body.source_reference,
        )
    except BenefitValidationError as error:
        # 422 with every problem at once, so a form is corrected in one pass.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=error.problems
        ) from error

    benefit = get_catalogue().create(
        category=category,
        title=body.title,
        actor_role=session.role,
        actor_id=session.subject_id,
        description=body.description,
        criteria_summary=body.criteria_summary,
        provenance=provenance,
        source_reference=body.source_reference,
    )
    return benefit.to_json()


@router.put("/api/admin/benefits/{benefit_id}")
def update_benefit(benefit_id: str, body: BenefitPatch, session: AdminSession) -> dict[str, Any]:
    """Change a benefit. Only the fields sent are touched."""
    changes = {
        name: value
        for name, value in body.model_dump(exclude={"reason"}).items()
        if value is not None and name in EDITABLE_FIELDS
    }
    if not changes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Nothing to change. Editable fields are: {', '.join(EDITABLE_FIELDS)}.",
        )

    if "category" in changes:
        try:
            Category(changes["category"])
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No such category: {changes['category']}",
            ) from error

    try:
        benefit = get_catalogue().update(
            benefit_id,
            actor_role=session.role,
            actor_id=session.subject_id,
            reason=body.reason,
            **changes,
        )
    except BenefitNotFound as error:
        raise _not_found(benefit_id) from error
    return benefit.to_json()


@router.delete("/api/admin/benefits/{benefit_id}")
def retire_benefit(benefit_id: str, body: RetireIn, session: AdminSession) -> dict[str, Any]:
    """Remove a benefit from the active catalogue.

    The row is retired rather than dropped, so a nomination submitted against it
    still resolves and the record of what was offered survives. The response says
    so explicitly - a client that assumed a hard delete should be able to see that
    it did not get one.
    """
    try:
        benefit = get_catalogue().retire(
            benefit_id,
            actor_role=session.role,
            actor_id=session.subject_id,
            reason=body.reason,
        )
    except BenefitNotFound as error:
        raise _not_found(benefit_id) from error

    return {
        "benefit": benefit.to_json(),
        "retired": True,
        "note": (
            "Removed from the active catalogue. The row is kept so that nominations "
            "submitted against it still resolve, and can be restored."
        ),
    }


@router.post("/api/admin/benefits/{benefit_id}/restore")
def restore_benefit(benefit_id: str, body: RetireIn, session: AdminSession) -> dict[str, Any]:
    """Put a retired benefit back into the active catalogue."""
    try:
        benefit = get_catalogue().restore(
            benefit_id,
            actor_role=session.role,
            actor_id=session.subject_id,
            reason=body.reason,
        )
    except BenefitNotFound as error:
        raise _not_found(benefit_id) from error
    return benefit.to_json()


@router.get("/api/admin/benefits/{benefit_id}/history")
def benefit_history(benefit_id: str, _: AdminSession) -> dict[str, Any]:
    """Every recorded change to one benefit, oldest first."""
    catalogue = get_catalogue()
    try:
        benefit = catalogue.get(benefit_id)
    except BenefitNotFound as error:
        raise _not_found(benefit_id) from error

    return {
        "benefit": benefit.to_json(),
        "history": [entry.to_json() for entry in catalogue.history(benefit_id)],
    }


@router.post("/api/admin/seed")
def seed_catalogue(session: AdminSession) -> dict[str, Any]:
    """Fill empty categories from the published criteria this project encodes.

    Idempotent by category, so it is safe to press twice and safe to press after
    the team has edited something: a category that already holds a row is left
    exactly as it is.
    """
    written = get_catalogue().seed_published(actor_id=session.subject_id)
    return {
        "seeded": written,
        "note": (
            "Seeded from docs/criteria.md as this project transcribes it. Categories "
            "that already held a benefit were left untouched."
            if written
            else "Nothing to seed - every category with published criteria already "
            "holds at least one benefit."
        ),
    }


# ---------------------------------------------------------------------------
# Verification methods found by the discovery agent (src/discovery/)
#
# The agent finds how an unknown issuer verifies and tests what it wrote; this is
# where a person decides whether to trust it. Nothing the agent writes is used to
# confirm a certificate until a review here approves it, and a review is recorded
# only with an explicit confirmation (design rules §2, rule 6).
# ---------------------------------------------------------------------------


class DiscoveryRunIn(BaseModel):
    """What the Internal Team knows about a certificate from an unknown issuer."""

    issuer_name: str = Field(default="", max_length=200)
    qr_url: str = Field(default="", max_length=500)
    certificate_id: str = Field(default="", max_length=120)
    candidate_name: str = Field(default="", max_length=200)


class DiscoveryReviewIn(BaseModel):
    """A person's decision on one discovered recipe."""

    approve: bool
    confirm: bool = False
    reason: str = Field(default="", max_length=MAX_REASON)


async def run_discovery(
    issuer_name: str, certificate_id: str, candidate_name: str, qr_url: str | None
) -> dict[str, Any]:
    """Run the discovery agent once with its real dependencies."""
    from src.discovery.graph import discover

    return dict(await discover(issuer_name, certificate_id, candidate_name, qr_url))


@router.get("/api/admin/discovery")
def list_discovered(_: AdminSession) -> dict[str, Any]:
    """Every recipe the agent recorded, and what the agent has to work with."""
    from src.discovery import store as discovery_store
    from src.discovery.search import configured_search

    return {
        "recipes": [recipe.to_json() for recipe in discovery_store.list_recipes()],
        "search_configured": configured_search() is not None,
        "note": (
            "A recipe here confirms nothing until it is approved. Approval trusts the "
            "portal for every later certificate from exactly this issuer."
        ),
    }


@router.post("/api/admin/discovery/run")
async def run_discovery_route(body: DiscoveryRunIn, _: AdminSession) -> dict[str, Any]:
    """Research one unknown issuer now and record what the agent found."""
    from src.discovery import store as discovery_store

    if not (body.issuer_name.strip() or body.qr_url.strip()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Give the issuer's name, the address its QR code carries, or both.",
        )
    final = await run_discovery(
        body.issuer_name, body.certificate_id, body.candidate_name, body.qr_url or None
    )
    recipe_id = final.get("recipe_id")
    stored = discovery_store.get(recipe_id) if recipe_id else None
    return {
        "status": final.get("status", ""),
        "entry": "qr" if body.qr_url.strip() else "search",
        "notes": list(final.get("notes") or []),
        "recipe": stored.to_json() if stored else None,
    }


@router.post("/api/admin/discovery/{recipe_id}/review")
def review_discovered(
    recipe_id: str, body: DiscoveryReviewIn, session: AdminSession
) -> dict[str, Any]:
    """Approve or reject one discovered recipe, with an explicit confirmation."""
    from src.discovery import store as discovery_store

    if not body.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Approving or rejecting a verification method needs an explicit confirmation.",
        )
    try:
        updated = discovery_store.review(
            recipe_id, approve=body.approve, reviewer=session.subject_id, reason=body.reason
        )
    except discovery_store.ReviewRefused as error:
        code = status.HTTP_404_NOT_FOUND if "No such" in str(error) else status.HTTP_409_CONFLICT
        raise HTTPException(status_code=code, detail=str(error)) from error
    return {"recipe": updated.to_json()}


# ---------------------------------------------------------------------------
# People and access (src/workflow/accounts.py)
#
# Who may sign in to which desk. The Internal Team adds a person, issues their
# access code, renames them, and disables them; it never sees a code again after
# issuing it, and never sets one by hand. A code is generated here, shown once in
# the response, and stored only as a hash - so no code in this system is anybody's
# UMS password (design rules §2, rule 5).
#
# Changing someone's desk is not an edit. Role and category are fixed on an
# account, because the history of every nomination that person decided has to keep
# meaning what it meant: a new desk is a new account.
# ---------------------------------------------------------------------------


class AccountIn(BaseModel):
    """A new person, as the panel submits it."""

    model_config = ConfigDict(extra="forbid")

    role: Role
    login_id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=MAX_ACCOUNT_NAME)
    designation: str = Field(default="", max_length=40)
    department: str = Field(default="", max_length=MAX_ACCOUNT_DEPARTMENT)
    category: Category | None = None


class AccountPatch(BaseModel):
    """A rename or a change of designation or department. Only what changed is sent."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=MAX_ACCOUNT_NAME)
    designation: str | None = Field(default=None, max_length=40)
    department: str | None = Field(default=None, max_length=MAX_ACCOUNT_DEPARTMENT)


class AccountActiveIn(BaseModel):
    """Enabling or disabling one account, confirmed by the person doing it."""

    model_config = ConfigDict(extra="forbid")

    active: bool
    confirm: bool = False


class ConfirmIn(BaseModel):
    """An explicit yes, for an action that ends someone's access."""

    model_config = ConfigDict(extra="forbid")

    confirm: bool = False


# Which link on the sign-in page takes a setup code. A staff account's first code
# goes under "Set up your account"; a student's code, and any code after a reset,
# goes under "Forgot password?" - a student opens a new account with "Create an
# account" instead, which takes no code. The page has one form for every desk, so
# the link is all the person needs to be told.
FIRST_CODE_LINK = "Set up your account"
RESET_CODE_LINK = "Forgot password?"


def _code_note(account: Account, *, reset: bool) -> str:
    """How the person uses the setup code just issued, for the sheet that shows it."""
    link = RESET_CODE_LINK if reset or account.role is Role.STUDENT else FIRST_CODE_LINK
    return (
        f'Give this one-time setup code to the person. On the sign-in page they choose '
        f'"{link}", enter their login ID and this code, and choose their password. '
        "The code works once, is shown once and cannot be read back; if it is lost, "
        "reset the account again."
    )


def _account_refused(error: AccountValidationError) -> HTTPException:
    """A 422 naming the field, so the panel can put the message beside it."""
    return HTTPException(
        status_code=422,
        detail={"field": error.field, "message": str(error)},
    )


def _account_missing(error: AccountNotFound) -> HTTPException:
    """A 404 for a login ID with no account."""
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))


@router.get("/api/admin/accounts")
def list_accounts(_: AdminSession) -> dict[str, Any]:
    """Every account, and what the add form needs to offer."""
    return {
        "accounts": [account.to_json() for account in get_accounts().list_all()],
        "committee_designations": list(COMMITTEE_DESIGNATIONS),
        "categories": [
            {"value": category.value, "label": CATEGORY_LABELS[category]} for category in Category
        ],
        "note": (
            "Setup codes are generated by this system, shown once and used once, to "
            "choose a password. Nobody - the Internal Team included - can read a code or "
            "a password back."
        ),
    }


@router.post("/api/admin/accounts", status_code=status.HTTP_201_CREATED)
def create_account(body: AccountIn, session: AdminSession) -> dict[str, Any]:
    """Add a person and issue the one-time setup code they choose a password with."""
    try:
        account, code = get_accounts().create(
            role=body.role,
            login_id=body.login_id,
            display_name=body.display_name,
            designation=body.designation,
            department=body.department,
            category=body.category,
            actor_id=session.subject_id,
        )
    except AccountValidationError as error:
        raise _account_refused(error) from error
    logger.info("Account created for %s by %s.", account.subject_id, session.subject_id)
    _move_the_queue()
    return {
        "account": account.to_json(),
        "setup_code": code,
        "note": _code_note(account, reset=False),
    }


@router.patch("/api/admin/accounts/{login_id}")
def update_account(login_id: str, body: AccountPatch, session: AdminSession) -> dict[str, Any]:
    """Rename a person, or change their designation or department."""
    try:
        account = get_accounts().update(
            login_id,
            display_name=body.display_name,
            designation=body.designation,
            department=body.department,
            actor_id=session.subject_id,
        )
    except AccountNotFound as error:
        raise _account_missing(error) from error
    except AccountValidationError as error:
        raise _account_refused(error) from error
    _move_the_queue()
    return {"account": account.to_json()}


@router.post("/api/admin/accounts/{login_id}/code")
def reissue_code(login_id: str, body: ConfirmIn, session: AdminSession) -> dict[str, Any]:
    """Reset an account: a new setup code, the password cleared, open sessions ended."""
    if not body.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Resetting clears this person's password and signs them out. Confirm it "
                "explicitly."
            ),
        )
    try:
        account, code = get_accounts().reissue(login_id, actor_id=session.subject_id)
    except AccountNotFound as error:
        raise _account_missing(error) from error
    logger.info("Account %s reset by %s.", account.subject_id, session.subject_id)
    return {
        "account": account.to_json(),
        "setup_code": code,
        "note": _code_note(account, reset=True),
    }


@router.post("/api/admin/accounts/{login_id}/active")
def set_account_active(
    login_id: str, body: AccountActiveIn, session: AdminSession
) -> dict[str, Any]:
    """Enable or disable one account. Disabling signs the person out at once."""
    if not body.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enabling or disabling an account needs an explicit confirmation.",
        )
    try:
        account = get_accounts().set_active(login_id, body.active, actor_id=session.subject_id)
    except AccountNotFound as error:
        raise _account_missing(error) from error
    except AccountValidationError as error:
        raise _account_refused(error) from error
    _move_the_queue()
    return {"account": account.to_json()}


@router.get("/api/admin/accounts/{login_id}/history")
def account_history(login_id: str, _: AdminSession) -> dict[str, Any]:
    """Every change made to one account, newest first. Never contains a code."""
    directory = get_accounts()
    if directory.get(login_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such account.")
    return {"login_id": login_id, "entries": directory.audit(login_id)}


# ---------------------------------------------------------------------------
# What the server refused
# ---------------------------------------------------------------------------


@router.get("/api/admin/security-events")
def security_events(
    _: AdminSession,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    """The requests this server refused, newest first, and a day's summary.

    Wrong codes, locks, rate limits, oversized bodies, unknown hosts, sessions that
    open nothing, a role asking for another desk's route, and drafts whose prepared
    content did not carry this server's seal. For the Internal Team only: an event
    names a network address and at most a pseudonymous handle, never a code, a
    token or what was typed into the login box (src/workflow/security_log.py).
    """
    log = get_security_log()
    return {
        "events": log.recent(limit),
        "summary": log.summary(hours=24),
        "note": (
            "A refused request is a fact about a request, not a finding about a "
            "person. Repeats within a minute are counted on one row."
        ),
    }
