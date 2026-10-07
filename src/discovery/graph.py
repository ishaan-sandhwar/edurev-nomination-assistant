"""The discovery agent as a LangGraph ``StateGraph``.

::

    START ──route_entry──► inspect_dom            (the document printed a QR or text address)
      │                     search_for_portal      (no QR address, an issuer name to search)
      │                     human_review           (neither)
    search_for_portal ─► inspect_dom | human_review
    inspect_dom ───────► synthesize_recipe | human_review
    synthesize_recipe ─► sandbox_test | human_review
    sandbox_test ──────► persist_recipe (control passed, real identifier named the holder)
                         human_review   (anything else)
    persist_recipe ────► END   saved as a *candidate* for the Internal Team
    human_review ──────► END   saved as *needs a person* when there is anything to keep

**An address on the document skips the search.** An address the document itself
printed - in its QR code, or as text ("Verify at https://www.pickl.ai/verify-
certificate") - is the issuer's own claim about where it verifies; searching the
web for a portal when one is in hand only adds a less trustworthy source. Search
runs only when the document names no address and there is an issuer name to search
for.

Every dependency - search, browser, synthesizer, DNS - is passed in, so the graph
runs in tests with no network and no browser, and the same graph runs in the server.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

from langgraph.graph import END, START, StateGraph

from src.discovery import store
from src.discovery.page import PlaywrightPortalBrowser, PortalBrowser, sanitise_dom, visible_text
from src.discovery.recipe import DiscoveredRecipe
from src.discovery.safety import (
    Resolver,
    address_problem,
    host_of,
    registrable_domain,
    resolve_addresses,
)
from src.discovery.sandbox import run_sandbox
from src.discovery.search import (
    MIN_PORTAL_SCORE,
    PortalSearch,
    choose_portal,
    configured_search,
    query_for,
)
from src.discovery.state import DiscoveryState
from src.discovery.synthesize import (
    RecipeSynthesizer,
    RuleSynthesizer,
    has_identifier_field,
    has_scan_control,
)
from src.extraction.security import detect_instruction_patterns

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------- routing

# How many of the search's best pages are opened looking for one that takes a
# certificate number. Saylor Academy's first result is a help article about
# verifying, with no box on it; its second is the verification form (7 October
# 2026). One per page: the same page with a tracking parameter is not another.
MAX_PORTALS_TRIED = 4


def portal_candidates(state: DiscoveryState) -> list[str]:
    """The search's chosen portal and its runners-up, best first, one address per page."""
    first = (state.get("portal_url") or "").strip()
    ranked = sorted(
        (
            item
            for item in state.get("search_results") or []
            if item.get("score", -1) >= MIN_PORTAL_SCORE
        ),
        key=lambda item: -item["score"],
    )
    seen: set[str] = set()
    chosen: list[str] = []
    for url in [first, *(item["url"] for item in ranked)]:
        page = url.split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()
        if url and page not in seen:
            seen.add(page)
            chosen.append(url)
    return chosen[:MAX_PORTALS_TRIED]


# Where a portal address came from, as the notes say it.
SOURCE_WORDS = {
    "qr": "from the QR code",
    "printed": "from the address printed on the certificate",
    "search": "from search",
}


def route_entry(state: DiscoveryState) -> str:
    """An address on the document → inspect it; else an issuer name → search; else a person."""
    if (state.get("qr_url") or "").strip() or (state.get("printed_url") or "").strip():
        return "inspect_dom"
    if (state.get("issuer_name") or "").strip():
        return "search_for_portal"
    return "human_review"


def after_search(state: DiscoveryState) -> str:
    """A portal was chosen, or a person has to supply one."""
    return "inspect_dom" if state.get("portal_url") else "human_review"


def after_inspect(state: DiscoveryState) -> str:
    """The page was read, or a person has to look."""
    return "synthesize_recipe" if state.get("dom_snapshot") else "human_review"


def after_synthesis(state: DiscoveryState) -> str:
    """A recipe was written, or a person has to write one."""
    return "sandbox_test" if state.get("synthesized_recipe") else "human_review"


def after_sandbox(state: DiscoveryState) -> str:
    """The recipe earned candidacy, or a person has to judge it."""
    return "persist_recipe" if state.get("sandbox_success") else "human_review"


# --------------------------------------------------------------------- graph


def build_graph(
    *,
    search: PortalSearch | None,
    browser: PortalBrowser,
    synthesizer: RecipeSynthesizer,
    resolver: Resolver | None = resolve_addresses,
    persist: bool = True,
):
    """Compile the discovery graph around these dependencies."""

    async def search_for_portal(state: DiscoveryState) -> dict[str, Any]:
        """Search the web for the issuer's verification portal and pick the likeliest."""
        issuer = (state.get("issuer_name") or "").strip()
        if search is None:
            return {
                "status": "no_search",
                "notes": [
                    "No web search is available and the document printed no QR "
                    "address, so the portal has to come from a person."
                ],
            }
        try:
            hits = await asyncio.to_thread(search.search, query_for(issuer))
        except Exception as error:  # noqa: BLE001 - a search failure is a missing portal
            logger.warning("Portal search failed: %s", type(error).__name__)
            return {"status": "search_failed", "notes": ["The web search could not be completed."]}
        portal, scored = choose_portal(issuer, hits)
        if portal is None:
            return {
                "status": "no_portal",
                "search_results": scored,
                "notes": [
                    f"None of {len(hits)} search results looked like {issuer}'s own "
                    "verification portal."
                ],
            }
        return {
            "portal_url": portal,
            "source": "search",
            "search_results": scored,
            "notes": [f"Search chose a portal on {registrable_domain(host_of(portal))}."],
        }

    async def inspect_dom(state: DiscoveryState) -> dict[str, Any]:
        """Open the portal - or, from a search, its runners-up in turn - and keep its form.

        A page the document named is read as it is. From a search, the first page
        with a box for a certificate number wins (or one behind a login, which is
        itself the answer); with none, the best page is kept for a person.
        """
        searched = (state.get("portal_url") or "").strip()
        qr = (state.get("qr_url") or "").strip()
        source = (state.get("source") or "search") if searched else ("qr" if qr else "printed")
        addresses = (
            portal_candidates(state) if searched else [qr or (state.get("printed_url") or "")]
        )
        first: dict[str, Any] | None = None
        for tried, url in enumerate(addresses, start=1):
            result = await read_portal(url.strip(), source)
            if result.get("dom_snapshot") and (
                result.get("has_identifier_box") or result.get("is_login_gated")
            ):
                if tried > 1:
                    result["notes"] = [
                        f"The search's first {tried - 1} page(s) had no box for a certificate "
                        "number; this one does.",
                        *result["notes"],
                    ]
                result.pop("has_identifier_box", None)
                return result
            # Kept for a person: the best page that could be read, else the first failure.
            if first is None or (result.get("dom_snapshot") and not first.get("dom_snapshot")):
                first = result
        assert first is not None
        first.pop("has_identifier_box", None)
        return first

    async def read_portal(url: str, source: str) -> dict[str, Any]:
        """Screen one address, load the page, and keep its form structure."""
        domain = registrable_domain(host_of(url))

        problem = await asyncio.to_thread(address_problem, url, resolver)
        if problem:
            return {
                "portal_url": None,
                "source": source,
                "status": "address_refused",
                "notes": [f"The portal address was not opened: {problem}."],
            }

        page = await browser.read(url)
        if page.error or not page.html:
            return {
                "portal_url": url,
                "source": source,
                "status": "portal_unreadable",
                "unreachable": True,
                "notes": [
                    f"The portal on {domain} could not be read: {page.error or 'it was empty'}."
                ],
            }
        if registrable_domain(host_of(page.final_url)) != domain:
            return {
                "portal_url": url,
                "source": source,
                "status": "portal_redirected",
                "notes": [
                    f"The portal on {domain} sent the browser to another domain, so "
                    "nothing was read."
                ],
            }

        injection = bool(detect_instruction_patterns(visible_text(page.html), where="portal page"))
        notes = [f"Read the portal page on {domain} ({SOURCE_WORDS.get(source, source)})."]
        if page.revealed_by:
            notes.append("Its certificate number box appeared after pressing a tab on the page.")
        if page.is_login_gated:
            notes.append("The portal appears to require an account login to view certificates.")
        if injection:
            notes.append(
                "The page carries text shaped like instructions to a model. It was treated as "
                "data, and the method still has to pass every check a person reviews."
            )
        return {
            "portal_url": page.final_url or url,
            "source": source,
            "dom_snapshot": sanitise_dom(page.html),
            "dom_sha256": hashlib.sha256(page.html.encode("utf-8")).hexdigest(),
            "injection_suspected": injection,
            "portal_screenshot": page.screenshot_bytes,
            "is_login_gated": page.is_login_gated,
            "reveal_selector": page.revealed_by,
            # A way to put the certificate in: a box for its number, or the page's
            # own QR scanner.
            "has_identifier_box": has_identifier_field(page.html) or has_scan_control(page.html),
            "notes": notes,
        }

    async def synthesize_recipe(state: DiscoveryState) -> dict[str, Any]:
        """Write the recipe from the page."""
        result = await synthesizer.synthesize(
            issuer_name=state.get("issuer_name") or "",
            portal_url=state.get("portal_url") or "",
            dom=state.get("dom_snapshot") or "",
            reveal_selector=state.get("reveal_selector") or "",
        )
        if result.recipe is None:
            return {
                "synthesizer": result.synthesizer,
                "status": "no_recipe",
                "notes": [f"No way to check this issuer was found: {result.problem}."],
            }
        return {
            "synthesized_recipe": result.recipe.model_dump(mode="json"),
            "synthesizer": result.synthesizer,
            "notes": ["A way to check this issuer was found. It is tested next."],
        }

    async def sandbox_test(state: DiscoveryState) -> dict[str, Any]:
        """Run the recipe with a control identifier, then with the real one where allowed."""
        recipe = DiscoveredRecipe.model_validate(state["synthesized_recipe"])
        outcome = await run_sandbox(
            recipe,
            browser,
            issuer_name=state.get("issuer_name") or "",
            certificate_id=state.get("certificate_id") or "",
            candidate_name=state.get("candidate_name") or "",
            source=state.get("source") or "",
            qr_payload=state.get("qr_payload") or b"",
        )
        return {
            "control_result": outcome.control,
            "positive_result": outcome.positive,
            "sandbox_success": outcome.success,
            "result_screenshot": outcome.screenshot_bytes,
            "result_marked": outcome.marked,
            "notes": [outcome.reason],
        }

    async def persist_recipe(state: DiscoveryState) -> dict[str, Any]:
        """Save the recipe as a candidate. It confirms nothing until a person approves it."""
        recipe_id = store.save(state, store.RecipeStatus.CANDIDATE) if persist else None
        return {
            "recipe_id": recipe_id,
            "status": store.RecipeStatus.CANDIDATE.value,
            "notes": ["Saved for the Internal Team to approve. It confirms nothing until they do."],
        }

    async def human_review(state: DiscoveryState) -> dict[str, Any]:
        """Hand the run to a person, keeping whatever the agent found."""
        # A portal that could not be loaded at all is a fault of the network, not
        # something for a person to finish - and recorded, it would hold the next
        # upload's run back for a week.
        found_something = bool(state.get("portal_url") or state.get("search_results"))
        recipe_id = (
            store.save(state, store.RecipeStatus.NEEDS_PERSON)
            if persist and found_something and not state.get("unreachable")
            else None
        )
        return {
            "recipe_id": recipe_id,
            "status": store.RecipeStatus.NEEDS_PERSON.value,
            "notes": [
                "A person has to finish this one; everything the search found is kept with it."
            ],
        }

    graph = StateGraph(DiscoveryState)
    graph.add_node("search_for_portal", search_for_portal)
    graph.add_node("inspect_dom", inspect_dom)
    graph.add_node("synthesize_recipe", synthesize_recipe)
    graph.add_node("sandbox_test", sandbox_test)
    graph.add_node("persist_recipe", persist_recipe)
    graph.add_node("human_review", human_review)

    graph.add_conditional_edges(
        START,
        route_entry,
        {
            "inspect_dom": "inspect_dom",
            "search_for_portal": "search_for_portal",
            "human_review": "human_review",
        },
    )
    graph.add_conditional_edges(
        "search_for_portal",
        after_search,
        {"inspect_dom": "inspect_dom", "human_review": "human_review"},
    )
    graph.add_conditional_edges(
        "inspect_dom",
        after_inspect,
        {"synthesize_recipe": "synthesize_recipe", "human_review": "human_review"},
    )
    graph.add_conditional_edges(
        "synthesize_recipe",
        after_synthesis,
        {"sandbox_test": "sandbox_test", "human_review": "human_review"},
    )
    graph.add_conditional_edges(
        "sandbox_test",
        after_sandbox,
        {"persist_recipe": "persist_recipe", "human_review": "human_review"},
    )
    graph.add_edge("persist_recipe", END)
    graph.add_edge("human_review", END)
    return graph.compile()


def initial_state(
    issuer_name: str,
    certificate_id: str = "",
    candidate_name: str = "",
    qr_url: str | None = None,
    printed_url: str | None = None,
    qr_payload: bytes | None = None,
) -> DiscoveryState:
    """The state a run starts from."""
    return {
        "issuer_name": issuer_name.strip(),
        "certificate_id": certificate_id.strip(),
        "candidate_name": candidate_name.strip(),
        "qr_url": (qr_url or "").strip() or None,
        "printed_url": (printed_url or "").strip() or None,
        "qr_payload": qr_payload or None,
        "portal_url": None,
        "dom_snapshot": None,
        "synthesized_recipe": None,
        "sandbox_success": False,
        "portal_screenshot": None,
        "result_screenshot": None,
        "is_login_gated": False,
        "status": "started",
        "notes": [],
    }


async def discover(
    issuer_name: str,
    certificate_id: str = "",
    candidate_name: str = "",
    qr_url: str | None = None,
    *,
    printed_url: str | None = None,
    qr_payload: bytes | None = None,
    graph: Any | None = None,
) -> DiscoveryState:
    """Run the agent once with the free web search, the real browser and the rules."""
    compiled = graph or build_graph(
        search=configured_search(),
        browser=PlaywrightPortalBrowser(),
        synthesizer=RuleSynthesizer(),
    )
    return await compiled.ainvoke(
        initial_state(
            issuer_name, certificate_id, candidate_name, qr_url, printed_url, qr_payload
        )
    )
