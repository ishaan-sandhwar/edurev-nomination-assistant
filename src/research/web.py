"""Reading the web from this laptop, for the research engine.

The model that reads what is found runs on this machine's GPU; nothing here sends a
certificate, a name or a question to an AI company. What goes out is what a person
researching a certification would type into a search box - the credential's name
and its issuer - and ordinary page requests to the pages that come back.

Two operations, both screened by the discovery agent's address rules
(``src/discovery/safety.py``): only https, only public hosts, no credentials in an
address, DNS answers checked, and every redirect screened again before it is
followed, because a public page can redirect to a private address.

**Search needs no key.** DuckDuckGo's HTML endpoint answers a plain request. It is
the one outside service this module depends on and it can refuse or change; when
it does, research falls back to the pages the catalogue already names for the
issuer, and failing those it says it found nothing. It never guesses.
"""

from __future__ import annotations

import contextlib
import logging
import re
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import parse_qs, urljoin, urlsplit

from src.discovery.safety import address_problem, host_of, registrable_domain
from src.verification.network import retried

logger = logging.getLogger(__name__)

SEARCH_URL = "https://html.duckduckgo.com/html/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
)
TIMEOUT_SECONDS = 12.0
MAX_REDIRECTS = 3
MAX_PAGE_BYTES = 2_000_000
MAX_PAGE_CHARS = 80_000

# Sites that write about certifications and are never the issuer's own price. They
# are skipped rather than ranked low: a forum post quoting last year's price is
# worse than no price.
SKIPPED_DOMAINS = frozenset(
    {
        "linkedin.com",
        "youtube.com",
        "facebook.com",
        "instagram.com",
        "twitter.com",
        "x.com",
        "quora.com",
        "reddit.com",
        "medium.com",
        "pinterest.com",
        "scribd.com",
        "slideshare.net",
        "duckduckgo.com",
        "google.com",
        "bing.com",
    }
)

# Words a price sits beside. A window of text around one of these is what the
# model is shown, so a 60,000-character page becomes a few hundred words.
PRICE_MARKERS = re.compile(
    r"(?:₹|\brs\.?\s?\d|\binr\b|\busd\b|us\$|\$\s?\d|exam fee|registration fee|"
    r"exam price|voucher|\bprice\b|\bcost\b|\bfree\b)",
    re.IGNORECASE,
)
WINDOW_CHARS = 260

# An amount with its currency: what makes a page worth showing the model at all.
AMOUNT = re.compile("(?:" + chr(0x20B9) + r"|\brs\.?|\binr\b|\busd\b|us\$|\$)\s?\d", re.IGNORECASE)


@dataclass(frozen=True)
class SearchResult:
    """One search result that may be opened."""

    url: str
    title: str
    snippet: str = ""


@dataclass(frozen=True)
class PageText:
    """A page's visible text, or why it could not be read."""

    url: str
    text: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        """True when some text was read."""
        return bool(self.text) and not self.error


class Searcher(Protocol):
    """Anything that turns a query into results. The real one is ``search``."""

    def __call__(self, query: str, limit: int = ...) -> list[SearchResult]: ...


class Fetcher(Protocol):
    """Anything that turns an address into page text. The real one is ``fetch_text``."""

    def __call__(self, url: str) -> PageText: ...


def _client():
    """An httpx client that follows no redirect on its own."""
    import httpx

    return httpx.Client(
        timeout=TIMEOUT_SECONDS,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-IN,en;q=0.9"},
    )


def _unwrap(href: str) -> str:
    """The real address behind a DuckDuckGo result link."""
    absolute = urljoin(SEARCH_URL, href)
    parts = urlsplit(absolute)
    if parts.netloc.endswith("duckduckgo.com") and parts.path.startswith("/l/"):
        target = parse_qs(parts.query).get("uddg", [""])[0]
        return target
    return absolute


def search(query: str, limit: int = 6) -> list[SearchResult]:
    """Search the web without a key. Empty when the search engine refuses or fails."""
    from bs4 import BeautifulSoup

    try:
        with _client() as client:
            response = retried(lambda: client.post(SEARCH_URL, data={"q": query, "kl": "in-en"}))
    except Exception as error:  # network down, DNS, TLS - research simply finds nothing
        logger.info("Search failed: %s", type(error).__name__)
        return []
    if response.status_code != 200:
        logger.info("Search answered %s", response.status_code)
        return []

    soup = BeautifulSoup(response.text, "html.parser")
    results: list[SearchResult] = []
    seen_domains: set[str] = set()
    for anchor in soup.select("a.result__a"):
        url = _unwrap(anchor.get("href") or "")
        domain = registrable_domain(host_of(url))
        if not domain or domain in SKIPPED_DOMAINS or domain in seen_domains:
            continue
        if address_problem(url, resolver=None) is not None:
            continue
        seen_domains.add(domain)
        container = anchor.find_parent(class_="result")
        snippet_node = container.select_one(".result__snippet") if container else None
        results.append(
            SearchResult(
                url=url,
                title=anchor.get_text(" ", strip=True)[:200],
                snippet=snippet_node.get_text(" ", strip=True)[:400] if snippet_node else "",
            )
        )
        if len(results) >= limit:
            break
    return results


def _visible_text(html: str) -> str:
    """A page's readable words, with scripts, styles and markup removed."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "template", "iframe"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)[:MAX_PAGE_CHARS]


def fetch_text(url: str) -> PageText:
    """Open one page and return its visible text, screening every hop."""
    current = url
    try:
        with _client() as client:
            for _ in range(MAX_REDIRECTS + 1):
                problem = address_problem(current)
                if problem is not None:
                    return PageText(url=current, error=f"not opened: {problem}")
                # Streamed, and read no further than the cap: a page that answers
                # with a gigabyte is refused after two megabytes, not after the
                # gigabyte has been held in memory.
                # Opened by hand rather than with client.stream() so that a handshake
                # the network re-signed can be tried again (src/verification/network.py).
                opened = retried(
                    lambda current=current: client.send(
                        client.build_request("GET", current), stream=True
                    )
                )
                with contextlib.closing(opened) as response:
                    if response.is_redirect:
                        location = response.headers.get("location", "")
                        if not location:
                            return PageText(url=current, error="a redirect with no destination")
                        current = urljoin(current, location)
                        continue
                    if response.status_code != 200:
                        return PageText(
                            url=current, error=f"the page answered {response.status_code}"
                        )
                    kind = response.headers.get("content-type", "")
                    if "html" not in kind and "text" not in kind:
                        return PageText(url=current, error=f"not a web page ({kind or 'no type'})")
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_PAGE_BYTES:
                            return PageText(url=current, error="the page is too large to read")
                    encoding = response.encoding or "utf-8"
                    text = bytes(body).decode(encoding, errors="replace")
                return PageText(url=current, text=_visible_text(text))
    except Exception as error:  # timeouts, TLS, DNS - reported, never raised
        return PageText(url=current, error=f"could not be read: {type(error).__name__}")
    return PageText(url=current, error="too many redirects")


def states_an_amount(text: str) -> bool:
    """True when a page prints at least one amount with its currency."""
    return AMOUNT.search(text or "") is not None


def price_extract(text: str, words: tuple[str, ...], limit: int = 2400) -> str:
    """The parts of a page that talk about a price, best first, up to ``limit`` characters.

    Windows are scored by how many of the credential's own words they carry, so
    the price beside "Security+" beats the price beside an unrelated course on the
    same page.
    """
    if not text:
        return ""
    lowered = text.lower()
    wanted = tuple(word for word in (w.lower() for w in words) if len(word) >= 3)
    windows: list[tuple[int, int, int]] = []
    for found in PRICE_MARKERS.finditer(text):
        start = max(0, found.start() - WINDOW_CHARS)
        end = min(len(text), found.end() + WINDOW_CHARS)
        score = sum(1 for word in wanted if word in lowered[start:end])
        windows.append((score, start, end))

    chosen: list[tuple[int, int]] = []
    used = 0
    for _, start, end in sorted(windows, key=lambda item: (-item[0], item[1])):
        if any(start < kept_end and end > kept_start for kept_start, kept_end in chosen):
            continue
        if used + (end - start) > limit:
            break
        chosen.append((start, end))
        used += end - start
    return " ... ".join(text[start:end].strip() for start, end in sorted(chosen))


__all__ = [
    "PageText",
    "states_an_amount",
    "SearchResult",
    "fetch_text",
    "price_extract",
    "search",
]
