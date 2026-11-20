"""The form-driving route, and the guards that make a fragile route safe.

No browser is launched here. What is worth testing is not that Playwright can
click a button - it can - but that every way this route fails leads somewhere
harmless. A CSS selector on somebody else's site stops matching without warning,
and the only outcome that must never follow from that is a confident one.
"""

from __future__ import annotations

import pytest

from src.verification import browser
from src.verification.browser import (
    RECIPES,
    browser_checking_enabled,
    check_form,
    recipe_for,
)
from src.verification.issuers import BY_KEY, ISSUERS
from src.verification.router import Route, VerificationRouter, _page_names_the_holder
from src.verification.schema import CheckOutcome

NPTEL = BY_KEY["nptel"]
COURSERA = BY_KEY["coursera"]


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A cache per test. A shared one makes these pass or fail by order."""
    monkeypatch.setattr(browser, "CACHE_DIR", tmp_path / "forms")


@pytest.fixture(autouse=True)
def no_real_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may launch a browser or reach the network.

    This is here because one did. A test that named an issuer as "having no
    recipe" kept passing until the recipe was written, and then quietly started
    driving a real Chromium at a real government portal from the suite. Blocking
    the launcher itself means the next such test fails in a millisecond with no
    outbound traffic, rather than passing slowly because a site happened to be up.
    """
    import playwright.sync_api

    def refuse(*args, **kwargs):
        raise RuntimeError("a test tried to launch a real browser")

    monkeypatch.setattr(playwright.sync_api, "sync_playwright", refuse)


@pytest.fixture
def gate_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERIFICATION_BROWSER_CHECK", "1")


# ------------------------------------------------------------------ the gate


def test_the_route_is_off_unless_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """An institution can run the whole system with no outbound traffic."""
    monkeypatch.delenv("VERIFICATION_BROWSER_CHECK", raising=False)
    assert browser_checking_enabled() is False
    outcome, _ = check_form(NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder)
    assert outcome is CheckOutcome.NOT_ATTEMPTED


def test_no_browser_is_launched_while_the_gate_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The expensive part must not start before the cheap check refuses it."""
    monkeypatch.delenv("VERIFICATION_BROWSER_CHECK", raising=False)

    def explode(*args, **kwargs):
        raise AssertionError("a browser was launched with the gate off")

    monkeypatch.setattr(browser, "_drive", explode)
    check_form(NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder)


# --------------------------------------------------------------- the recipes


def test_every_form_issuer_that_has_a_recipe_names_a_registered_issuer() -> None:
    """A recipe keyed on a typo is a recipe that never runs and nobody notices."""
    keys = {issuer.key for issuer in ISSUERS}
    for key, recipe in RECIPES.items():
        assert key in keys, key
        assert recipe.issuer_key == key


def test_every_recipe_points_at_its_own_issuers_domain() -> None:
    """The page a recipe opens has to be the issuer's, or the guard aborts it."""
    from src.verification.issuers import is_registered_domain

    for key, recipe in RECIPES.items():
        assert is_registered_domain(recipe.url, BY_KEY[key]), key


def test_no_recipe_claims_to_be_verified_yet() -> None:
    """None has been run against a real credential. The day one is, this changes."""
    assert all(not recipe.verified for recipe in RECIPES.values())


def test_an_issuer_without_a_recipe_is_reported_not_guessed_at(
    gate_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every registered form issuer has a recipe today, so one is taken away.

    Written this way on purpose: an issuer named here as "the one without a
    recipe" becomes wrong the day somebody writes its recipe, and a test that
    goes wrong silently is worse than no test.
    """
    monkeypatch.setitem(RECIPES, "isc2", None)
    monkeypatch.delitem(RECIPES, "isc2")
    outcome, detail = check_form(
        BY_KEY["isc2"], "ABC123", "Ishaan Sandhwar", _page_names_the_holder
    )
    assert outcome is CheckOutcome.NOT_ATTEMPTED
    assert "no method" in detail


def test_recipe_lookup_is_by_issuer() -> None:
    assert recipe_for(NPTEL) is not None
    assert recipe_for(COURSERA) is None  # a direct URL needs no form


def test_every_form_issuer_now_has_a_recipe() -> None:
    """The twelve that publish nothing but a form are all covered."""
    form_issuers = {
        issuer.key
        for issuer in ISSUERS
        if VerificationRouter.route_for(issuer) is Route.WEB_AUTOMATION
    }
    assert form_issuers - set(RECIPES) == set()


# ------------------------------------------------------- the failure paths


class TestFailuresStaySafe:
    """A stale selector must never be able to say a real credential is absent."""

    def test_a_browser_failure_is_unreachable_and_never_a_denial(
        self, gate_on, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(*args, **kwargs):
            raise RuntimeError("Timeout 12000ms exceeded waiting for locator")

        monkeypatch.setattr(browser, "_page", broken)
        outcome, detail = check_form(
            NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder
        )
        assert outcome is CheckOutcome.UNREACHABLE
        assert "says nothing about the document" in detail
        for word in ("fake", "forged", "fraud", "invalid"):
            assert word not in detail.lower()

    def test_an_unverified_recipe_says_so_in_its_own_result(
        self, gate_on, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing should rest on a selector nobody has run."""
        def broken(*args, **kwargs):
            raise RuntimeError("no such element")

        monkeypatch.setattr(browser, "_page", broken)
        _, detail = check_form(NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder)
        assert "not been run against a real credential" in detail

    def test_a_form_the_network_re_signs_every_time_says_so(
        self, gate_on, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The college firewall re-signs some connections (src/verification/network.py)."""
        from contextlib import contextmanager

        from src.verification.network import BLOCKED_MESSAGE, RETRIES

        tries: list[str] = []

        class Page:
            def goto(self, url: str, **_: object) -> None:
                tries.append(url)
                raise RuntimeError(f"Page.goto: net::ERR_CERT_AUTHORITY_INVALID at {url}")

        @contextmanager
        def page(_issuer):
            yield Page()

        monkeypatch.setattr(browser, "_page", page)
        outcome, detail = check_form(
            NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder
        )
        assert outcome is CheckOutcome.UNREACHABLE
        assert detail == BLOCKED_MESSAGE
        assert len(tries) == RETRIES + 1

    def test_a_missing_identifier_is_not_typed_into_a_form(self, gate_on) -> None:
        outcome, detail = check_form(NPTEL, "", "Ishaan Sandhwar", _page_names_the_holder)
        assert outcome is CheckOutcome.NOT_ATTEMPTED
        assert "nothing to type" in detail


# ---------------------------------------------------------------- the cache


def test_the_second_look_at_a_packet_costs_nothing(
    gate_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A committee opens one packet several times."""
    calls: list[str] = []

    def once(recipe, issuer, identifier, candidate_name, names_the_holder):
        calls.append(identifier)
        return CheckOutcome.ANSWERED, "answered"

    monkeypatch.setattr(browser, "_drive", once)
    for _ in range(3):
        outcome, _ = check_form(NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder)
        assert outcome is CheckOutcome.ANSWERED
    assert calls == ["NPTEL25CS01"]


def test_a_result_read_from_the_cache_says_it_was(
    gate_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        browser, "_drive", lambda *a, **k: (CheckOutcome.CONFIRMED, "first look")
    )
    check_form(NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder)
    outcome, detail = check_form(
        NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder
    )
    assert outcome is CheckOutcome.CONFIRMED
    assert "earlier check" in detail


# ------------------------------------------------------------- the handler


def test_the_router_reaches_this_route_for_a_form_issuer() -> None:
    assert VerificationRouter.route_for(NPTEL) is Route.WEB_AUTOMATION


def test_twelve_issuers_depend_on_this_route() -> None:
    """The size of the prize, asserted so a routing change shows up here."""
    form_issuers = [
        issuer for issuer in ISSUERS
        if VerificationRouter.route_for(issuer) is Route.WEB_AUTOMATION
    ]
    assert len(form_issuers) == 12


# --------------------------------------------------- running under the server


class TestRunsUnderTheServer:
    """The regression that cost a live upload to find.

    Playwright's synchronous API refuses to start inside a running asyncio loop,
    and every call into this module arrives from one - the upload endpoint is
    ``async def``. So the launch raised immediately, the handler caught it, and
    the whole route reported UNREACHABLE for every document while looking like it
    was working. The tests could not see it: they never launch a browser, which is
    the same reason they are fast and offline.

    So the shape of the call is tested instead of the browser: the work has to
    reach a thread with no loop on it.
    """

    def test_the_check_still_runs_when_called_from_inside_an_event_loop(
        self, gate_on, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import asyncio

        reached: list[bool] = []

        def fake_drive(*args, **kwargs):
            # The property that matters: no loop is running on whatever thread
            # the browser is started from.
            try:
                asyncio.get_running_loop()
                reached.append(False)
            except RuntimeError:
                reached.append(True)
            return CheckOutcome.ANSWERED, "answered"

        monkeypatch.setattr(browser, "_drive", fake_drive)

        async def call_it():
            return check_form(NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder)

        outcome, _ = asyncio.run(call_it())
        assert outcome is CheckOutcome.ANSWERED
        assert reached == [True], "the browser was started on a thread with a live event loop"

    def test_it_still_runs_directly_when_there_is_no_loop(
        self, gate_on, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A script or a test calls this with no loop at all; no thread needed."""
        monkeypatch.setattr(
            browser, "_drive", lambda *a, **k: (CheckOutcome.CONFIRMED, "direct")
        )
        outcome, detail = check_form(
            NPTEL, "NPTEL25CS01", "Ishaan Sandhwar", _page_names_the_holder
        )
        assert outcome is CheckOutcome.CONFIRMED
        assert detail == "direct"
