"""Where discovery meets a real upload: approved recipes used, unknown issuers researched.

Two things happen here, both behind switches.

**An approved recipe is used like a registered issuer.** When a certificate's
issuer is not in the registry but the Internal Team approved a discovered recipe
for exactly that name, the recipe is driven with the certificate's identifier and
the page is read for the holder's name - the check Handler D makes for the
registered form issuers, and behind the same ``VERIFICATION_BROWSER_CHECK`` switch.

**An unknown issuer can start the agent.** With ``VERIFICATION_DISCOVERY`` on, an
upload whose issuer nothing covers starts a discovery run in the background, at
most once a week per issuer. The student waits for none of it; the result lands
in the Internal Team's queue.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from src.discovery import store
from src.discovery.page import PlaywrightPortalBrowser, PortalBrowser
from src.discovery.safety import on_domain
from src.extraction.schema import Extraction
from src.verification.router import _page_names_the_holder as names_the_holder
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    IssuerLink,
    VerificationTier,
)

logger = logging.getLogger(__name__)

BROWSER_CHECK_ENV = "VERIFICATION_BROWSER_CHECK"
DISCOVERY_ENV = "VERIFICATION_DISCOVERY"
RETRY_AFTER = timedelta(days=7)
SWITCHED_ON = frozenset({"1", "true", "yes", "on"})


def _switched_on(variable: str) -> bool:
    """True when an environment switch is explicitly on."""
    return os.environ.get(variable, "").strip().lower() in SWITCHED_ON


async def check_with_approved_recipe(
    verification: DocumentVerification,
    extraction: Extraction,
    browser: PortalBrowser | None = None,
) -> DocumentVerification:
    """Drive an approved discovered recipe for an issuer the registry does not cover."""
    if not _switched_on(BROWSER_CHECK_ENV):
        return verification
    if verification.tier.is_source_backed or verification.outcome is CheckOutcome.NO_RECORD:
        return verification

    stored = store.approved_for(extraction.value("organization") or "")
    recipe = stored.parsed_recipe if stored else None
    certificate_id = extraction.value("verification_id") or ""
    holder = extraction.value("holder_name") or ""
    if stored is None or recipe is None or not certificate_id:
        return verification

    link = IssuerLink(
        url=stored.portal_url,
        issuer_name=stored.issuer_name,
        is_search_form=recipe.kind.value == "form",
        identifier=certificate_id,
    )
    approved = (
        f"{stored.issuer_name}'s portal was found by this system's discovery agent and "
        f"approved by the Internal Team on {(stored.reviewed_at or '')[:10]}. The link opens it."
    )
    base = replace(
        verification,
        issuer_name=stored.issuer_name,
        identifier=certificate_id,
        link=link,
        tier=VerificationTier.ISSUER_CHECKABLE,
        tier_detail=approved,
    )

    run = await (browser or PlaywrightPortalBrowser()).run(
        recipe, certificate_id, holder if recipe.name_selector else ""
    )
    if run.error or not on_domain(run.final_url, stored.portal_domain):
        return replace(
            base,
            outcome=CheckOutcome.UNREACHABLE,
            outcome_detail=(
                f"{stored.issuer_name}'s portal could not be driven to a result. That is a "
                "fact about the portal or the network and says nothing about the document."
            ),
        )
    if holder and names_the_holder(run.text, holder):
        return replace(
            base,
            tier=VerificationTier.ISSUER_CONFIRMED,
            outcome=CheckOutcome.CONFIRMED,
            outcome_detail=(
                f"{stored.issuer_name}'s own portal returned a result carrying the holder's name."
            ),
        )
    return replace(
        base,
        outcome=CheckOutcome.ANSWERED,
        outcome_detail=(
            f"{stored.issuer_name}'s portal answered, but the holder's name was not read in "
            "the result. Open it and read it."
        ),
    )


def should_discover(verification: DocumentVerification, extraction: Extraction) -> bool:
    """True when this upload's issuer is unknown and has not been researched lately."""
    if not _switched_on(DISCOVERY_ENV):
        return False
    if verification.tier.is_source_backed:
        return False
    issuer = (extraction.value("organization") or "").strip()
    if not issuer:
        return False
    since = (datetime.now(UTC) - RETRY_AFTER).isoformat(timespec="seconds")
    return not store.recently_tried(issuer, since)


async def discover_in_background(
    issuer_name: str, certificate_id: str, candidate_name: str, qr_url: str | None
) -> None:
    """Run the agent for one upload; never raises into the server."""
    from src.discovery.graph import discover

    try:
        final = await discover(issuer_name, certificate_id, candidate_name, qr_url)
        logger.info("Discovery for an unknown issuer ended: %s", final.get("status"))
    except Exception as error:  # noqa: BLE001 - a background run must not take the server down
        logger.warning("Discovery run failed: %s", type(error).__name__)
