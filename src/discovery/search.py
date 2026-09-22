"""Finding an issuer's verification portal on the web.

Search is the least trustworthy input the agent has: results carry look-alike
"verify your certificate" sites, profile pages, forum threads and document
mirrors alongside the issuer's own page. So results are ranked by what a portal
of this issuer should look like - the issuer's name in its own domain, a
verification word in the address - aggregators are dropped outright, and an
address that may not be opened is never ranked at all.

Tavily is used when ``TAVILY_API_KEY`` is set. Without it the agent does not
search: the portal address comes from the document's QR code, or from a person.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Protocol

from src.discovery.safety import address_problem, host_of, registrable_domain

logger = logging.getLogger(__name__)

TAVILY_ENV = "TAVILY_API_KEY"
TAVILY_URL = "https://api.tavily.com/search"
TAVILY_TIMEOUT_SECONDS = 20.0
MAX_RESULTS = 8

# Sites that carry pages about certificates and are never an issuer's portal.
AGGREGATOR_DOMAINS = frozenset(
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
        "scribd.com",
        "slideshare.net",
        "wikipedia.org",
        "github.com",
        "naukri.com",
        "indeed.com",
        "glassdoor.com",
        "coursehero.com",
        "google.com",
        "bing.com",
        "pinterest.com",
        "studocu.com",
    }
)
VERIFY_WORDS = ("verify", "verification", "validate", "validation", "credential", "certview")

# Words in an issuer's name that say nothing about which domain is theirs.
GENERIC_NAME_WORDS = frozenset(
    {
        "certificate",
        "certification",
        "academy",
        "university",
        "institute",
        "online",
        "learning",
        "limited",
        "private",
        "technologies",
        "technology",
        "solutions",
        "india",
        "global",
        "foundation",
        "education",
        "services",
        "training",
        "the",
        "and",
        "of",
        "school",
        "college",
        "center",
        "centre",
    }
)
MIN_PORTAL_SCORE = 2


@dataclass(frozen=True)
class SearchHit:
    """One web search result."""

    title: str
    url: str
    snippet: str = ""


class PortalSearch(Protocol):
    """Anything that turns a query into results."""

    def search(self, query: str) -> list[SearchHit]: ...


class TavilySearch:
    """Tavily's search API. The key is read from the environment and never logged."""

    def __init__(self, api_key: str, client: Any | None = None) -> None:
        self._api_key = api_key
        self._client = client

    def search(self, query: str) -> list[SearchHit]:
        """Up to ``MAX_RESULTS`` results for one query."""
        import httpx

        client = self._client or httpx.Client(timeout=TAVILY_TIMEOUT_SECONDS)
        try:
            response = client.post(
                TAVILY_URL,
                json={"query": query, "max_results": MAX_RESULTS, "search_depth": "basic"},
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
            response.raise_for_status()
            results = response.json().get("results", [])
        finally:
            if self._client is None:
                client.close()
        return [
            SearchHit(
                title=str(item.get("title") or ""),
                url=str(item.get("url") or ""),
                snippet=str(item.get("content") or "")[:300],
            )
            for item in results
            if isinstance(item, dict) and item.get("url")
        ]


class DuckDuckGoHtmlSearch:
    """Free web search using DuckDuckGo's public HTML interface. No API key needed."""

    DUCKDUCKGO_URL = "https://html.duckduckgo.com/html/"
    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
    )

    def __init__(self, client: Any | None = None) -> None:
        self._client = client

    def _parse_html(self, html: str) -> list[SearchHit]:
        """Parse organic search hits from DuckDuckGo HTML output."""
        import urllib.parse

        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        hits: list[SearchHit] = []
        for result in soup.select(".result"):
            link_tag = (
                result.select_one(".result__title a.result__a")
                or result.select_one("a.result__url")
                or result.select_one("a")
            )
            if not link_tag:
                continue
            raw_url = str(link_tag.get("href") or "").strip()
            if "duckduckgo.com/l/?" in raw_url or raw_url.startswith("/l/?"):
                parsed = urllib.parse.urlparse(raw_url)
                qs = urllib.parse.parse_qs(parsed.query)
                target_url = qs.get("uddg", [raw_url])[0]
            elif raw_url.startswith("//"):
                target_url = f"https:{raw_url}"
            else:
                target_url = raw_url
            if not target_url.startswith("http"):
                continue

            snippet_tag = result.select_one(".result__snippet")
            snippet = snippet_tag.get_text(" ", strip=True)[:300] if snippet_tag else ""
            title = link_tag.get_text(" ", strip=True)[:150]
            hits.append(SearchHit(title=title, url=target_url, snippet=snippet))
            if len(hits) >= MAX_RESULTS:
                break
        return hits

    def search(self, query: str) -> list[SearchHit]:
        """Fetch organic search results for the given query."""
        import httpx

        client = self._client or httpx.Client(timeout=15.0)
        try:
            response = client.post(
                self.DUCKDUCKGO_URL,
                data={"q": query},
                headers={"User-Agent": self.USER_AGENT},
            )
            response.raise_for_status()
            return self._parse_html(response.text)
        except Exception as error:  # noqa: BLE001 - network or parsing failures
            logger.warning("DuckDuckGo search failed: %s", type(error).__name__)
            return []
        finally:
            if self._client is None:
                client.close()


class DomainProberSearch:
    """Probes candidate verification addresses on the issuer's own domain."""

    COMMON_PATHS = (
        "/verify",
        "/verification",
        "/verify-certificate",
        "/certificates",
        "/certificate",
        "/credentials",
        "/check",
    )

    def __init__(
        self,
        client: Any | None = None,
        endpoints: tuple[str, ...] | None = None,
    ) -> None:
        self._client = client
        self.endpoints = endpoints or self.COMMON_PATHS

    def _probe_url(self, url: str) -> bool:
        """HEAD request to verify if the URL responds with a 2xx status."""
        import httpx

        client = self._client or httpx.Client(timeout=5.0, follow_redirects=True)
        try:
            resp = client.head(url)
            return resp.is_success
        finally:
            if self._client is None:
                client.close()

    def search(self, query: str) -> list[SearchHit]:
        """Probe common verification paths on candidate domains."""
        tokens = [
            t for t in re.findall(r"[a-z0-9]+", query.lower()) if t not in GENERIC_NAME_WORDS
        ]
        if not tokens:
            return []
        primary = tokens[0]
        candidate_hosts = [
            f"{primary}.com",
            f"{primary}.org",
            f"verify.{primary}.com",
            f"verify.{primary}.org",
        ]
        hits: list[SearchHit] = []
        for host in candidate_hosts:
            for path in self.endpoints:
                url = f"https://{host}{path}"
                try:
                    if self._probe_url(url):
                        hits.append(
                            SearchHit(
                                title=f"{primary.title()} Verification Portal",
                                url=url,
                                snippet=f"Direct verification endpoint on {host}",
                            )
                        )
                        if len(hits) >= 2:
                            return hits
                except Exception:  # noqa: BLE001
                    continue
        return hits


class LocalSearch:
    """Free, multi-strategy local search: DuckDuckGo HTML search with domain probing."""

    def __init__(
        self,
        ddg: DuckDuckGoHtmlSearch | None = None,
        prober: DomainProberSearch | None = None,
    ) -> None:
        self._ddg = ddg or DuckDuckGoHtmlSearch()
        self._prober = prober or DomainProberSearch()

    def search(self, query: str) -> list[SearchHit]:
        hits = list(self._ddg.search(query))
        seen = {h.url for h in hits}
        if len(hits) < MAX_RESULTS:
            for hit in self._prober.search(query):
                if hit.url not in seen:
                    hits.append(hit)
                    seen.add(hit.url)
                    if len(hits) >= MAX_RESULTS:
                        break
        return hits


def configured_search() -> PortalSearch:
    """Tavily when its key is set; otherwise free local search."""
    key = os.environ.get(TAVILY_ENV, "").strip()
    return TavilySearch(key) if key else LocalSearch()


def query_for(issuer_name: str) -> str:
    """The query the agent sends."""
    return f"{issuer_name.strip()} verify certificate online"


def issuer_tokens(issuer_name: str) -> list[str]:
    """The distinctive words of an issuer's name, lowercased."""
    words = re.findall(r"[a-z0-9]+", issuer_name.lower())
    return [word for word in words if len(word) >= 4 and word not in GENERIC_NAME_WORDS]


def domain_carries_issuer(host: str, issuer_name: str) -> bool:
    """True when the registrable domain spells a distinctive word of the issuer's name.

    ``learn.deeplearning.ai`` carries "DeepLearning.AI"; ``certificate-check.net``
    carries nobody. Also matches the name's words run together, as domains write them.
    """
    label = registrable_domain(host).split(".")[0]
    tokens = issuer_tokens(issuer_name)
    joined = "".join(re.findall(r"[a-z0-9]+", issuer_name.lower()))
    return bool(tokens) and (
        any(token in label for token in tokens) or (len(joined) >= 4 and joined in label)
    )


def score_hit(issuer_name: str, hit: SearchHit) -> int:
    """How much a result looks like this issuer's verification portal. Negative drops it."""
    if address_problem(hit.url, resolver=None):
        return -1
    host = host_of(hit.url)
    if registrable_domain(host) in AGGREGATOR_DOMAINS:
        return -1
    score = 0
    if domain_carries_issuer(host, issuer_name):
        score += 3
    address = hit.url.lower()
    if any(word in address for word in VERIFY_WORDS):
        score += 2
    if any(word in hit.title.lower() for word in VERIFY_WORDS):
        score += 1
    return score


def choose_portal(
    issuer_name: str, hits: list[SearchHit]
) -> tuple[str | None, list[dict[str, Any]]]:
    """The most portal-like result, and every result's score for the record."""
    scored = [
        {"url": hit.url, "title": hit.title[:120], "score": score_hit(issuer_name, hit)}
        for hit in hits
    ]
    eligible = [item for item in scored if item["score"] >= MIN_PORTAL_SCORE]
    best = max(eligible, key=lambda item: item["score"], default=None)
    return (best["url"] if best else None), scored
