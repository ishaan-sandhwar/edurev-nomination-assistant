"""HTTP layer over the nomination assistant.

    uvicorn src.api.main:app --reload

The rule engine, the checklist, the review worklist and the retrievers are all
plain Python and stay that way. This module validates a request, calls them, and
serialises what comes back. It adds no rule and makes no decision.

Design notes worth keeping:

* **One round trip.** ``POST /api/prepare`` returns eligibility, the document
  packet, the committee worklist and the course suggestions together. Four
  endpoints would produce a loading waterfall in the browser, and a waterfall is
  what "the demo felt laggy" actually means.
* **The corpus is a file drop.** Course mapping reads ``data/processed/courses.json``
  when it exists and falls back to the synthetic development fixture otherwise,
  reporting ``reportable: false`` either way until the real catalogue is present.
  When the catalogue arrives, nothing here changes.
* **Read-only.** There is no write endpoint, no submission endpoint, and no
  decision endpoint, because the system holds no such authority
  (design rules §2).
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.api import admin, analytics, decision_notes, portal, routing
from src.api.hardening import (
    BodyLimitMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    TrustedHostMiddleware,
    client_address,
)
from src.api.integrity import seal_prepared
from src.api.models import PrepareRequest, ProfileIn
from src.api.security import TOKEN_HEADER, StudentSession
from src.api.serialize import eligibility_to_json, packet_to_json, review_to_json, to_json
from src.committee import local_polish
from src.committee.note import note_to_json, read_note
from src.committee.review import build_review_checklist, build_verification_points
from src.documents.checklist import build_checklist, missing_documents
from src.eligibility.constants import (
    CATEGORY_LABELS,
    CRITERIA_PENDING_CATEGORIES,
    DOCUMENTED_CATEGORIES,
)
from src.eligibility.matrices import typed_grade_up
from src.env import load as load_env
from src.extraction import pdfium_guard
from src.mapping import syllabus
from src.mapping.corpus import CourseCorpus, load_corpus
from src.mapping.retrieval import EmbeddingRetriever, Retriever, TfidfRetriever
from src.schemas import Category
from src.workflow import security_log
from src.workflow.store import get_store

# The app object is built at import time, so the environment is read first.
load_env()

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REAL_CORPUS_PATH = PROJECT_ROOT / "data" / "processed" / "courses.json"
FIXTURE_CORPUS_PATH = PROJECT_ROOT / "tests" / "fixtures" / "courses_synthetic.json"

# The Vite dev server, on loopback or on this machine's address on the local
# network. The second matters: demonstrating on a phone means the browser asks
# for http://192.168.x.x:5173, and a fixed loopback allowlist blocks every request
# it makes before the request leaves the handset.
#
# Only loopback and the three private ranges are accepted, and only on the ports
# Vite serves from (dev 5173/5174, preview 4173). A public origin never matches,
# and neither does some other program on the same network - a page on
# http://192.168.1.50:8080 is not this portal. Production serves the built bundle
# from the same origin and makes no cross-origin request at all.
DEV_ORIGIN_PATTERN = (
    r"^https?://("
    r"localhost"
    r"|127\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|\[::1\]"
    r"|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"):(5173|5174|4173)$"
)
# Other origins that may call this API from a browser, comma-separated - a tunnel
# serving the dev frontend, say. Unset is the right value for a built frontend.
CORS_ORIGINS_ENV = "PORTAL_CORS_ORIGINS"
# FastAPI's interactive API explorer (/docs, /redoc, /openapi.json). Off unless set:
# it is a map of every route and every field, which is a gift to anyone probing.
API_DOCS_ENV = "PORTAL_API_DOCS"


def _api_docs_enabled() -> bool:
    """Whether /docs, /redoc and /openapi.json are served."""
    return os.environ.get(API_DOCS_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _cors_origins() -> list[str]:
    """The extra origins named in PORTAL_CORS_ORIGINS."""
    raw = os.environ.get(CORS_ORIGINS_ENV, "")
    return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]

DISCLAIMER = (
    "This service prepares a draft. It never approves, rejects, submits, or writes "
    "to any institutional system. Every decision stays with the Standing Committee "
    "and the Category Incharge."
)

@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Load the corpus and the encoder before the server reports itself ready.

    Encoding the corpus takes about ten seconds. Left until the first request,
    that lands on whoever first types into the form, and a mapping panel that
    takes ten seconds to appear reads as a broken page rather than a warm cache.
    Paying it here means uvicorn announces itself only when it can actually answer.

    A failure is not fatal. ``get_retriever`` already falls back to TF-IDF and logs
    why; warming early only moves that decision to startup, where the log is read.

    The note rewriter is warmed only when POLISH_WARM is set. Its weights are far
    larger than the encoder's and most sessions never write a note, so the default
    is to leave them until something actually asks - see ``local_polish.warm``.
    """
    corpus, is_catalogue = get_corpus()
    logger.info(
        "Corpus: %d course(s), %s",
        len(corpus),
        "the real catalogue" if is_catalogue else "the synthetic fixture",
    )
    retriever = get_retriever()
    # The same encoder reads what a claim is about for routing (src/routing/classify.py):
    # a patent that names no keyword of its domain is still near it in meaning.
    if isinstance(retriever, EmbeddingRetriever):
        from src.routing import classify

        classify.use_encoder(
            lambda texts: retriever.model.encode(
                list(texts),
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        )

    if local_polish.warm_at_startup():
        logger.info("POLISH_WARM is set; loading the note rewriter before serving.")
        started = time.perf_counter()
        if local_polish.warm():
            logger.info("Note rewriter ready in %.1fs.", time.perf_counter() - started)

    # Pages held with no reading kept under the current reading rules - uploaded
    # before a rules change, or before readings were kept at all - are read in the
    # background now rather than on a reviewer's first click (portal.read_ahead).
    queued = portal.read_ahead_held(get_store())
    if queued:
        logger.info("Reading ahead the pages of %d nomination(s).", queued)

    # PDFium draws pages in a helper process (src/extraction/pdfium_guard.py).
    # Started now, so that the first upload does not wait for it and one that
    # cannot start is in the log at startup; and off the event loop, because a
    # helper that is not coming takes a minute to give up on.
    threading.Thread(target=pdfium_guard.start_helper, daemon=True, name="pdf-helper").start()

    yield


_docs = _api_docs_enabled()
app = FastAPI(
    title="EDU Revolution nomination assistant",
    description=DISCLAIMER,
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_origin_regex=DEV_ORIGIN_PATTERN,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", TOKEN_HEADER],
    # A browser hides every response header but the safelisted six from the page
    # that fetched it. The decision sheet is served cross-origin in development
    # (Vite on 5173, this on 8000), and without these two the download lands with
    # a generic filename and the screen reports a count of zero for a file that
    # is not empty. Nothing sensitive is exposed: one is the filename, the other
    # is a row count the page could have derived from its own queue.
    expose_headers=["Content-Disposition", "X-Decision-Count", "X-Report-Rows"],
)
# Added innermost first: each wraps everything added before it, so a request meets
# them in the reverse order - headers on every answer, then the host check, the
# rate limit and the body limit, and only then CORS and a route (src/api/hardening.py).
app.add_middleware(BodyLimitMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(TrustedHostMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

# Both portals. Authorization lives on the routes themselves, not here.
app.include_router(portal.router)

# The internal team's benefit catalogue. Every route inside requires Role.ADMIN,
# checked on the route rather than by the screen declining to draw a button.
app.include_router(admin.router)

# Heads of Department's routing profiles, and students' allocations (src/routing).
app.include_router(routing.router)

# The analytics desks: a Head of Department, the Head of School and the
# Coordinator of School (src/analytics). Each route settles the caller's reach.
app.include_router(analytics.router)

# A reviewer's short note written out in clear English, for them to check.
app.include_router(decision_notes.router)


def mount_built_frontend() -> bool:
    """Serve the built React bundle from this process, when there is one.

    Development runs two servers - uvicorn and Vite - which is what the README
    describes and what gives hot reload. A container has no Vite, so the built
    bundle is served here instead and the whole application is one port.

    Mounted after the API routes so a route can never be shadowed by a file, and
    only when `frontend/dist` actually exists: a checkout that has not run
    `npm run build` still serves the API rather than failing to start.
    """
    from pathlib import Path

    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (dist / "index.html").exists():
        logger.info("No built frontend at %s; serving the API only.", dist)
        return False

    from fastapi.staticfiles import StaticFiles

    # html=True makes unknown paths fall back to index.html, which is what a
    # single-page application needs for a deep link to resolve.
    app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")
    logger.info("Serving the built frontend from %s", dist)
    return True


@lru_cache(maxsize=1)
def get_corpus() -> tuple[CourseCorpus, bool]:
    """Load the course corpus once. Returns the corpus and whether it is the real one."""
    if REAL_CORPUS_PATH.exists():
        logger.info("Loading course catalogue from %s", REAL_CORPUS_PATH)
        return load_corpus(REAL_CORPUS_PATH), True
    logger.warning(
        "No course catalogue at %s - falling back to the synthetic development fixture. "
        "Course-mapping results will report reportable=false.",
        REAL_CORPUS_PATH,
    )
    return load_corpus(FIXTURE_CORPUS_PATH), False


@lru_cache(maxsize=1)
def get_retriever() -> Retriever:
    """The retriever the portal ranks with: sentence embeddings, TF-IDF if they fail.

    Embeddings are the method Stage C is built on and the one the portal should
    show. TF-IDF is not deleted for it - design rules §13 asks that every model
    claim carry a baseline, and a baseline that cannot be run is not a baseline.
    It stays as the comparison ``demo_mapping.py`` scores both against, and as the
    fallback here.

    The fallback is the reason this is wrapped rather than constructed directly. A
    missing sentence-transformers install, a model not yet downloaded, or a machine
    with no working GPU path are all recoverable: TF-IDF needs none of them and
    ranks the same corpus. Losing the better method is worth a warning in the log;
    a portal that cannot rank a course at all is not.

    Cached because the corpus is encoded once at construction. Doing that per
    request would put a model load in front of every keystroke in the form.
    """
    corpus, _ = get_corpus()
    try:
        retriever = EmbeddingRetriever(corpus)
    except Exception:  # noqa: BLE001 - any failure to load falls back, none is fatal
        logger.warning(
            "Sentence embeddings are unavailable, so course mapping is running on the "
            "TF-IDF baseline. Ranking still works; it is the weaker of the two.",
            exc_info=True,
        )
        return TfidfRetriever(corpus)
    logger.info("Course mapping is running on %s", retriever.name)
    return retriever


@app.get("/api/health")
def health() -> dict[str, Any]:
    """Liveness, plus whether the real catalogue is loaded."""
    corpus, is_real = get_corpus()
    return {
        "status": "ok",
        "course_count": len(corpus),
        "corpus_is_catalogue": is_real,
        "disclaimer": DISCLAIMER,
    }


@app.get("/api/courses")
def courses() -> dict[str, Any]:
    """The courses this system holds, so a student picks one instead of typing it.

    Read-only, and it is this system's own corpus rather than a University
    catalogue: `data/processed/courses.json` is a file drop, and what is in it is
    what the retriever ranks against. `described` says whether a course carries
    syllabus text beyond its title, which is the difference between a mapping
    that means something and a title match.

    The list is a convenience, never a constraint. A student whose course is not
    in it must still be able to name it, so the field that reads this accepts a
    typed code as well (design rules §2, rule 7 - the system offers help, it does
    not narrow what someone is allowed to claim).
    """
    corpus, is_catalogue = get_corpus()
    return {
        "courses": [
            {
                "code": course.code,
                "title": course.title,
                "credits": course.credits,
                "described": course.is_described,
            }
            for course in sorted(corpus, key=lambda item: item.code)
        ],
        "is_catalogue": is_catalogue,
    }


@app.get("/api/categories")
def categories() -> dict[str, Any]:
    """Every category the portal offers, and whether criteria are published for it."""
    return {
        "documented": [
            {"value": category.value, "label": CATEGORY_LABELS[category]}
            for category in DOCUMENTED_CATEGORIES
        ],
        "criteria_pending": [
            {"value": category.value, "label": CATEGORY_LABELS[category]}
            for category in CRITERIA_PENDING_CATEGORIES
        ],
        "note": (
            "The portal lists 13 categories. The guide's text says 11 and details 10. "
            "No criteria are invented for the three that publish none."
        ),
    }


@app.post("/api/categories/open")
def open_categories(standing: ProfileIn, session: StudentSession) -> dict[str, Any]:
    """Which categories this standing can apply under, and for the rest, why not.

    Read before anything is claimed, so a student whose CGPA misses a category's bar
    is told so on the category's tile rather than after uploading a packet for it
    (``src/eligibility/gate.py``, 26 September 2026). Behind a student session like
    /api/prepare; nothing is stored and nothing is logged - the standing is the
    student's own, stated for this one answer.
    """
    from src.eligibility.gate import check_standing

    profile = standing.to_domain()
    return {
        "categories": {
            category.value: check_standing(category, profile).to_json()
            for category in (*DOCUMENTED_CATEGORIES, *CRITERIA_PENDING_CATEGORIES)
        }
    }


@app.get("/api/grade-upgradation/learned")
def grade_upgradation_learned(session: StudentSession) -> dict[str, Any]:
    """Levels the Committee has accepted that the published table does not print.

    Separate from the routes above, which are the University's own table and public:
    these are words students typed, offered only after the Committee accepted them
    and two different students used them (src/learning/typed_levels.py), and only
    to a signed-in student.
    """
    from src.eligibility.matrices import OTHER_ROUTE, GradeUpCategory
    from src.learning.typed_levels import get_typed_levels

    store = get_typed_levels()
    learned = {
        route: [item.to_json() for item in store.offered(route)]
        for route in (*(item.value for item in GradeUpCategory), OTHER_ROUTE)
    }
    return {"learned": {route: items for route, items in learned.items() if items}}


@app.get("/api/grade-upgradation/routes")
def grade_upgradation_routes() -> dict[str, Any]:
    """The nine achievement types Grade Upgradation grades, and the levels of each.

    Served rather than hard-coded in the browser for the same reason the checklist
    is: the table is transcribed once, in ``matrices.py``, and a second copy in
    TypeScript would drift from it silently the first time a row changed.
    """
    from src.eligibility.matrices import GradeUpCategory, grade_up_rows

    return {
        "routes": [
            {
                "value": route.value,
                "label": route.label,
                "levels": [row.level for row in grade_up_rows(route)],
            }
            for route in GradeUpCategory
        ],
        "note": (
            "Position matters and participation alone earns nothing. A level the table "
            "does not grade is reported as having no row, never as a refusal."
        ),
    }


@app.get("/api/checklist/{category}")
def checklist(category: Category) -> dict[str, Any]:
    """The document checklist for one category, before anything is supplied.

    The browser needs this to render "which of these do you already have?" without
    first sending a full evaluation.
    """
    from src.schemas import Achievement

    documents = build_checklist(category, Achievement(category=category))
    return {
        "category": category.value,
        "label": CATEGORY_LABELS[category],
        "documents": to_json(documents),
    }


@app.post("/api/prepare")
def prepare(request: PrepareRequest, session: StudentSession) -> dict[str, Any]:
    """Evaluate one nomination end to end and return every panel in one response.

    Behind a student session, and sealed for that student (``src/api/integrity.py``):
    the browser carries this result back when the draft is saved, and the seal is
    how the save route knows the eligibility a reviewer will read is the one this
    server computed, not one edited on the way.
    """
    from src.eligibility.engine import evaluate_all
    from src.eligibility.gate import Gate, check

    profile = request.profile.to_domain()
    achievement = request.achievement.to_domain()
    supplied = set(request.supplied_document_codes)
    stated = set(request.stated_document_codes)

    results = evaluate_all(profile, achievement)
    claimed = next((item for item in results if item.category is achievement.category), None)
    gate = (
        check(
            achievement.category,
            claimed.requirements,
            profile,
            [flag.code for flag in claimed.flags],
        )
        if claimed is not None
        else Gate(achievement.category.value)
    )
    packet = missing_documents(
        achievement.category, achievement, supplied, stated_codes=stated
    )
    review = build_review_checklist(achievement.category, results, packet)

    payload: dict[str, Any] = {
        "claimed_category": achievement.category.value,
        # The standing the eligibility above was computed from, carried with the
        # draft so a reviewer compares the figures this nomination actually rests
        # on rather than whatever the form holds when they open it. Stated by the
        # student and labelled that way; `record_match` compares it against the
        # record and the reviewer overrides either.
        "standing": request.profile.model_dump(exclude_none=True, exclude={"student_id"}),
        # The claim it was computed from, for the same reason - and so a draft opened
        # again comes back as the student left it. Nothing kept it: a level typed in,
        # a course chosen, an amount or a number of hours went back to whatever the
        # documents suggested the moment the draft was reopened (8 October 2026). The
        # title, description and note are kept by the save route itself.
        "claim": request.achievement.model_dump(
            mode="json", exclude_none=True, exclude={"title", "description", "student_note"}
        ),
        "eligibility": [eligibility_to_json(result) for result in results],
        # Whether this nomination may be saved and sent at all: the published bars it
        # misses, in the student's words, and the cautions that stop nothing. The
        # submit route reads the eligibility above again rather than trusting this.
        "gate": gate.to_json(),
        "packet": packet_to_json(packet),
        "review": review_to_json(review),
        # The student's own note, with its addresses and times lifted out. Always
        # present, empty text and all, so the browser tests one shape rather than
        # branching on whether the key exists.
        "note": note_to_json(read_note(achievement.student_note)),
        # The short list a reviewer ticks, computed here where the domain objects
        # are and stored with the draft, so the reviewer portal reads it rather
        # than re-deriving it from serialised JSON. Identity and issuer points are
        # added when the nomination is read - neither is known at this point.
        "verification_points": [
            point.to_json()
            for point in build_verification_points(achievement.category, results)
        ],
        "mapping": None,
        "disclaimer": DISCLAIMER,
        # What the student typed where the University's table had nothing that fits.
        # Sealed with the rest, so the words the decision teaches the portal
        # (src/learning/typed_levels.py) are the words this draft was checked with.
        "typed_grade_up": (
            typed_grade_up(achievement.grade_up_route, achievement.grade_up_level)
            if achievement.category is Category.GRADE_UPGRADATION
            else None
        ),
    }

    if request.include_mapping:
        payload["mapping"] = suggest_courses(achievement, request.mapping_top_k)

    # Sealed in the shape it is sent in, so what the browser returns is compared
    # with exactly what it was given.
    return seal_prepared(jsonable_encoder(payload), session.subject_id, achievement.category.value)


def suggest_courses(achievement, top_k: int) -> dict[str, Any]:
    """Rank courses against the achievement text, with the reportability gate attached.

    The gate travels with the numbers rather than sitting in a document nobody
    reads: a score measured on the synthetic fixture arrives labelled as one.
    """
    corpus, is_real = get_corpus()
    query = " ".join(part for part in (achievement.title, achievement.description) if part)

    coverage = corpus.coverage()
    blocking = []
    if coverage.blocking_reason:
        blocking.append(f"corpus: {coverage.blocking_reason}")
    if not query.strip():
        blocking.append("query: no achievement title or description supplied")

    if not query.strip():
        return {"matches": [], "reportable": False, "blocking_reasons": blocking}

    # A title with nothing else is widened with topics the local model imagines for
    # it (src/mapping/syllabus.py). Off unless switched on, and never a reportable
    # figure: the topics are synthetic, and a query-side change does not move the
    # corpus gate above.
    expansion = None
    if syllabus.expansion_enabled() and not (achievement.description or "").strip():
        expansion = syllabus.synthesize_syllabus(achievement.title)
        if expansion.topics:
            query = expansion.text

    ranked = get_retriever().rank(query, k=top_k)
    return {
        "query_expansion": (
            {
                **expansion.to_json(),
                "note": (
                    "Topics a local model imagined from the title to widen the search. "
                    "Not a syllabus from the issuer or from the University."
                ),
            }
            if expansion is not None
            else None
        ),
        "matches": [
            {
                "course_code": item.course_code,
                "title": corpus.by_code(item.course_code).title,
                "score": round(item.score, 4),
                "rank": item.rank,
            }
            for item in ranked
        ],
        "retriever": get_retriever().name,
        "corpus_is_catalogue": is_real,
        "reportable": not blocking,
        "blocking_reasons": blocking,
        "note": (
            "Suggestions for the Head of School, who decides the mapping. "
            "Stage C proposes; it does not assign."
        ),
    }


@app.exception_handler(FileNotFoundError)
def corpus_missing(_request, error: FileNotFoundError) -> JSONResponse:
    """A missing corpus is a configuration problem, not a bad request.

    The path is logged and not sent: a file path in a response tells a stranger
    where this server keeps its data.
    """
    logger.error("A file the server needs is missing: %s", error)
    return JSONResponse(
        status_code=503,
        content={"detail": "The server is missing a file it needs. Tell the Internal Team."},
    )


@app.exception_handler(StarletteHTTPException)
async def refused(request: Request, error: StarletteHTTPException):
    """Every refusal a route raises, answered as FastAPI would, and a probe noted.

    A 404 on a nomination is what a student trying other students' ids gets -
    visibility answers a nomination someone may not see exactly like one that
    does not exist - so a run of them from one address is worth the Internal
    Team's eye. One or two are a stale link, which is why it is only information.
    """
    if error.status_code == 404 and request.url.path.startswith("/api/nominations/"):
        security_log.record(
            "nomination_not_found",
            severity=security_log.INFO,
            client=client_address(request.scope),
            detail=f"{request.method} {request.url.path}",
        )
    return await http_exception_handler(request, error)


@app.exception_handler(Exception)
def unexpected(request: Request, error: Exception) -> JSONResponse:
    """Any failure nobody anticipated: logged in full here, one line and a reference out.

    A traceback in a response is a map of the code; the reference is enough for
    the person reading the log to find this one.
    """
    reference = uuid.uuid4().hex[:10]
    logger.error(
        "Unhandled error %s on %s %s", reference, request.method, request.url.path, exc_info=error
    )
    return JSONResponse(
        status_code=500,
        content={"detail": f"Something went wrong on the server. Reference {reference}."},
    )


# Last line of the module on purpose: a StaticFiles mount at "/" matches
# everything, so it has to be registered after every API route or it would
# shadow them.
mount_built_frontend()
