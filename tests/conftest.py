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

import pytest

from src.workflow.store import Store, set_store

# Everything that can open a socket. Forced off for every test; a test that wants
# one sets it with its own monkeypatch, which runs after this.
OUTBOUND_GATES = (
    "VERIFICATION_LIVE_CHECK",
    "VERIFICATION_BROWSER_CHECK",
    "VERIFICATION_MAILBOX_CHECK",
    # The discovery agent searches the web and opens portals; its search key alone
    # is enough to send a query, so both go.
    "VERIFICATION_DISCOVERY",
    "TAVILY_API_KEY",
    # Not a socket, but it loads a 3B model into the GPU from a mapping request.
    "MAPPING_QUERY_EXPANSION",
    # The research engine searches the web and loads the local model to read what
    # it finds (src/research/lookup.py).
    "CREDENTIAL_RESEARCH",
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
    turns it off again where the point is that it is shut. Demo accounts are left
    at their default (on) whatever someone's .env says.
    """
    monkeypatch.setenv("PORTAL_OPEN_SIGN_IN", "1")
    monkeypatch.delenv("PORTAL_DEMO_ACCOUNTS", raising=False)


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
