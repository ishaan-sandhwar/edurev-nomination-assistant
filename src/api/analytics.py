"""The analytics desks, as HTTP: the page, the reports, and the assistant.

Three desks call these routes - a Head of Department, the Head of School and the
Coordinator of School - and every route decides the caller's reach from their
session before anything is read (``src/analytics/scope.py``). A Faculty Member on
the Committee, a Category Incharge, a student and the Internal Team are refused.

Nothing here moves a nomination or writes to any University system. Every file
handed out is built in memory and recorded in the security log with who took it,
because a report with names in it is the most sensitive thing this portal serves
in one piece (design rules §5).
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from src.analytics import assistant, metrics, reports
from src.analytics.facts import OUTCOME_LABELS, OUTCOMES, Snapshot, build_snapshot, to_ist
from src.analytics.reasons import SummaryRequest, cached, summarise
from src.analytics.scope import NotAnAnalyticsDesk, Reach, Viewer, viewer_for
from src.api.hardening import client_address
from src.api.security import require
from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import Category
from src.workflow import security_log
from src.workflow.models import Role
from src.workflow.store import Session

logger = logging.getLogger(__name__)

router = APIRouter()

AnalyticsSession = Annotated[Session, Depends(require(Role.COMMITTEE, Role.HOS, Role.COS))]

SCHOOL_ONLY = (
    "This is for the Head of School and the Coordinator of School. A Head of "
    "Department's analytics show students by how many nominations they submitted, "
    "without outcomes beside names."
)


def _viewer(session: Session) -> Viewer:
    """The analytics desk behind a session, or 403 for a desk that has none."""
    try:
        return viewer_for(session)
    except NotAnAnalyticsDesk as error:
        raise HTTPException(status_code=403, detail=str(error)) from None


def _date(value: str | None, name: str) -> date | None:
    """A "YYYY-MM-DD" query value, or a 422 naming it."""
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{name} is a date, like 2026-09-01.") from None


def _snapshot(
    viewer: Viewer,
    period: str,
    start: str | None,
    end: str | None,
    categories: list[str] | None,
    departments: list[str] | None,
    outcomes: list[str] | None,
) -> tuple[Snapshot, Snapshot]:
    """The reader's whole snapshot, and the same narrowed to what they chose."""
    if period not in assistant.PERIODS:
        raise HTTPException(status_code=422, detail="That is not a period this page offers.")
    known_categories = {category.value for category in Category}
    unknown = [item for item in categories or [] if item not in known_categories]
    if unknown:
        raise HTTPException(status_code=422, detail="That is not a category this portal knows.")
    if any(item not in OUTCOMES for item in outcomes or []):
        raise HTTPException(status_code=422, detail="That is not an outcome this page offers.")
    whole = build_snapshot(viewer)
    chosen = tuple(departments or [])
    if chosen:
        if viewer.reach is not Reach.SCHOOL:
            raise HTTPException(status_code=403, detail="Your analytics cover your own department.")
        if any(item not in whole.departments for item in chosen):
            raise HTTPException(
                status_code=422, detail="That is not a department this portal knows."
            )
    request = assistant.Request(
        period=period,
        start=_date(start, "from"),
        end=_date(end, "to"),
        categories=tuple(categories or []),
        outcomes=tuple(outcomes or []),
        departments=chosen,
    )
    today = to_ist(whole.generated_at).date()  # type: ignore[union-attr]
    return whole, whole.narrowed(request.filters(today))


# The narrowing every read route takes, as query parameters.
Period = Annotated[str, Query(max_length=20)]
DateParam = Annotated[str | None, Query(max_length=10)]
Many = Annotated[list[str] | None, Query(max_length=20)]


def _options(snapshot: Snapshot) -> dict[str, Any]:
    """What the page's filters may choose from."""
    return {
        "periods": [{"key": key, "label": label} for key, label in assistant.PERIODS.items()],
        "categories": [
            {"value": category.value, "label": label} for category, label in CATEGORY_LABELS.items()
        ],
        "outcomes": [{"value": key, "label": OUTCOME_LABELS[key]} for key in OUTCOMES],
        "departments": list(snapshot.departments) if snapshot.viewer.reach is Reach.SCHOOL else [],
    }


def _summary_request(whole: Snapshot, narrowed: Snapshot) -> SummaryRequest:
    """What a rejection summary for this page is written from."""
    return SummaryRequest(
        reasons=metrics.reasons_of(narrowed),
        scope=f"{narrowed.viewer.scope_label} · {narrowed.filters.describe()}",
        names=metrics.student_names(whole),
    )


def _assistant_on() -> bool:
    """Whether the local model is switched on here - said on the page, never assumed."""
    from src.committee.local_polish import LocalPolisher, enabled

    return enabled() and LocalPolisher.available()


@router.get("/api/analytics/overview")
def overview(
    session: AnalyticsSession,
    period: Period = "all",
    start: Annotated[str | None, Query(alias="from", max_length=10)] = None,
    end: Annotated[str | None, Query(alias="to", max_length=10)] = None,
    category: Many = None,
    department: Many = None,
    outcome: Many = None,
) -> dict[str, Any]:
    """Every section of the analytics page, for this desk's reach and filters."""
    viewer = _viewer(session)
    whole, narrowed = _snapshot(viewer, period, start, end, category, department, outcome)
    summary_request = _summary_request(whole, narrowed)
    written = cached(summary_request.reasons, summary_request.scope)
    return {
        **metrics.overview(narrowed),
        "reports": reports.available(narrowed),
        "options": _options(whole),
        "summary": written.to_json() if written is not None else None,
        "assistant_on": _assistant_on(),
    }


@router.get("/api/analytics/students")
def students(
    session: AnalyticsSession,
    query: Annotated[str, Query(max_length=80)] = "",
    period: Period = "all",
    start: Annotated[str | None, Query(alias="from", max_length=10)] = None,
    end: Annotated[str | None, Query(alias="to", max_length=10)] = None,
    category: Many = None,
    department: Many = None,
    outcome: Many = None,
) -> dict[str, Any]:
    """Every student in reach with what was decided. The school-wide desks only."""
    viewer = _viewer(session)
    if viewer.reach is not Reach.SCHOOL:
        raise HTTPException(status_code=403, detail=SCHOOL_ONLY)
    _, narrowed = _snapshot(viewer, period, start, end, category, department, outcome)
    rows = metrics.students(narrowed)
    wanted = " ".join(query.casefold().split())
    if wanted:
        rows = [
            row
            for row in rows
            if wanted in row["name"].casefold()
            or wanted in row["registration_number"]
            or wanted in row["programme"].casefold()
        ]
    return {"students": rows, "total": len(rows)}


@router.get("/api/analytics/students/{registration_number}")
def student(session: AnalyticsSession, registration_number: str) -> dict[str, Any]:
    """One student's nominations, for the school-wide desks' drill-down."""
    viewer = _viewer(session)
    if viewer.reach is not Reach.SCHOOL:
        raise HTTPException(status_code=403, detail=SCHOOL_ONLY)
    record = metrics.student_record(build_snapshot(viewer), registration_number[:20])
    if record is None:
        raise HTTPException(status_code=404, detail="No such student here.")
    return record


class FiltersIn(BaseModel):
    """The narrowing a POST route takes in its body."""

    model_config = ConfigDict(extra="forbid")

    period: str = Field(default="all", max_length=20)
    start: str | None = Field(default=None, alias="from", max_length=10)
    end: str | None = Field(default=None, alias="to", max_length=10)
    categories: list[str] = Field(default_factory=list, max_length=20)
    departments: list[str] = Field(default_factory=list, max_length=20)
    outcomes: list[str] = Field(default_factory=list, max_length=20)


@router.post("/api/analytics/reasons/summary")
async def write_summary(session: AnalyticsSession, body: FiltersIn) -> dict[str, Any]:
    """Why claims were not accepted, written by the local model from the reasons.

    Takes the GPU for some seconds on the laptop, so it runs when asked rather than
    on every page load, and is kept once written (``reasons.py``).
    """
    viewer = _viewer(session)
    whole, narrowed = _snapshot(
        viewer, body.period, body.start, body.end, body.categories, body.departments, body.outcomes
    )
    request = _summary_request(whole, narrowed)
    written = await run_in_threadpool(summarise, request)
    return written.to_json()


def _send(built: reports.ReportFile, session: Session, http: Request, what: str) -> Response:
    """A built report as a download, recorded in the security log with who took it."""
    security_log.record(
        "report_downloaded",
        severity=security_log.INFO,
        client=client_address(http.scope),
        subject=f"{session.role.value}:{session.subject_id}",
        detail=f"{what}: {built.filename}, {built.rows} rows",
    )
    return Response(
        content=built.body,
        media_type=built.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{built.filename}"',
            "X-Report-Rows": str(built.rows),
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/analytics/report")
def download_report(
    session: AnalyticsSession,
    http: Request,
    kind: Annotated[str, Query(max_length=20)] = "master",
    output: Annotated[str, Query(alias="format", max_length=5)] = "xlsx",
    style: Annotated[str, Query(max_length=10)] = "designed",
    period: Period = "all",
    start: Annotated[str | None, Query(alias="from", max_length=10)] = None,
    end: Annotated[str | None, Query(alias="to", max_length=10)] = None,
    category: Many = None,
    department: Many = None,
    outcome: Many = None,
) -> Response:
    """One report - the master or a particular one - as Excel or CSV."""
    viewer = _viewer(session)
    if output not in ("xlsx", "csv"):
        raise HTTPException(status_code=422, detail="A report is an Excel file (xlsx) or CSV.")
    if style not in ("designed", "plain"):
        raise HTTPException(status_code=422, detail="A workbook is designed or plain.")
    _, narrowed = _snapshot(viewer, period, start, end, category, department, outcome)
    try:
        built = reports.build(kind, narrowed, output, designed=style == "designed")
    except reports.UnknownReport:
        raise HTTPException(
            status_code=404, detail="There is no such report for this desk."
        ) from None
    return _send(built, session, http, f"{kind} report")


class QuestionIn(BaseModel):
    """One question to the assistant."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=2, max_length=assistant.MAX_QUESTION)


@router.post("/api/analytics/ask")
async def ask(session: AnalyticsSession, body: QuestionIn) -> dict[str, Any]:
    """Answer a question about the analytics, and build any file it asks for.

    The model reads the question on this machine and fills a request from fixed
    lists; the server computes the answer from this desk's own reach
    (``src/analytics/assistant.py``). The question itself is not logged: it may name
    a student.
    """
    viewer = _viewer(session)
    whole = build_snapshot(viewer)
    answered = await run_in_threadpool(assistant.answer, body.question, whole)
    logger.info("The assistant answered a %s question (%s).", viewer.reach.value, answered.method)
    return answered.to_json()


@router.get("/api/analytics/files/{token}")
def take_file(session: AnalyticsSession, http: Request, token: str) -> Response:
    """A file the assistant offered this desk, built now from this desk's own reach."""
    viewer = _viewer(session)
    stored = assistant.SHELF.take(token[:64], session.subject_id)
    if stored is None:
        raise HTTPException(
            status_code=404,
            detail="That file is no longer held. Ask the assistant for it again.",
        )
    request, report_key, detail = assistant.request_from_json(stored)
    whole = build_snapshot(viewer)
    narrowed = whole.narrowed(request.filters(to_ist(whole.generated_at).date()))  # type: ignore[union-attr]
    try:
        built = reports.build(report_key, narrowed, request.output, request.designed, detail=detail)
    except reports.UnknownReport:
        raise HTTPException(
            status_code=404, detail="There is no such report for this desk."
        ) from None
    return _send(built, session, http, "assistant file")


__all__ = ["router"]
