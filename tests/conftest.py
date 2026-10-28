"""Shared test setup.

Two things the suite must not inherit from the machine it runs on.

**The workflow store is a file.** Without this, running the suite would write into
``outputs/nominations.sqlite`` and every run would inherit the previous run's
nominations - which makes a queue test pass or fail depending on what ran before
it. One temporary database per session, thrown away afterwards.

**The developer's ``.env`` is loaded by the application.** So a gate switched on
for a live demo - ``VERIFICATION_BROWSER_CHECK`` - was switched on inside the test
process too, and a test that expected "this route is off" got a cached answer
from a real browser run. It would have made real requests to real issuers from
the suite, and on a different machine it would have passed. Every outbound gate
is forced off here and a test that wants one turns it on for itself.
"""

from __future__ import annotations

import os

import pytest

# The server's secret, fixed for the suite and set before anything reads it, so no
# test run writes a key file under outputs/ and every seal a test makes is checked
# against the same key the app uses (src/workflow/server_key.py). A server started
# by a test in a subprocess inherits it.
TEST_SECRET = "5e" * 32
os.environ["PORTAL_SECRET_KEY"] = TEST_SECRET
# The Starlette test client sends "Host: testserver", a name the host check does not
# know. A real server needs a real name, or a private address, and nothing else.
os.environ["PORTAL_ALLOWED_HOSTS"] = "testserver"

from src.workflow.store import Store, set_store  # noqa: E402 - after the environment above

# Everything that can open a socket. Forced off for every test; a test that wants
# one sets it with its own monkeypatch, which runs after this.
OUTBOUND_GATES = (
    "VERIFICATION_LIVE_CHECK",
    "VERIFICATION_BROWSER_CHECK",
    "VERIFICATION_MAILBOX_CHECK",
    # The discovery agent searches the web and opens portals.
    "VERIFICATION_DISCOVERY",
    # Not a socket, but it loads a 3B model into the GPU from a mapping request.
    "MAPPING_QUERY_EXPANSION",
    # The research engine searches the web and loads the local model to read what
    # it finds (src/research/lookup.py).
    "CREDENTIAL_RESEARCH",
    # Loads the local model to read an exam document's title (src/extraction/exams.py).
    "EXAM_TITLE_MODEL",
    # Loads the local model to read what any page is for, who issued it and when
    # (src/extraction/model_read.py).
    "DOCUMENT_MODEL_READ",
)


@pytest.fixture(autouse=True)
def outbound_gates_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches the network because of what is in someone's .env."""
    for gate in OUTBOUND_GATES:
        monkeypatch.delenv(gate, raising=False)


@pytest.fixture(autouse=True)
def developer_door_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fixtures sign in as "a Committee session" without an account per handle.

    POST /api/session - a role and a handle, no code - is served only when
    PORTAL_OPEN_SIGN_IN is set, and is off on every real server. The suite turns it
    on so the hundreds of workflow tests need no accounts; tests/test_accounts.py
    turns it off again where the point is that it is shut. Demo accounts are off by
    default on a real server; the suite switches all of them on, whatever someone's
    .env says, and the tests of the default unset it again.
    """
    monkeypatch.setenv("PORTAL_OPEN_SIGN_IN", "1")
    monkeypatch.setenv("PORTAL_DEMO_ACCOUNTS", "1")


@pytest.fixture(autouse=True)
def cheap_password_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Passwords hashed at a token scrypt cost, so a sign-in costs milliseconds here.

    At the real cost every password a test sets or checks takes a third of a second.
    Each stored hash carries the cost it was made at, so checking is unchanged;
    tests/test_accounts.py checks the real cost itself.
    """
    from src.workflow import accounts

    monkeypatch.setattr(accounts, "PASSWORD_SCRYPT_N", 2**10)
    monkeypatch.setattr(accounts, "PASSWORD_SCRYPT_P", 1)


@pytest.fixture(autouse=True)
def rate_limits_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hundreds of tests share one client address; the limiter is tested on its own.

    tests/test_hardening.py switches it back on, with a fresh limiter, where the
    point is that it refuses.
    """
    monkeypatch.setenv("PORTAL_RATE_LIMIT", "0")


@pytest.fixture(autouse=True)
def no_reading_ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    """No background thread reads a test's pages behind its back.

    A real server reads a nomination's pages as soon as it is sent. In the suite that
    thread would still be writing to a store a later test has swapped out.
    tests/test_read_endpoints.py turns it on where the point is that it reads ahead.
    """
    monkeypatch.setenv("PORTAL_READ_AHEAD", "0")


@pytest.fixture(autouse=True)
def no_mooc_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """The University's MOOC list is a gitignored file on the developer's machine.

    A test reading it would rank an NPTEL certificate one way on this laptop and
    another on a fresh clone. Tests that want a list build one and pass it in.
    """
    from src.research import engine
    from src.research.mooc_list import MoocList

    monkeypatch.setattr(engine, "load_mooc_list", lambda: MoocList())


@pytest.fixture(autouse=True)
def isolated_verification_cache(tmp_path_factory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Issuer answers are cached to disk. Not into the developer's cache."""
    root = tmp_path_factory.mktemp("verification-cache")

    from src.verification import browser, live

    monkeypatch.setattr(live, "CACHE_DIR", root / "issuers")
    monkeypatch.setattr(browser, "CACHE_DIR", root / "forms")


@pytest.fixture(autouse=True, scope="session")
def isolated_store(tmp_path_factory: pytest.TempPathFactory):
    """Point the process at a throwaway database for the whole session."""
    store = Store(tmp_path_factory.mktemp("workflow") / "nominations.sqlite")
    set_store(store)
    yield store
    store.close()
    set_store(None)


@pytest.fixture(autouse=True)
def fresh_budgets():
    """Background-work budgets are per process; each test starts with them unspent."""
    from src.workflow.budget import DISCOVERY, RESEARCH

    DISCOVERY.reset()
    RESEARCH.reset()
    yield
    DISCOVERY.reset()
    RESEARCH.reset()


@pytest.fixture(autouse=True)
def statements_read_as_written(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Head of Department's sentence is rewritten by the note rewriter in the app.

    The suite must not load a model or reach a provider for it, so the sentence is
    kept as written; the reading that routing uses is made by rule either way.
    """
    from src.routing import statements

    monkeypatch.setattr(statements, "rewrite", lambda text: text)
