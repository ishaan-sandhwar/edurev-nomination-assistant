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


def configured_search() -> PortalSearch | None:
    """Tavily when its key is set; otherwise no search at all."""
    key = os.environ.get(TAVILY_ENV, "").strip()
    return TavilySearch(key) if key else None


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
