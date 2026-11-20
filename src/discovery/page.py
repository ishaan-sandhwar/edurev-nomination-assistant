"""Reading a portal and driving a recipe, in a browser that can reach only that portal.

Two operations, both through Playwright's async API so they run inside the
server's event loop without the thread workaround the synchronous API needs.

Every page opened here refuses requests off the portal's registrable domain. A
verification page pulls analytics, fonts and advertising from a dozen third
parties, and each of those is a request made on a student's behalf about a
document of theirs; refusing them keeps the check to the issuer and removes the
redirect-to-anywhere problem with it (design rules §5).
"""

from __future__ import annotations

import contextlib
import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from src.browser_loop import with_a_browser_loop
from src.browser_slots import browser_slot
from src.discovery.recipe import DiscoveredRecipe, RecipeKind
from src.discovery.safety import host_of, on_domain, registrable_domain
from src.discovery.synthesize import OTHER_WAY_IN, QUOTABLE, REVEAL_WORDS, has_identifier_field
from src.verification.network import retried_async

logger = logging.getLogger(__name__)

PAGE_TIMEOUT_MS = 20_000
SETTLE_TIMEOUT_MS = 8_000
# A result page is pictured whole - Pickl.ai prints the holder's name under an
# embedded copy of the certificate, below the first screen - but never taller than
# this, so an endless page cannot become an endless picture.
MAX_PICTURE_HEIGHT = 4_000
# How long a submitted form is given to answer, how often it is looked at, and how
# long its words must stay unchanged to count as the answer.
ANSWER_TIMEOUT_MS = 20_000
ANSWER_POLL_MS = 400
ANSWER_STILL_MS = 1_500
# Words a page shows while it is still working on the answer.
BUSY_WORDS = re.compile(
    r"\b(?:verifying|loading|processing|searching|checking|please\s+wait)\b\s*(?:\.\.\.|…)",
    re.IGNORECASE,
)

# Every visible control a page could be switched with, and the words on it.
CONTROLS_SCRIPT = """() => [...document.querySelectorAll('button, a, [role="tab"]')]
    .filter((element) => element.offsetWidth || element.offsetHeight)
    .map((element) => ({
        tag: element.tagName.toLowerCase(),
        role: element.getAttribute('role') || '',
        words: (element.innerText || '').trim().replace(/\\s+/g, ' '),
    }))"""

# The page as the model sees it: form structure and the words around it, nothing
# that executes and nothing that identifies a visitor.
MAX_SNAPSHOT_CHARS = 12_000
DROPPED_TAGS = (
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "template",
    "link",
    "meta",
    "img",
    "video",
    "audio",
    "canvas",
    "picture",
    "object",
    "embed",
)
KEPT_ATTRIBUTES = frozenset(
    {
        "id",
        "name",
        "type",
        "placeholder",
        "for",
        "action",
        "method",
        "aria-label",
        "href",
        "class",
        "role",
        "title",
        "value",
    }
)
MAX_ATTRIBUTE_CHARS = 80


@dataclass(frozen=True)
class PageRead:
    """A portal page as loaded."""

    final_url: str
    html: str
    error: str = ""
    screenshot_bytes: bytes | None = None
    is_login_gated: bool = False
    # The control pressed to show the identifier box, as a selector, or "".
    revealed_by: str = ""


@dataclass(frozen=True)
class RunRead:
    """What a recipe run left on screen."""

    final_url: str
    text: str
    error: str = ""
    screenshot_bytes: bytes | None = None
    is_login_gated: bool = False
    # Whether the holder's name was outlined on the page before it was pictured.
    marked: bool = False


class PortalBrowser(Protocol):
    """Reads a portal and drives a recipe on it."""

    async def read(self, url: str) -> PageRead: ...

    async def run(
        self,
        recipe: DiscoveredRecipe,
        certificate_id: str,
        candidate_name: str,
        secondary_value: str = "",
        qr_payload: bytes = b"",
        mark_name: str = "",
    ) -> RunRead: ...


def sanitise_dom(html: str, limit: int = MAX_SNAPSHOT_CHARS) -> str:
    """The page stripped to structure a recipe can be written from."""
    from bs4 import BeautifulSoup, Comment

    soup = BeautifulSoup(html, "html.parser")
    for element in soup(DROPPED_TAGS):
        element.decompose()
    for comment in soup.find_all(string=lambda value: isinstance(value, Comment)):
        comment.extract()
    for element in soup.find_all(True):
        kept = {}
        for attribute, value in element.attrs.items():
            if attribute not in KEPT_ATTRIBUTES:
                continue
            text = " ".join(value) if isinstance(value, list) else str(value)
            # A hidden field's value is a token or a session, never structure.
            if attribute == "value" and (element.get("type") or "").lower() == "hidden":
                continue
            kept[attribute] = text[:MAX_ATTRIBUTE_CHARS]
        element.attrs = kept
    root = soup.body or soup
    compact = re.sub(r"\s+", " ", str(root)).strip()
    return compact[:limit]


def visible_text(html: str) -> str:
    """The words a visitor would read on the page."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for element in soup(DROPPED_TAGS):
        element.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def _camera_feed(qr_payload: bytes, folder: Path) -> Path | None:
    """The certificate's QR code, redrawn from its exact bytes, as a fake camera's video."""
    from src.verification.scanned_page import redraw, write_feed

    try:
        return write_feed(redraw(qr_payload), folder)
    except (ValueError, ImportError) as error:
        logger.info("No camera picture for the scanner: %s", error)
        return None


def _cropped(shot: bytes) -> bytes:
    """A picture no taller than ``MAX_PICTURE_HEIGHT``, as JPEG."""
    import io

    from src.extraction.security import open_image

    with open_image(shot) as image:
        if image.height <= MAX_PICTURE_HEIGHT:
            return shot
        top = image.crop((0, 0, image.width, MAX_PICTURE_HEIGHT)).convert("RGB")
    buffer = io.BytesIO()
    top.save(buffer, format="JPEG", quality=60)
    return buffer.getvalue()


class PlaywrightPortalBrowser:
    """The real browser. Headless Chromium, one browser per operation."""

    async def _guarded_page(self, browser: Any, domain: str, camera: bool = False) -> Any:
        """A page whose every request and websocket off ``domain`` is refused.

        ``camera`` lets the page use the browser's camera - a fake one, showing only
        the certificate's QR code (``_run_scan``).
        """
        context = await browser.new_context(
            ignore_https_errors=False,
            permissions=["camera"] if camera else [],
            service_workers="block",
        )
        page = await context.new_page()
        page.set_default_timeout(PAGE_TIMEOUT_MS)

        async def gate(route: Any) -> None:
            url = route.request.url
            if on_domain(url, domain) or url.startswith(("data:", "blob:")):
                await route.continue_()
            else:
                await route.abort()

        async def socket_gate(socket: Any) -> None:
            address = socket.url.replace("wss://", "https://", 1).replace("ws://", "https://", 1)
            if on_domain(address, domain):
                socket.connect_to_server()
            else:
                await socket.close()

        await page.route("**/*", gate)
        await page.route_web_socket(lambda _: True, socket_gate)
        return page

    async def _settle(self, page: Any) -> None:
        """Wait for the page to go quiet, without failing when it never does."""
        # A busy page is still a page.
        with contextlib.suppress(Exception):
            await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)

    async def _reveal(self, page: Any) -> str:
        """Press the tab that shows the certificate number box; its selector, or "" if none.

        Only a control whose own words name a certificate number or ID is pressed -
        "Verify with Certificate Number" - never one leading to another way in.
        """
        controls = await page.evaluate(CONTROLS_SCRIPT)
        for control in controls:
            words = control.get("words") or ""
            if not REVEAL_WORDS.search(words) or OTHER_WAY_IN.search(words):
                continue
            if not QUOTABLE.match(words):
                continue
            tag = control["tag"]
            if tag not in ("button", "a"):
                tag = f'[role="{control["role"]}"]'
            selector = f'{tag}:has-text("{words}")'
            try:
                await page.locator(selector).first.click(timeout=PAGE_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 - a control that will not press reveals nothing
                continue
            return selector
        return ""

    async def _await_answer(self, page: Any, before: str, in_flight: set[Any]) -> None:
        """Wait for the page to answer a submit: its words changed, then quiet and still.

        Waiting for the network to go idle is not enough once a page has loaded - it
        already was, so the wait returns at once and the page is read while it still
        says "Verifying..." (Pickl.ai, 7 October 2026). So the page's own words are
        watched until they differ from before the submit, no request is open, no
        busy word is showing, and nothing has changed for a moment.
        """
        waited = still = 0
        last = before
        while waited < ANSWER_TIMEOUT_MS:
            await page.wait_for_timeout(ANSWER_POLL_MS)
            waited += ANSWER_POLL_MS
            try:
                now = await page.inner_text("body")
            except Exception:  # noqa: BLE001 - a page between two documents has no words yet
                still = 0
                continue
            if now != last:
                last, still = now, 0
                continue
            still += ANSWER_POLL_MS
            busy = bool(in_flight) or bool(BUSY_WORDS.search(now))
            if now != before and not busy and still >= ANSWER_STILL_MS:
                return

    async def _run_scan(
        self, recipe: DiscoveredRecipe, qr_payload: bytes, mark_name: str = ""
    ) -> RunRead:
        """Show the portal's own scanner the certificate's QR code, and read its answer.

        Chromium is started with a fake camera whose only picture is the code, redrawn
        from the exact bytes read off the certificate (the way Infosys Springboard's
        page is checked, src/verification/scanned_page.py), the page's scan button is
        pressed, and the page's answer is waited for like a form's.
        """
        from playwright.async_api import async_playwright

        if not qr_payload:
            return RunRead(final_url="", text="", error="the certificate carries no QR code")
        domain = registrable_domain(host_of(recipe.portal_url))
        with tempfile.TemporaryDirectory(prefix="edurev-camera-") as folder:
            feed = _camera_feed(qr_payload, Path(folder))
            if feed is None:
                return RunRead(final_url="", text="", error="the QR code could not be redrawn")
            try:
                async with browser_slot(), async_playwright() as driver:
                    browser = await driver.chromium.launch(
                        headless=True,
                        args=[
                            "--use-fake-device-for-media-stream",
                            "--use-fake-ui-for-media-stream",
                            f"--use-file-for-fake-video-capture={feed.as_posix()}",
                        ],
                    )
                    try:
                        page = await self._guarded_page(browser, domain, camera=True)
                        in_flight: set[Any] = set()

                        def opened(request: Any) -> None:
                            in_flight.add(request)

                        def closed(request: Any) -> None:
                            in_flight.discard(request)

                        page.on("request", opened)
                        page.on("requestfinished", closed)
                        page.on("requestfailed", closed)
                        await retried_async(
                            lambda: page.goto(
                                recipe.portal_url,
                                wait_until="domcontentloaded",
                                timeout=PAGE_TIMEOUT_MS,
                            )
                        )
                        await self._settle(page)
                        before = await page.inner_text("body")
                        await page.locator(recipe.scan_selector).first.click()
                        await self._await_answer(page, before, in_flight)
                        text = await page.inner_text("body")
                        marked = await self._mark(page, mark_name)
                        picture = await self._picture(page)
                        return RunRead(
                            final_url=page.url, text=text, screenshot_bytes=picture, marked=marked
                        )
                    finally:
                        await browser.close()
            except Exception as error:  # noqa: BLE001 - every browser failure reads alike
                logger.warning("Scan run failed on %s: %s", domain, type(error).__name__)
                return RunRead(
                    final_url="", text="", error="the portal's scanner could not be shown the code"
                )

    async def _mark(self, page: Any, name: str) -> bool:
        """Outline the holder's name on the answer: the one mark this system adds.

        The same outline the registered issuers' pictures carry (capture.py), so a
        reviewer finds the name at a glance; the caption says the outline is ours.
        """
        if not name.strip():
            return False
        from src.verification.capture import MARK_COLOUR, MARK_LIMIT, MARK_SCRIPT

        try:
            return await page.evaluate(MARK_SCRIPT, [name, MARK_COLOUR, MARK_LIMIT]) > 0
        except Exception:  # noqa: BLE001 - an outline is a courtesy, never a failure
            return False

    async def _picture(self, page: Any) -> bytes | None:
        """The whole page as a JPEG, cut off at ``MAX_PICTURE_HEIGHT``."""
        try:
            shot = await page.screenshot(type="jpeg", quality=60, full_page=True)
        except Exception:  # noqa: BLE001 - a run without a picture is still a run
            return None
        return _cropped(shot)

    @with_a_browser_loop
    async def read(self, url: str) -> PageRead:
        """Load one portal page and return its HTML and screenshot."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return PageRead(final_url=url, html="", error="the browser is not installed")

        domain = registrable_domain(host_of(url))
        try:
            async with browser_slot(), async_playwright() as driver:
                browser = await driver.chromium.launch(headless=True)
                try:
                    page = await self._guarded_page(browser, domain)
                    await retried_async(
                        lambda: page.goto(
                            url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS
                        )
                    )
                    await self._settle(page)
                    has_password = await page.locator('input[type="password"]').count() > 0
                    lower_url = page.url.lower()
                    is_login = has_password or any(
                        m in lower_url for m in ("/login", "/signin", "/auth/", "/cas/login")
                    )
                    html = await page.content()
                    revealed_by = ""
                    if not is_login and not has_identifier_field(html):
                        revealed_by = await self._reveal(page)
                        if revealed_by:
                            await self._settle(page)
                            html = await page.content()
                    screenshot: bytes | None = None
                    with contextlib.suppress(Exception):
                        screenshot = await page.screenshot(type="jpeg", quality=60)
                    return PageRead(
                        final_url=page.url,
                        html=html,
                        screenshot_bytes=screenshot,
                        is_login_gated=is_login,
                        revealed_by=revealed_by,
                    )
                finally:
                    await browser.close()
        except Exception as error:  # noqa: BLE001 - every browser failure reads alike
            logger.warning("Portal read failed on %s: %s", domain, type(error).__name__)
            return PageRead(final_url=url, html="", error="the portal could not be loaded")

    @with_a_browser_loop
    async def run(
        self,
        recipe: DiscoveredRecipe,
        certificate_id: str,
        candidate_name: str,
        secondary_value: str = "",
        qr_payload: bytes = b"",
        mark_name: str = "",
    ) -> RunRead:
        """Drive the recipe once and return what the result area says and shows.

        ``mark_name`` is outlined on the answer before it is pictured - the holder's
        name, on the run made with the certificate's own number, never the control's.
        """
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return RunRead(final_url="", text="", error="the browser is not installed")
        if recipe.kind is RecipeKind.SCAN:
            return await self._run_scan(recipe, qr_payload, mark_name)

        start = recipe.start_url(certificate_id)
        domain = registrable_domain(host_of(recipe.portal_url))
        try:
            async with browser_slot(), async_playwright() as driver:
                browser = await driver.chromium.launch(headless=True)
                try:
                    page = await self._guarded_page(browser, domain)
                    in_flight: set[Any] = set()

                    def opened(request: Any) -> None:
                        in_flight.add(request)

                    def closed(request: Any) -> None:
                        in_flight.discard(request)

                    page.on("request", opened)
                    page.on("requestfinished", closed)
                    page.on("requestfailed", closed)
                    await retried_async(
                        lambda: page.goto(
                            start, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS
                        )
                    )
                    if recipe.kind is RecipeKind.FORM:
                        # A page built in a framework ignores what is typed before it
                        # has finished starting, so it is let settle first.
                        await self._settle(page)
                        if recipe.reveal_selector:
                            await page.locator(recipe.reveal_selector).first.click()
                        if recipe.dropdown_selector and recipe.dropdown_value:
                            with contextlib.suppress(Exception):
                                await page.locator(recipe.dropdown_selector).first.select_option(
                                    recipe.dropdown_value
                                )
                        field = page.locator(recipe.input_selector).first
                        await field.wait_for(state="visible", timeout=PAGE_TIMEOUT_MS)
                        await field.fill(certificate_id)
                        if recipe.name_selector and candidate_name:
                            await page.locator(recipe.name_selector).first.fill(candidate_name)
                        if recipe.secondary_selector and secondary_value:
                            with contextlib.suppress(Exception):
                                await page.locator(recipe.secondary_selector).first.fill(
                                    secondary_value
                                )
                        before = await page.inner_text("body")
                        if recipe.submit_selector:
                            await page.locator(recipe.submit_selector).first.click()
                        else:
                            await field.press("Enter")
                        await self._await_answer(page, before, in_flight)
                    else:
                        await self._settle(page)
                    if recipe.result_selector:
                        text = await page.locator(recipe.result_selector).first.inner_text()
                    else:
                        text = await page.inner_text("body")
                    marked = await self._mark(page, mark_name)
                    return RunRead(
                        final_url=page.url,
                        text=text,
                        screenshot_bytes=await self._picture(page),
                        marked=marked,
                    )
                finally:
                    await browser.close()
        except Exception as error:  # noqa: BLE001 - every browser failure reads alike
            logger.warning("Recipe run failed on %s: %s", domain, type(error).__name__)
            return RunRead(
                final_url="", text="", error="the portal could not be driven to a result"
            )
