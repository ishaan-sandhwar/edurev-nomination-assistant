"""The two portals, as HTTP.

One router carries both because they are one process with two audiences, and the
difference between them is authorization rather than code. A student creates and
submits; the Standing Committee and the Category Incharge review. Which
nominations a caller can even see is decided in ``store.visible_to``, so this
layer never filters a list it should not have fetched.

The chain these routes implement is the one the Division runs:

    student submits -> Standing Committee -> Category Incharge -> accepted
                             |
                             +-> returned, and it stops there

Two desks, not three. Heads of School and of Department sit on the Standing
Committee rather than after it. The desk after it is the Category Incharge, and
there is one per category, so an Incharge session names the category it holds and
every route scopes to it.

A nomination the Committee returns never enters an Incharge queue. That is
asserted by the store's query and by a test, not by a conditional in a
component.

Nothing here decides anything. Every transition is requested by a signed-in
person, requires an explicit confirmation, and is recorded with the role that
made it (design rules §2, rules 1, 3 and 6).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import queue
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from time import monotonic
from typing import Annotated, Any

import anyio
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.encoders import jsonable_encoder
from starlette.concurrency import run_in_threadpool

from src.api import integrity
from src.api.hardening import client_address
from src.api.models import (
    MAX_GIVEN_LINK_CHARS,
    ActionRequest,
    ActivateRequest,
    CheckRequest,
    ClaimDraftRequest,
    HeldLinkIn,
    LoginRequest,
    NameRequest,
    NominationRequest,
    NotCheckedIn,
    NoteRewriteRequest,
    RegisterRequest,
    SessionRequest,
)
from src.api.security import (
    CurrentSession,
    ReviewerSession,
    StudentSession,
    WorkflowSession,
    require,
)
from src.api.serialize import (
    capture_to_json,
    research_to_json,
    suggestions_to_json,
    to_json,
    verification_to_json,
)
from src.browser_slots import on_behalf_of
from src.committee import note_style
from src.committee.draft import draft_claim
from src.committee.draft import to_json as draft_to_json
from src.committee.names import NameCrossMatch, cross_match
from src.committee.names import to_json as names_to_json
from src.committee.note import note_to_json, read_note
from src.committee.polish import polish_note, polished_to_json, survives, ungrounded
from src.committee.review import IDENTITY_POINTS, issuer_points, name_point
from src.discovery.use import (
    check_with_approved_recipe,
    discover_in_background,
    document_portal,
    issuer_for,
    should_discover,
    verify_by_discovery,
    verify_can_discover,
    with_discovered_picture,
)
from src.eligibility.constants import CATEGORY_LABELS
from src.eligibility.gate import CANNOT_SUBMIT, check_stored
from src.eligibility.matrices import MAX_TYPED_CHARS, clean_typed
from src.extraction import model_read
from src.extraction.cache import (
    ExtractionCache,
    content_hash,
    extraction_from_json,
    extraction_to_json,
    reading_version,
)
from src.extraction.dossier import dossier_to_fields, extract_dossier
from src.extraction.links import read_link_annotations
from src.extraction.pipeline import (
    DOCUMENT_TYPE_TO_CHECKLIST_CODES,
    extract,
    field_rows,
    read_pdf_text,
)
from src.extraction.qr import read_codes as read_qr_codes
from src.extraction.schema import DocumentType, Extraction
from src.extraction.security import MAGIC_BYTES, MAX_IMAGE_PIXELS, open_image, validate_upload
from src.extraction.visual import extract_visual_assets, looks_blank
from src.research.catalogue import load_catalogue
from src.research.engine import research as research_document
from src.research.receipt import amount_paid
from src.research.schema import Fee, Finding
from src.routing.assign import capacity as routing_capacity
from src.routing.assign import rebalance as rebalance_routing
from src.routing.assign import route as route_nomination
from src.routing.assign import summary_for as routing_summary
from src.routing.profiles import is_head_of_department
from src.schemas import Category
from src.suggest.route import suggest as suggest_categories
from src.verification import not_checked
from src.verification.barcodes import compare_barcodes
from src.verification.capture import capture_enabled, capture_issuer_page, names_the_student
from src.verification.live import check as check_issuer
from src.verification.router import check_document as route_check
from src.verification.scanned_page import capture_scanned_record
from src.verification.schema import CheckOutcome, DocumentVerification, VerificationTier
from src.verification.signed_qr import (
    SignatureOutcome,
    check_signed_credential,
    read_signed_record,
)
from src.verification.simplilearn import check_simplilearn
from src.verification.verify import verify_extraction
from src.workflow import grant as grant_rules
from src.workflow import identity, security_log
from src.workflow.accounts import (
    REGISTRATION_NUMBER_SHAPE,
    Account,
    AccountExists,
    AccountNotFound,
    AccountValidationError,
    LockedOut,
    NotAnAccessCode,
    SignInRefused,
    get_accounts,
    open_sign_in_enabled,
)
from src.workflow.export import decision_rows, filename_for, to_xlsx
from src.workflow.identity import LABELS, VERIFY_IN_UMS
from src.workflow.ledger import POLICY_NOTE as CLAIM_POLICY_NOTE
from src.workflow.ledger import ClaimHistory
from src.workflow.ledger import to_json as claims_to_json
from src.workflow.models import (
    OPEN_STAGES,
    ROLE_LABELS,
    STAGE_LABELS,
    Action,
    Event,
    Role,
    Stage,
    TransitionError,
    available_actions,
)
from src.workflow.record_match import match_against_record
from src.workflow.record_match import to_json as matches_to_json
from src.workflow.store import (
    EvidenceFile,
    LimitReached,
    Nomination,
    Session,
    Store,
    check_editable,
    deadline_label,
    get_store,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# One cache for the process. The same certificate re-uploaded costs nothing the
# second time, which during a demo is most of the uploads (design rules §6).
_cache = ExtractionCache()


class _ReadOnlyCache(ExtractionCache):
    """The shared extraction cache, read but never written.

    For the read endpoints, which read with the model switched off. On a scan that
    yields a reading the upload path would not have made, and stored, it would be
    handed to the next upload of the same file as though it were the real one.
    """

    def put(self, data: bytes, extraction: Extraction) -> None:
        """Nothing: a reading made without the model is not stored."""


@dataclass(frozen=True)
class _ReaderView:
    """What a reviewer's copy of one held file shows, derived once from its bytes.

    Shared between requests, so read-only: callers copy before changing anything.
    """

    extraction: Extraction
    fields: tuple[dict[str, Any], ...]
    dossier: dict[str, Any]
    visual_assets: dict[str, str]
    suggestions: dict[str, Any]


# The read endpoints build a view of every held file on every request. Held per
# file content, the PDF is parsed once per process rather than once per page load;
# a reading that failed is not held, so the next request tries again. Across
# restarts a held page's reading is kept with the page itself (``_held_view``).
MAX_READER_VIEWS = 64
_reader_views: OrderedDict[str, _ReaderView] = OrderedDict()
_reader_views_lock = threading.Lock()
# Pages being read right now, by content. A second request for the same page waits
# for that reading instead of starting its own: a scan's OCR is 25 s of CPU.
_readings_underway: dict[str, threading.Lock] = {}


def _remembered_view(key: str) -> _ReaderView | None:
    """The view this process holds for this content, if it holds one."""
    with _reader_views_lock:
        view = _reader_views.get(key)
        if view is not None:
            _reader_views.move_to_end(key)
        return view


def _remember_view(key: str, view: _ReaderView) -> None:
    """Hold a view for this process, dropping the oldest past the cap."""
    with _reader_views_lock:
        _reader_views[key] = view
        _reader_views.move_to_end(key)
        while len(_reader_views) > MAX_READER_VIEWS:
            _reader_views.popitem(last=False)


def _fields_with_dossier(extraction: Extraction, dossier: dict[str, Any]) -> list[dict[str, Any]]:
    """Stage A's field rows, then the dossier's rows for names Stage A did not read."""
    base_fields = field_rows(extraction)
    names_seen = {row["name"] for row in base_fields}
    extra = [row for row in dossier_to_fields(dossier) if row["name"] not in names_seen]
    return [*base_fields, *extra]


def _reader_view(body: bytes, label: str) -> _ReaderView:
    """The reading, dossier and pictures of one held file, for a read endpoint.

    Never calls the model. A reviewer opening a nomination must not spend tokens,
    and after a schema change empties the cache, re-reading every held scan with
    the model is what each page load would do. The reading comes from the shared
    cache when it is there and from the free local routes when it is not.
    """
    key = content_hash(body)
    view = _remembered_view(key)
    if view is not None:
        return view
    with _reader_views_lock:
        underway = _readings_underway.setdefault(key, threading.Lock())
    with underway:
        try:
            view = _remembered_view(key)
            if view is None:
                with model_read.rules_only():
                    extraction = extract(
                        body, filename=label, cache=_ReadOnlyCache(_cache.directory)
                    )
                dossier = extract_dossier(_printed_text(body))
                view = _ReaderView(
                    extraction=extraction,
                    fields=tuple(_fields_with_dossier(extraction, dossier)),
                    dossier=dossier,
                    visual_assets=extract_visual_assets(body),
                    suggestions=suggestions_to_json(suggest_categories(extraction)),
                )
                if extraction.succeeded:
                    _remember_view(key, view)
        finally:
            with _reader_views_lock:
                if _readings_underway.get(key) is underway:
                    del _readings_underway[key]
    return view


# The photo and signature crops make a reading tens of kilobytes. One far past that
# is not worth carrying in the page's row; it is held in memory like any other.
MAX_KEPT_READING_CHARS = 2_000_000


def _view_to_json(view: _ReaderView) -> dict[str, Any]:
    """A reader view as JSON, to keep with its page."""
    return {
        "extraction": extraction_to_json(view.extraction),
        "fields": list(view.fields),
        "dossier": view.dossier,
        "visual_assets": view.visual_assets,
        "suggestions": view.suggestions,
    }


def _view_from_json(kept: dict[str, Any]) -> _ReaderView:
    """A reader view kept by ``_view_to_json``."""
    return _ReaderView(
        extraction=extraction_from_json(kept["extraction"]),
        fields=tuple(kept["fields"]),
        dossier=kept["dossier"],
        visual_assets=kept["visual_assets"],
        suggestions=kept["suggestions"],
    )


def _held_view(store: Store, nomination_id: str, held: EvidenceFile) -> _ReaderView:
    """A held page's reader view: from this process, from the page's row, or read now.

    Before 28 October 2026 a held page was read again on its first open after every
    server start, and a development server restarts on every saved file: a reviewer
    waited 1-5 s for a PDF and 25 s for a scan. A reading made now is kept in the
    page's row, so a page is read once per set of reading rules.

    Only a reading that succeeded is kept, as only one that succeeded is held in
    memory: the next open tries a failed one again. A failure is still marked as
    tried under these rules, so a scan nothing can read is not read again in the
    background on every start (``read_ahead_held``). What is kept is this server's
    reading of the page's own bytes, never a reading that came through a browser,
    and it is deleted with the page (``Store.purge_evidence``).
    """
    key = content_hash(held.body)
    version = reading_version()
    kept = store.kept_reading(nomination_id, held.document_id, version)
    if kept:
        view = _remembered_view(key)
        if view is not None:
            return view
        try:
            view = _view_from_json(json.loads(kept))
        except (ValueError, KeyError, TypeError) as error:
            # Written by another build, or damaged. The page is read again below.
            logger.warning(
                "The kept reading of page %s was not usable: %s",
                held.document_id,
                type(error).__name__,
            )
        else:
            _remember_view(key, view)
            return view

    view = _reader_view(held.body, held.label)
    text = ""
    if view.extraction.succeeded:
        try:
            text = json.dumps(_view_to_json(view), ensure_ascii=False)
        except (TypeError, ValueError) as error:
            logger.warning(
                "The reading of page %s could not be kept: %s",
                held.document_id,
                type(error).__name__,
            )
        if len(text) > MAX_KEPT_READING_CHARS:
            text = ""
    store.keep_reading(nomination_id, held.document_id, version, text)
    return view


# Reading ahead. A nomination's pages are read in the background as soon as it is
# sent, and at start for any page with no reading kept under the current rules, so a
# reviewer's first open finds the reading already kept. One thread, one page at a
# time: OCR is CPU that uploads want too. A daemon, so a server stopping or
# reloading never waits for a page it was only reading ahead.
READ_AHEAD_ENV = "PORTAL_READ_AHEAD"
_read_ahead_queue: queue.Queue[tuple[Store, str]] = queue.Queue()
_read_ahead_waiting: set[str] = set()
_read_ahead_lock = threading.Lock()
_read_ahead_threads: list[threading.Thread] = []


def read_ahead_enabled() -> bool:
    """On unless PORTAL_READ_AHEAD is set to 0."""
    return os.environ.get(READ_AHEAD_ENV, "").strip().lower() not in {"0", "false", "no", "off"}


def _read_ahead_worker() -> None:
    """Read each queued nomination's pages and keep each reading with its page."""
    while True:
        store, nomination_id = _read_ahead_queue.get()
        with _read_ahead_lock:
            _read_ahead_waiting.discard(nomination_id)
        try:
            for item in store.list_evidence(nomination_id):
                held = store.read_evidence(nomination_id, item.document_id)
                if held is None:
                    continue
                try:
                    _held_view(store, nomination_id, held)
                except Exception as error:  # noqa: BLE001 - one page never stops the rest
                    logger.warning(
                        "Page %s of %s could not be read ahead: %s",
                        item.document_id,
                        nomination_id,
                        type(error).__name__,
                    )
        except Exception as error:  # noqa: BLE001 - reading ahead never takes the server down
            logger.warning(
                "Pages of %s could not be read ahead: %s", nomination_id, type(error).__name__
            )
        finally:
            _read_ahead_queue.task_done()


def read_ahead(store: Store, nomination_ids: list[str]) -> None:
    """Queue nominations whose pages should be read before anyone opens them."""
    if not read_ahead_enabled() or not nomination_ids:
        return
    with _read_ahead_lock:
        if not any(thread.is_alive() for thread in _read_ahead_threads):
            worker = threading.Thread(target=_read_ahead_worker, name="read-ahead", daemon=True)
            worker.start()
            _read_ahead_threads[:] = [worker]
        for nomination_id in nomination_ids:
            if nomination_id not in _read_ahead_waiting:
                _read_ahead_waiting.add(nomination_id)
                _read_ahead_queue.put((store, nomination_id))


def read_ahead_held(store: Store) -> int:
    """Queue every nomination holding a page with no current reading. Returns how many."""
    if not read_ahead_enabled():
        return 0
    waiting = store.nominations_needing_readings(reading_version())
    read_ahead(store, waiting)
    return len(waiting)

# What /api/research/{document_id} needs to work a finding out again once a lookup
# on this laptop has finished: the reading and the page text, held in memory per
# student and file. Never written anywhere - a restart forgets it, and the portal
# then keeps the finding it already has.
MAX_HELD_READINGS = 256


@dataclass(frozen=True)
class _HeldReading:
    """One uploaded file's reading, kept so its finding can be worked out again."""

    extraction: Extraction
    text: str
    signed_issuer: str
    signed_course: str


_held_readings: OrderedDict[tuple[str, str], _HeldReading] = OrderedDict()
_held_readings_lock = threading.Lock()


def _hold_reading(subject_id: str, reading: _HeldReading) -> None:
    """Keep one reading for its student, dropping the oldest past the cap."""
    key = (subject_id, reading.extraction.document_id)
    with _held_readings_lock:
        _held_readings[key] = reading
        _held_readings.move_to_end(key)
        while len(_held_readings) > MAX_HELD_READINGS:
            _held_readings.popitem(last=False)


def _find_out(subject_id: str, reading: _HeldReading, paid: Fee | None = None) -> Finding | None:
    """The research engine's finding for one reading, or None if it could not run.

    None rather than an error: a student who uploaded a certificate must never see
    an upload fail because the research layer did. The plain ranking still arrives.
    """
    try:
        return research_document(
            reading.extraction,
            reading.text,
            standing=identity.example_standing_for(subject_id),
            signed_issuer=reading.signed_issuer,
            signed_course=reading.signed_course,
            # Taken out of anything the engine searches for or keeps, whatever a
            # layout pattern happened to read into a credential's title.
            names=(identity.example_for(subject_id).full_name,),
            paid=paid,
        )
    except Exception as error:  # noqa: BLE001 - any failure degrades to the plain ranking
        logger.warning("Research could not run on %s: %s", reading.extraction.document_id, error)
        return None


CONFIRMATION_REQUIRED = (
    "Every action that moves a nomination needs an explicit confirmation. "
    "Send confirm=true once the person has actually chosen it."
)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


SESSION_NOTE = (
    "This signs you in to this portal only; it is not a University login. Your "
    "password for it is stored only in a form nobody can read back, and it is never "
    "sent to any University system."
)


def _session_payload(session: Session) -> dict[str, Any]:
    """Who a session belongs to, as every sign-in route and the session read report it."""
    account = get_accounts().by_subject(session.subject_id, session.role)
    example = identity.example_for(session.subject_id)
    if (
        account is not None
        and session.role is Role.STUDENT
        and not example.registration_number
        and REGISTRATION_NUMBER_SHAPE.fullmatch(account.login_id)
    ):
        # A student's login ID is the registration number they created the account
        # with, so the form opens with it rather than empty. Their own words, not a
        # University record (design rules §2, rule 4), and still editable.
        example = replace(example, registration_number=account.login_id)
    if (
        account is not None
        and session.role is Role.STUDENT
        and not example.full_name
        and account.display_name
    ):
        # The full name they gave for the account, checked when they gave it.
        example = replace(example, full_name=account.display_name)
    return {
        "role": session.role.value,
        "role_label": ROLE_LABELS[session.role],
        "subject_id": session.subject_id,
        "category": session.category.value if session.category else None,
        "category_label": CATEGORY_LABELS[session.category] if session.category else None,
        # The person behind the handle, from the account the Internal Team issued.
        # Null for a session opened through the developer door with a handle no
        # account holds.
        "account": (
            {"login_id": account.login_id, **account.card()} if account is not None else None
        ),
        # An example record for this handle, so the demonstration does not open on
        # somebody typing their own name. It is a fixture in this repository and
        # the portal says so; nothing here was read from any University system
        # (design rules §2, rules 4 and 5).
        "example_identity": example.to_json(),
        # The standing that goes with it - CGPA, attendance, term. Held apart
        # from the identity because that record carries no history, and sent
        # empty for any handle without a fixture.
        # A student without one opens on the default standing instead, to edit
        # (src/workflow/identity.py, DEFAULT_STANDING).
        "example_standing": (
            identity.starting_standing_for(session.subject_id)
            if session.role is Role.STUDENT
            else identity.example_standing_for(session.subject_id)
        ),
    }


def _open_desk(account: Account, client: str) -> dict[str, Any]:
    """Open the one live session an account may hold, and report who it belongs to.

    Exclusive: any other session this account holds ends in the same write, and its
    window is told it was signed in somewhere else (src/workflow/store.py).
    """
    session = get_store().open_session(
        account.role, account.subject_id, account.category, exclusive=True
    )
    logger.info("Signed in: %s as %s.", account.subject_id, account.role.value)
    if account.role is not Role.STUDENT:
        # Staff sign-ins are rare and each one opens a desk that decides; the
        # Internal Team can see who opened which, from where.
        security_log.record(
            "staff_signed_in",
            severity=security_log.INFO,
            client=client,
            subject=f"{account.role.value}:{account.subject_id}",
            detail=f"{account.login_id} signed in as {account.role.value}",
        )
    return {"token": session.token, **_session_payload(session), "note": SESSION_NOTE}


def _locked(error: LockedOut, client: str) -> HTTPException:
    """A 429 for an attempt a lock refused before anything was compared."""
    security_log.record(
        "sign_in_while_locked",
        severity=security_log.INFO,
        client=client,
        detail="an attempt refused by a lock, before any password or code was compared",
    )
    return HTTPException(
        status_code=429,
        detail=str(error),
        headers={"Retry-After": str(_seconds_until(error.until))},
    )


def _rule_broken(error: AccountValidationError) -> HTTPException:
    """A 422 naming the field, so the form can put the message beside it."""
    return HTTPException(
        status_code=422, detail={"field": error.field, "message": str(error)}
    )


@router.post("/api/login", status_code=status.HTTP_201_CREATED)
def log_in(request: LoginRequest, http: Request) -> dict[str, Any]:
    """Sign in with a login ID and password, to whichever desk the account holds.

    Nobody chooses a desk (15 October 2026): the desk - and for a Category Incharge,
    the one category held - comes from the account, and the page opens it. Five
    wrong tries from one device lock that device out of that login ID for fifteen
    minutes, many devices guessing one ID lock it everywhere, and an unknown ID gets
    the same answers as a real one (src/workflow/accounts.py). Signing in ends the
    account's other session.
    """
    client = client_address(http.scope)
    try:
        account = get_accounts().authenticate(
            request.login_id, request.password, client=client
        )
    except LockedOut as error:
        raise _locked(error, client) from None
    except SignInRefused as error:
        logger.info("A sign-in was refused.")
        raise HTTPException(status_code=401, detail=str(error)) from None
    return _open_desk(account, client)


@router.post("/api/accounts/register", status_code=status.HTTP_201_CREATED)
def register_student(request: RegisterRequest, http: Request) -> dict[str, Any]:
    """A student creates their own account, and is signed in to it.

    A student's 8-digit registration number only, so no staff number or ID can be
    claimed this way; every other desk's account is made by the Internal Team. One
    address may create only so many accounts an hour, and each one is in the
    security log.
    """
    client = client_address(http.scope)
    try:
        account = get_accounts().register_student(
            request.login_id, request.password, client=client, full_name=request.full_name
        )
    except AccountValidationError as error:
        raise _rule_broken(error) from None
    except AccountExists as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    except LockedOut as error:
        raise _locked(error, client) from None
    return _open_desk(account, client)


@router.post("/api/account/name")
def name_own_account(session: StudentSession, request: NameRequest) -> dict[str, Any]:
    """A student gives their full name, on an account made before it was asked for.

    The portal reaches nothing for such an account until this is done (5 October
    2026, "fake names not allowed"): the name is checked as at registration, and it
    becomes the name on their nominations, compared with every certificate's.
    """
    try:
        get_accounts().name_student(session.subject_id, request.full_name)
    except AccountValidationError as error:
        raise _rule_broken(error) from None
    except AccountNotFound:
        raise HTTPException(
            status_code=404, detail="No student account holds this session."
        ) from None
    return _session_payload(session)


@router.post("/api/accounts/activate", status_code=status.HTTP_201_CREATED)
def activate_account(request: ActivateRequest, http: Request) -> dict[str, Any]:
    """Choose a password with a one-time setup code, and be signed in.

    How a staff account made by the Internal Team is first opened, and how anybody's
    forgotten password is replaced. The code works once. The new password is checked
    against the rules before anything is counted; the code's shape is checked before
    it is compared, so a password typed into the code box is never hashed or kept.
    """
    client = client_address(http.scope)
    try:
        account = get_accounts().activate(
            request.login_id, request.setup_code, request.password, client=client
        )
    except AccountValidationError as error:
        raise _rule_broken(error) from None
    except NotAnAccessCode as error:
        raise HTTPException(
            status_code=422, detail={"field": "setup_code", "message": str(error)}
        ) from None
    except LockedOut as error:
        raise _locked(error, client) from None
    except SignInRefused as error:
        logger.info("A setup code was refused.")
        raise HTTPException(status_code=401, detail=str(error)) from None
    return _open_desk(account, client)


def _seconds_until(stamp: str) -> int:
    """Whole seconds from now until an ISO timestamp, at least one."""
    from datetime import UTC, datetime

    try:
        remaining = datetime.fromisoformat(stamp) - datetime.now(UTC)
    except ValueError:
        return 60
    return max(1, int(remaining.total_seconds()) + 1)


@router.post("/api/session", status_code=status.HTTP_201_CREATED)
def open_session(request: SessionRequest) -> dict[str, Any]:
    """The developer door: a session for a role and a handle, with no code.

    Served only when PORTAL_OPEN_SIGN_IN is set - the test suite and local
    debugging, where a fixture needs "a Committee session" without an account for
    every handle. Everywhere else it refuses, and signing in means POST /api/login.

    A Category Incharge names the category they are holding here, and it is fixed
    for the life of the token. Holding a different one means signing in again,
    which keeps the scope of a session a fact established at the door rather than
    something a later request can argue its way out of.
    """
    if not open_sign_in_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Open sign-in is switched off on this server. Sign in at POST "
                "/api/login with a login ID and password."
            ),
        )
    try:
        session = get_store().open_session(
            request.role, request.subject_id, request.category
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"token": session.token, **_session_payload(session), "note": SESSION_NOTE}


@router.get("/api/session")
def read_session(session: CurrentSession) -> dict[str, Any]:
    """Who the caller is signed in as, and for a Category Incharge, what they hold."""
    return _session_payload(session)


@router.delete("/api/session", status_code=status.HTTP_204_NO_CONTENT)
def close_session(session: CurrentSession) -> None:
    """End the session."""
    get_store().close_session(session.token)

# ---------------------------------------------------------------------------
# The decision sheet a Category Incharge hands on
# ---------------------------------------------------------------------------


@router.get("/api/decisions.xlsx")
def download_decisions(
    session: Annotated[Session, Depends(require(Role.INCHARGE))],
) -> Response:
    """Every settled nomination in the category this Incharge holds, as a workbook.

    An approval is not the end of the work: the Examination department updates a
    grade, the Attendance department applies an attendance benefit, and neither
    reads this portal. This is the handover, and it is a record of decisions
    people already made - producing it moves nothing and decides nothing
    (design rules §2, rule 1).

    Scoped to the held category by going through the same visibility rule the
    queue uses, so the file cannot hold a row the screen would not show.
    """
    if session.category is None:  # pragma: no cover - open_session forbids it
        raise HTTPException(
            status_code=409,
            detail="This session holds no category, so there is no sheet to build.",
        )

    rows = decision_rows(get_store(), session.category)
    body = to_xlsx(rows, session.category)
    logger.info(
        "Built a decision sheet for %s: %d settled nominations.",
        session.category.value,
        len(rows),
    )
    return Response(
        content=body,
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": (
                f'attachment; filename="{filename_for(session.category)}"'
            ),
            # The count is on the response so the screen can say what it just
            # handed over without parsing the workbook back.
            "X-Decision-Count": str(len(rows)),
        },
    )



# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------



# How many uploads are parsed, decoded and read at once. Each one is CPU work - PDF
# parsing, OCR, QR decoding, image extraction - and a server asked to do fifty at
# once does all fifty slowly. Past this, an upload waits for a slot, and one that
# waits too long is told the server is busy rather than holding a thread forever.
UPLOAD_SLOTS = 4
UPLOAD_WAIT_SECONDS = 60
_upload_slots = threading.BoundedSemaphore(UPLOAD_SLOTS)
# How often an upload waiting for a slot looks again. It waits on the event loop,
# holding nothing, rather than inside a worker thread (see _heavy).
SLOT_POLL_SECONDS = 0.1

BUSY = "The server is reading several files at once. Try this one again in a minute."


async def _heavy(work):
    """Run blocking work in a worker thread, inside one of the upload slots.

    Off the event loop, so a slow PDF delays only the person who sent it: before,
    the parsing ran on the loop itself and every other request - every reviewer's
    queue poll - waited for it.

    The wait for a slot happens here, before any thread is taken. Until 25 October
    2026 a waiting upload sat inside one of the server's forty worker threads, so
    forty uploads queued behind four slots left no thread for anybody's sign-in,
    queue poll or page load - a health check took 24 s with five hundred students
    uploading at once.
    """
    deadline = monotonic() + UPLOAD_WAIT_SECONDS
    while not _upload_slots.acquire(blocking=False):
        if monotonic() >= deadline:
            raise HTTPException(status_code=503, detail=BUSY, headers={"Retry-After": "30"})
        await anyio.sleep(SLOT_POLL_SECONDS)

    started = False

    def slotted():
        nonlocal started
        started = True
        try:
            return work()
        finally:
            _upload_slots.release()

    try:
        return await run_in_threadpool(slotted)
    except BaseException:
        if not started:
            # Cancelled before a worker thread took it up, so the slot is still ours.
            _upload_slots.release()
        raise


def _printed_text(data: bytes) -> str:
    """The document's text layer, used only to find the link printed on the page.

    Best effort by design. A scan carries no text layer and returns nothing, which
    costs the reviewer the printed-link check and nothing else - the issuer's own
    address is still built from the identifier. Never raises: a provenance card is
    an aid, and failing to render one must not fail the upload behind it.
    """
    # A photograph has no text layer. Handed to the PDF reader it only logs "No /Root
    # object!", on every open of the nomination that holds it.
    if not data.startswith(MAGIC_BYTES["pdf"]):
        return ""
    try:
        text, _ = read_pdf_text(data)
    except Exception:  # noqa: BLE001 - any read failure just means no printed link
        return ""
    return text


def _accepts_badge_link(
    extraction: Extraction,
    provenance: DocumentVerification,
    text: str = "",
) -> bool:
    """True when a student could meaningfully supply a digital badge or share link.

    Offered for online certificates and digital credentials (e.g. MOOC certificates,
    Credly badges, Oracle CertView, Microsoft Learn), but never for administrative
    or examination documents like GATE application forms, admit cards, undertakings,
    score cards, bank statements, or tax returns.
    """
    non_badge_types = {
        DocumentType.ADMIT_CARD,
        DocumentType.APPLICATION_FORM,
        DocumentType.UNDERTAKING,
        DocumentType.SCORE_CARD,
        DocumentType.BANK_STATEMENT,
        DocumentType.INCOME_TAX_RETURN,
        DocumentType.GEOTAGGED_PHOTO,
        DocumentType.INTERNSHIP_OFFER_LETTER,
        DocumentType.INTERNSHIP_COMPLETION,
        DocumentType.NGO_CERTIFICATE,
        DocumentType.PUBLICATION,
        DocumentType.PATENT,
        DocumentType.PAYMENT_RECEIPT,
    }
    if extraction.document_type in non_badge_types:
        return False
    if extraction.document_type is DocumentType.MOOC_CERTIFICATE:
        return True
    if provenance.link is not None and provenance.link.source.value == "given":
        return True
    if provenance.issuer_name and provenance.tier.is_source_backed:
        return True
    # For unrecognised documents, check if it looks like an exam or administrative doc
    lowered = (
        text
        + " "
        + (extraction.value("course_title") or "")
        + " "
        + (extraction.value("organization") or "")
    ).lower()
    exam_markers = (
        "admit card",
        "hall ticket",
        "application form",
        "confirmation page",
        "gate 20",
        "graduate aptitude test",
        "examination form",
        "roll number",
        "registration number",
    )
    if any(marker in lowered for marker in exam_markers):
        return False
    cert_hints = (
        "certificate",
        "certification",
        "credential",
        "badge",
        "licensed",
        "completion",
    )
    return any(hint in lowered for hint in cert_hints)


@router.post("/api/extract")
async def extract_document(
    session: StudentSession,
    file: Annotated[UploadFile, File()],
    background: BackgroundTasks,
    link: Annotated[str, Form(max_length=MAX_GIVEN_LINK_CHARS)] = "",
    verify: Annotated[bool, Form()] = False,
) -> dict[str, Any]:
    """Read one uploaded file through the Stage A cascade.

    The file is validated by signature inside ``extract`` before anything parses
    it, so an extension is never trusted (design rules §5). Most files never
    reach a model at all: a PDF with a text layer, and a scan local OCR can read,
    are handled on this machine for nothing.

    A failed read is a 200 carrying flags, not an error. "This scan needs a human"
    is an outcome the interface has to render, not an exception to swallow.

    ``link`` is a badge or share link the student gives for a certificate that
    carries none - sent again with the same file once the card has asked for it. It
    is opened only on the issuer's own domains, and only when shaped like one
    certificate's page there (src/verification/verify.py).

    ``verify`` is the Verify button: a certificate naming a verification site nothing
    knows yet is checked there before the answer comes back, rather than in the
    background (src/discovery/use.py).
    """
    data = await file.read()
    return await _read_upload(session, data, file.filename or "", link, background, verify)


async def _read_upload(
    session: Session,
    data: bytes,
    filename: str,
    link: str,
    background: BackgroundTasks,
    verify: bool = False,
) -> dict[str, Any]:
    """One file read through Stage A and every verification route, sealed for this student.

    Shared by /api/extract and by a link given for a page a draft already holds, so a
    reading is made the same way whichever door the file came in by.

    Every browser the reading starts is counted as this student's: the browsers are
    few, and one account sending files in a loop takes its turn for them with
    everybody else instead of keeping them all (src/browser_slots.py).
    """
    with on_behalf_of(session.subject_id):
        return await _read_one_file(session, data, filename, link, background, verify)


async def _read_one_file(
    session: Session,
    data: bytes,
    filename: str,
    link: str,
    background: BackgroundTasks,
    verify: bool,
) -> dict[str, Any]:
    """The reading itself: the file parsed and read, then each verification route in turn."""
    given = (link.strip(),) if link.strip() else ()

    def read_the_page() -> tuple[Extraction, str, Any, DocumentVerification, tuple[str, str]]:
        """Everything about the file that needs no browser: parse, read, decode, ask."""
        extraction = extract(data, filename=filename, cache=_cache)
        text = _printed_text(data)
        kind = validate_upload(data, filename).detected_kind
        # The addresses the page offers: printed in its text, and hidden behind its
        # clickable links, which credential platforms often use instead of printing one.
        addresses = "\n".join([text, *read_link_annotations(data, kind)])
        # An address the issuer printed on the certificate as a QR code. For the
        # thirteen issuers that publish a search form rather than a per-record URL,
        # this is the only per-record address that exists - and it came from them,
        # not from us guessing one. Checked against their registered domains before
        # it is used for anything. The same rendering also yields each code's raw
        # bytes, for issuers that print a signed record rather than an address.
        found = read_qr_codes(data, kind)
        checked = check_issuer(
            verify_extraction(extraction, addresses, qr_urls=found.urls, given_urls=given)
        )
        # Where the certificate itself says it is verified - its QR code, or an
        # address printed as text - for a site the registry does not know.
        return extraction, text, found, checked, document_portal(addresses, found.urls)

    extraction, text, found, checked, (portal, portal_source) = await _heavy(read_the_page)
    codes, payloads = found.urls, found.payloads
    # Five stages, each doing what the one before it cannot. `verify_extraction`
    # decides offline what is checkable and builds the address - or takes the one in
    # the QR code. `check_issuer` asks the issuers that publish a per-record URL and
    # reads the status line. `capture_issuer_page` opens that record page in a
    # browser, reads it for the holder's name, and keeps a picture of it for the
    # committee. `route_check` reads, with a plain fetch, any page the browser did
    # not, and takes the routes that are not a fetch at all, such as Oracle's
    # credential arriving by mail. `check_signed_credential` checks a record the
    # issuer signed into the QR code itself, offline, against the key the issuer
    # publishes. Each is gated separately and each returns its input untouched when
    # its gate is off.
    store = get_store()
    earlier = (
        store.staged_capture(session.subject_id, extraction.document_id)
        if capture_enabled()
        else None
    )
    checked = await capture_issuer_page(checked, extraction, earlier=earlier)
    if checked.capture is not None and checked.capture is not earlier:
        # Held server-side against this student and this file, never handed to the
        # browser to carry: the reviewer's copy is made from this row when the file
        # is attached to a nomination.
        store.stage_capture(session.subject_id, extraction.document_id, checked.capture)
    signed = read_signed_record(payloads) if payloads else None
    # A plain fetch of the issuer's page, and a mailbox read for Oracle: blocking
    # network calls, so they run beside the event loop rather than on it.
    provenance = await run_in_threadpool(
        lambda: check_signed_credential(
            route_check(checked, extraction),
            extraction,
            payloads,
            record=signed,
        )
    )
    # Infosys Springboard's page verifies only through a camera, so once the signature
    # above has checked, its own scanner is shown this certificate's QR code and a
    # picture of its answer is kept (src/verification/scanned_page.py). Off unless
    # VERIFICATION_BROWSER_CHECK is on.
    provenance = await capture_scanned_record(
        provenance, extraction, payloads, signed, earlier=earlier
    )
    # Simplilearn's certificates are Accredible credentials behind a JavaScript page,
    # so they are rendered and checked with controls first (src/verification/simplilearn.py).
    # Off unless VERIFICATION_BROWSER_CHECK is on.
    provenance = await check_simplilearn(provenance, extraction)
    # An issuer the registry does not know may still have a verification method the
    # discovery agent found and the Internal Team approved. And where it has none,
    # the agent can go and look - after this response, so the student waits for none
    # of it, and at most once a week per issuer. Both are off unless switched on.
    # The certificate's QR code as read, for a portal that checks it through its own
    # scanner rather than by its number.
    record = payloads[0] if payloads else b""
    provenance = await check_with_approved_recipe(
        provenance, extraction, portal=portal, qr_payload=record
    )
    # A run started at upload has since kept its picture of the issuer's answer.
    provenance = with_discovered_picture(provenance, extraction, earlier)
    ran_now = False
    if verify and verify_can_discover(provenance, extraction, portal):
        provenance = await verify_by_discovery(
            provenance,
            extraction,
            portal=portal,
            source=portal_source,
            student_id=session.subject_id,
            qr_payload=record,
        )
        ran_now = True
    if provenance.capture is not None and provenance.capture is not earlier:
        store.stage_capture(session.subject_id, extraction.document_id, provenance.capture)
    # A barcode no issuer lets anyone look up - GATE's Code 39 of the enrollment ID -
    # can still say whether the document agrees with itself: its text is compared with
    # what the page prints, and a difference is left for a person
    # (src/verification/barcodes.py). Never a verdict, never a tier.
    provenance = compare_barcodes(provenance, extraction, found.barcodes, text)
    if not ran_now and should_discover(provenance, extraction, portal):
        background.add_task(
            discover_in_background,
            issuer_for(extraction, portal),
            extraction.value("verification_id") or "",
            extraction.value("holder_name") or "",
            codes[0] if codes else None,
            session.subject_id,
            extraction.document_id,
            portal if portal_source == "printed" else None,
            record or None,
        )
    signature_checked = signed is not None and signed.outcome is SignatureOutcome.CHECKS
    held = _HeldReading(
        extraction=extraction,
        text=text,
        signed_issuer=signed.issuer.name if signature_checked and signed.issuer else "",
        signed_course=signed.course if signature_checked else "",
    )
    _hold_reading(session.subject_id, held)

    def read_what_it_is() -> tuple[Finding | None, Any, dict[str, Any], list, dict]:
        """The research finding, the ranking, the form details and the pictures."""
        finding = _find_out(session.subject_id, held)
        suggested = (
            finding.ranking if finding is not None else suggest_categories(extraction, text)
        )
        dossier = extract_dossier(text)
        return (
            finding,
            suggested,
            dossier,
            _fields_with_dossier(extraction, dossier),
            extract_visual_assets(data),
        )

    finding, suggested, dossier, all_fields, visual_assets = await _heavy(read_what_it_is)

    reading = {
        "document_id": extraction.document_id,
        "source_label": extraction.source_label,
        "route": extraction.route.value,
        "document_type": extraction.document_type.value,
        # Which checklist requirements this file can satisfy. Served rather than
        # derived in the browser: the portal used to uppercase the document type
        # and hope it matched a checklist code, which it mostly did not -
        # "mooc_certificate" became "MOOC_CERTIFICATE" and the requirement it
        # answers is called ACHIEVEMENT_CERTIFICATE, so a read certificate moved
        # the packet meter by nothing. The mapping has one home, and this is it.
        "checklist_codes": sorted(
            DOCUMENT_TYPE_TO_CHECKLIST_CODES.get(extraction.document_type, set())
        ),
        "fields": all_fields,
        "visual_assets": visual_assets,
        "dossier": dossier,
        "flags": to_json(list(extraction.flags)),
        "tokens_used": extraction.tokens_used,
        "usable": extraction.succeeded,
        "needs_review": len(extraction.fields_needing_review),
        "verification": verification_to_json(
            provenance,
            accepts_link=capture_enabled()
            and _accepts_badge_link(extraction, provenance, text=text)
            and provenance.capture is None
            and provenance.outcome is not CheckOutcome.CONFIRMED,
        ),
        "suggested_categories": suggestions_to_json(suggested),
        # What the document is, what the credential on it is worth and the category
        # the form should open in - Deep Document Intelligence (src/research). A
        # finding whose lookup is still running says "researching", and the portal
        # asks /api/research/{document_id} again until it is not.
        "research": research_to_json(finding) if finding is not None else None,
        # The course, issuer and date the issuer signed into this page's QR code -
        # served only when that signature checked. Kept out of `fields` on purpose:
        # Stage A did not read these off the page, and a schema that carried them
        # would let every reader downstream mistake them for something it did
        # (design rules §5). Their one consumer is the claim drafter, which the
        # portal calls with them; Infosys Springboard's certificate prints no
        # issuer name and no course code at all, so without these the drafter has
        # a holder's name and nothing else to name the achievement with.
        "signed_record": (
            {
                "issuer": signed.issuer.name if signed.issuer else "",
                "course": signed.course,
                "issued_on": signed.issued_on,
            }
            if signed is not None and signed.outcome is SignatureOutcome.CHECKS
            else None
        ),
        "note": (
            "Values are read from the document as printed. Nothing here judges "
            "whether the document is genuine, and nothing here decides anything."
        ),
    }
    # The browser holds this reading and sends it back inside the draft. Sealed for
    # this student, so the fields and the issuer's answer a reviewer reads are the
    # ones this server produced (src/api/integrity.py).
    return integrity.seal_reading(jsonable_encoder(reading), session.subject_id)


@router.get("/api/research/{document_id}")
def research_again(
    session: StudentSession, document_id: str, receipt: str | None = None
) -> dict[str, Any]:
    """The finding for a file this student uploaded, worked out again now.

    Asked by the portal while a lookup on this laptop is running: once the lookup
    has learned what the credential is and what it costs, the same reading ranks
    differently and the form can move to the category that now fits. Scoped to the
    student who uploaded the file - another student's document id finds nothing.

    ``receipt`` names a payment receipt the same student uploaded. The amount is
    read here off that receipt's own page, never taken from the request, and
    becomes the certificate's fee where nothing else knows one.
    """
    with _held_readings_lock:
        held = _held_readings.get((session.subject_id, document_id))
        paid_by = _held_readings.get((session.subject_id, receipt)) if receipt else None
    if held is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="That file is not held for this session. Upload it again to research it.",
        )
    paid = None
    if receipt:
        if paid_by is None or paid_by.extraction.document_type is not DocumentType.PAYMENT_RECEIPT:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="That receipt is not held for this session. Upload it again.",
            )
        paid = amount_paid(paid_by.text, load_catalogue().usd_to_inr)
        if paid is None:
            raise HTTPException(
                status_code=422,
                detail="The amount paid could not be read off that receipt.",
            )
    finding = _find_out(session.subject_id, held, paid=paid)
    if finding is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Research could not run just now. The ranking from the upload still stands.",
        )
    return {
        "research": research_to_json(finding),
        "suggested_categories": suggestions_to_json(finding.ranking),
    }


PHOTO_MAX_EDGE = 320
PHOTO_PREFIX = "data:image/jpeg;base64,"
# A 320px JPEG at quality 82 is 20-40 KB. Anything far past that did not come out
# of _reencoded_photo.
MAX_PHOTO_BYTES = 200_000

NOT_OUR_PHOTO = (
    "The photograph has to be one uploaded through this portal. Upload it again "
    "with the photo button."
)


def _reencoded_photo(data: bytes) -> bytes:
    """``data`` decoded and saved again as a small JPEG, with no metadata of any kind.

    Raises whatever Pillow raises for a file it cannot read.
    """
    from io import BytesIO

    from PIL import Image

    # Defence in depth behind the header check in ``validate_upload``. Pillow's
    # own default is a warning, not a refusal, until twice this figure; setting
    # it to the same ceiling makes an oversized image raise here rather than
    # allocate.
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

    image = open_image(data)
    image = image.convert("RGB")
    image.thumbnail((PHOTO_MAX_EDGE, PHOTO_MAX_EDGE))
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=82, optimize=True)
    return buffer.getvalue()


def _clean_photo(value: str) -> str:
    """The stated photograph, re-encoded on this side, or a 422.

    The identity's photo is a field the browser sends, and a reviewer's screen
    draws it as an image. Without this it could be any address at all - a picture
    on someone else's server, which would tell that server every time a reviewer
    opened the nomination - or bytes that are not a picture. So only a JPEG data
    URI is accepted, and it is decoded and saved again here whatever it contains.
    """
    import binascii

    if not value:
        return ""
    if not value.startswith(PHOTO_PREFIX):
        raise HTTPException(status_code=422, detail=NOT_OUR_PHOTO)
    try:
        raw = base64.b64decode(value[len(PHOTO_PREFIX):], validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail=NOT_OUR_PHOTO) from None
    if len(raw) > MAX_PHOTO_BYTES or validate_upload(raw).detected_kind != "jpg":
        raise HTTPException(status_code=422, detail=NOT_OUR_PHOTO)
    try:
        jpeg = _reencoded_photo(raw)
    except Exception:  # noqa: BLE001 - any decoder failure is a photo we refuse
        raise HTTPException(status_code=422, detail=NOT_OUR_PHOTO) from None
    return PHOTO_PREFIX + base64.standard_b64encode(jpeg).decode("ascii")


@router.post("/api/photo")
async def upload_photo(
    session: StudentSession,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Accept a photograph and return it as a small JPEG data URI.

    Re-encoding is not only a size measure. A photograph taken on a phone carries
    EXIF, and EXIF routinely carries GPS coordinates - so uploading a selfie to
    identify yourself would otherwise also upload where you were standing.
    Decoding and re-saving drops every EXIF field, and this is the only path by
    which a photograph enters the system.

    The file is validated by signature first, so a renamed executable is refused
    before any decoder touches it (design rules §5).
    """
    data = await file.read()
    verdict = validate_upload(data, file.filename or "")
    if not verdict.accepted:
        raise HTTPException(status_code=400, detail=verdict.reason)
    if verdict.detected_kind not in {"jpg", "png"}:
        raise HTTPException(
            status_code=400, detail="A photograph has to be a JPG or a PNG."
        )

    try:
        jpeg = await _heavy(lambda: _reencoded_photo(data))
    except HTTPException:
        raise
    except Exception as error:  # a decoder failure is a bad file, not a crash
        logger.warning("Photograph could not be read: %s", error)
        raise HTTPException(
            status_code=400, detail="That image could not be read."
        ) from error

    encoded = base64.standard_b64encode(jpeg).decode("ascii")
    return {
        "photo": f"{PHOTO_PREFIX}{encoded}",
        "bytes": len(jpeg),
        "note": (
            "Reduced to a thumbnail and re-encoded, which removes EXIF - including "
            "any location the camera recorded. It is shown to the Standing "
            "Committee alongside this nomination and nowhere else."
        ),
    }


# ---------------------------------------------------------------------------
# Nominations
# ---------------------------------------------------------------------------


def _hold_json(record: Nomination, role: Role) -> dict[str, Any] | None:
    """A hold as both desks read it: what was asked, by when, and whether time is up."""
    if record.stage is not Stage.ON_HOLD or not record.hold_until:
        return None
    until = datetime.fromisoformat(record.hold_until)
    left = (until - datetime.now(UTC)).total_seconds() / 86_400
    hold: dict[str, Any] = {
        "until": record.hold_until,
        "until_label": deadline_label(record.hold_until),
        "ended": record.hold_has_ended(),
        "days_left": round(max(0.0, left), 1),
        "asked": record.reason,
    }
    # Whether the student's portal has told them this deadline passed, so the box
    # that says so opens once (``tell_hold_ended``). Sent to the student only:
    # whether a student has looked is nothing a reviewer decides on.
    if role is Role.STUDENT:
        hold["told"] = record.hold_told == record.hold_until
    return hold


def _moves(record: Nomination, role: Role) -> list[str]:
    """The moves this role may make now. A student's hold, once its time is up, has none."""
    moves = available_actions(role, record.stage)
    if role is Role.STUDENT and record.hold_has_ended():
        moves = [item for item in moves if item is not Action.SUBMIT]
    return [item.value for item in moves]


def _serialise(record: Nomination, role: Role) -> dict[str, Any]:
    """One nomination as the portal sees it, with the moves this role may make."""
    # A reviewer's list shows the CGPA the student stated beside the name, as the
    # Committee's own list in UMS does. It is the nomination's own figure, kept
    # beside the payload so a list reads no payload (store._glance); a student's
    # rows have no use for it and do not carry it.
    stated = (
        {"stated_cgpa": record.glance.get("cgpa")}
        if role in (Role.COMMITTEE, Role.INCHARGE)
        else {}
    )
    return {
        **stated,
        "id": record.id,
        "student_id": record.student_id,
        "stage": record.stage.value,
        "stage_label": STAGE_LABELS[record.stage],
        "category": record.category,
        "title": record.title,
        "reason": record.reason,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "available_actions": _moves(record, role),
        # While on hold: what the reviewer asked for and the deadline. Null otherwise.
        "hold": _hold_json(record, role),
        # Stated by the student, on the queue row as well as the detail, so a
        # reviewer can tell one nomination from another without opening each.
        "identity": record.identity.to_json(),
        # Which Head of Department has it and why, for a reviewer; where it is, for
        # the student - never who (src/routing/assign.py, summary_for).
        "routing": routing_summary(record, role),
        # What the Committee granted when it passed this on: the course and how much
        # of it, in its own words for the Incharge. Null until then.
        "granted": record.granted or None,
    }


# What a reviewer's queue row may show of the student: the name, the registration
# number and the programme (frontend/src/portals/Worklist.tsx). The email, the phone,
# the school and the photograph stay on the nomination itself, so one list call is not
# every queued student's contact details and face (security review, 25 November 2026).
# The keys stay, empty, so a row keeps the shape the browser's types describe.
QUEUE_ROW_WITHHELD = ("email", "phone", "photo", "school")


def _queue_row_identity(stated: dict[str, Any]) -> dict[str, Any]:
    """A reviewer's queue row: the student's identity without contact details or photo."""
    return {**stated, **{field: "" for field in QUEUE_ROW_WITHHELD}}


# The desks that are shown which person acted before them. A student's own portal
# keeps role labels only: nothing a student does turns on which member of a desk
# it was, and the reviewers' names are the reviewers' to be read by colleagues.
NAMED_FOR = frozenset({Role.COMMITTEE, Role.INCHARGE})


def _staff_cards(events: list[Event], viewer: Role) -> dict[tuple[Role, str], dict[str, Any]]:
    """Name cards for the staff who acted in ``events``, when ``viewer`` is a reviewer.

    Looked up at read time from the accounts. The event log itself keeps handles
    only, as it always has (design rules §5); a student actor is never looked up.
    """
    if viewer not in NAMED_FOR:
        return {}
    return get_accounts().cards_for((event.actor_role, event.actor_id) for event in events)


def _pass_summary(
    event: Event, cards: dict[tuple[Role, str], dict[str, Any]]
) -> dict[str, Any]:
    """One Standing Committee approval, as the Category Incharge reads it."""
    return {
        # Null when the handle has no account - a session opened through the
        # developer door - and the screen then says only "the Standing Committee".
        "person": cards.get((event.actor_role, event.actor_id)),
        "at": event.at.isoformat(timespec="seconds"),
        "note": event.reason,
    }


def _passed_by(
    events: list[Event], cards: dict[tuple[Role, str], dict[str, Any]]
) -> dict[str, Any] | None:
    """Who on the Standing Committee last passed this nomination on, and when.

    What the Category Incharge reads first. "Passed by the Head of Department" is
    what a signature on a paper file tells them today, and it lets them read the
    packet with that in mind. It grants nothing and settles nothing: the Incharge
    still makes and confirms their own decision (design rules §2, rules 1 and 6).
    """
    passes = [
        event
        for event in events
        if event.actor_role is Role.COMMITTEE and event.action is Action.APPROVE
    ]
    return _pass_summary(passes[-1], cards) if passes else None


def _named_checks(
    checks: dict[str, dict[str, str]], viewer: Role
) -> dict[str, dict[str, Any]]:
    """The check map with the confirming reviewer's name card added, for reviewers."""
    if viewer not in NAMED_FOR or not checks:
        return checks
    cards = get_accounts().cards_for(
        (Role(record["role"]), record["by"]) for record in checks.values()
    )
    return {
        code: {**record, "person": cards.get((Role(record["role"]), record["by"]))}
        for code, record in checks.items()
    }


@router.post("/api/claim/draft")
def draft_claim_text(_: StudentSession, request: ClaimDraftRequest) -> dict[str, Any]:
    """Suggest a title and description from what the uploaded documents say.

    Behind a student session because it can cost a model run on this machine.
    Nothing is stored: the answer fills two form fields, and what is submitted is
    whatever the student leaves in them (design rules §2, rule 3).
    """
    readings = [reading.to_domain() for reading in request.readings]
    return draft_to_json(draft_claim(request.category, readings))


@router.post("/api/note/polish")
def rewrite_note(session: StudentSession, request: NoteRewriteRequest) -> dict[str, Any]:
    """Rewrite one note into English so the student can check it.

    Behind a student session because it costs a model call, not because the text
    is sensitive. Nothing here is written or kept: the reply goes to the student,
    who accepts it or edits it, and only then does it travel with a draft
    (design rules §2, rule 3). The local model reads it on this machine.
    """
    return polished_to_json(polish_note(request.text))


def _confirmed_note(request: NominationRequest) -> tuple[str, str]:
    """The note rules a draft cannot be saved without, enforced on this side.

    Every nomination reaches a reviewer with a note, written in English, that the
    student has seen. The browser walks them through that; this is what makes it
    true whatever the browser did.

    The last check is the rewriter's own fact-survival test applied to the pair
    that actually arrived, which is what catches a note edited after it was
    confirmed: the confirmation was for the text that was shown, not for whatever
    replaced it.
    """
    original = request.student_note.strip()
    english = request.student_note_english.strip()

    if not original:
        raise HTTPException(
            status_code=422,
            detail="Add a note for the committee before saving this nomination.",
        )
    if not english or not request.note_confirmed:
        raise HTTPException(
            status_code=422,
            detail="Check the English version of your note and confirm it before saving.",
        )
    if survives(original, english):
        raise HTTPException(
            status_code=422,
            detail=(
                "Your note changed after it was confirmed. Check the English version "
                "again so the committee reads what you wrote."
            ),
        )
    # Points are an index over the English, so they may not assert anything the
    # English does not. A reviewer scans them first, and a summary carrying an
    # amount that appears nowhere in the note is the one thing they could act on
    # without ever seeing that it was invented.
    if ungrounded(tuple(request.student_note_claims), english):
        raise HTTPException(
            status_code=422,
            detail=(
                "The summary points say something your note does not. Check them "
                "again before saving."
            ),
        )
    return original, english


def _note_into(request: NominationRequest, original: str, english: str) -> dict[str, Any]:
    """The draft's payload with the confirmed note written into it.

    The reviewer's panel reads the note off the payload, so the confirmed English
    is put there rather than left in two places that could disagree. Addresses
    and times are lifted from the English because that is the text being scanned;
    the original travels alongside so a reviewer can always see what the student
    actually typed.
    """
    payload = dict(request.payload)
    reading = note_to_json(read_note(english))
    reading["original"] = original
    reading["was_rewritten"] = english != original
    reading["claims"] = list(request.student_note_claims)
    payload["note"] = reading
    return payload


def _reasons_into(
    payload: dict[str, Any], given: list[NotCheckedIn], kept: Any = None
) -> dict[str, Any]:
    """The payload with the student's reasons for pages the issuer's site did not check.

    Written from the request's own field, never taken from inside ``payload``: the
    payload passes through the browser and this part is checked here. ``kept`` is the
    reasons a draft already holds, for a send that adds to them.
    """
    try:
        reasons = not_checked.reasons_for(
            payload,
            [(item.document_id, item.reason, item.detail) for item in given],
            kept=kept,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    written = {key: value for key, value in payload.items() if key != not_checked.PAYLOAD_KEY}
    if reasons:
        written[not_checked.PAYLOAD_KEY] = reasons
    return written


# Where a saved draft keeps the claim's description. The reviewer's page reads it
# from here, and a reopened draft puts it back into the form.
DESCRIPTION_KEY = "description"


def _description_into(payload: dict[str, Any], description: str) -> dict[str, Any]:
    """The payload with the claim's description, as the student left it, written in.

    Written from the request's own field, never taken from inside ``payload``, the
    same as the note and the reasons: a value arriving in the payload is dropped.
    Nothing is written when the student left the box empty.
    """
    written = {key: value for key, value in payload.items() if key != DESCRIPTION_KEY}
    text = description.strip()
    if text:
        written[DESCRIPTION_KEY] = text
    return written


# The checklist row a page was attached against, as the browser labels it: a
# checklist code such as ACHIEVEMENT_CERTIFICATE.
ATTACHED_FOR_SHAPE = re.compile(r"[A-Z0-9_]{1,64}")

# The one row a student may add beyond the checklist (7 October 2026): a document
# that supports the claim and is on no list. The student says what it is; the
# words travel with the page as ``student_label`` and are allowed on this row only.
OTHER_DOCUMENT = "OTHER_DOCUMENT"

TAMPERED = (
    "This draft was not saved, because part of what the portal prepared for it was "
    "changed before it came back. Nothing was stored. Upload the pages again and "
    "let the form refresh, then save."
)
STALE_PREPARED = (
    "The eligibility check on this draft is from before you changed the category. "
    "Wait a moment for it to refresh, then save again."
)


def _refuse_tampered(session: Session, http: Request, what: str) -> None:
    """Refuse a draft whose prepared content does not carry this server's seal."""
    security_log.record(
        "draft_tampered",
        severity=security_log.CRITICAL,
        client=client_address(http.scope),
        subject=f"{session.role.value}:{session.subject_id}",
        detail=f"{what} did not match the seal this server put on it",
    )
    raise HTTPException(status_code=422, detail=TAMPERED)


def _checked_payload(
    session: Session,
    request: NominationRequest,
    http: Request,
    trusted: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """The draft's payload, once every part the server prepared is shown to be its own.

    The payload travels through the student's browser, so it is the one place a
    request could put words in this server's mouth - an issuer's confirmation, a
    criterion marked met. Each part carries the seal it was given when it was
    prepared (src/api/integrity.py): the prepared result from /api/prepare, bound
    to this student and this category, and each page's reading from /api/extract,
    bound to this student. A part whose seal does not match is refused. An empty
    payload has nothing to seal and is accepted as it is. ``trusted`` names pages
    whose reading was put back from the draft this server stored, not taken from
    the request.
    """
    payload = request.payload
    evidence = payload.get("evidence")
    if evidence is None:
        evidence = []
    if not isinstance(evidence, list):
        _refuse_tampered(session, http, "the list of page readings")

    prepared = integrity.sealed_part(payload, integrity.PREPARED_UNSEALED)
    if (prepared or integrity.SEAL_KEY in payload) and not integrity.prepared_is_sealed(
        payload, session.subject_id, request.category.value
    ):
        claimed = payload.get("claimed_category")
        if (
            isinstance(claimed, str)
            and claimed != request.category.value
            and integrity.prepared_is_sealed(payload, session.subject_id, claimed)
        ):
            raise HTTPException(status_code=422, detail=STALE_PREPARED)
        _refuse_tampered(session, http, "the prepared eligibility and packet")

    for number, item in enumerate(evidence, start=1):
        if not isinstance(item, dict):
            _refuse_tampered(session, http, f"the reading of page {number}")
        if item.get("document_id") not in trusted and not integrity.reading_is_sealed(
            item, session.subject_id
        ):
            _refuse_tampered(session, http, f"the reading of page {number}")
        attached = item.get("attached_for")
        if attached is not None and not (
            isinstance(attached, str) and ATTACHED_FOR_SHAPE.fullmatch(attached)
        ):
            _refuse_tampered(session, http, f"the checklist row of page {number}")
        described = item.get("student_label")
        if described is not None:
            if (
                not isinstance(described, str)
                or len(described) > MAX_TYPED_CHARS
                or attached != OTHER_DOCUMENT
            ):
                _refuse_tampered(session, http, f"the description of page {number}")
            # The student's own words, kept printable and single-spaced.
            item["student_label"] = clean_typed(described)
        for key in ("research", "suggested_categories"):
            if item.get(key) is not None and not isinstance(item.get(key), dict):
                _refuse_tampered(session, http, f"the {key} of page {number}")
    return payload


def _stated_identity(request: NominationRequest):
    """The identity as the store keeps it, with the photograph re-encoded here."""
    from dataclasses import replace

    stated = request.identity.to_domain()
    return replace(stated, photo=_clean_photo(stated.photo))


@router.post("/api/nominations", status_code=status.HTTP_201_CREATED)
def create_nomination(
    session: StudentSession, request: NominationRequest, http: Request
) -> dict[str, Any]:
    """Save a prepared draft. A draft is not a submission (design rules §2, rule 3)."""
    original, english = _confirmed_note(request)
    _checked_payload(session, request, http)
    payload = _description_into(
        _reasons_into(_note_into(request, original, english), request.not_checked),
        request.description,
    )

    try:
        record = get_store().create(
            student_id=session.subject_id,
            category=request.category.value,
            title=request.title,
            payload=payload,
            identity=_stated_identity(request),
        )
    except LimitReached as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return _serialise(record, session.role)


@router.get("/api/nominations")
def list_nominations(session: WorkflowSession) -> dict[str, Any]:
    """Every nomination this role may see, newest first.

    The filtering happens in the store's query. An Incharge asking for this
    list is not sent returned nominations and then trusted to hide them.
    """
    store = get_store()
    # A row shows nothing of the prepared payload, so none is read (store.LIST_COLUMNS).
    records = store.visible_to(
        session.role, session.subject_id, session.category, with_payload=False
    )
    rows = [_serialise(item, session.role) for item in records]
    # A student's own rows keep everything: the form opens from them. Anyone else's
    # row is for telling rows apart, and carries only what the list shows.
    if session.role is not Role.STUDENT:
        for row in rows:
            row["identity"] = _queue_row_identity(row["identity"])
    # A reviewer's queue row says who on the Committee passed it on, so the
    # Incharge can see "passed by the Head of Department" before opening anything.
    if session.role in NAMED_FOR:
        passes = store.committee_passes([item.id for item in records])
        cards = _staff_cards(list(passes.values()), session.role)
        for row in rows:
            event = passes.get(row["id"])
            row["passed_by"] = _pass_summary(event, cards) if event else None
    return {
        "role": session.role.value,
        "nominations": rows,
        "queue_note": _queue_note(session.role, session.category, _is_hod(session)),
    }


def _is_hod(session: Session) -> bool:
    """Whether a Committee session belongs to a Head of Department's account."""
    if session.role is not Role.COMMITTEE:
        return False
    return is_head_of_department(get_accounts().by_subject(session.subject_id, session.role))


def _queue_note(role: Role, category: Category | None = None, is_hod: bool = False) -> str:
    """What this queue contains, said plainly on the screen that shows it."""
    if role is Role.STUDENT:
        return "Your nominations, at every stage."
    if role is Role.COMMITTEE and is_hod:
        limit = routing_capacity()
        return (
            "Nominations routed to you - your own students', and claims in the domains "
            "you cover"
            + (f" - at most {limit} open at once" if limit else "")
            + ", and those you have handled. Returning one ends it here; it does not "
            "reach the Category Incharge."
        )
    if role is Role.COMMITTEE:
        return (
            "Nominations awaiting the Standing Committee, and those it has already "
            "handled. Returning one ends it here; it does not reach the Category Incharge."
        )
    # An Incharge holds one category, and saying which one on the screen is what
    # stops a short queue reading as a quiet system rather than as the other
    # categories being somebody else to see.
    held = CATEGORY_LABELS[category] if category else "your category"
    return (
        f"Nominations the Standing Committee has passed on in {held}. Another "
        "category belongs to another Incharge, and anything the Committee "
        "returned is not in this queue and never was."
    )


# Which reviewer points this system has already settled for itself, and what it
# compared to settle them. The rule is one line: a point whose comparison has
# already been made by the system is not work for a person.
#
#   record:CGPA_MIN                  the figure this claim gates on, against the record
#   record:ATTENDANCE_FLOOR_...      the same, for attendance
#
# Identity points are settled the same way through `record_match`, and the packet
# name point through the cross-match that already read every name off every page.
# Issuer points are settled by the issuer's own answer.
#
# Settling a point is never an approval (design rules §2, rule 1). It says two
# values agreed, and the reviewer can still open the record and disagree.
RECORD_POINT_FIELDS: dict[str, str] = {
    "record:CGPA_MIN": "cgpa",
    "record:ATTENDANCE_FLOOR": "attendance",
    "record:ATTENDANCE_FLOOR_DUTY_LEAVE": "attendance",
}


def _as_number(value: object) -> float | None:
    """A figure from a record or a payload as a float, or None when it is not one."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_whole(value: object) -> int | None:
    """A count or a year as an int, or None when it is not a whole number."""
    number = _as_number(value)
    return int(number) if number is not None and number.is_integer() else None


def _settled_points(record) -> dict[str, dict[str, str]]:
    """Every point the system has already compared, and what it compared.

    Returned as a map from point code to the evidence, so the caller stamps it
    onto whichever points exist rather than each builder having to know about the
    others. A point that cannot be settled simply never appears here, and the
    reviewer's checkbox stands exactly as it did.
    """
    settled: dict[str, dict[str, str]] = {}
    # "checked against a sample record (UMS not connected yet)" until the seam reads
    # UMS - a point settled on a fixture must not read as settled on UMS.
    by_record = identity.record_label()

    matches = _record_match(record)
    by_field = {item["field"]: item for item in matches["fields"]}
    for item in matches["fields"]:
        if item["outcome"] != "matched":
            continue
        settled[f"identity:{item['field']}"] = {
            "by": by_record,
            "value": item["on_record"] or item["stated"],
        }

    for code, field in RECORD_POINT_FIELDS.items():
        item = by_field.get(field)
        if item and item["outcome"] == "matched":
            settled[code] = {
                "by": by_record,
                "value": item["on_record"] or item["stated"],
            }

    # Academic standing checks against institutional record (UMS).
    # When UMS student standing is available, verify attendance, year of study,
    # conduct, and application records automatically if the institutional record
    # confirms the requirement and does not conflict with stated claims.
    #
    # Only agreement settles, as everywhere above: the student stated a value and
    # the record holds the same one. A value the student left blank was compared
    # with nothing, so its checkbox stands. The stated side comes from the draft's
    # payload, which is opaque, so every figure in it is parsed, never trusted to
    # be a number - one that is not simply settles nothing.
    rec_standing = identity.example_standing_for(record.student_id)
    if rec_standing:
        payload = record.payload if isinstance(record.payload, dict) else {}
        stated_standing = (
            payload.get("standing")
            if isinstance(payload.get("standing"), dict)
            else {}
        )
        att_outcome = by_field.get("attendance", {}).get("outcome")

        # 1. Attendance floor (excluding bonus)
        rec_att = _as_number(rec_standing.get("attendance_excluding_bonus"))
        if rec_att is not None and att_outcome == "matched":
            settled["record:ATTENDANCE_FLOOR"] = {
                "by": by_record,
                "value": f"{rec_att:.1f}%",
            }

        # 2. Attendance floor for duty leave (excluding bonus & duty leave)
        rec_att_dl = _as_number(rec_standing.get("attendance_excluding_bonus_and_duty_leave"))
        if rec_att_dl is not None and att_outcome == "matched":
            settled["record:ATTENDANCE_FLOOR_DUTY_LEAVE"] = {
                "by": by_record,
                "value": f"{rec_att_dl:.1f}%",
            }

        # 3. Pre-final or final year of study, and 4. not first year: both read the
        # year, and both need the student's stated year to be the record's.
        rec_year = _as_whole(rec_standing.get("year_of_study"))
        stated_year = _as_whole(stated_standing.get("year_of_study"))
        if rec_year is not None and stated_year == rec_year:
            duration = _as_whole(stated_standing.get("programme_duration_years")) or 4
            if rec_year >= (duration - 1):
                settled["record:SENIOR_YEAR_ONLY"] = {
                    "by": by_record,
                    "value": f"yr {rec_year}",
                }
            if rec_year >= 2:
                settled["record:NOT_FIRST_YEAR"] = {
                    "by": by_record,
                    "value": f"yr {rec_year}",
                }

        # 5. Conduct / indiscipline record
        rec_disc = rec_standing.get("has_indiscipline_record")
        stated_disc = stated_standing.get("has_indiscipline_record")
        if rec_disc is False and stated_disc is False:
            settled["record:NO_INDISCIPLINE"] = {
                "by": by_record,
                "value": "none",
            }

        # 6. RPL application cap
        rec_rpl = _as_whole(rec_standing.get("rpl_applications_this_term"))
        stated_rpl = _as_whole(stated_standing.get("rpl_applications_this_term"))
        if rec_rpl is not None and stated_rpl == rec_rpl and rec_rpl <= 2:
            settled["record:RPL_APPLICATION_CAP"] = {
                "by": by_record,
                "value": str(rec_rpl),
            }

        # 7. Active backlogs zero
        rec_backlogs = _as_whole(rec_standing.get("active_backlogs"))
        stated_backlogs = _as_whole(stated_standing.get("active_backlogs"))
        if rec_backlogs == 0 and stated_backlogs == 0:
            settled["record:ACTIVE_BACKLOGS_ZERO"] = {
                "by": by_record,
                "value": "0",
            }

    # The packet's names. The cross-match has already read every name off every
    # page and normalised them, which is the comparison this point asks for -
    # "ISHAAN SANDHWAR" and "Ishaan Sandhwar" are one name, and it knows that.
    # Only agreement settles it: a disagreement is precisely what a person is for.
    cross = _name_cross_match(record)
    if len(cross.comparable) >= 2 and cross.is_consistent:
        settled["names:packet"] = {
            "by": f"the {len(cross.comparable)} names printed on the documents",
            "value": cross.stated_printed or "",
        }

    # The issuer's own answer. CONFIRMED means the issuing authority returned a
    # record for this identifier carrying the holder's name - there is nothing
    # left for a reviewer to open.
    payload = record.payload if isinstance(record.payload, dict) else {}
    documents = payload.get("provenance")
    if isinstance(documents, list):
        for document in documents:
            if not isinstance(document, dict):
                continue
            if document.get("outcome") != "confirmed":
                continue
            issuer = str(document.get("issuer") or "").strip()
            code = f"issuer:{document.get('document_id') or issuer}"
            settled[code] = {
                "by": issuer or "the issuer",
                "value": str(document.get("identifier") or ""),
            }

    return settled


def _verification_points(record) -> list[dict[str, str]]:
    """Identity, then the record figures this claim rests on, then the issuers.

    Ordered the way a reviewer works: establish who this is, confirm the numbers
    the rule turns on, then open the issuer's page for anything the student
    attached. Nothing here is a decision and no point asserts anything is wrong -
    each names a value and the source to compare it against (design rules §2,
    rule 2).

    Points the system has already compared are stamped as settled and carry no
    checkbox in the portal. That is the whole of what this system claims to save a
    reviewer: not the deciding, which stays theirs, but the looking-up.
    """
    points: list[dict[str, str]] = []

    if record.identity.is_supplied:
        points.extend(
            {"code": f"identity:{field}", "label": prompt, "against": "UMS", "value": ""}
            for field, prompt in IDENTITY_POINTS
        )

    payload = record.payload if isinstance(record.payload, dict) else {}
    stored = payload.get("verification_points")
    if isinstance(stored, list):
        points.extend(item for item in stored if isinstance(item, dict))

    documents = payload.get("provenance")
    if isinstance(documents, list):
        points.extend(point.to_json() for point in issuer_points(documents))

    # Whether this packet is about one person. Last, because it is the question a
    # reviewer settles once the individual documents are in front of them.
    match = _name_cross_match(record)
    points.extend(
        point.to_json()
        for point in name_point(len(match.comparable), match.is_consistent)
    )

    settled = _settled_points(record)
    for point in points:
        found = settled.get(str(point.get("code", "")))
        if found:
            point["settled_by"] = found["by"]
            val = str(point.get("value") or "").strip()
            if not val or val in ("—", "–"):
                val = found["value"]
            point["settled_value"] = val

    return points


def _name_cross_match(record) -> NameCrossMatch:
    """Compare the holder name across this packet's readings.

    The student's own stated name joins the comparison as another reading, not as
    the answer: they typed it and nothing here has checked it against UMS, which
    this system never reads (design rules §2, rule 4).
    """
    payload = record.payload if isinstance(record.payload, dict) else {}
    documents = payload.get("evidence")
    return cross_match(
        documents if isinstance(documents, list) else [],
        record.identity.full_name,
    )


def _record_match(record) -> dict[str, Any]:
    """The five UMS items, compared instead of asked about.

    Run when the nomination is read rather than stored with the draft: the record
    is the moving side. A CGPA recorded this term is not the one recorded when the
    student prepared the draft, and a comparison held in a payload would quietly
    age into a claim about a figure nobody had looked at.
    """
    payload = record.payload if isinstance(record.payload, dict) else {}
    standing = payload.get("standing")
    on_record = identity.example_for(record.student_id)
    match = matches_to_json(
        match_against_record(
            record.identity,
            standing if isinstance(standing, dict) else {},
            on_record,
            identity.example_standing_for(record.student_id),
        ),
        identity.record_source(),
    )
    # The record's own photograph, for a reviewer to set beside the face on the
    # documents (his ask, 6 October 2026). It comes through the same seam as the
    # rest of the record, in the same small JPEG data URI a photo upload makes, so
    # it is empty until that seam reads UMS - no fixture carries a face.
    match["photo"] = on_record.photo
    return match


def _assembled_evidence(
    store: Store,
    nomination_id: str,
    payload_evidence: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Assemble fresh, complete extractions for all held evidence documents.

    Runs on a GET, so it changes nothing a decision rests on: not the evidence rows'
    document type and issuer, which are what Stage A made of the page when it was
    attached and what the learning corpus is written from at decision time, and not
    the extraction cache (``_reader_view``). The one thing it may write is its own
    reading of a page, kept in that page's row so the page is not read again
    (``_held_view``). Where the fresh reading fails - a scan, with the model off on
    this path - the reading stored with the draft stands, and only the dossier and
    the pictures are added to it.
    """
    held_evidence = store.list_evidence(nomination_id)
    if not held_evidence:
        return payload_evidence

    evidence_by_id = {
        item.get("document_id"): item
        for item in payload_evidence
        if isinstance(item, dict) and item.get("document_id")
    }
    updated: list[dict[str, Any]] = []

    for held_item in held_evidence:
        held = store.read_evidence(nomination_id, held_item.document_id)
        if held is None:
            continue
        view = _held_view(store, nomination_id, held)
        extraction = view.extraction

        existing = evidence_by_id.get(held.document_id, {})
        merged = dict(existing)
        merged["visual_assets"] = view.visual_assets
        merged["dossier"] = view.dossier
        stored_fields = [row for row in existing.get("fields") or [] if isinstance(row, dict)]
        if extraction.succeeded or not stored_fields:
            merged["document_id"] = extraction.document_id
            merged["source_label"] = extraction.source_label
            merged["route"] = extraction.route.value
            merged["document_type"] = extraction.document_type.value
            merged["checklist_codes"] = sorted(
                DOCUMENT_TYPE_TO_CHECKLIST_CODES.get(extraction.document_type, set())
            )
            merged["fields"] = [dict(row) for row in view.fields]
            merged["flags"] = to_json(list(extraction.flags))
            merged["usable"] = extraction.succeeded
            merged["needs_review"] = len(extraction.fields_needing_review)
            merged["suggested_categories"] = view.suggestions
        else:
            names_seen = {row.get("name") for row in stored_fields}
            extra = [
                dict(row)
                for row in dossier_to_fields(view.dossier)
                if row["name"] not in names_seen
            ]
            merged["fields"] = [*stored_fields, *extra]
        verif = dict(merged.get("verification") or {})
        if not verif:
            verif = {
                "document_id": extraction.document_id,
                "tier": "cross_document",
                "badge": VerificationTier.CROSS_DOCUMENT.label,
                "issuer": extraction.value("organization") or "",
                "identifier": extraction.value("verification_id") or "",
                "outcome": "not_attempted",
                "link": None,
                "printed_link": "",
                "printed_link_origin": "absent",
                "identifier_confirmed": True,
                "needs_attention": False,
                "lines": [],
                "capture": None,
                "accepts_link": False,
            }
        else:
            if not verif.get("issuer") and extraction.value("organization"):
                verif["issuer"] = extraction.value("organization")
            if not verif.get("identifier") and extraction.value("verification_id"):
                verif["identifier"] = extraction.value("verification_id")
        merged["verification"] = verif

        updated.append(merged)

    return updated or payload_evidence


@router.get("/api/nominations/{nomination_id}")
def read_nomination(session: WorkflowSession, nomination_id: str) -> dict[str, Any]:
    """One nomination, its prepared content, and its full history."""
    store = get_store()
    if not store.can_see(
        session.role, session.subject_id, nomination_id, session.category
    ):
        # Deliberately the same answer as a genuinely absent record: whether a
        # nomination exists is itself something a reviewer should not learn from
        # a portal they have no standing in.
        raise HTTPException(status_code=404, detail="No such nomination.")

    record = store.get(nomination_id)
    assert record is not None  # can_see already established it
    payload = dict(record.payload) if record.payload else {}
    if payload:
        payload["evidence"] = _assembled_evidence(
            store, nomination_id, payload.get("evidence") or []
        )
    events = store.history(nomination_id)
    cards = _staff_cards(events, session.role)
    return {
        **_serialise(record, session.role),
        "payload": payload,
        # Which Committee member passed this on, for the reviewers' screens. Null
        # for a student, and for a nomination the Committee has not passed.
        "passed_by": _passed_by(events, cards) if session.role in NAMED_FOR else None,
        # Named checks rather than a general "verify this": a reviewer's time
        # should go on deciding, not on working out what to look up (§11).
        "verify_in_ums": [
            {"field": field, "label": LABELS.get(field, field), "prompt": prompt}
            for field, prompt in VERIFY_IN_UMS
        ],
        # The same five items, already compared against the record this system
        # holds. Where a comparison could be made the reviewer reads a result
        # instead of opening UMS and typing; where none could, `verify_in_ums`
        # above still stands and the portal shows the prompt it always showed.
        # A match is a comparison and never an approval (design rules §2, rule 1).
        "record_match": _record_match(record),
        # The list this reviewer works through, and what has already been ticked
        # on it. Assembled here rather than stored whole: the record points were
        # computed when the draft was prepared, the identity points depend on
        # whether the student stated one, and the issuer points depend on what was
        # actually uploaded afterwards.
        "verification_points": _verification_points(record),
        # Sent to every role that can see the nomination, because the point of
        # recording a tick is that the Category Incharge reads the Committee work
        # rather than repeating it - and, for a reviewer, whose work it was.
        "checks": _named_checks(store.checks_for(nomination_id), session.role),
        # What each document in this packet has already been claimed for. A
        # record, not a rule: the guide does not say whether one achievement may
        # support more than one benefit, so this reports the earlier nomination
        # and leaves the question to the desk that holds it
        # (docs/data_gaps.md §7).
        "prior_claims": {
            "documents": claims_to_json(store.claim_history(nomination_id)),
            "note": CLAIM_POLICY_NOTE,
        },
        # The holder name printed on each document, compared. Computed here
        # rather than stored with the draft, because a packet saved before this
        # existed still has the names in its readings - and because the student's
        # stated identity can be edited after the draft was written. Reports a
        # difference and never a finding (see src/committee/names.py).
        "name_check": names_to_json(_name_cross_match(record)),
        # What each issuer's own page showed when this system opened it, from this
        # server's copies rather than the draft's payload - which came through the
        # student's browser. The image is fetched separately, on the route below.
        #
        # Where no name could be read off the certificate, the name this nomination
        # gives is looked for on the page instead - and reported as exactly that,
        # the student's own statement compared with the issuer's page. Computed on
        # every read, because the student can correct their stated name on a draft.
        "issuer_captures": [
            capture_to_json(
                capture,
                document_id,
                f"/api/nominations/{nomination_id}/captures/{document_id}",
                names_student=bool(record.identity.is_supplied)
                and names_the_student(capture, record.identity.full_name),
            )
            for document_id, capture in store.captures_for(nomination_id)
            if capture.url
            and not capture.issuer_name.lower().startswith("i fulfil")
            and "criteria to appear" not in capture.issuer_name.lower()
        ],
        "history": [
            {
                "actor_role": event.actor_role.value,
                "actor_label": ROLE_LABELS[event.actor_role],
                # The staff member behind the handle, for reviewers only.
                "actor": cards.get((event.actor_role, event.actor_id)),
                "action": event.action.value,
                "from_stage": STAGE_LABELS[event.source],
                "to_stage": STAGE_LABELS[event.destination],
                "reason": event.reason,
                "at": event.at.isoformat(timespec="seconds"),
                "line": event.describe(),
            }
            for event in events
        ],
    }


# What a check point's code looks like: identity:full_name, record:CGPA_MIN,
# issuer:<document id>, names:packet.
CHECK_CODE_SHAPE = re.compile(r"[A-Za-z0-9_.:\-]{1,120}")


@router.put("/api/nominations/{nomination_id}/checks/{item_code}")
def set_check(
    session: ReviewerSession,
    nomination_id: str,
    item_code: str,
    request: CheckRequest,
) -> dict[str, Any]:
    """Mark one check point confirmed, or clear it.

    This records that a person looked, and nothing more. It moves no nomination,
    grants no benefit, and is not a decision - the stage still changes only
    through ``/actions`` with an explicit confirmation (design rules §2, rules 1
    and 6). It exists so the Category Incharge can see what the Standing Committee
    already verified instead of verifying it a second time.

    Reviewers only. A student cannot mark their own claim as checked, which is why
    this route takes a reviewer session rather than any session at all.
    """
    if not CHECK_CODE_SHAPE.fullmatch(item_code):
        raise HTTPException(status_code=422, detail="That is not a check point on any nomination.")
    store = get_store()
    if not store.can_see(
        session.role, session.subject_id, nomination_id, session.category
    ):
        raise HTTPException(status_code=404, detail="No such nomination.")

    record = store.get(nomination_id)
    assert record is not None
    if record.stage not in OPEN_STAGES:
        raise HTTPException(
            status_code=409,
            detail="This nomination is settled. Its checks are part of the record now.",
        )

    store.set_check(
        nomination_id, item_code, session.role, session.subject_id, request.checked
    )
    return {"checks": _named_checks(store.checks_for(nomination_id), session.role)}


@router.put("/api/nominations/{nomination_id}")
def update_nomination(
    session: StudentSession, nomination_id: str, request: NominationRequest, http: Request
) -> dict[str, Any]:
    """Replace a draft's content. Only the owner, and only while it is a draft."""
    store = get_store()
    record = store.get(nomination_id)
    if record is None or record.student_id != session.subject_id:
        raise HTTPException(status_code=404, detail="No such nomination.")

    # Stage before content. Editing a nomination that has already gone to a
    # reviewer is refused because of where it is, not because of what is in it,
    # and telling that student to check their English would answer a question
    # they did not ask. A nomination on hold is the exception, until its deadline:
    # the student is adding what the reviewer asked for.
    try:
        check_editable(record)
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None

    # The same note rule as on create. An edit replaces the whole payload, so
    # without this a draft saved with a confirmed English note could be re-saved
    # carrying the raw text from /api/prepare - unconfirmed, and with the
    # student's original and the scan points dropped on the floor. The rule is
    # about what a reviewer ends up reading, and that is decided here.
    original, english = _confirmed_note(request)
    # The category is fixed when a draft is created (it decides which Incharge
    # will ever see it), so an edit's prepared result must be for that category.
    if request.category.value != record.category:
        raise HTTPException(
            status_code=409,
            detail="A draft's category is fixed when it is created. Start a new draft "
            "for a different category.",
        )
    held = {item.document_id for item in store.list_evidence(nomination_id)}
    request, trusted = _with_held_readings(request, record, held)
    _checked_payload(session, request, http, trusted=trusted)
    payload = _description_into(
        _reasons_into(_note_into(request, original, english), request.not_checked),
        request.description,
    )

    try:
        updated = store.update_draft(
            nomination_id, payload, request.title, _stated_identity(request)
        )
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    # A page the student took off the draft goes with it. Left held, it would still
    # be in front of the reviewer, who reads the pages held rather than the list.
    listed = {
        item.get("document_id")
        for item in payload.get("evidence") or []
        if isinstance(item, dict)
    }
    store.release_evidence(nomination_id, held - listed)
    return _serialise(updated, session.role)


def _with_held_readings(
    request: NominationRequest, record: Nomination, held: set[str]
) -> tuple[NominationRequest, set[str]]:
    """The request with this server's own reading for every page the draft holds.

    A reopened draft is edited from what GET returned, and GET reads each held page
    afresh (``_assembled_evidence``), so those readings no longer carry the seal
    they were saved with. The reading stored with the draft is the server's own
    and needs no seal; it is used for every page already held, and only a page
    new to this draft must bring one. Which checklist row a page answers stays the
    student's to change. Returns the request and the pages whose reading is the
    server's own.
    """
    incoming = request.payload.get("evidence")
    if not held or not isinstance(incoming, list):
        return request, set()
    stored = {
        item.get("document_id"): item
        for item in (record.payload or {}).get("evidence") or []
        if isinstance(item, dict) and item.get("document_id") in held
    }
    merged: list[Any] = []
    for item in incoming:
        document_id = item.get("document_id") if isinstance(item, dict) else None
        if document_id in stored:
            kept = dict(stored[document_id])
            for key in ("attached_for", "student_label"):
                if key in item:
                    kept[key] = item[key]
            merged.append(kept)
        else:
            merged.append(item)
    replaced = request.model_copy(update={"payload": {**request.payload, "evidence": merged}})
    return replaced, set(stored)


# What a student is told when a document in the packet already backed an accepted
# nomination, and what they have to do about it.
#
# This stops a submission. It does not decide one, and the difference is the whole
# design.
#
# What is known: the Division has refused a second use. A nomination was rejected
# with the reason "already one time used", first-hand and dated
# (docs/data_gaps.md §7). That is real and a student needs to hear it before they
# spend a submission on it.
#
# What is not known: any published rule saying so. It is in neither supplied
# document, and design rules §13 is explicit that an unpublished practice is recorded
# rather than encoded. One account is also one account - it does not establish
# that every category, or every Incharge, treats reuse the same way.
#
# So the warning is specific and the refusal is not final: the student is told
# what happened to someone else, and may still submit by saying why this case is
# different. What they write goes into the append-only history the Committee
# reads. A hard block would be this system ruling the claim disallowed, which is
# rule 1 and not its call; a silent pass is how the same certificate reached two
# approvals in the other account behind this feature.
REUSE_MUST_BE_DECLARED = (
    "One of these documents already backed a nomination that was accepted. The "
    "Division has rejected a repeat use before, with the reason \"already one time "
    "used\" - though no published criterion states the rule, so this is what has "
    "happened rather than what must happen. Either remove the document, or say why "
    "this claim is different and submit. What you write goes to the Committee with "
    "the nomination."
)


# What a reviewer cannot act on a nomination without, asked for when a student
# sends one. On 5 October 2026 two Heads of Department received a nomination with
# no name, no registration number and one photo of a dark table: there was nothing
# to decide and no one to ask. This is not a judgement on the claim (design rules
# §2, rule 7 governs those) - it is a form that has not been filled in yet, said to
# the one person who can fill it.
NOT_READY_TO_SEND = (
    "A reviewer cannot act on this nomination yet. Add what is listed, then send it."
)

# What a student is told when a document the issuer's own site could check was
# neither checked nor explained (src/verification/not_checked.py). What to do, and
# that a reason is always enough: nobody is stopped for an issuer that offers no
# link (design rules §2, rule 7).
NOT_CHECKED_YET = (
    "These documents can be checked on the issuer's own site. Check each one with its "
    "Verify button, or pick why it cannot be checked - either way the nomination can "
    "be sent."
)


def _missing_before_send(store: Any, held: Nomination) -> list[dict[str, str]]:
    """What the student has to add before a reviewer can act, or nothing.

    Pages are judged from the files held, not from the readings in the draft: a
    picture is looked at again here (a few milliseconds), so a blank photo counts
    for nothing however the draft was put together.
    """
    missing: list[dict[str, str]] = []
    if not held.identity.full_name.strip():
        missing.append({"field": "full_name", "label": "Your name"})
    if not held.identity.registration_number.strip():
        missing.append({"field": "registration_number", "label": "Your registration number"})

    readable = 0
    for listed in store.list_evidence(held.id):
        if listed.media_type.startswith("image/"):
            page = store.read_evidence(held.id, listed.document_id)
            if page is None or looks_blank(page.body):
                continue
        readable += 1
    if readable == 0:
        missing.append(
            {
                "field": "documents",
                "label": (
                    "At least one document a person can read - a blank or dark photo "
                    "does not count"
                ),
            }
        )
    return missing


def _accepted_prior_uses(nomination_id: str) -> list[str]:
    """Documents in this packet that already backed an accepted nomination.

    Only accepted ones. A returned or rejected prior nomination granted nothing,
    so a document coming back from one is an ordinary resubmission and stopping it
    would be a penalty nobody published.
    """
    store = get_store()
    lines: list[str] = []
    for history in store.claim_history(nomination_id):
        for use in history.uses:
            if use.outcome == Stage.ACCEPTED.value:
                lines.append(f"{history.label}: {use.describe()}")
    return lines


@router.post("/api/nominations/{nomination_id}/actions")
def act_on_nomination(
    session: WorkflowSession, nomination_id: str, request: ActionRequest
) -> dict[str, Any]:
    """Move a nomination, if this role may and the person has confirmed it.

    Three checks, in order, each refusing before anything is written: the caller
    can see it, the caller confirmed, and the move is legal for this role from
    this stage. The last is ``models.ALLOWED``, which is where the chain lives.
    """
    store = get_store()
    if not store.can_see(
        session.role, session.subject_id, nomination_id, session.category
    ):
        raise HTTPException(status_code=404, detail="No such nomination.")

    if not request.confirm:
        raise HTTPException(status_code=400, detail=CONFIRMATION_REQUIRED)

    # A nomination that misses a published bar does not reach a reviewer (design
    # rules §2, rule 7, as changed on 26 September 2026). Read from the eligibility
    # this server sealed into the draft, not from anything in this request, and
    # checked on every send - a first submission, one after a return, and one sent
    # back from hold - because the draft may have been edited in between.
    if request.action is Action.SUBMIT and session.role is Role.STUDENT:
        held = store.get(nomination_id)
        if held is not None:
            gate = check_stored(held.category, held.payload)
            if not gate.can_apply:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": CANNOT_SUBMIT,
                        "needs": "eligibility",
                        "reasons": [reason.to_json() for reason in gate.reasons],
                    },
                )
            # Asked after the bar: a student who cannot apply is not sent to fetch
            # a document first.
            missing = _missing_before_send(store, held)
            if missing:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": NOT_READY_TO_SEND,
                        "needs": "completeness",
                        "missing": missing,
                    },
                )
            # Asked after completeness, because a page has to be there before it can
            # be checked. Reasons given in the box that stopped an earlier try are
            # kept with the draft first, so a second stop never asks again.
            if request.not_checked:
                stored = held.payload or {}
                try:
                    held = store.update_draft(
                        nomination_id,
                        _reasons_into(
                            stored,
                            request.not_checked,
                            kept=stored.get(not_checked.PAYLOAD_KEY),
                        ),
                        held.title,
                    )
                except TransitionError as error:
                    raise HTTPException(status_code=409, detail=str(error)) from None
            waiting = not_checked.missing(held.payload or {})
            if waiting:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": NOT_CHECKED_YET,
                        "needs": "verification",
                        "documents": waiting,
                        **not_checked.reasons_json(),
                    },
                )

    # Checked on submission only, and only for the student sending it. A reviewer
    # acting on the same nomination is not the person being asked to declare
    # anything, and blocking them would be stopping the desk that is supposed to
    # decide this.
    declared = request.reuse_note.strip()
    if request.action is Action.SUBMIT and session.role is Role.STUDENT and not declared:
        already = _accepted_prior_uses(nomination_id)
        if already:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": REUSE_MUST_BE_DECLARED,
                    "needs": "reuse_note",
                    "documents": already,
                },
            )

    deadline = _deadline_from(request.hold_until) if request.hold_until.strip() else None
    before = store.get(nomination_id)
    from_hold = before is not None and before.stage is Stage.ON_HOLD

    # What the Committee grants travels with its pass to the Category Incharge and
    # with nothing else: the course and how much of it, said by the person deciding
    # (src/workflow/grant.py). Checked here so a member is told what is missing.
    granted = None
    if request.grant is not None:
        if not (request.action is Action.APPROVE and session.role is Role.COMMITTEE):
            raise HTTPException(
                status_code=422,
                detail="Only the Committee's pass to the Category Incharge says what is granted.",
            )
        try:
            granted = grant_rules.checked(
                request.grant.exemption, request.grant.course, request.grant.cas
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None

    reason = request.reason
    if declared and request.action is Action.SUBMIT:
        # Recorded on the transition, so it is in the append-only history the
        # Committee reads rather than in a field that a later edit could quietly
        # change.
        reason = (
            f"{reason}\n\n" if reason else ""
        ) + f"Declared reuse of an already-accepted document: {declared}"

    try:
        updated = store.apply(
            nomination_id,
            role=session.role,
            actor_id=session.subject_id,
            action=request.action,
            reason=reason,
            hold_until=deadline,
            grant=granted,
        )
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LimitReached as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    if session.role in (Role.COMMITTEE, Role.INCHARGE) and request.reason.strip():
        _learn_how_they_write(session.subject_id, request, before)

    # A submission is routed to one Head of Department (src/routing). A Committee
    # decision closes a form, which is room for one that was waiting. Either way the
    # queue is moved now, not on some later request. A held nomination sent back is
    # not routed again: it returns to the desk that held it.
    if request.action is Action.SUBMIT and not from_hold:
        route_nomination(store, nomination_id)
    if request.action is Action.SUBMIT or session.role is Role.COMMITTEE:
        rebalance_routing(store)
    # Its pages are read now, in the background, so the reviewer's first open finds
    # each reading already kept rather than waiting for it.
    if request.action is Action.SUBMIT:
        read_ahead(store, [nomination_id])
    updated = store.get(nomination_id) or updated

    return {
        **_serialise(updated, session.role),
        "outcome": _outcome_note(request.action, updated, from_hold=from_hold),
    }


def _from_the_grant(request: ActionRequest, before: Nomination | None) -> bool:
    """Whether the confirmed message is the one written from this decision's grant."""
    from src.committee.decision_note import grant_message
    from src.workflow import grant as grants

    message = " ".join(request.reason.split())
    candidates: list[str | None] = []
    if request.grant is not None:
        try:
            made = grants.checked(request.grant.exemption, request.grant.course, request.grant.cas)
        except ValueError:
            made = None
        candidates.append(grant_message(made, request.action, Role.COMMITTEE))
    if before is not None:
        candidates.append(
            grant_message(grants.from_json(before.granted), request.action, Role.INCHARGE)
        )
    return any(candidate is not None and candidate == message for candidate in candidates)


def _learn_how_they_write(
    reviewer: str, request: ActionRequest, before: Nomination | None
) -> None:
    """Keep the message a reviewer confirmed, so the note writer learns how they write.

    After the decision is recorded, never instead of it: a line that cannot be kept
    costs the reviewer nothing. The student's name, registration number and contact
    details are passed so that no line carrying them is kept (``note_style``).
    """
    avoid: list[str] = []
    if before is not None:
        identity = before.identity
        avoid = [
            before.student_id,
            identity.full_name,
            identity.registration_number,
            identity.email,
            identity.phone,
        ]
    # A message written from the grant names this nomination's course and how much of
    # it. Kept as a line of the reviewer's own, it would come back for the same words
    # on a nomination with another grant.
    if _from_the_grant(request, before):
        return
    try:
        note_style.remember(
            reviewer, request.action, request.note_from, request.reason, avoid=avoid
        )
    except Exception as error:  # noqa: BLE001 - learning never fails a decision
        logger.warning(
            "A confirmed note could not be kept for the writer: %s", type(error).__name__
        )


# A hold's deadline given as a date means the end of that day where the University
# is, not midnight UTC - which would be half past five in the morning in India.
_IST = timezone(timedelta(hours=5, minutes=30))
_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _deadline_from(raw: str) -> datetime:
    """The deadline a reviewer chose, as a moment, or a 422 saying what to send."""
    text = raw.strip()
    try:
        if _DATE_ONLY.fullmatch(text):
            day = date.fromisoformat(text)
            return datetime.combine(day, time(23, 59, 59), tzinfo=_IST)
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="A deadline is a date, like 2026-10-02.",
        ) from None
    return moment if moment.tzinfo else moment.replace(tzinfo=_IST)


def _outcome_note(action: Action, record: Nomination, *, from_hold: bool = False) -> str:
    """What just happened, in the words the person on the screen needs."""
    stage = record.stage
    if action is Action.SUBMIT and from_hold:
        return (
            "Sent back to the reviewer who asked for more. It is with them again, "
            "with what you added."
        )
    if action is Action.SUBMIT:
        return (
            "Submitted to the Standing Committee. Nothing has been decided, and "
            "nothing has been written to any University system."
        )
    if action is Action.APPROVE and stage is Stage.INCHARGE_REVIEW:
        return "Passed to the Category Incharge who holds this category."
    if action is Action.APPROVE and stage is Stage.ACCEPTED:
        return "Accepted by the Category Incharge."
    if action is Action.RETURN:
        return (
            "Returned to the student with the reason recorded. It does not go "
            "further up the chain until it is resubmitted."
        )
    if action is Action.REJECT:
        return "Rejected, with the reason recorded. The student is shown it."
    if action is Action.HOLD:
        return (
            "On hold. The student has been asked to add what you listed by "
            f"{deadline_label(record.hold_until)}, and it stays in your queue meanwhile."
        )
    if action is Action.EXTEND:
        return f"The deadline is now {deadline_label(record.hold_until)}."
    return "Reopened as a draft. It can be edited and submitted again."


@router.post(
    "/api/nominations/{nomination_id}/hold-told", status_code=status.HTTP_204_NO_CONTENT
)
def tell_hold_ended(session: StudentSession, nomination_id: str) -> None:
    """Note that the student's portal has told them a hold's time is up.

    The box that says so opens once for each deadline, wherever the student signs
    in. Kept in the browser, it opened again on every new link to the portal, in a
    second browser and on a phone. This records that the box was shown and nothing
    more: no stage moves and nothing is decided (design rules §2, rules 1 and 6).

    Only the student whose nomination it is. Anyone else is told there is no such
    nomination, and a reviewer is refused by the session check before that.
    """
    store = get_store()
    if not store.can_see(session.role, session.subject_id, nomination_id):
        raise HTTPException(status_code=404, detail="No such nomination.")
    if not store.tell_hold_ended(nomination_id, session.subject_id):
        raise HTTPException(
            status_code=409, detail="The time to add to this nomination has not ended."
        )


@router.get("/api/nominations/{nomination_id}/history")
def read_history(session: WorkflowSession, nomination_id: str) -> dict[str, Any]:
    """The audit trail on its own, for the history panel.

    Append-only: nothing in this system updates or deletes an entry, so a decision
    cannot be quietly rewritten after the fact (design rules §5).
    """
    store = get_store()
    if not store.can_see(
        session.role, session.subject_id, nomination_id, session.category
    ):
        raise HTTPException(status_code=404, detail="No such nomination.")
    events = store.history(nomination_id)
    cards = _staff_cards(events, session.role)
    return {
        "nomination_id": nomination_id,
        "entries": [
            {
                "actor_label": ROLE_LABELS[event.actor_role],
                "actor": cards.get((event.actor_role, event.actor_id)),
                "action": event.action.value,
                "at": event.at.isoformat(timespec="seconds"),
                "line": event.describe(),
            }
            for event in events
        ],
    }


# Kept out of the student and reviewer paths: it exists so tests and the console
# can assert the chain, not because a portal screen needs it.
@router.get("/api/workflow")
def describe_workflow(
    _: Annotated[object, Depends(require(Role.COMMITTEE, Role.INCHARGE))],
) -> dict:
    """The legal moves, as data, for whoever wants to check the chain."""
    from src.workflow.models import ALLOWED

    return {
        "stages": {item.value: STAGE_LABELS[item] for item in Stage},
        "transitions": [
            {
                "role": item.role.value,
                "action": item.action.value,
                "from": item.source.value,
                "to": item.destination.value,
                "requires_reason": item.requires_reason,
            }
            for item in ALLOWED
        ],
    }


# ---------------------------------------------------------------------------
# Evidence a reviewer can open without downloading anything
#
# The committee's complaint about the current process is that every nomination
# arrives as one merged PDF that has to be saved and opened before anything can
# be judged. So these routes exist to serve a page inline, in the browser, beside
# the checks it needs to be read against.
#
# Serving bytes a student uploaded is the sharpest security surface in this
# codebase, and two things hold it. The content type comes from a fixed allowlist
# rather than from the upload, so a page cannot be served as HTML and run script
# in the portal's own origin; and ``nosniff`` stops a browser deciding for itself
# that a file is something more interesting than what it was told.
# ---------------------------------------------------------------------------

# What may be rendered inline, and as what. Anything not on this list is refused
# rather than served as a download - a download is the workflow this replaces.
# Keyed by the kind the signature check detected, never by anything the upload
# claimed about itself.
KIND_MEDIA_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
}

# The only types that may leave this server as a renderable body.
INLINE_MEDIA_TYPES: frozenset[str] = frozenset(KIND_MEDIA_TYPES.values())

EVIDENCE_MAX_BYTES = 12 * 1024 * 1024


@router.post("/api/nominations/{nomination_id}/evidence", status_code=status.HTTP_201_CREATED)
async def attach_evidence(
    session: StudentSession,
    nomination_id: str,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Attach one already-read document to the student's own nomination.

    Only while it is a draft: what the Standing Committee reviews is what the
    Category Incharge later reads, so a submitted packet does not change
    (``Store.attach_evidence``). Refused before the file is read, so a page sent
    to a submitted nomination costs no parsing.
    """
    store = get_store()
    record = store.get(nomination_id)
    if record is None or record.student_id != session.subject_id:
        raise HTTPException(status_code=404, detail="No such nomination.")
    try:
        check_editable(record)
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None

    data = await file.read()
    if len(data) > EVIDENCE_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"That file is larger than {EVIDENCE_MAX_BYTES // (1024 * 1024)} MB.",
        )

    # Validated by signature, never by extension - the same check the extraction
    # cascade applies, applied again because this path stores what it accepts.
    verdict = validate_upload(data, file.filename or "")
    if not verdict.accepted:
        raise HTTPException(status_code=400, detail=verdict.reason)

    media_type = KIND_MEDIA_TYPES.get(verdict.detected_kind)
    if media_type is None:
        raise HTTPException(
            status_code=415,
            detail=(
                "That kind of file cannot be shown in the browser. Attach a PDF, "
                "PNG or JPEG so a reviewer can read it without downloading it."
            ),
        )

    label = file.filename or ""
    extraction = await _heavy(lambda: extract(data, filename=label, cache=_cache))
    credential_id = extraction.value("verification_id") or ""
    try:
        store.attach_evidence(
            nomination_id=nomination_id,
            document_id=extraction.document_id,
            media_type=media_type,
            label=extraction.source_label,
            body=data,
            credential_id=credential_id,
            # Carried so a decision can write the learning corpus without re-reading
            # the file, at the one moment the page and the decision coexist.
            document_type=extraction.document_type.value,
            issuer=extraction.value("organization") or "",
        )
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except LimitReached as error:
        raise HTTPException(status_code=413, detail=str(error)) from None
    # The picture of the issuer's page this file's upload produced, if there was
    # one, joins the nomination with the file. Taken from this server's own copy,
    # never from anything the browser sent.
    store.adopt_capture(nomination_id, session.subject_id, extraction.document_id)
    # Attaching to a nomination already with a reviewer is the one way a page can
    # join a live claim after submission, so the ledger is brought up to date here
    # too. A draft records nothing: a draft is not a submission
    # (design rules §2, rule 3).
    store.record_claims(nomination_id)

    # Told to the student at the moment they attach, not held back for a
    # reviewer to raise later. It is their own record either way, and knowing a
    # certificate is already carrying a nomination is remediation, not a warning
    # about them (design rules §2, rules 7 and 8).
    prior = store.prior_uses(
        content_hash=extraction.document_id,
        credential_id=credential_id,
        exclude_nomination_id=nomination_id,
        student_id=session.subject_id,
    )
    return {
        "document_id": extraction.document_id,
        "label": extraction.source_label,
        "media_type": media_type,
        "size": len(data),
        "prior_claims": {
            "count": len(prior),
            "uses": claims_to_json(
                [
                    ClaimHistory(
                        document_id=extraction.document_id,
                        label=extraction.source_label,
                        uses=tuple(prior),
                    )
                ]
            )[0],
            "note": CLAIM_POLICY_NOTE,
        },
        "note": (
            "Held while this nomination is under review, and deleted when a final "
            "decision is recorded (design rules section 5)."
        ),
    }


@router.post("/api/nominations/{nomination_id}/evidence/{document_id}/check")
async def check_held_page(
    session: StudentSession,
    nomination_id: str,
    document_id: str,
    given: HeldLinkIn,
    background: BackgroundTasks,
) -> dict[str, Any]:
    """Check a page this draft already holds again: every automatic layer, and a link.

    What the Verify button runs. The held bytes are read again exactly as /api/extract
    reads an upload - the QR code, the ID looked up with the issuer, the issuer's page
    opened and read, the signed record, the approved recipes - so a site that was down
    at upload, or a recipe approved since, is tried now. A badge or share link, when
    the student gives one, is opened with them. The picture of the issuer's page joins
    the nomination and the draft's reading of the page is replaced by this one - the
    server's own, so nothing the browser sent is trusted. The owner only, and only
    while the draft can change, as for attaching a page.
    """
    store = get_store()
    record = store.get(nomination_id)
    if record is None or record.student_id != session.subject_id:
        raise HTTPException(status_code=404, detail="No such nomination.")
    try:
        check_editable(record)
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    held = store.read_evidence(nomination_id, document_id)
    if held is None:
        raise HTTPException(status_code=404, detail="That page is no longer held.")

    reading = await _read_upload(
        session, held.body, held.label, given.link, background, verify=True
    )
    if reading.get("document_id") != document_id:  # pragma: no cover - same bytes, same id
        raise HTTPException(status_code=409, detail="That page could not be read again.")
    store.adopt_capture(nomination_id, session.subject_id, document_id)

    payload = dict(record.payload or {})
    pages = payload.get("evidence")
    fresh = dict(reading)
    replaced: list[Any] = []
    found = False
    for page in pages if isinstance(pages, list) else []:
        if isinstance(page, dict) and page.get("document_id") == document_id:
            for key in ("attached_for", "student_label"):
                if key in page:
                    fresh[key] = page[key]
            replaced.append(fresh)
            found = True
        else:
            replaced.append(page)
    if not found:
        replaced.append(fresh)
    payload["evidence"] = replaced
    # A reason given for this page stays only while the page still needs a check.
    payload = _reasons_into(payload, [], kept=payload.get(not_checked.PAYLOAD_KEY))
    try:
        store.update_draft(nomination_id, payload, record.title)
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return fresh


@router.get("/api/verification/reasons")
def not_checked_reasons(session: CurrentSession) -> dict[str, Any]:
    """The reasons a student may give for a document the issuer's site did not check.

    Any signed-in desk: the student picks from them and a reviewer reads them. The
    list itself says nothing about anybody.
    """
    del session  # being signed in is the whole requirement
    return not_checked.reasons_json()


@router.get("/api/nominations/{nomination_id}/evidence")
def list_evidence(session: WorkflowSession, nomination_id: str) -> dict[str, Any]:
    """What can be opened for this nomination, without the bytes."""
    store = get_store()
    if not store.can_see(
        session.role, session.subject_id, nomination_id, session.category
    ):
        raise HTTPException(status_code=404, detail="No such nomination.")

    held = store.list_evidence(nomination_id)
    documents = []
    for item in held:
        doc_entry = {
            "document_id": item.document_id,
            "label": item.label,
            "media_type": item.media_type,
            "size": item.size,
            "url": f"/api/nominations/{nomination_id}/evidence/{item.document_id}",
        }
        held_obj = store.read_evidence(nomination_id, item.document_id)
        if held_obj is not None:
            # Model-free, like the nomination read (see _reader_view and _held_view).
            view = _held_view(store, nomination_id, held_obj)
            doc_entry["document_type"] = view.extraction.document_type.value
            doc_entry["fields"] = [dict(row) for row in view.fields]
            doc_entry["visual_assets"] = view.visual_assets
            doc_entry["dossier"] = view.dossier
        documents.append(doc_entry)

    return {
        "nomination_id": nomination_id,
        "documents": documents,
        "note": (
            "Open each one in place. Nothing here needs downloading, and nothing "
            "here is a judgement about the document."
            if held
            else "No pages are held for this nomination."
        ),
    }


@router.get("/api/nominations/{nomination_id}/evidence/{document_id}")
def open_evidence(session: WorkflowSession, nomination_id: str, document_id: str) -> Response:
    """Serve one held page inline, for reading in the browser."""
    store = get_store()
    if not store.can_see(
        session.role, session.subject_id, nomination_id, session.category
    ):
        raise HTTPException(status_code=404, detail="No such nomination.")

    held = store.read_evidence(nomination_id, document_id)
    if held is None:
        raise HTTPException(status_code=404, detail="That page is no longer held.")

    if held.media_type not in INLINE_MEDIA_TYPES:  # pragma: no cover - write path refuses these
        raise HTTPException(status_code=415, detail="That page cannot be shown inline.")

    return _inline(held.body, held.media_type)


def _inline(body: bytes, media_type: str) -> Response:
    """Held bytes served for reading in place, and for nothing else."""
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": "inline",
            # Without this a browser may decide the bytes are something other than
            # what they were served as, which is the whole of the risk here.
            "X-Content-Type-Options": "nosniff",
            # A student's PDF, rendered in a reviewer's browser on this origin.
            # ``sandbox`` drops it into an opaque origin with scripts, forms,
            # popups and top-level navigation all off, so a file carrying an
            # action cannot act - not on this page, and not on the session
            # holding it. ``default-src 'none'`` stops it fetching anything.
            #
            # This is the defence; ``scan_active_content`` is only the warning.
            # A scan can miss a name inside a compressed stream, and the header
            # does not care whether anything was found.
            "Content-Security-Policy": (
                "sandbox; default-src 'none'; base-uri 'none'; form-action 'none'; "
                "frame-ancestors 'self'"
            ),
            "Cache-Control": "private, no-store",
        },
    )


# ---------------------------------------------------------------------------
# Pictures of issuers' pages
# ---------------------------------------------------------------------------


@router.get("/api/captures/{document_id}")
def open_staged_capture(session: StudentSession, document_id: str) -> Response:
    """The picture this student's own upload produced, before it joins a nomination.

    Keyed on the signed-in student as well as the document, so a document id is
    not a way to see a picture of someone else's issuer page.
    """
    capture = get_store().staged_capture(session.subject_id, document_id)
    if capture is None:
        raise HTTPException(status_code=404, detail="No picture is held for that file.")
    return _inline(capture.image, capture.media_type)


@router.get("/api/nominations/{nomination_id}/captures/{document_id}")
def open_capture(session: WorkflowSession, nomination_id: str, document_id: str) -> Response:
    """One picture of an issuer's page, for anyone who may see the nomination."""
    store = get_store()
    if not store.can_see(
        session.role, session.subject_id, nomination_id, session.category
    ):
        raise HTTPException(status_code=404, detail="No such nomination.")

    capture = store.read_capture(nomination_id, document_id)
    if capture is None:
        raise HTTPException(status_code=404, detail="That picture is no longer held.")
    return _inline(capture.image, capture.media_type)
