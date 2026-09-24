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

import inspect
import logging
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from src.discovery import store
from src.discovery.page import PlaywrightPortalBrowser, PortalBrowser
from src.discovery.safety import on_domain
from src.extraction.schema import DocumentType, Extraction
from src.verification.capture import APPROVED_PORTAL, CANDIDATE_PORTAL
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


def _switched_on(variable: str, default: bool = False) -> bool:
    """True when an environment switch is on, or default if unset."""
    val = os.environ.get(variable)
    if val is None:
        return default
    return val.strip().lower() in SWITCHED_ON


def _takes_secondary_value(browser: PortalBrowser) -> bool:
    """Whether this browser's ``run`` accepts ``secondary_value`` (older doubles do not).

    Asked of the signature rather than learned from a TypeError: that also caught
    a TypeError raised inside a run, and answered it by driving the portal twice.
    """
    try:
        return "secondary_value" in inspect.signature(browser.run).parameters
    except (TypeError, ValueError):
        return False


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
    # A receipt's payee is not the issuer of anything it proves, and its order
    # number is no certificate's (src/verification/verify.py).
    if extraction.document_type is DocumentType.PAYMENT_RECEIPT:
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

    if recipe.is_login_gated:
        # Nothing to drive: the portal wants an account this system does not hold,
        # so no lookup was made and there is no result page to picture.
        return replace(
            base,
            outcome=CheckOutcome.NOT_ATTEMPTED,
            outcome_detail=(
                f"{stored.issuer_name}'s verification portal asks for a login, so no "
                "lookup was made. Open the link and check it directly."
            ),
        )

    sec_val = extraction.value(recipe.secondary_field) if recipe.secondary_field else ""
    active_browser = browser or PlaywrightPortalBrowser()
    extra = {}
    if sec_val and _takes_secondary_value(active_browser):
        extra["secondary_value"] = sec_val
    run = await active_browser.run(
        recipe,
        certificate_id,
        holder if recipe.name_selector else "",
        **extra,
    )

    capture = None
    if run.screenshot_bytes and not run.error:
        from src.verification.schema import PageCapture

        capture = PageCapture(
            url=stored.portal_url,
            final_url=run.final_url or stored.portal_url,
            issuer_name=stored.issuer_name,
            captured_at=datetime.now(UTC).isoformat(timespec="seconds"),
            image=run.screenshot_bytes,
            name_sought=bool(holder),
            names_holder=bool(holder) and names_the_holder(run.text, holder),
            marked=False,
            media_type="image/jpeg",
            page_text=" ".join(run.text.split())[:1000],
            address_source=APPROVED_PORTAL,
        )

    if getattr(run, "is_login_gated", False):
        return replace(
            base,
            outcome=CheckOutcome.NOT_ATTEMPTED,
            outcome_detail=(
                f"{stored.issuer_name}'s verification portal asked for a login, so no "
                "lookup was made. Open the link and check it directly."
            ),
        )

    if run.error or not on_domain(run.final_url, stored.portal_domain):
        # No picture: a page the run failed on, or one off the portal's domain, is
        # not the issuer's page for this certificate.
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
            capture=capture or base.capture,
        )
    return replace(
        base,
        outcome=CheckOutcome.ANSWERED,
        outcome_detail=(
            f"{stored.issuer_name}'s portal answered, but the holder's name was not read in "
            "the result. Open it and read it."
        ),
        capture=capture or base.capture,
    )


def should_discover(verification: DocumentVerification, extraction: Extraction) -> bool:
    """True when this upload's issuer is unknown and has not been researched lately."""
    # Off unless switched on, like every other outbound gate: the agent searches the
    # web and opens portals, and an unset variable must not do that.
    if not _switched_on(DISCOVERY_ENV):
        return False
    if verification.tier.is_source_backed:
        return False
    non_discovery_types = {
        DocumentType.ADMIT_CARD,
        DocumentType.APPLICATION_FORM,
        DocumentType.UNDERTAKING,
        DocumentType.BANK_STATEMENT,
        DocumentType.INCOME_TAX_RETURN,
        DocumentType.GEOTAGGED_PHOTO,
        DocumentType.PAYMENT_RECEIPT,
    }
    if extraction.document_type in non_discovery_types:
        return False
    issuer = (extraction.value("organization") or "").strip()
    if not issuer:
        return False
    since = (datetime.now(UTC) - RETRY_AFTER).isoformat(timespec="seconds")
    return not store.recently_tried(issuer, since)


async def discover_in_background(
    issuer_name: str,
    certificate_id: str,
    candidate_name: str,
    qr_url: str | None,
    student_id: str = "",
    document_id: str = "",
) -> None:
    """Run the agent for one upload; never raises into the server.

    Only within the discovery budget (src/workflow/budget.py): one run at a time,
    a dozen an hour, three a day per student. The issuer name that starts a run is
    printed on the document, so a script could otherwise start a browser per upload.
    """
    from src.discovery.graph import discover
    from src.workflow import security_log
    from src.workflow.budget import DISCOVERY

    refused = DISCOVERY.take(student_id)
    if refused is not None:
        logger.info("Discovery not started: %s.", refused)
        security_log.record(
            "background_budget",
            severity=security_log.INFO,
            subject=f"student:{student_id}" if student_id else "",
            detail=f"discovery for an unknown issuer not started: {refused}",
        )
        return
    try:
        final = await discover(issuer_name, certificate_id, candidate_name, qr_url)
        logger.info("Discovery for an unknown issuer ended: %s", final.get("status"))

        # Only a run whose sandbox passed leaves a picture for the reviewer: its real
        # run showed the holder's name for this certificate's identifier and its
        # control run did not. A portal's landing or login page, or the page shown
        # for the made-up control identifier, says nothing about this certificate -
        # and captioned as the issuer's page with the name "not found on it", it
        # read as a finding against it.
        shot = final.get("result_screenshot") if final.get("sandbox_success") else None
        if shot and student_id and document_id:
            from src.verification.schema import PageCapture
            from src.workflow.store import get_store

            notes_str = "; ".join(final.get("notes") or [])
            target_url = (
                final.get("inspected_url")
                or (final.get("candidate_urls") or [""])[0]
                or qr_url
                or ""
            )
            capture = PageCapture(
                url=target_url,
                final_url=target_url,
                issuer_name=issuer_name,
                captured_at=datetime.now(UTC).isoformat(timespec="seconds"),
                image=shot,
                name_sought=bool(candidate_name),
                # The sandbox passes only when the real run named the holder. The
                # graph never ends on a "confirmed" status, which this used to test.
                names_holder=bool(candidate_name),
                marked=False,
                media_type="image/jpeg",
                page_text=notes_str[:1000],
                address_source=CANDIDATE_PORTAL,
            )
            get_store().stage_capture(student_id, document_id, capture)
            logger.info("Staged discovery capture for %s (%s)", issuer_name, document_id)
    except Exception as error:  # noqa: BLE001 - a background run must not take the server down
        logger.warning("Discovery run failed: %s", type(error).__name__)
    finally:
        DISCOVERY.release()
