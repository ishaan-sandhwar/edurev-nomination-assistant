"""A reviewer's short note written out in clear English, for them to check.

One route, for the two reviewing desks. It takes the few words a reviewer typed and
the move they are about to make, and returns a message for the student - which
the reviewer can change, and which goes nowhere until they confirm the decision
through the ordinary action route (design rules §2, rule 6). Beside it, each
reviewer's phrasebook: what the writer has learned of how they write, which they
can read and forget, line by line or all at once.

Scoped like every reviewer route: a nomination the caller cannot see is a 404, so
nobody can use this to learn a category or a stage they have no business with.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from src.analytics.facts import category_label
from src.api.models import GrantIn
from src.api.security import ReviewerSession
from src.committee import note_style
from src.committee.decision_note import MAX_NOTE, write_note
from src.workflow import grant as grants
from src.workflow.models import Action, Role
from src.workflow.store import Nomination, get_store

router = APIRouter()


class NoteIn(BaseModel):
    """What a reviewer typed, and the move it goes with."""

    model_config = ConfigDict(extra="forbid")

    nomination_id: str = Field(min_length=1, max_length=40)
    action: Action
    text: str = Field(min_length=1, max_length=MAX_NOTE)
    # What the Committee member has picked so far in the same box, when passing the
    # nomination on. Read only for that move; the Category Incharge's comes from the
    # nomination itself.
    grant: GrantIn | None = None


def grant_for(role: Role, body: NoteIn, record: Nomination) -> grants.Grant | None:
    """The grant this note is about: the one being picked, or the one already made.

    A grant still being filled in is no grant yet, and the note is written without
    one rather than refused.
    """
    if role is Role.COMMITTEE:
        if body.action is not Action.APPROVE or body.grant is None:
            return None
        try:
            return grants.checked(body.grant.exemption, body.grant.course, body.grant.cas)
        except ValueError:
            return None
    return grants.from_json(record.granted)


@router.post("/api/review/note")
async def write_out(session: ReviewerSession, body: NoteIn) -> dict[str, Any]:
    """The reviewer's words as a message to the student, checked by the rules in
    ``src/committee/decision_note.py``, or their own words back with the reason."""
    store = get_store()
    if not store.can_see(session.role, session.subject_id, body.nomination_id, session.category):
        raise HTTPException(status_code=404, detail="No such nomination.")
    record = store.get(body.nomination_id)
    if record is None:  # pragma: no cover - can_see found it a moment ago
        raise HTTPException(status_code=404, detail="No such nomination.")
    written = await run_in_threadpool(
        write_note,
        body.text,
        body.action,
        category_label(record.category),
        None,
        session.subject_id,
        session.role,
        grant_for(session.role, body, record),
    )
    return written.to_json()


# A reviewer's phrasebook: what the writer has kept of how they write. Each reviewer
# reads and forgets only their own lines; nobody else's are reachable from here.


@router.get("/api/review/note-style")
async def my_phrasebook(session: ReviewerSession) -> dict[str, Any]:
    """Every line the writer keeps for this reviewer, newest first."""
    kept = await run_in_threadpool(note_style.lines, session.subject_id)
    return {"lines": kept, "limit": note_style.KEEP_PER_REVIEWER}


@router.delete("/api/review/note-style/{line_id}")
async def forget_line(session: ReviewerSession, line_id: int) -> dict[str, Any]:
    """Forget one of this reviewer's lines. Another reviewer's line is not found."""
    if not await run_in_threadpool(note_style.forget, session.subject_id, line_id):
        raise HTTPException(status_code=404, detail="No such line.")
    return {"forgotten": 1}


@router.delete("/api/review/note-style")
async def forget_everything(session: ReviewerSession) -> dict[str, Any]:
    """Forget every line kept for this reviewer."""
    return {"forgotten": await run_in_threadpool(note_style.forget_all, session.subject_id)}


__all__ = ["router"]
