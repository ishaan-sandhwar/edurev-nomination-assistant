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

**The certificate's own address comes first** (the author's ask, 7 October 2026:
understand the certificate, find how it verifies, open the site, find where the
number goes, and type it in - or say that the site needs a login). A QR code, or an
address printed as text - "Verify at https://www.pickl.ai/verify-certificate" -
is where the agent starts, and a method it found there is used for that very
certificate: the picture of the issuer's answer joins it, and pressing Verify waits
for a run rather than leaving it to the background. A site behind a login is said
to be one, so the Standing Committee knows the system could not check it itself.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from src.browser_slots import on_behalf_of
from src.discovery import store
from src.discovery.page import PlaywrightPortalBrowser, PortalBrowser
from src.discovery.safety import host_of, on_domain, registrable_domain
from src.discovery.sandbox import takes
from src.extraction.schema import DocumentType, Extraction
from src.verification.capture import APPROVED_PORTAL, CANDIDATE_PORTAL
from src.verification.router import _page_names_the_holder as names_the_holder
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    IssuerLink,
    PageCapture,
    VerificationTier,
)

logger = logging.getLogger(__name__)

BROWSER_CHECK_ENV = "VERIFICATION_BROWSER_CHECK"
DISCOVERY_ENV = "VERIFICATION_DISCOVERY"
RETRY_AFTER = timedelta(days=7)
SWITCHED_ON = frozenset({"1", "true", "yes", "on"})
# How long Verify waits for a run on a site nothing knows yet: reading the page, a
# control identifier and the real one, each in a fresh browser.
VERIFY_WAIT_SECONDS = 150

# An address printed on a certificate, and the words that make it a verification
# address rather than the issuer's home page or a course link.
PRINTED_ADDRESS = re.compile(r"https://[^\s<>\"'()\[\]]+", re.IGNORECASE)
VERIFY_WORDS = re.compile(r"verif|validat|authentic|credential|certificate", re.IGNORECASE)
WORDS_BEFORE = 40

LOGIN_WALL = (
    "{issuer}'s verification page asks for a login, so this system could not check the "
    "certificate by itself. The Standing Committee checks it on the issuer's site."
)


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


def document_portal(text: str, qr_urls: tuple[str, ...] = ()) -> tuple[str, str]:
    """Where the certificate itself says it is verified: (address, "qr" | "printed").

    ("", "") when it names nowhere. A QR code's address first; else an https
    address printed on the page whose path, or the few words before it, speak of
    verifying - "Verify at https://www.pickl.ai/verify-certificate".
    """
    for url in qr_urls:
        if url.lower().startswith("https://"):
            return url, "qr"
    for found in PRINTED_ADDRESS.finditer(text or ""):
        url = found.group().rstrip(".,;:")
        parts = urlsplit(url)
        before = (text or "")[max(0, found.start() - WORDS_BEFORE) : found.start()]
        if VERIFY_WORDS.search(f"{parts.path}?{parts.query}") or VERIFY_WORDS.search(before):
            return url, "printed"
    return "", ""


def issuer_for(extraction: Extraction, portal: str = "") -> str:
    """The issuer as the certificate names it, else the site its own address is on."""
    named = (extraction.value("organization") or "").strip()
    if named:
        return named
    return registrable_domain(host_of(portal)) if portal else ""


async def check_with_approved_recipe(
    verification: DocumentVerification,
    extraction: Extraction,
    browser: PortalBrowser | None = None,
    portal: str = "",
    qr_payload: bytes = b"",
) -> DocumentVerification:
    """Drive a discovered recipe for an issuer the registry does not cover.

    One the Internal Team approved for the issuer the certificate names; else, for
    the site the certificate's own address is on (``portal``), the method a run
    found there (``store.usable_for_portal``).
    """
    if not _switched_on(BROWSER_CHECK_ENV):
        return verification
    if verification.tier.is_source_backed or verification.outcome is CheckOutcome.NO_RECORD:
        return verification
    # A receipt's payee is not the issuer of anything it proves, and its order
    # number is no certificate's (src/verification/verify.py).
    if extraction.document_type is DocumentType.PAYMENT_RECEIPT:
        return verification

    stored = store.approved_for(extraction.value("organization") or "")
    if stored is None and portal:
        stored = store.usable_for_portal(registrable_domain(host_of(portal)))
    if stored is None:
        # A method an earlier search saved for this issuer: the next certificate
        # from it is one run, not another search.
        stored = store.usable_for_issuer(issuer_for(extraction, portal))
    recipe = stored.parsed_recipe if stored else None
    certificate_id = extraction.value("verification_id") or ""
    holder = extraction.value("holder_name") or ""
    if stored is None or recipe is None:
        return verification
    if recipe.is_login_gated:
        return _behind_a_login(verification, stored.issuer_name, stored.portal_url)
    # A scan method needs the certificate's QR code; any other, its number.
    scanning = recipe.kind.value == "scan"
    if (scanning and not qr_payload) or (not scanning and not certificate_id):
        return verification

    link = IssuerLink(
        url=stored.portal_url,
        issuer_name=stored.issuer_name,
        is_search_form=recipe.kind.value == "form",
        identifier=certificate_id,
    )
    is_approved = stored.status is store.RecipeStatus.APPROVED
    approved = (
        f"{stored.issuer_name}'s portal was found by this system's issuer search and "
        f"approved by the Internal Team on {(stored.reviewed_at or '')[:10]}. The link opens it."
        if is_approved
        else (
            f"{stored.issuer_name}'s verification page is the one this certificate names. "
            "This system found how to check it there; the Internal Team has not approved "
            "that method yet. The link opens the page."
        )
    )
    base = replace(
        verification,
        issuer_name=stored.issuer_name,
        identifier=certificate_id,
        link=link,
        tier=VerificationTier.ISSUER_CHECKABLE,
        tier_detail=approved,
    )

    sec_val = extraction.value(recipe.secondary_field) if recipe.secondary_field else ""
    active_browser = browser or PlaywrightPortalBrowser()
    extra: dict[str, Any] = {}
    if sec_val and _takes_secondary_value(active_browser):
        extra["secondary_value"] = sec_val
    if scanning:
        extra["qr_payload"] = qr_payload
    if holder and takes(active_browser, "mark_name"):
        extra["mark_name"] = holder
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
            marked=bool(getattr(run, "marked", False)),
            media_type="image/jpeg",
            page_text=" ".join(run.text.split())[:1000],
            address_source=APPROVED_PORTAL if is_approved else CANDIDATE_PORTAL,
        )

    if getattr(run, "is_login_gated", False):
        return _behind_a_login(verification, stored.issuer_name, stored.portal_url)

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


def _behind_a_login(
    verification: DocumentVerification, issuer_name: str, portal_url: str
) -> DocumentVerification:
    """The certificate as checked as far as a login wall: said so, for the Committee."""
    return replace(
        verification,
        issuer_name=verification.issuer_name or issuer_name,
        link=verification.link
        or IssuerLink(url=portal_url, issuer_name=issuer_name, is_search_form=True),
        outcome=CheckOutcome.NOT_ATTEMPTED,
        outcome_detail=LOGIN_WALL.format(issuer=issuer_name),
    )


def with_discovered_picture(
    verification: DocumentVerification, extraction: Extraction, picture: PageCapture | None
) -> DocumentVerification:
    """A discovery run's picture of the issuer's answer, joined to the certificate it was for.

    Kept by a run whose sandbox passed: its real run showed the holder's name for
    this certificate's identifier on the site the certificate names, and its control
    run did not. Never over a check another route made, and never over a denial.
    """
    if picture is None or picture.address_source not in (APPROVED_PORTAL, CANDIDATE_PORTAL):
        return verification
    if verification.capture is not None or verification.tier.is_source_backed:
        return verification
    if verification.outcome is CheckOutcome.NO_RECORD:
        return verification
    named = picture.names_holder
    return replace(
        verification,
        issuer_name=verification.issuer_name or picture.issuer_name,
        identifier=verification.identifier or (extraction.value("verification_id") or ""),
        link=verification.link
        or IssuerLink(
            url=picture.url,
            issuer_name=picture.issuer_name,
            is_search_form=True,
            identifier=extraction.value("verification_id") or "",
        ),
        tier=VerificationTier.ISSUER_CONFIRMED if named else VerificationTier.ISSUER_CHECKABLE,
        tier_detail=(
            f"This system found {picture.issuer_name}'s verification page, typed the "
            "certificate's number into it and kept a picture of the answer; the Internal "
            "Team has not approved that method yet."
        ),
        outcome=CheckOutcome.CONFIRMED if named else CheckOutcome.ANSWERED,
        outcome_detail=(
            f"{picture.issuer_name}'s own page returned a result carrying the holder's name."
            if named
            else (
                f"{picture.issuer_name}'s own page answered for this certificate's ID, but the "
                "name printed on the certificate is not on its answer. Compare the picture "
                "with the certificate."
            )
        ),
        capture=picture,
        asks_for_a_person=verification.asks_for_a_person or not named,
    )


def should_discover(
    verification: DocumentVerification, extraction: Extraction, portal: str = ""
) -> bool:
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
    issuer = issuer_for(extraction, portal)
    if not issuer:
        return False
    since = (datetime.now(UTC) - RETRY_AFTER).isoformat(timespec="seconds")
    return not store.recently_tried(issuer, since)


def verify_can_discover(
    verification: DocumentVerification, extraction: Extraction, portal: str
) -> bool:
    """True when Verify should wait for a run: no saved method covers this certificate yet.

    That is, the site the certificate names has none, or - naming no site - its
    issuer has none, and the agent searches for the issuer's site itself. Not held
    to the weekly limit ``should_discover`` keeps for uploads - pressing
    Verify asks for exactly this - but to the discovery budget, which allows one run
    at a time, a dozen an hour and three a day for each student.
    """
    if not _switched_on(DISCOVERY_ENV):
        return False
    if verification.tier.is_source_backed or verification.capture is not None:
        return False
    if verification.outcome in (CheckOutcome.CONFIRMED, CheckOutcome.NO_RECORD):
        return False
    if extraction.document_type is DocumentType.PAYMENT_RECEIPT:
        return False
    if portal:
        return store.usable_for_portal(registrable_domain(host_of(portal))) is None
    # No site on the certificate: the agent searches for the issuer's, as it does
    # in the background after an upload.
    issuer = issuer_for(extraction, portal)
    return bool(issuer) and store.usable_for_issuer(issuer) is None


async def discover_in_background(
    issuer_name: str,
    certificate_id: str,
    candidate_name: str,
    qr_url: str | None,
    student_id: str = "",
    document_id: str = "",
    printed_url: str | None = None,
    qr_payload: bytes | None = None,
) -> None:
    """Run the agent for one upload; never raises into the server."""
    await discover_for_document(
        issuer_name,
        certificate_id,
        candidate_name,
        qr_url=qr_url,
        printed_url=printed_url,
        qr_payload=qr_payload,
        student_id=student_id,
        document_id=document_id,
    )


async def discover_for_document(
    issuer_name: str,
    certificate_id: str,
    candidate_name: str,
    *,
    qr_url: str | None = None,
    printed_url: str | None = None,
    qr_payload: bytes | None = None,
    student_id: str = "",
    document_id: str = "",
) -> dict[str, Any] | None:
    """Run the agent for one certificate and keep the picture it earned; None if not run.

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
        return {"status": "refused", "refused": refused}
    final: dict[str, Any] | None = None
    try:
        # Named only when there is one, so a caller standing in for the agent with the
        # older four-argument shape still fits.
        printed = {"printed_url": printed_url} if printed_url else {}
        if qr_payload:
            printed["qr_payload"] = qr_payload
        # The browsers a run opens are this student's, as an upload's are: a run in
        # the background starts after the request that marked itself has ended.
        with on_behalf_of(student_id):
            final = dict(
                await discover(issuer_name, certificate_id, candidate_name, qr_url, **printed)
            )
        logger.info("Discovery for an unknown issuer ended: %s", final.get("status"))

        # A picture for the reviewer only of the issuer's answer for THIS certificate's
        # identifier: from a run whose sandbox passed (the name was on it, and not on
        # the made-up control's page), or from a real run that ended on the portal
        # and answered differently than for the control - the issuer holds something
        # under this identifier, and the name on the certificate is not on it. Saylor
        # Academy's page did exactly that on 7 October 2026: "This certificate is
        # valid", under another person's name. A landing page, a login page or the
        # control's page says nothing about this certificate and is never kept.
        shot = final.get("result_screenshot") if _answered_for_it(final) else None
        if shot and student_id and document_id:
            from src.verification.schema import PageCapture
            from src.workflow.store import get_store

            notes_str = "; ".join(final.get("notes") or [])
            target_url = final.get("portal_url") or qr_url or printed_url or ""
            capture = PageCapture(
                url=target_url,
                final_url=target_url,
                issuer_name=issuer_name,
                captured_at=datetime.now(UTC).isoformat(timespec="seconds"),
                image=shot,
                name_sought=bool(candidate_name),
                # The sandbox passes only when the real run named the holder. The
                # graph never ends on a "confirmed" status, which this used to test.
                names_holder=bool(candidate_name) and bool(final.get("sandbox_success")),
                marked=bool(final.get("result_marked")),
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
    return final


def _answered_for_it(final: dict[str, Any]) -> bool:
    """Whether a run's real lookup got the issuer's answer for this certificate's identifier."""
    if final.get("sandbox_success"):
        return True
    positive = final.get("positive_result") or {}
    control = final.get("control_result") or {}
    return bool(
        positive
        and not positive.get("error")
        and positive.get("on_portal_domain")
        and positive.get("text_sha256")
        and positive.get("text_sha256") != control.get("text_sha256")
    )


def _why_not_checked(final: dict[str, Any] | None) -> str:
    """The sentence a student reads when a run on a new site gave no answer, or ""."""
    if final is None:
        return "Another check is running. Press Verify again shortly."
    refused = str(final.get("refused") or "")
    if "a day" in refused:
        return (
            "Today's three automatic checks on new sites are used. Press Verify again "
            "tomorrow."
        )
    if "an hour" in refused:
        return "Many checks ran in the last hour. Press Verify again in a while."
    if refused:
        return "Another check is running. Press Verify again shortly."
    if final.get("unreachable"):
        return (
            "The issuer's site could not be opened just now - the network may be blocking "
            "it. Press Verify again later."
        )
    return ""


async def verify_by_discovery(
    verification: DocumentVerification,
    extraction: Extraction,
    *,
    portal: str,
    source: str,
    student_id: str,
    qr_payload: bytes = b"",
) -> DocumentVerification:
    """What Verify does for a certificate whose site nothing knows yet: run, wait, read.

    The run is the agent's own - page read, form found, a control identifier, then
    this certificate's - and its answer is joined to this certificate before Verify
    returns. A run that is refused, takes too long or finds nothing leaves the
    certificate as it was, with a sentence saying why.
    """
    from src.workflow.store import get_store

    try:
        final = await asyncio.wait_for(
            discover_for_document(
                issuer_for(extraction, portal),
                extraction.value("verification_id") or "",
                extraction.value("holder_name") or "",
                qr_url=portal if source == "qr" else None,
                printed_url=portal if source == "printed" else None,
                qr_payload=qr_payload or None,
                student_id=student_id,
                document_id=extraction.document_id,
            ),
            timeout=VERIFY_WAIT_SECONDS,
        )
    except TimeoutError:
        final = None
        note = "The issuer's site took too long to answer. Press Verify again in a few minutes."
    else:
        note = _why_not_checked(final)
    if final is not None and final.get("is_login_gated"):
        return _behind_a_login(verification, issuer_for(extraction, portal), portal)
    picture = get_store().staged_capture(student_id, extraction.document_id)
    checked = with_discovered_picture(verification, extraction, picture)
    if checked is verification and note:
        return replace(verification, notes=verification.notes + (note,))
    return checked
