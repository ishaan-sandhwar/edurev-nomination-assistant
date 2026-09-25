"""A reviewer's short note written out in clear English, for them to check.

One route, for the two reviewing desks. It takes the few words a reviewer typed and
the move they are about to make, and returns a message for the student - which
the reviewer can change, and which goes nowhere until they confirm the decision
through the ordinary action route (design rules §2, rule 6).

Scoped like every reviewer route: a nomination the caller cannot see is a 404, so
nobody can use this to learn a category or a stage they have no business with.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from src.analytics.facts import category_label
from src.api.security import ReviewerSession
from src.committee.decision_note import MAX_NOTE, write_note
from src.workflow.models import Action
from src.workflow.store import get_store

router = APIRouter()


class NoteIn(BaseModel):
    """What a reviewer typed, and the move it goes with."""

    model_config = ConfigDict(extra="forbid")

    nomination_id: str = Field(min_length=1, max_length=40)
    action: Action
    text: str = Field(min_length=1, max_length=MAX_NOTE)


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
        write_note, body.text, body.action, category_label(record.category)
    )
    return written.to_json()


__all__ = ["router"]
