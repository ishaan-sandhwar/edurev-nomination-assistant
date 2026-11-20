"""Driving the issuer's own search form, for the issuers that publish nothing else.

Twelve of the nineteen registered issuers answer only through a form: a box, a
button, and a result rendered by their own JavaScript. There is no address to
build and no API to call, so for those the choice is a person typing an
identifier or a browser typing it. This module is the browser.

It is the most expensive route in the system and the most fragile, and both are
by design rather than by accident:

**Expensive.** A headless Chromium costs a second or two and a few hundred
megabytes. So results are cached by issuer and identifier exactly as ``live.py``
caches its own, a form is driven only inside one of the server's browser slots
(``src/browser_slots.py``), and the whole module is off unless
``VERIFICATION_BROWSER_CHECK`` is set.

**Fragile, and safely so.** A recipe below is a CSS selector on somebody else's
site. They change it without telling anyone, and the recipe silently stops
matching. That failure has exactly one acceptable outcome, and the code is
arranged so it is the only reachable one: a recipe that no longer matches
produces UNREACHABLE or ANSWERED - never NO_RECORD and never CONFIRMED. A broken
selector must never be able to say a real credential does not exist, and it must
never be able to say an unchecked one does.

**The recipes are unverified.** They are written from the published shape of each
form and have not been run against the live sites - several of these portals rate
limit, some sit behind a captcha, and one is a government search that changes
between sessions. Each carries ``verified=False`` until somebody runs it against
a real credential and records what happened. The handler reports an unverified
recipe as exactly that, so nothing rests on a selector nobody has checked.

Nothing here decides whether a document is genuine (design rules §2, rule 2). The
strongest thing a form can produce is the issuer's own page carrying the holder's
name, which is the issuer agreeing with the document - and a person can open the
same page and read the same thing.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.browser_slots import BrowserBusy, browser_slot_sync
from src.verification.issuers import Issuer, domain_of, is_registered_domain
from src.verification.network import BLOCKED_MESSAGE, NetworkResigned, retried
from src.verification.schema import CheckOutcome

logger = logging.getLogger(__name__)

BROWSER_CHECK_ENV = "VERIFICATION_BROWSER_CHECK"
CACHE_DIR = Path(os.environ.get("VERIFICATION_CACHE_DIR", ".cache/verification")) / "forms"

# A form is slower than an endpoint: the page loads, then its script fetches the
# record. Generous enough for a slow portal, short enough that a packet of eight
# documents does not hold a request open for a minute.
PAGE_TIMEOUT_MS = 20_000
RESULT_TIMEOUT_MS = 12_000


@dataclass(frozen=True)
class FormRecipe:
    """How to drive one issuer's verification form.

    ``verified`` is the field that matters. False means the selectors below were
    written from the form's published shape and never run against a real
    credential, and the handler says so in its result rather than presenting an
    unchecked recipe's silence as an answer.
    """

    issuer_key: str
    url: str
    identifier_field: str
    submit: str = ""  # empty means press Enter in the field
    result_region: str = ""  # empty means read the whole body
    wait_for: str = ""  # a selector that appears once results have rendered
    verified: bool = False
    note: str = ""


# ---------------------------------------------------------------------------
# The recipes
#
# One entry per issuer whose route is WEB_AUTOMATION. Selectors are deliberately
# written as broadly as the form allows - an attribute a site is unlikely to
# rename beats a generated class name that changes on every deploy.
# ---------------------------------------------------------------------------

RECIPES: dict[str, FormRecipe] = {
    "nptel": FormRecipe(
        issuer_key="nptel",
        url="https://nptel.ac.in/noc",
        identifier_field="input[type='text']",
        result_region="body",
        note="NPTEL publishes results per course rather than per certificate; the "
        "roll number reaches a result page, the certificate number may not.",
    ),
    "aws": FormRecipe(
        issuer_key="aws",
        url="https://aws.amazon.com/verification",
        identifier_field="input[name='validationNumber'], input[type='text']",
        submit="button[type='submit']",
        note="Where a Credly badge ID was also read, that route is stronger "
        "and this one is not attempted.",
    ),
    "cisco": FormRecipe(
        issuer_key="cisco",
        url="https://www.cisco.com/c/en/us/training-events/training-certifications/certifications/verify.html",
        identifier_field="input[type='text']",
        submit="button[type='submit']",
    ),
    "microsoft": FormRecipe(
        issuer_key="microsoft",
        url="https://learn.microsoft.com/en-us/credentials/",
        identifier_field="input[type='search'], input[type='text']",
    ),
    "comptia": FormRecipe(
        issuer_key="comptia",
        url="https://www.comptia.org/certifications/verify",
        identifier_field="input[type='text']",
        submit="button[type='submit']",
    ),
    "ec_council": FormRecipe(
        issuer_key="ec_council",
        url="https://aspen.eccouncil.org/verify",
        identifier_field="input[type='text']",
        submit="button[type='submit']",
    ),
    "swayam": FormRecipe(
        issuer_key="swayam",
        url="https://swayam.gov.in",
        identifier_field="input[type='text'], input[type='search']",
        note="SWAYAM hosts NPTEL and several other providers, and the certificate "
        "usually carries the hosting provider's own number rather than a SWAYAM "
        "one. Where the document names NPTEL, that method is the right one.",
    ),
    "google_cloud": FormRecipe(
        issuer_key="google_cloud",
        url="https://cloud.google.com/learn/certification/directory",
        identifier_field="input[type='search'], input[type='text']",
        note="The directory searches by holder name, not by certificate number. "
        "Where the document carries an Accredible link, that route is stronger "
        "and the router takes it before reaching this.",
    ),
    "isc2": FormRecipe(
        issuer_key="isc2",
        url="https://www.isc2.org/find-a-member",
        identifier_field="input[type='text']",
        submit="button[type='submit']",
        note="Member lookup rather than credential lookup: it answers about a "
        "person, and only for members who chose to be listed. A silent result "
        "here is ordinary and means very little.",
    ),
    "sap": FormRecipe(
        issuer_key="sap",
        url="https://www.credly.com/organizations/sap/badges",
        identifier_field="input[type='search'], input[type='text']",
        note="SAP issues through Credly. Where the badge ID or link was "
        "read, the Credly entry is a per-record page and the router prefers it; "
        "this listing is the weaker fallback.",
    ),
    "income_tax_80g": FormRecipe(
        issuer_key="income_tax_80g",
        url="https://www.incometax.gov.in/iec/foportal/",
        identifier_field="input[type='text']",
        submit="button[type='submit'], input[type='submit']",
        note="The 80G register is searched by the NGO's registration number, not "
        "by anything printed on a student's service certificate. It answers "
        "whether the organisation is registered - never whether the student "
        "served there, which no register anywhere records.",
    ),
    "ip_india": FormRecipe(
        issuer_key="ip_india",
        url="https://iprsearch.ipindia.gov.in/PublicSearch/",
        identifier_field="input[type='text']",
        submit="input[type='submit'], button[type='submit']",
        note="A government search that carries a captcha on most sessions. Expect "
        "this method to reach the captcha and stop there, which is UNREACHABLE.",
    ),
}


def browser_checking_enabled() -> bool:
    """True only when the browser route has been explicitly switched on."""
    return os.environ.get(BROWSER_CHECK_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def recipe_for(issuer: Issuer) -> FormRecipe | None:
    """The recipe for this issuer, if one has been written."""
    return RECIPES.get(issuer.key)


# ---------------------------------------------------------------------------
# The cache
#
# Same shape as live.py's, and for the same reason: a committee opens one packet
# several times, and a form that took two seconds should take none the second
# time. Keyed on issuer and identifier, holding only an outcome - never a page,
# never a name, never anything read off a document.
# ---------------------------------------------------------------------------


def _cache_path(issuer_key: str, identifier: str) -> Path:
    from hashlib import sha256

    digest = sha256(f"{issuer_key}:{identifier}".encode()).hexdigest()[:16]
    return CACHE_DIR / f"{digest}.json"


def _read_cache(issuer_key: str, identifier: str) -> CheckOutcome | None:
    path = _cache_path(issuer_key, identifier)
    if not path.exists():
        return None
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        return CheckOutcome(stored["outcome"])
    except (OSError, ValueError, KeyError):
        return None


def _write_cache(issuer_key: str, identifier: str, outcome: CheckOutcome) -> None:
    path = _cache_path(issuer_key, identifier)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"outcome": outcome.value}), encoding="utf-8")
    except OSError as error:  # a cache that cannot be written is not an error
        logger.debug("Form cache not written: %s", type(error).__name__)


# ---------------------------------------------------------------------------
# Driving the form
# ---------------------------------------------------------------------------


@contextmanager
def _page(issuer: Issuer):
    """A headless page that can only talk to this issuer's own domains.

    The route handler is the guard that matters. A verification form pulls in
    analytics, fonts and advertising from a dozen third parties, and every one of
    those is a request this system would be making on a student's behalf about a
    document of theirs. Blocking everything off the issuer's domains keeps the
    check to the issuer, and removes the redirect-to-anywhere problem in the same
    stroke (design rules §5).
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True)
        try:
            context = browser.new_context(ignore_https_errors=False)
            page = context.new_page()
            page.set_default_timeout(RESULT_TIMEOUT_MS)

            def gate(route: Any) -> None:
                if is_registered_domain(route.request.url, issuer):
                    route.continue_()
                else:
                    route.abort()

            page.route("**/*", gate)
            yield page
        finally:
            browser.close()


def check_form(
    issuer: Issuer,
    identifier: str,
    candidate_name: str,
    names_the_holder: Any,
    force: bool = False,
) -> tuple[CheckOutcome, str]:
    """Type the identifier into the issuer's form and read what comes back.

    ``names_the_holder`` is passed in rather than imported so this module does not
    reach back into the router - the comparison lives in one place and both
    handlers use the same one.

    Returns the outcome and the sentence a reviewer reads. The failure paths all
    lead to UNREACHABLE or ANSWERED on purpose: a selector that stopped matching
    must not be able to report a real credential as absent.
    """
    if not force and not browser_checking_enabled():
        return CheckOutcome.NOT_ATTEMPTED, ""

    recipe = recipe_for(issuer)
    if recipe is None:
        return (
            CheckOutcome.NOT_ATTEMPTED,
            f"{issuer.name} publishes a search form and no method for it has been "
            "written. A reviewer opens the form and types the certificate ID.",
        )
    if not identifier:
        return (
            CheckOutcome.NOT_ATTEMPTED,
            "No certificate ID was read from the document, so there is nothing to type "
            "into the form.",
        )

    cached = _read_cache(issuer.key, identifier)
    if cached is not None and not force:
        return cached, f"Read from an earlier check of {issuer.name}."

    outcome, detail = _off_the_event_loop(
        _drive, recipe, issuer, identifier, candidate_name, names_the_holder
    )
    # A form that could not be reached - the site down, or every browser slot
    # taken while a class uploads together - has said nothing, so it is not
    # remembered: the next look tries again instead of repeating a bad moment.
    if outcome is not CheckOutcome.UNREACHABLE:
        _write_cache(issuer.key, identifier, outcome)
    return outcome, detail


def _off_the_event_loop(work: Any, *args: Any) -> tuple[CheckOutcome, str]:
    """Run the browser on a thread that has no asyncio loop running on it.

    Playwright's synchronous API refuses to start inside a running event loop,
    and every call into this module arrives from one: the upload endpoint is
    ``async def``. Without this the launch raises immediately and the whole route
    degrades to UNREACHABLE - which is exactly what it did, silently, because the
    failure is caught and reported as a browser that could not be driven.

    It cost a live upload to find, and the tests could not have found it: they
    never launch a browser, which is also why they are fast and offline. So the
    guard is here, and ``test_browser.py`` calls this module from inside a loop to
    hold it.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return work(*args)  # no loop on this thread; run it here

    # With a copy of this thread's context: the form is still the check of whoever's
    # upload asked for it, which decides its place in the line for a browser
    # (src/browser_slots.py). A thread started bare would begin with none.
    context = contextvars.copy_context()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="form-check") as pool:
        return pool.submit(context.run, work, *args).result()


def _drive(
    recipe: FormRecipe,
    issuer: Issuer,
    identifier: str,
    candidate_name: str,
    names_the_holder: Any,
) -> tuple[CheckOutcome, str]:
    """One pass at the form. Every exit that is not a read page is UNREACHABLE."""
    unverified = (
        ""
        if recipe.verified
        else (
            " This form's method has not been run against a real credential yet, so "
            "treat a silent result as untested rather than as an answer."
        )
    )

    try:
        with browser_slot_sync(), _page(issuer) as page:
            retried(
                lambda: page.goto(
                    recipe.url, timeout=PAGE_TIMEOUT_MS, wait_until="domcontentloaded"
                )
            )

            field = page.locator(recipe.identifier_field).first
            field.wait_for(state="visible", timeout=RESULT_TIMEOUT_MS)
            field.fill(identifier)

            if recipe.submit:
                page.locator(recipe.submit).first.click()
            else:
                field.press("Enter")

            if recipe.wait_for:
                page.locator(recipe.wait_for).first.wait_for(timeout=RESULT_TIMEOUT_MS)
            else:
                page.wait_for_load_state("networkidle", timeout=RESULT_TIMEOUT_MS)

            # Where the form ended up still has to be the issuer's own site.
            if not is_registered_domain(page.url, issuer):
                return (
                    CheckOutcome.UNREACHABLE,
                    "The form navigated off the issuer's own domains, so nothing was "
                    f"read from it (it went to {domain_of(page.url)}).",
                )

            region = page.locator(recipe.result_region).first if recipe.result_region else None
            text = region.inner_text() if region is not None else page.inner_text("body")
    except BrowserBusy:
        logger.info("Form check for %s not started: every browser slot was taken.", issuer.key)
        return (
            CheckOutcome.UNREACHABLE,
            f"{issuer.name}'s verification form was not opened just now, because this "
            "server was already running as many checks as it runs at once. That says "
            "nothing about the document; checking again tries the form again.",
        )
    except NetworkResigned:
        return CheckOutcome.UNREACHABLE, BLOCKED_MESSAGE
    except Exception as error:  # noqa: BLE001 - every browser failure reads alike
        logger.warning("Form check failed for %s: %s", issuer.key, type(error).__name__)
        return (
            CheckOutcome.UNREACHABLE,
            f"{issuer.name}'s verification form could not be driven to a result. "
            "That is a fact about the form or the network and says nothing about "
            "the document." + unverified,
        )

    if candidate_name and names_the_holder(text, candidate_name):
        return (
            CheckOutcome.CONFIRMED,
            f"{issuer.name}'s own verification form returned a result carrying the "
            "holder's name.",
        )

    # The form answered and this system could not read a confirmation in it. Not a
    # denial: the result may render after this read, behind a tab, or in wording
    # no recipe anticipated.
    return (
        CheckOutcome.ANSWERED,
        f"{issuer.name}'s form was submitted and answered, but this system could "
        "not read the holder's name in the result. Open the form and read it."
        + unverified,
    )
