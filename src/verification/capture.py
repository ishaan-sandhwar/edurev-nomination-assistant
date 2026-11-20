"""A picture of the issuer's own page, kept for the person who decides.

When this system opens the page an issuer keeps for one certificate - the address
in the certificate's QR code, or the one built from its identifier - it now keeps a
picture of what that page showed, with the holder's name outlined where it appears.
The picture is stored beside the uploaded pages and shown to the Standing Committee
next to the certificate.

Why a picture and not only a badge. "Issuer-confirmed" asks a reviewer to take this
system's word for what a page said. A picture of the issuer's page lets them read
the issuer's answer themselves - the holder's name, the event, the organiser, and
whatever the issuer prints beside them - which is the only kind of claim design
rules §2 rule 2 lets this system make. The committee's trust stays on the issuer.

Four properties hold.

**Only the issuer's page.** Addresses arrive from ``verify.py``, which has already
put them on the issuer's registered domains. They are checked again here before a
browser opens them. The browser refuses every request off those domains, except
pictures, fonts and styles from hosts the registry names as the issuer's own asset
hosts; it blocks service workers, which could otherwise answer requests the gate
never sees; it closes any websocket off the domains; and the page it ends on must
still be on them.

**The words decide, not the picture.** A confirmation comes from the page's text,
under the same rule ``router.py``'s Handler A applies to a fetched page: the name
printed on the certificate, found on a page whose address has a certificate page's
shape and does not itself carry the name. A link the student gave must also show
the certificate's title or identifier, because the name alone proves only that the
page is theirs - not that it is this certificate rather than another they hold. The
picture is what lets a person check that reading.

**Additive.** An issuer's denial is never overturned, a tier is never lowered, and
a document with no record page to open is returned untouched. A page that cannot
be rendered changes nothing, and the plain fetch in ``router.py`` still runs.

**Held like the documents.** The picture shows a student's name, so it is never
cached here. ``src/api/portal.py`` stores it beside the uploaded pages and it is
deleted with them when a decision is recorded (design rules §5).
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Protocol

from src.browser_loop import with_a_browser_loop
from src.browser_slots import browser_slot
from src.extraction.schema import Extraction
from src.verification.issuers import ISSUERS, Issuer, domain_of, is_registered_domain
from src.verification.network import retried_async
from src.verification.router import _page_names_the_holder as names_the_holder
from src.verification.router import reads_as_the_record
from src.verification.schema import (
    AddressSource,
    CheckOutcome,
    DocumentVerification,
    PageCapture,
    VerificationTier,
)

logger = logging.getLogger(__name__)

BROWSER_CHECK_ENV = "VERIFICATION_BROWSER_CHECK"
SWITCHED_ON = frozenset({"1", "true", "yes", "on"})

VIEWPORT = {"width": 1280, "height": 900}
PAGE_TIMEOUT_MS = 30_000
# How long a page's own script is given to put the record on screen. Examly's took
# about five seconds after its document had loaded, on 2026-09-17.
RECORD_WAIT_MS = 15_000
POLL_MS = 500
SETTLE_TIMEOUT_MS = 5_000

# Pages animate their answer in. Infosys Springboard's result fades and slides in
# over about 800 ms, and a picture taken the moment the name appeared showed it
# half-drawn - faded, its last rows not yet in (seen 2026-09-22). So finite
# animations and images still loading are waited for, never longer than this. An
# infinite animation - a spinner - is not waited for at all.
ANIMATION_WAIT_MS = 3_000
SETTLE_SCRIPT = """(limit) => {
  const finite = document.getAnimations().filter((animation) => {
    const timing = animation.effect && animation.effect.getComputedTiming();
    return !timing || timing.iterations !== Infinity;
  });
  const loading = [...document.images].filter((image) => !image.complete);
  return Promise.race([
    Promise.all([
      ...finite.map((animation) => animation.finished.catch(() => null)),
      ...loading.map((image) => new Promise((done) => {
        image.addEventListener("load", done);
        image.addEventListener("error", done);
      })),
    ]),
    new Promise((done) => setTimeout(done, limit)),
  ]).then(() => true);
}"""
# The record is taken to be on screen once the page carries this much text and it
# has stopped changing. A loading placeholder ("Loading...") is a few characters;
# Examly's record page is well over a hundred. Waiting for a name that is not there
# gives the page longer to settle, because stopping early there costs a match.
MIN_RECORD_CHARS = 80
STABLE_POLLS = 3
STABLE_POLLS_SEEKING_A_NAME = 8
# A certificate page is a screen or two. Past this the picture is cut off rather
# than stored as megabytes of footer.
MAX_PICTURE_HEIGHT = 3_000

# What an asset host may serve. None of these can put words on the page that the
# name check reads, and none can take the page somewhere else.
STATIC_RESOURCES = frozenset({"image", "stylesheet", "font", "media"})

MARK_COLOUR = "#e8a200"
MARK_LIMIT = 5

# How much of a record page's text is kept beside its picture. A certificate page
# says what it has to in a few hundred characters; the rest is navigation.
MAX_PAGE_TEXT_CHARS = 20_000

# Outlines the smallest visible elements whose text holds the whole name, folded the
# way ``names.normalise`` folds it. An outline takes no space, so nothing on the
# issuer's page moves.
MARK_SCRIPT = """
([name, colour, limit]) => {
  const fold = (value) => (value || "")
    .normalize("NFKD").replace(/[\\u0300-\\u036f]/g, "")
    .toLowerCase().replace(/[^a-z\\s]+/g, " ").replace(/\\s+/g, " ").trim();
  const wanted = fold(name);
  if (!wanted || !document.body) return 0;
  const reversed = wanted.split(" ").reverse().join(" ");
  const holds = (element) => {
    const text = fold(element.innerText);
    return text.includes(wanted) || text.includes(reversed);
  };
  const skipped = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE"]);
  const found = [];
  for (const element of document.body.querySelectorAll("*")) {
    if (skipped.has(element.tagName) || !holds(element)) continue;
    if ([...element.children].some(holds)) continue;
    const box = element.getBoundingClientRect();
    if (box.width === 0 || box.height === 0) continue;
    found.push(element);
    if (found.length >= limit) break;
  }
  for (const element of found) {
    element.style.setProperty("outline", `3px solid ${colour}`, "important");
    element.style.setProperty("outline-offset", "3px", "important");
  }
  return found.length;
}
"""


def capture_enabled() -> bool:
    """True only when the browser route has been explicitly switched on."""
    return os.environ.get(BROWSER_CHECK_ENV, "").strip().lower() in SWITCHED_ON


# ---------------------------------------------------------------------------
# Which page, and what the browser may load while showing it
# ---------------------------------------------------------------------------


def issuer_named(name: str) -> Issuer | None:
    """The registry entry a verification names, by its exact name.

    Not ``issuers.find``: that matches by containment and skips the issuers known
    only by their QR domain, and a verification already carries the registry's own
    spelling of the name.
    """
    return next((issuer for issuer in ISSUERS if issuer.name == name), None)


def record_address(verification: DocumentVerification, issuer: Issuer) -> str:
    """The issuer's page for this one certificate, or "" when there is none to open.

    Three kinds of link are never opened as a record: a search form, which shows no
    record until someone types into it; a scanner page, which needs a camera; and an
    address built from an identifier nobody has confirmed, or from a template nobody
    has confirmed, where an empty page would look exactly like a missing record. A
    link the student gave must also have the shape of one certificate's page - it is
    checked where it was chosen, and again here, because this is where it is opened.
    """
    link = verification.link
    if link is None or link.is_search_form or link.scans_qr:
        return ""
    if not is_registered_domain(link.url, issuer):
        return ""
    if link.source is AddressSource.GIVEN and not issuer.is_record_address(link.url):
        return ""
    if not link.is_given_whole and not (
        verification.identifier_confirmed and issuer.is_fetchable
    ):
        return ""
    return link.url


def may_load(request_url: str, resource_type: str, issuer: Issuer) -> bool:
    """Whether the page may make this request while it is being captured."""
    if request_url.startswith(("data:", "blob:")):
        return True
    if is_registered_domain(request_url, issuer):
        return True
    if resource_type not in STATIC_RESOURCES:
        return False
    host = domain_of(request_url)
    return bool(host) and any(
        host == allowed or host.endswith(f".{allowed}") for allowed in issuer.asset_hosts
    )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RenderedRecord:
    """What the browser saw at one address."""

    final_url: str
    text: str
    image: bytes = field(default=b"", repr=False)
    marked: bool = False
    error: str = ""


class RecordRenderer(Protocol):
    """Anything that opens an issuer's page and returns its words and a picture."""

    async def render(self, url: str, issuer: Issuer, candidate_name: str) -> RenderedRecord: ...


class PlaywrightRecordRenderer:
    """Headless Chromium that can reach only the issuer, and keeps a picture."""

    @with_a_browser_loop
    async def render(self, url: str, issuer: Issuer, candidate_name: str) -> RenderedRecord:
        """Open one record page, wait for the record, outline the name, take the picture."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return RenderedRecord("", "", error="the browser is not installed")

        try:
            async with browser_slot(), async_playwright() as driver:
                browser = await _launch(driver)
                try:
                    context = await browser.new_context(
                        viewport=VIEWPORT, service_workers="block", ignore_https_errors=False
                    )
                    page = await context.new_page()
                    page.set_default_timeout(PAGE_TIMEOUT_MS)
                    await page.route("**/*", _request_gate(issuer))
                    await page.route_web_socket(lambda _: True, _socket_gate(issuer))
                    await retried_async(
                        lambda: page.goto(
                            url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS
                        )
                    )
                    text = await _wait_for_record(page, candidate_name)

                    if not is_registered_domain(page.url, issuer):
                        return RenderedRecord(
                            page.url, "", error="the page ended off the issuer's own domains"
                        )
                    marked = False
                    if candidate_name and names_the_holder(text, candidate_name):
                        with contextlib.suppress(Exception):  # an outline is a courtesy
                            marked = (
                                await page.evaluate(
                                    MARK_SCRIPT, [candidate_name, MARK_COLOUR, MARK_LIMIT]
                                )
                                > 0
                            )
                    return RenderedRecord(page.url, text, await _picture(page), marked)
                finally:
                    await browser.close()
        except Exception as error:  # noqa: BLE001 - every browser failure reads alike
            logger.warning(
                "Issuer page could not be captured for %s: %s", issuer.key, type(error).__name__
            )
            return RenderedRecord("", "", error="the issuer's page could not be rendered")


async def _launch(driver: Any) -> Any:
    """Full Chromium in headless mode, or the headless shell where that is all there is.

    Full Chromium first because some portals turn the shell away: Examly answered it
    with "Please use latest version of Google Chrome" and rendered nothing else.
    """
    try:
        return await driver.chromium.launch(headless=True, channel="chromium")
    except Exception as error:  # noqa: BLE001 - a missing build is not a failure yet
        logger.info(
            "Full Chromium unavailable (%s); using the headless shell", type(error).__name__
        )
        return await driver.chromium.launch(headless=True)


def _request_gate(issuer: Issuer) -> Any:
    """A route handler that lets through only what ``may_load`` allows."""

    async def gate(route: Any) -> None:
        request = route.request
        if may_load(request.url, request.resource_type, issuer):
            await route.continue_()
        else:
            await route.abort()

    return gate


def may_open_socket(socket_url: str, issuer: Issuer) -> bool:
    """Whether the page may open this websocket while it is being captured.

    The registry's domain check reads web addresses, so the socket's scheme is read
    as one: ``wss://host/path`` sits on the same host as ``https://host/path``.
    """
    address = re.sub(r"^wss?://", "https://", socket_url.strip(), flags=re.IGNORECASE)
    return is_registered_domain(address, issuer)


def _socket_gate(issuer: Issuer) -> Any:
    """A websocket handler that connects only to the issuer's own domains."""

    async def gate(socket: Any) -> None:
        if may_open_socket(socket.url, issuer):
            socket.connect_to_server()
        else:
            await socket.close()

    return gate


async def _visible_text(page: Any) -> str:
    """The page's visible words, or "" while it has none to give."""
    try:
        return await page.inner_text("body")
    except Exception:  # noqa: BLE001 - a page mid-navigation has no body yet
        return ""


async def _wait_for_record(page: Any, candidate_name: str) -> str:
    """The page's text once the record is on screen, or once waiting stops helping.

    With a name to look for, the wait ends when it appears. Otherwise it ends when
    the page carries a record's worth of text that has stopped changing - sooner
    when there was no name to wait for. Either way it ends at ``RECORD_WAIT_MS``,
    and whatever is on screen then is what is read.
    """
    needed = STABLE_POLLS_SEEKING_A_NAME if candidate_name else STABLE_POLLS
    text = ""
    previous = None
    unchanged = 0
    for _ in range(RECORD_WAIT_MS // POLL_MS):
        text = await _visible_text(page)
        if candidate_name and names_the_holder(text, candidate_name):
            break
        unchanged = unchanged + 1 if text == previous else 0
        previous = text
        if len(" ".join(text.split())) >= MIN_RECORD_CHARS and unchanged >= needed:
            break
        await page.wait_for_timeout(POLL_MS)

    # Pictures and fonts are still arriving once the words are there.
    with contextlib.suppress(Exception):
        await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
    # And the answer is still being drawn: animations finishing, images decoding.
    with contextlib.suppress(Exception):
        await page.evaluate(SETTLE_SCRIPT, ANIMATION_WAIT_MS)
    return await _visible_text(page) or text


async def _picture(page: Any) -> bytes:
    """The whole page as a PNG, cut off at ``MAX_PICTURE_HEIGHT``."""
    height = await page.evaluate(
        "() => Math.max(document.documentElement.scrollHeight,"
        " document.body ? document.body.scrollHeight : 0)"
    )
    clipped = max(VIEWPORT["height"], min(int(height or 0), MAX_PICTURE_HEIGHT))
    return await page.screenshot(
        type="png",
        full_page=True,
        animations="disabled",
        clip={"x": 0, "y": 0, "width": VIEWPORT["width"], "height": clipped},
    )


# ---------------------------------------------------------------------------
# The upload pipeline stage
# ---------------------------------------------------------------------------


def _folded(text: str) -> str:
    """Lowercase letters and digits in single-spaced words, accents folded away."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


# Words a certificate prints around its title that an issuer's page may not repeat.
# Dropped from the ends of a title only: in the middle they are part of the name.
GENERIC_TITLE_EDGES = frozenset(
    {
        "certificate", "certification", "of", "in", "for", "the", "course", "completion",
        "completing", "achievement", "participation", "award", "awarded", "program",
        "programme",
    }
)


def title_on_page(page_text: str, title: str) -> bool:
    """True when a certificate's printed title appears on the page, as a phrase.

    As a phrase and in order, because neighbouring credentials differ by a word in
    the middle: "Oracle Cloud Infrastructure 2025 Certified AI Foundations Associate"
    carries every word of "... 2025 Certified Foundations Associate", and a year or a
    version is one word too. Generic words at either end - "Certificate of" - are
    dropped first, since a certificate prints them and the issuer's page may not.
    """
    wanted = _folded(title).split()
    while wanted and wanted[0] in GENERIC_TITLE_EDGES:
        wanted.pop(0)
    while wanted and wanted[-1] in GENERIC_TITLE_EDGES:
        wanted.pop()
    if len(wanted) < 2:
        return False
    return f" {' '.join(wanted)} " in f" {_folded(page_text)} "


def identifier_on_page(page_text: str, identifier: str) -> bool:
    """True when a certificate's identifier is on the page, however it is spaced."""
    wanted = re.sub(r"[^a-z0-9]", "", identifier.lower())
    if len(wanted) < 6:
        return False
    return wanted in re.sub(r"[^a-z0-9]", "", (page_text or "").lower())


def unties_from_the_certificate(page_text: str, title: str, identifier: str) -> str:
    """Why a page may be another credential of the same holder, or "" when it is this one."""
    if identifier_on_page(page_text, identifier) or title_on_page(page_text, title):
        return ""
    if not title and not identifier:
        return (
            "That page carries the name printed on the certificate, but no title or "
            "certificate ID was read off the certificate to show the page is about this "
            "one, and one person can hold several credentials. Compare the page's "
            "title with the certificate."
        )
    return (
        "That page carries the name printed on the certificate, but not the "
        "certificate's title or certificate ID, so it may be another credential held by "
        "the same person. Compare the two."
    )


def _source_of(verification: DocumentVerification) -> AddressSource:
    """Where the opened address came from."""
    return verification.link.source if verification.link is not None else AddressSource.BUILT


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def capture_issuer_page(
    verification: DocumentVerification,
    extraction: Extraction,
    renderer: RecordRenderer | None = None,
    earlier: PageCapture | None = None,
) -> DocumentVerification:
    """Open the issuer's page for this certificate, keep a picture, and read it.

    ``earlier`` is a picture this student already had taken of the same page. It is
    reused rather than opening the issuer again for every re-upload of one file; the
    caller decides how old is too old.
    """
    if not capture_enabled():
        return verification
    issuer = issuer_named(verification.issuer_name)
    if issuer is None:
        return verification
    address = record_address(verification, issuer)
    if not address:
        return verification

    holder = (extraction.value("holder_name") or "").strip()
    # What ties an issuer's page to this certificate rather than to the holder: the
    # title the certificate prints (read into `role`) and its identifier.
    title = (extraction.value("role") or "").strip()
    identifier = (extraction.value("verification_id") or "").strip()
    if earlier is not None and earlier.url == address and earlier.name_sought == bool(holder):
        return _read(verification, issuer, earlier, holder, title, identifier)

    rendered = await (renderer or PlaywrightRecordRenderer()).render(address, issuer, holder)
    if rendered.error or not rendered.image:
        logger.info("No picture of %s's page: %s", issuer.name, rendered.error or "empty")
        # Nothing about the outcome changes - the plain fetch in router.py still
        # runs - but a reviewer who expects a picture is told why there is none.
        return replace(
            verification,
            notes=verification.notes
            + (
                f"{issuer.name}'s page for this certificate could not be opened in a "
                "browser just now, so no picture of it was kept. The link opens the "
                "same page.",
            ),
        )

    capture = PageCapture(
        url=address,
        final_url=rendered.final_url,
        issuer_name=issuer.name,
        captured_at=_now(),
        image=rendered.image,
        name_sought=bool(holder),
        names_holder=bool(holder) and names_the_holder(rendered.text, holder),
        marked=rendered.marked,
        page_text=" ".join(rendered.text.split())[:MAX_PAGE_TEXT_CHARS],
        address_source=_source_of(verification).value,
    )
    return _read(verification, issuer, capture, holder, title, identifier)


def _read(
    verification: DocumentVerification,
    issuer: Issuer,
    capture: PageCapture,
    holder: str,
    title: str = "",
    identifier: str = "",
) -> DocumentVerification:
    """The verification with the picture attached and what its page says folded in."""
    # The generic tier sentences describe a page nobody has opened, identified by an
    # identifier. Neither is true once there is a picture of it, and an address that
    # arrived whole may not involve an identifier at all.
    where = _source_of(verification).where
    pictured = replace(
        verification,
        capture=capture,
        tier_detail=verification.tier_detail
        or (
            f"{issuer.name} keeps a page for this certificate, {where}. This system "
            "opened it and kept a picture of it; the link opens the same page."
        ),
    )

    # A denial stands. The picture still goes to the reviewer: what "no record"
    # looked like on the issuer's own page is worth seeing.
    if verification.outcome is CheckOutcome.NO_RECORD:
        return pictured

    refusal = reads_as_the_record(capture.url, issuer, holder) or reads_as_the_record(
        capture.final_url, issuer, holder
    )
    # A link the student chose can be any credential they hold. The name proves the
    # page is theirs; only the title or the identifier proves it is this one.
    if not refusal and capture.address_source == AddressSource.GIVEN.value:
        refusal = unties_from_the_certificate(capture.page_text, title, identifier)
    if capture.names_holder and not refusal:
        said = "That page carries the name printed on the certificate."
        if capture.address_source == AddressSource.GIVEN.value:
            tie = "identifier" if identifier_on_page(capture.page_text, identifier) else "title"
            said = f"That page carries the name and the {tie} printed on the certificate."
        return replace(
            pictured,
            tier=VerificationTier.ISSUER_CONFIRMED,
            outcome=CheckOutcome.CONFIRMED,
            outcome_detail=said,
        )

    # Confirmed earlier by another route: the picture is added, nothing is lowered.
    if verification.outcome is CheckOutcome.CONFIRMED:
        return pictured

    if capture.names_holder:
        detail = refusal
    elif not capture.name_sought:
        detail = (
            "No name was read off the certificate to look for on that page, so compare "
            "the picture with the certificate."
        )
    else:
        detail = (
            "The name printed on the certificate was not found on that page. Compare the "
            "picture with the certificate."
        )
    return replace(
        pictured,
        outcome=CheckOutcome.ANSWERED,
        outcome_detail=detail,
        asks_for_a_person=True,
    )


def names_the_student(capture: PageCapture, stated_name: str) -> bool:
    """Whether the name given in a nomination appears on this issuer's page.

    For the reviewer's screen, where the nomination's identity is known and a scan
    may have yielded no printed name at all. It is a weaker fact than
    ``names_holder`` and is never used to confirm anything: the stated name is the
    student's own word, so this says the issuer's page names the person who
    submitted, not that the certificate agrees with the issuer. The same address
    rules apply - a page that could be repeating its address says nothing here
    either.
    """
    issuer = issuer_named(capture.issuer_name)
    if issuer is None or not stated_name.strip() or not capture.page_text:
        return False
    # A link the student pasted can be any credential of theirs, and their stated
    # name is on every one of them. Without the certificate's title to tie the page
    # to - which this check does not have - the name says nothing about this one.
    if capture.address_source == AddressSource.GIVEN.value:
        return False
    if reads_as_the_record(capture.url, issuer, stated_name) or reads_as_the_record(
        capture.final_url, issuer, stated_name
    ):
        return False
    return names_the_holder(capture.page_text, stated_name)


# Where the opened address came from, as the caption's first sentence ends.
# Where a picture from the discovery agent was taken (src/discovery/use.py): at a
# portal the Internal Team approved, or at one whose sandbox run passed but which no
# person has approved yet. Neither is in the registry, so the caption says so.
APPROVED_PORTAL = "discovered"
CANDIDATE_PORTAL = "discovered_candidate"
# A page that verifies only through a camera, shown the certificate's own QR code
# (src/verification/scanned_page.py). No address was opened: the issuer's scanner read
# the code, so the caption says that rather than naming an address.
SCANNED_BY_ISSUER = "scanned"

OPENED_AT: dict[str, str] = {
    AddressSource.QR_CODE.value: " at the address in the certificate's QR code",
    AddressSource.PRINTED.value: " at the address printed on the certificate",
    AddressSource.GIVEN.value: (
        " at a link the student gave, which is on the issuer's own website"
    ),
    AddressSource.BUILT.value: " at the address built from the certificate's ID",
    APPROVED_PORTAL: (
        " at the portal this system's issuer search found, approved by the Internal Team"
    ),
    CANDIDATE_PORTAL: (
        " at a portal this system's issuer search found, which the Internal Team "
        "has not yet approved"
    ),
    SCANNED_BY_ISSUER: (
        ", after its own scanner read the QR code printed on the certificate"
    ),
}


def caption(capture: PageCapture, names_student: bool = False) -> str:
    """The sentences under the picture, saying where it was opened and which marks are ours."""
    at = OPENED_AT.get(capture.address_source, "")
    opened = f"{capture.issuer_name}'s own page, as it looked when this system opened it{at}."
    if capture.marked:
        said = (
            f"{opened} The outline around the holder's name was drawn by this system; "
            "everything else is the issuer's page."
        )
    elif capture.names_holder:
        said = f"{opened} The name printed on the certificate appears on it."
    elif capture.name_sought:
        said = f"{opened} The name printed on the certificate was not found on it."
    elif names_student:
        said = f"{opened} No name was read off the certificate, so nothing on it is marked."
    else:
        said = (
            f"{opened} No name was read off the certificate, so nothing on it is marked - "
            "compare it with the certificate."
        )
    if names_student and not capture.names_holder:
        said += (
            " The name given in this nomination appears on it - the student's own "
            "statement, compared with the issuer's page."
        )
    return said
