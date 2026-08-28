"""The two portals, as HTTP.

One router carries both because they are one process with two audiences, and the
difference between them is authorization rather than code. A student creates and
submits; the Standing Committee and the Head of School review. Which nominations
a caller can even see is decided in ``store.visible_to``, so this layer never
filters a list it should not have fetched.

The chain these routes implement is the one the Division runs:

    student submits -> Standing Committee -> Head of School -> accepted
                             |
                             +-> returned, and it stops there

A nomination the Committee returns never enters the HoD queue. That is asserted
by the store's query and by a test, not by a conditional in a component.

Nothing here decides anything. Every transition is requested by a signed-in
person, requires an explicit confirmation, and is recorded with the role that
made it (design rules §2, rules 1, 3 and 6).
"""

from __future__ import annotations

import base64
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status

from src.api.models import (
    ActionRequest,
    CheckRequest,
    NominationRequest,
    SessionRequest,
)
from src.api.security import (
    CurrentSession,
    ReviewerSession,
    StudentSession,
    WorkflowSession,
    require,
)
from src.api.serialize import suggestions_to_json, to_json, verification_to_json
from src.committee.review import IDENTITY_POINTS, issuer_points
from src.extraction.cache import ExtractionCache
from src.extraction.pipeline import extract, field_rows, read_pdf_text
from src.extraction.qr import read_urls as read_qr_urls
from src.extraction.security import validate_upload
from src.suggest.route import suggest as suggest_categories
from src.verification.live import check as check_issuer
from src.verification.verify import verify_extraction
from src.workflow import identity
from src.workflow.identity import LABELS, VERIFY_IN_UMS
from src.workflow.models import (
    OPEN_STAGES,
    ROLE_LABELS,
    STAGE_LABELS,
    Action,
    Role,
    Stage,
    TransitionError,
    available_actions,
)
from src.workflow.store import Nomination, get_store

logger = logging.getLogger(__name__)

router = APIRouter()

# One cache for the process. The same certificate re-uploaded costs nothing the
# second time, which during a demo is most of the uploads (design rules §6).
_cache = ExtractionCache()

CONFIRMATION_REQUIRED = (
    "Every action that moves a nomination needs an explicit confirmation. "
    "Send confirm=true once the person has actually chosen it."
)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


@router.post("/api/session", status_code=status.HTTP_201_CREATED)
def open_session(request: SessionRequest) -> dict[str, Any]:
    """Start a session for a role.

    No password is taken, because there is nothing here to authenticate against
    that would not mean holding UMS credentials. What this does provide is the
    control §5 asks for: a token the server checks on every subsequent route.
    """
    session = get_store().open_session(request.role, request.subject_id)
    return {
        "token": session.token,
        "role": session.role.value,
        "role_label": ROLE_LABELS[session.role],
        "subject_id": session.subject_id,
        # An example record for this handle, so the demonstration does not open on
        # somebody typing their own name. It is a fixture in this repository and
        # the portal says so; nothing here was read from any University system
        # (design rules §2, rules 4 and 5).
        "example_identity": identity.example_for(session.subject_id).to_json(),
        "note": (
            "This identifies a role inside this portal only. It is not a University "
            "login, and no institutional credential is collected or stored."
        ),
    }


@router.get("/api/session")
def read_session(session: CurrentSession) -> dict[str, Any]:
    """Who the caller is signed in as."""
    return {
        "role": session.role.value,
        "role_label": ROLE_LABELS[session.role],
        "subject_id": session.subject_id,
        "example_identity": identity.example_for(session.subject_id).to_json(),
    }


@router.delete("/api/session", status_code=status.HTTP_204_NO_CONTENT)
def close_session(session: CurrentSession) -> None:
    """End the session."""
    get_store().close_session(session.token)


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------



def _printed_text(data: bytes) -> str:
    """The document's text layer, used only to find the link printed on the page.

    Best effort by design. A scan carries no text layer and returns nothing, which
    costs the reviewer the printed-link check and nothing else - the issuer's own
    address is still built from the identifier. Never raises: a provenance card is
    an aid, and failing to render one must not fail the upload behind it.
    """
    try:
        text, _ = read_pdf_text(data)
    except Exception:  # noqa: BLE001 - any read failure just means no printed link
        return ""
    return text


@router.post("/api/extract")
async def extract_document(
    session: StudentSession,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Read one uploaded file through the Stage A cascade.

    The file is validated by signature inside ``extract`` before anything parses
    it, so an extension is never trusted (design rules §5). Most files never
    reach a model at all: a PDF with a text layer, and a scan local OCR can read,
    are handled on this machine for nothing.

    A failed read is a 200 carrying flags, not an error. "This scan needs a human"
    is an outcome the interface has to render, not an exception to swallow.
    """
    data = await file.read()
    extraction = extract(data, filename=file.filename or "", cache=_cache)
    text = _printed_text(data)
    # An address the issuer printed on the certificate as a QR code. For the
    # thirteen issuers that publish a search form rather than a per-record URL,
    # this is the only per-record address that exists - and it came from them, not
    # from us guessing one. Checked against their registered domains before it is
    # used for anything.
    codes = read_qr_urls(data, validate_upload(data, file.filename or "").detected_kind)
    provenance = check_issuer(verify_extraction(extraction, text, qr_urls=codes))
    suggested = suggest_categories(extraction, text)

    return {
        "document_id": extraction.document_id,
        "source_label": extraction.source_label,
        "route": extraction.route.value,
        "document_type": extraction.document_type.value,
        "fields": field_rows(extraction),
        "flags": to_json(list(extraction.flags)),
        "tokens_used": extraction.tokens_used,
        "usable": extraction.succeeded,
        "needs_review": len(extraction.fields_needing_review),
        "verification": verification_to_json(provenance),
        "suggested_categories": suggestions_to_json(suggested),
        "note": (
            "Values are read from the document as printed. Nothing here judges "
            "whether the document is genuine, and nothing here decides anything."
        ),
    }


PHOTO_MAX_EDGE = 320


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
        from io import BytesIO

        from PIL import Image

        image = Image.open(BytesIO(data))
        image = image.convert("RGB")
        image.thumbnail((PHOTO_MAX_EDGE, PHOTO_MAX_EDGE))
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=82, optimize=True)
    except Exception as error:  # a decoder failure is a bad file, not a crash
        logger.warning("Photograph could not be read: %s", error)
        raise HTTPException(
            status_code=400, detail="That image could not be read."
        ) from error

    encoded = base64.standard_b64encode(buffer.getvalue()).decode("ascii")
    return {
        "photo": f"data:image/jpeg;base64,{encoded}",
        "bytes": buffer.tell(),
        "note": (
            "Reduced to a thumbnail and re-encoded, which removes EXIF - including "
            "any location the camera recorded. It is shown to the Standing "
            "Committee alongside this nomination and nowhere else."
        ),
    }


# ---------------------------------------------------------------------------
# Nominations
# ---------------------------------------------------------------------------


def _serialise(record: Nomination, role: Role) -> dict[str, Any]:
    """One nomination as the portal sees it, with the moves this role may make."""
    return {
        "id": record.id,
        "student_id": record.student_id,
        "stage": record.stage.value,
        "stage_label": STAGE_LABELS[record.stage],
        "category": record.category,
        "title": record.title,
        "reason": record.reason,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "available_actions": [item.value for item in available_actions(role, record.stage)],
        # Stated by the student, on the queue row as well as the detail, so a
        # reviewer can tell one nomination from another without opening each.
        "identity": record.identity.to_json(),
    }


@router.post("/api/nominations", status_code=status.HTTP_201_CREATED)
def create_nomination(session: StudentSession, request: NominationRequest) -> dict[str, Any]:
    """Save a prepared draft. A draft is not a submission (design rules §2, rule 3)."""
    record = get_store().create(
        student_id=session.subject_id,
        category=request.category.value,
        title=request.title,
        payload=request.payload,
        identity=request.identity.to_domain(),
    )
    return _serialise(record, session.role)


@router.get("/api/nominations")
def list_nominations(session: WorkflowSession) -> dict[str, Any]:
    """Every nomination this role may see, newest first.

    The filtering happens in the store's query. A Head of School asking for this
    list is not sent returned nominations and then trusted to hide them.
    """
    records = get_store().visible_to(session.role, session.subject_id)
    return {
        "role": session.role.value,
        "nominations": [_serialise(item, session.role) for item in records],
        "queue_note": _queue_note(session.role),
    }


def _queue_note(role: Role) -> str:
    """What this queue contains, said plainly on the screen that shows it."""
    if role is Role.STUDENT:
        return "Your nominations, at every stage."
    if role is Role.COMMITTEE:
        return (
            "Nominations awaiting the Standing Committee, and those it has already "
            "handled. Returning one ends it here; it does not reach the Head of School."
        )
    return (
        "Nominations the Standing Committee has passed on. Anything the Committee "
        "returned is not in this queue and never was."
    )


def _verification_points(record) -> list[dict[str, str]]:
    """Identity, then the record figures this claim rests on, then the issuers.

    Ordered the way a reviewer works: establish who this is, confirm the numbers
    the rule turns on, then open the issuer's page for anything the student
    attached. Nothing here is a decision and no point asserts anything is wrong -
    each names a value and the source to compare it against (design rules §2,
    rule 2).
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

    return points


@router.get("/api/nominations/{nomination_id}")
def read_nomination(session: WorkflowSession, nomination_id: str) -> dict[str, Any]:
    """One nomination, its prepared content, and its full history."""
    store = get_store()
    if not store.can_see(session.role, session.subject_id, nomination_id):
        # Deliberately the same answer as a genuinely absent record: whether a
        # nomination exists is itself something a reviewer should not learn from
        # a portal they have no standing in.
        raise HTTPException(status_code=404, detail="No such nomination.")

    record = store.get(nomination_id)
    assert record is not None  # can_see already established it
    return {
        **_serialise(record, session.role),
        "payload": record.payload,
        # Named checks rather than a general "verify this": a reviewer's time
        # should go on deciding, not on working out what to look up (§11).
        "verify_in_ums": [
            {"field": field, "label": LABELS.get(field, field), "prompt": prompt}
            for field, prompt in VERIFY_IN_UMS
        ],
        # The list this reviewer works through, and what has already been ticked
        # on it. Assembled here rather than stored whole: the record points were
        # computed when the draft was prepared, the identity points depend on
        # whether the student stated one, and the issuer points depend on what was
        # actually uploaded afterwards.
        "verification_points": _verification_points(record),
        # Sent to every role that can see the nomination, because the point of
        # recording a tick is that the Head of School reads the Committee's work
        # rather than repeating it.
        "checks": store.checks_for(nomination_id),
        "history": [
            {
                "actor_role": event.actor_role.value,
                "actor_label": ROLE_LABELS[event.actor_role],
                "action": event.action.value,
                "from_stage": STAGE_LABELS[event.source],
                "to_stage": STAGE_LABELS[event.destination],
                "reason": event.reason,
                "at": event.at.isoformat(timespec="seconds"),
                "line": event.describe(),
            }
            for event in store.history(nomination_id)
        ],
    }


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
    and 6). It exists so the Head of School can see what the Standing Committee
    already verified instead of verifying it a second time.

    Reviewers only. A student cannot mark their own claim as checked, which is why
    this route takes a reviewer session rather than any session at all.
    """
    store = get_store()
    if not store.can_see(session.role, session.subject_id, nomination_id):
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
    return {"checks": store.checks_for(nomination_id)}


@router.put("/api/nominations/{nomination_id}")
def update_nomination(
    session: StudentSession, nomination_id: str, request: NominationRequest
) -> dict[str, Any]:
    """Replace a draft's content. Only the owner, and only while it is a draft."""
    store = get_store()
    record = store.get(nomination_id)
    if record is None or record.student_id != session.subject_id:
        raise HTTPException(status_code=404, detail="No such nomination.")

    try:
        updated = store.update_draft(
            nomination_id, request.payload, request.title, request.identity.to_domain()
        )
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _serialise(updated, session.role)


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
    if not store.can_see(session.role, session.subject_id, nomination_id):
        raise HTTPException(status_code=404, detail="No such nomination.")

    if not request.confirm:
        raise HTTPException(status_code=400, detail=CONFIRMATION_REQUIRED)

    try:
        updated = store.apply(
            nomination_id,
            role=session.role,
            actor_id=session.subject_id,
            action=request.action,
            reason=request.reason,
        )
    except TransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error

    return {
        **_serialise(updated, session.role),
        "outcome": _outcome_note(request.action, updated.stage),
    }


def _outcome_note(action: Action, stage: Stage) -> str:
    """What just happened, in the words the person on the screen needs."""
    if action is Action.SUBMIT:
        return (
            "Submitted to the Standing Committee. Nothing has been decided, and "
            "nothing has been written to any University system."
        )
    if action is Action.APPROVE and stage is Stage.HOD_REVIEW:
        return "Passed to the Head of School."
    if action is Action.APPROVE and stage is Stage.ACCEPTED:
        return "Accepted by the Head of School."
    if action is Action.RETURN:
        return (
            "Returned to the student with the reason recorded. It does not go "
            "further up the chain until it is resubmitted."
        )
    return "Reopened as a draft. It can be edited and submitted again."


@router.get("/api/nominations/{nomination_id}/history")
def read_history(session: WorkflowSession, nomination_id: str) -> dict[str, Any]:
    """The audit trail on its own, for the history panel.

    Append-only: nothing in this system updates or deletes an entry, so a decision
    cannot be quietly rewritten after the fact (design rules §5).
    """
    store = get_store()
    if not store.can_see(session.role, session.subject_id, nomination_id):
        raise HTTPException(status_code=404, detail="No such nomination.")
    return {
        "nomination_id": nomination_id,
        "entries": [
            {
                "actor_label": ROLE_LABELS[event.actor_role],
                "action": event.action.value,
                "at": event.at.isoformat(timespec="seconds"),
                "line": event.describe(),
            }
            for event in store.history(nomination_id)
        ],
    }


# Kept out of the student and reviewer paths: it exists so tests and the console
# can assert the chain, not because a portal screen needs it.
@router.get("/api/workflow")
def describe_workflow(_: Annotated[object, Depends(require(Role.COMMITTEE, Role.HOD))]) -> dict:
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
    """Attach one already-read document to the student's own nomination."""
    store = get_store()
    record = store.get(nomination_id)
    if record is None or record.student_id != session.subject_id:
        raise HTTPException(status_code=404, detail="No such nomination.")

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

    extraction = extract(data, filename=file.filename or "", cache=_cache)
    store.attach_evidence(
        nomination_id=nomination_id,
        document_id=extraction.document_id,
        media_type=media_type,
        label=extraction.source_label,
        body=data,
    )
    return {
        "document_id": extraction.document_id,
        "label": extraction.source_label,
        "media_type": media_type,
        "size": len(data),
        "note": (
            "Held while this nomination is under review, and deleted when a final "
            "decision is recorded (design rules section 5)."
        ),
    }


@router.get("/api/nominations/{nomination_id}/evidence")
def list_evidence(session: WorkflowSession, nomination_id: str) -> dict[str, Any]:
    """What can be opened for this nomination, without the bytes."""
    store = get_store()
    if not store.can_see(session.role, session.subject_id, nomination_id):
        raise HTTPException(status_code=404, detail="No such nomination.")

    held = store.list_evidence(nomination_id)
    return {
        "nomination_id": nomination_id,
        "documents": [
            {
                "document_id": item.document_id,
                "label": item.label,
                "media_type": item.media_type,
                "size": item.size,
                "url": f"/api/nominations/{nomination_id}/evidence/{item.document_id}",
            }
            for item in held
        ],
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
    if not store.can_see(session.role, session.subject_id, nomination_id):
        raise HTTPException(status_code=404, detail="No such nomination.")

    held = store.read_evidence(nomination_id, document_id)
    if held is None:
        raise HTTPException(status_code=404, detail="That page is no longer held.")

    if held.media_type not in INLINE_MEDIA_TYPES:  # pragma: no cover - write path refuses these
        raise HTTPException(status_code=415, detail="That page cannot be shown inline.")

    return Response(
        content=held.body,
        media_type=held.media_type,
        headers={
            "Content-Disposition": "inline",
            # Without this a browser may decide the bytes are something other than
            # what they were served as, which is the whole of the risk here.
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
