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
from dataclasses import dataclass
from typing import Any, Protocol

from src.browser_loop import with_a_browser_loop
from src.discovery.recipe import DiscoveredRecipe, RecipeKind
from src.discovery.safety import host_of, on_domain, registrable_domain

logger = logging.getLogger(__name__)

PAGE_TIMEOUT_MS = 20_000
SETTLE_TIMEOUT_MS = 8_000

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


@dataclass(frozen=True)
class RunRead:
    """What a recipe run left on screen."""

    final_url: str
    text: str
    error: str = ""
    screenshot_bytes: bytes | None = None
    is_login_gated: bool = False


class PortalBrowser(Protocol):
    """Reads a portal and drives a recipe on it."""

    async def read(self, url: str) -> PageRead: ...

    async def run(
        self,
        recipe: DiscoveredRecipe,
        certificate_id: str,
        candidate_name: str,
        secondary_value: str = "",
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


class PlaywrightPortalBrowser:
    """The real browser. Headless Chromium, one browser per operation."""

    async def _guarded_page(self, browser: Any, domain: str) -> Any:
        """A page whose every request off ``domain`` is aborted."""
        context = await browser.new_context(ignore_https_errors=False)
        page = await context.new_page()
        page.set_default_timeout(PAGE_TIMEOUT_MS)

        async def gate(route: Any) -> None:
            url = route.request.url
            if on_domain(url, domain) or url.startswith(("data:", "blob:")):
                await route.continue_()
            else:
                await route.abort()

        await page.route("**/*", gate)
        return page

    async def _settle(self, page: Any) -> None:
        """Wait for the page to go quiet, without failing when it never does."""
        # A busy page is still a page.
        with contextlib.suppress(Exception):
            await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)

    @with_a_browser_loop
    async def read(self, url: str) -> PageRead:
        """Load one portal page and return its HTML and screenshot."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return PageRead(final_url=url, html="", error="the browser is not installed")

        domain = registrable_domain(host_of(url))
        try:
            async with async_playwright() as driver:
                browser = await driver.chromium.launch(headless=True)
                try:
                    page = await self._guarded_page(browser, domain)
                    await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
                    await self._settle(page)
                    has_password = await page.locator('input[type="password"]').count() > 0
                    lower_url = page.url.lower()
                    is_login = has_password or any(
                        m in lower_url for m in ("/login", "/signin", "/auth/", "/cas/login")
                    )
                    screenshot: bytes | None = None
                    with contextlib.suppress(Exception):
                        screenshot = await page.screenshot(type="jpeg", quality=60)
                    return PageRead(
                        final_url=page.url,
                        html=await page.content(),
                        screenshot_bytes=screenshot,
                        is_login_gated=is_login,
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
    ) -> RunRead:
        """Drive the recipe once and return what the result area says and shows."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return RunRead(final_url="", text="", error="the browser is not installed")

        start = recipe.start_url(certificate_id)
        domain = registrable_domain(host_of(recipe.portal_url))
        try:
            async with async_playwright() as driver:
                browser = await driver.chromium.launch(headless=True)
                try:
                    page = await self._guarded_page(browser, domain)
                    await page.goto(start, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
                    if recipe.kind is RecipeKind.FORM:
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
                        if recipe.submit_selector:
                            await page.locator(recipe.submit_selector).first.click()
                        else:
                            await field.press("Enter")
                    await self._settle(page)
                    if recipe.result_selector:
                        text = await page.locator(recipe.result_selector).first.inner_text()
                    else:
                        text = await page.inner_text("body")
                    screenshot: bytes | None = None
                    with contextlib.suppress(Exception):
                        screenshot = await page.screenshot(type="jpeg", quality=60)
                    return RunRead(
                        final_url=page.url, text=text, screenshot_bytes=screenshot
                    )
                finally:
                    await browser.close()
        except Exception as error:  # noqa: BLE001 - every browser failure reads alike
            logger.warning("Recipe run failed on %s: %s", domain, type(error).__name__)
            return RunRead(
                final_url="", text="", error="the portal could not be driven to a result"
            )
