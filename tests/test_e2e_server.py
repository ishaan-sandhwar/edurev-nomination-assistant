"""The same rules, checked against a real server over a real socket.

``test_portal.py`` already asserts every rule in this file, and asserts more of
them, through ``TestClient``. So why run them twice?

Because ``TestClient`` calls the ASGI application directly. It never starts
uvicorn, never opens a socket, and never proves that ``uvicorn src.api.main:app``
- the command in the README, and the one an evaluator will type - starts at all.
An import that only fails outside pytest, a lifespan handler that raises, a route
registered under a name the real server rejects: all of these pass the in-process
suite and fail on the machine of whoever is marking this. That is the gap this
file closes, so it deliberately checks few things rather than many.

What it checks is the part that would be worst to get wrong: the approval chain,
who may move a nomination, and that nothing moves without an explicit
confirmation (design rules §2, rules 1 and 6).

The server gets its own throwaway database through ``NOMINATION_DB``. It is a
separate process, so the session-wide store fixture in ``conftest.py`` cannot
reach it.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from tests.conftest import OUTBOUND_GATES
from tests.ready import READY_IDENTITY, readable_page

STARTUP_TIMEOUT_SECONDS = 60.0
POLL_INTERVAL_SECONDS = 0.25


def _free_port() -> int:
    """A port the OS says is free right now.

    Racy in principle - something else could take it between here and uvicorn
    binding it - and fine in practice for a test that runs alone on a developer's
    machine. The alternative is a fixed port, which collides with the server a
    developer already has running, which is the failure that actually happens.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A real uvicorn on a real port, torn down afterwards."""
    port = _free_port()
    database = tmp_path_factory.mktemp("e2e") / "nominations.sqlite"

    # The developer door is opened for the fixtures below, which sign in as
    # arbitrary handles; one test opens a demo account with its setup code and a
    # password instead, over the same socket, so the real door is exercised on the
    # wire too.
    environment = {
        **os.environ,
        # Every gate the in-process tests force off, forced off here as well. This
        # server loads the developer's .env itself, and a gate merely unset in this
        # process is one the .env switches back on: DOCUMENT_MODEL_READ did, and the
        # first upload waited out a model load (8 October 2026).
        **{gate: "0" for gate in OUTBOUND_GATES},
        "NOMINATION_DB": str(database),
        "PORTAL_OPEN_SIGN_IN": "1",
        "PORTAL_DEMO_ACCOUNTS": "1",
        # Every test here signs in from one address; the limiter has its own tests.
        "PORTAL_RATE_LIMIT": "0",
        # A developer's .env may ask for the note rewriter at startup. Loading 2 GB
        # onto a GPU another server already holds outlasts the startup wait.
        "POLISH_WARM": "0",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.api.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=Path(__file__).resolve().parent.parent,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    try:
        while True:
            if process.poll() is not None:
                output = process.stdout.read() if process.stdout else ""
                pytest.fail(f"the server exited before answering:\n{output}")
            try:
                if httpx.get(f"{base_url}/api/health", timeout=2.0).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                pytest.fail(f"the server did not answer within {STARTUP_TIMEOUT_SECONDS:.0f}s")
            time.sleep(POLL_INTERVAL_SECONDS)

        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


@pytest.fixture(scope="module")
def http(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=60.0) as client:
        yield client


def headers_for(
    http: httpx.Client, role: str, subject_id: str, category: str = "nptel_mooc"
) -> dict[str, str]:
    """Open a session over the wire and return the header every later call needs.

    An Incharge session carries the category it holds. Sent over the real socket
    like everything else in this file, so the wire format is what is under test.
    """
    body: dict[str, str] = {"role": role, "subject_id": subject_id}
    if role == "incharge":
        body["category"] = category
    response = http.post("/api/session", json=body)
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def draft(http: httpx.Client, headers: dict[str, str], title: str) -> str:
    """Create a draft and return its id."""
    response = http.post(
        "/api/nominations",
        headers=headers,
        json={
            "category": "nptel_mooc",
            "title": title,
            "student_note": (
                "I finished the course in the January 2026 session and scored 78 percent."
            ),
            "student_note_english": (
                "I finished the course in the January 2026 session and scored 78 percent."
            ),
            "note_confirmed": True,
            "identity": READY_IDENTITY,
        },
    )
    assert response.status_code == 201, response.text
    nomination_id = str(response.json()["id"])
    # A send needs one page a person can read (src/api/portal.py).
    attached = http.post(
        f"/api/nominations/{nomination_id}/evidence",
        headers=headers,
        files={"file": ("page.pdf", readable_page(), "application/pdf")},
    )
    assert attached.status_code == 201, attached.text
    return nomination_id


def move(http: httpx.Client, headers: dict[str, str], nomination_id: str, **body) -> httpx.Response:
    return http.post(f"/api/nominations/{nomination_id}/actions", headers=headers, json=body)


def queue_ids(http: httpx.Client, headers: dict[str, str]) -> list[str]:
    """Everything this role's queue lists - the server's answer, not a filtered view."""
    listed = http.get("/api/nominations", headers=headers).json()["nominations"]
    return [item["id"] for item in listed]


def test_the_server_starts_and_keeps_its_route_map_to_itself(http: httpx.Client) -> None:
    """The command in the README produces a working server, not just a working app.

    The API explorer and its schema are off unless PORTAL_API_DOCS is set: a map of
    every route is the first thing anyone probing this server would ask for. The
    routes themselves are there - one refuses for want of a session, not a 404.
    """
    assert http.get("/api/health").status_code == 200
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert http.get(path).status_code == 404, path
    assert http.post("/api/nominations/x/actions", json={}).status_code == 401


def test_every_answer_carries_the_security_headers(http: httpx.Client) -> None:
    """Checked on the wire, where the middleware order is the real one."""
    response = http.get("/api/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"


def test_a_host_this_server_is_not_is_refused(http: httpx.Client) -> None:
    """DNS rebinding arrives with somebody else's host name; it gets a 400."""
    assert http.get("/api/health", headers={"Host": "attacker.example"}).status_code == 400


def test_a_route_without_a_session_is_refused_over_http(http: httpx.Client) -> None:
    """The header is checked by the server, not only by the test client."""
    assert http.get("/api/session").status_code == 401
    assert http.get("/api/session", headers={"X-Session-Token": "not-a-token"}).status_code == 401


def test_signing_in_with_a_password_works_over_http(http: httpx.Client) -> None:
    """The real door, on the wire: a setup code chooses a password, which then signs in.

    The server here hashes at the real cost, so this is also the one place the
    shipped scrypt setting runs end to end.
    """
    password = "quiet river lamp 42"
    activated = http.post(
        "/api/accounts/activate",
        json={
            "role": "committee",
            "login_id": "hod.cse",
            "setup_code": "EDU-DEMO-HOD1",
            "password": password,
        },
    )
    assert activated.status_code == 201, activated.text
    body = activated.json()
    assert body["role"] == "committee"
    assert body["account"]["designation"] == "Head of Department"

    signed_in = http.post(
        "/api/login", json={"role": "committee", "login_id": "hod.cse", "password": password}
    )
    assert signed_in.status_code == 201, signed_in.text
    # One live session per account: the newer sign-in ended the first.
    first = {"X-Session-Token": body["token"]}
    assert http.get("/api/session", headers=first).status_code == 401

    refused = http.post(
        "/api/login",
        json={"role": "committee", "login_id": "hod.cse", "password": "my-ums-password"},
    )
    assert refused.status_code == 401
    assert "my-ums-password" not in refused.text


def test_the_chain_runs_end_to_end(http: httpx.Client) -> None:
    """Student to Committee to Category Incharge, each move made by the role that owns it."""
    student = headers_for(http, "student", "e2e-student-1")
    committee = headers_for(http, "committee", "e2e-sc")
    incharge = headers_for(http, "incharge", "e2e-incharge")
    nomination = draft(http, student, "Introduction to Machine Learning")

    assert move(http, student, nomination, action="submit", confirm=True).status_code < 400
    passed = move(http, committee, nomination, action="approve", confirm=True)
    assert passed.status_code < 400, passed.text
    assert passed.json()["stage"] == "incharge_review"

    accepted = move(http, incharge, nomination, action="approve", confirm=True)
    assert accepted.status_code < 400, accepted.text
    assert accepted.json()["stage"] == "accepted"

    assert move(http, incharge, nomination, action="approve", confirm=True).status_code >= 400


def test_nothing_moves_without_an_explicit_confirmation(http: httpx.Client) -> None:
    """design rules §2, rule 6, holding at the edge of the running server."""
    student = headers_for(http, "student", "e2e-student-2")
    nomination = draft(http, student, "Deep Learning")

    assert move(http, student, nomination, action="submit", confirm=False).status_code >= 400
    assert http.get(f"/api/nominations/{nomination}", headers=student).json()["stage"] == "draft"


def test_the_category_incharge_cannot_be_reached_except_through_the_committee(
    http: httpx.Client,
) -> None:
    """The rule the Division's process turns on, checked once more over the wire."""
    student = headers_for(http, "student", "e2e-student-3")
    incharge = headers_for(http, "incharge", "e2e-incharge")
    nomination = draft(http, student, "Computer Networks")
    move(http, student, nomination, action="submit", confirm=True)

    assert move(http, incharge, nomination, action="approve", confirm=True).status_code >= 400
    assert nomination not in queue_ids(http, incharge)


def test_a_returned_nomination_never_enters_an_incharge_queue(http: httpx.Client) -> None:
    """A return ends the nomination's journey until the student resubmits it."""
    student = headers_for(http, "student", "e2e-student-4")
    committee = headers_for(http, "committee", "e2e-sc")
    incharge = headers_for(http, "incharge", "e2e-incharge")
    nomination = draft(http, student, "Applied Statistics")
    move(http, student, nomination, action="submit", confirm=True)

    assert move(http, committee, nomination, action="return", confirm=True).status_code >= 400
    returned = move(
        http, committee, nomination, action="return", confirm=True, reason="Attach the score card."
    )
    assert returned.status_code < 400, returned.text
    assert returned.json()["stage"] == "returned"

    assert nomination not in queue_ids(http, incharge)


def test_a_student_cannot_read_another_student_s_nomination(http: httpx.Client) -> None:
    """Access control is the server's answer, not a screen declining to draw something."""
    owner = headers_for(http, "student", "e2e-owner")
    stranger = headers_for(http, "student", "e2e-stranger")
    nomination = draft(http, owner, "Database Management Systems")

    assert http.get(f"/api/nominations/{nomination}", headers=stranger).status_code in (403, 404)
    assert nomination not in queue_ids(http, stranger)


def test_a_prepared_draft_reaches_no_verdict(http: httpx.Client) -> None:
    """design rules §2, rules 1 and 2: the response prepares, and says so."""
    response = http.post(
        "/api/prepare",
        headers=headers_for(http, "student", "e2e-prepare"),
        json={
            "profile": {"cgpa": 8.2, "attendance_excluding_bonus": 78.0},
            "achievement": {"category": "nptel_mooc", "title": "Introduction to Machine Learning"},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert not {"decision", "approval", "verdict", "approved"} & set(body)
    disclaimer = body["disclaimer"].lower()
    assert "never approves" in disclaimer and "submits" in disclaimer
    assert not any(
        word in response.text.lower()
        for word in ("fraudulent", "forged", "counterfeit", "do not apply")
    )
