"""Simplilearn certificates, checked on the credential page the issuer actually uses.

What the address pattern turned out to be, probed on 2026-09-17:

* ``certificates.simplilearn.com/<id>`` is an Amazon S3 bucket behind CloudFront. A
  key that does not exist answers ``403 AccessDenied``, so a made-up identifier and
  a genuine one under a wrong pattern look exactly alike. It is not a verification
  route, and a check built on it would report every genuine certificate as missing.
* ``verify.simplilearn.com`` - Simplilearn's own verification directory, "Master
  Program and PGP certificates issued after 15 July 2020" - is an Accredible embed.
  Those certificates are Accredible credentials.
* An Accredible credential lives at ``www.credential.net/<id>``, a JavaScript
  application: the server answers ``200`` with the same page for any identifier,
  and only the rendered page says "we can't seem to find what you're looking for".
  A status code proves nothing here, so the page is rendered.

The check runs **controls first**: the fixed ``DUMMY_TEST_99999`` and an identifier
shaped like the real one. Each must render Accredible's not-found message and must
not show the holder's name. A portal that shows the name for an identifier that
cannot exist repeats its input, and nothing it says is believed. Only then is the
real identifier rendered, and a confirmation needs both the holder's name and
Simplilearn as the issuer on that page.

**Not yet confirmed against a real Simplilearn certificate:** that the credential id
printed on one is the Accredible id. Until it is, ``NOT_FOUND`` means only that this
address holds nothing - never a finding against the document - and the pipeline
stage maps it to an answer for a person, not to "no record".

The browser can reach only Accredible's own domains; analytics and trackers the
page pulls in are refused (design rules §5). No verdict about a document is ever
issued (design rules §2, rule 2).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Protocol

from src.browser_loop import with_a_browser_loop
from src.browser_slots import browser_slot
from src.discovery.safety import host_of, on_domain, registrable_domain
from src.discovery.sandbox import control_identifier
from src.extraction.schema import DocumentType, Extraction
from src.verification.network import BLOCKED_ERROR, BLOCKED_MESSAGE, NetworkResigned, retried_async
from src.verification.router import _page_names_the_holder as names_the_holder
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    IssuerLink,
    VerificationTier,
)

logger = logging.getLogger(__name__)

ISSUER_NAME = "Simplilearn"
CREDENTIAL_URL = "https://www.credential.net/{credential_id}"
VERIFY_DIRECTORY = "https://verify.simplilearn.com/"
ALLOWED_DOMAINS: tuple[str, ...] = ("credential.net", "accredible.com")

DUMMY_ID = "DUMMY_TEST_99999"
# Accredible identifiers are short alphanumeric strings. Anything else - a slash, a
# query, a dot - is refused before an address is built from it.
CREDENTIAL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
NOT_FOUND_MARKERS: tuple[str, ...] = ("we can't seem to find what you're looking for",)
ISSUER_MARKER = "simplilearn"

# Whether the id printed on a Simplilearn certificate has been confirmed to be the
# Accredible id. False until a real certificate has been run through this.
TEMPLATE_CONFIRMED = False

PAGE_TIMEOUT_MS = 30_000
SETTLE_TIMEOUT_MS = 15_000
# How long a passed control run stands for. The portal's behaviour does not change
# per certificate, so a demo does not pay for two extra renders on every upload.
CONTROLS_VALID_SECONDS = 6 * 60 * 60

BROWSER_CHECK_ENV = "VERIFICATION_BROWSER_CHECK"
SWITCHED_ON = frozenset({"1", "true", "yes", "on"})


class Status(str, Enum):
    """What one check came to."""

    ISSUER_CONFIRMED = "ISSUER_CONFIRMED"
    NOT_FOUND = "NOT_FOUND"
    ECHO_PORTAL_REJECTED = "ECHO_PORTAL_REJECTED"
    # A credential page that names someone else, or someone at another issuer.
    INCONSISTENCY_DETECTED = "INCONSISTENCY_DETECTED"
    # Nothing could be read, or the portal no longer behaves as the recipe expects.
    # Says nothing about the document.
    UNREACHABLE = "UNREACHABLE"


@dataclass(frozen=True)
class RenderedPage:
    """What a browser showed for one address."""

    url: str
    final_url: str
    text: str
    error: str = ""


class PageRenderer(Protocol):
    """Anything that renders an address to its visible text."""

    async def render(self, url: str) -> RenderedPage: ...


class PlaywrightRenderer:
    """Headless Chromium that can reach only Accredible's own domains."""

    @with_a_browser_loop
    async def render(self, url: str) -> RenderedPage:
        """Render one page and return its visible text."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return RenderedPage(url, "", "", error="the browser is not installed")

        try:
            async with browser_slot(), async_playwright() as driver:
                browser = await driver.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()

                    async def gate(route: Any) -> None:
                        request_url = route.request.url
                        allowed = any(on_domain(request_url, domain) for domain in ALLOWED_DOMAINS)
                        if allowed or request_url.startswith(("data:", "blob:")):
                            await route.continue_()
                        else:
                            await route.abort()

                    await page.route("**/*", gate)
                    await retried_async(
                        lambda: page.goto(
                            url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS
                        )
                    )
                    # A busy page is still a page.
                    with contextlib.suppress(Exception):
                        await page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
                    return RenderedPage(url, page.url, await page.inner_text("body"))
                finally:
                    await browser.close()
        except NetworkResigned:
            return RenderedPage(url, "", "", error=BLOCKED_ERROR)
        except Exception as error:  # noqa: BLE001 - every browser failure reads alike
            logger.warning("Credential page could not be rendered: %s", type(error).__name__)
            return RenderedPage(url, "", "", error="the credential page could not be rendered")


def _normalised(text: str) -> str:
    """Lowercase, straight apostrophes, single spaces."""
    return re.sub(r"\s+", " ", text.replace("’", "'")).strip().lower()


def _reading(page: RenderedPage, candidate_name: str) -> dict[str, Any]:
    """What one rendered page shows, without repeating the holder's name."""
    text = _normalised(page.text)
    on_allowed = bool(page.final_url) and any(
        on_domain(page.final_url, domain) for domain in ALLOWED_DOMAINS
    )
    return {
        "error": page.error,
        "ended_on": registrable_domain(host_of(page.final_url)) if page.final_url else "",
        "on_allowed_domain": on_allowed,
        "not_found_message": any(marker in text for marker in NOT_FOUND_MARKERS),
        "names_holder": bool(page.text) and names_the_holder(page.text, candidate_name),
        "names_issuer": ISSUER_MARKER in text,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else "",
    }


# When the controls last passed, in this process.
_controls_passed_at: float | None = None


def reset_controls() -> None:
    """Forget a passed control run, so the next check renders the controls again."""
    global _controls_passed_at
    _controls_passed_at = None


def _result(status: Status, reason: str, **details: Any) -> dict[str, Any]:
    """The result in the shape callers read."""
    return {
        "status": status.value,
        "details": {
            "reason": reason,
            "template": CREDENTIAL_URL,
            "template_confirmed": TEMPLATE_CONFIRMED,
            "human_route": VERIFY_DIRECTORY,
            **details,
        },
    }


async def verify_simplilearn(
    credential_id: str,
    candidate_name: str,
    renderer: PageRenderer | None = None,
) -> dict[str, Any]:
    """Check one Simplilearn credential: controls first, then the real identifier.

    Raises ``ValueError`` for an identifier that is not shaped like an Accredible id
    or an empty name - both are the caller's to fix, and neither is looked up.
    """
    global _controls_passed_at

    credential_id = credential_id.strip()
    if not CREDENTIAL_ID.match(credential_id):
        raise ValueError("not shaped like an Accredible credential id")
    if not candidate_name.strip():
        raise ValueError("a holder name is needed to confirm anything")

    renderer = renderer or PlaywrightRenderer()
    controls: list[dict[str, Any]] = []
    fresh = (
        _controls_passed_at is not None
        and time.monotonic() - _controls_passed_at < CONTROLS_VALID_SECONDS
    )
    if not fresh:
        for control in dict.fromkeys((DUMMY_ID, control_identifier(credential_id))):
            page = await renderer.render(CREDENTIAL_URL.format(credential_id=control))
            reading = _reading(page, candidate_name)
            controls.append(reading)
            if reading["error"] or not reading["on_allowed_domain"]:
                reason = (
                    BLOCKED_MESSAGE
                    if reading["error"] == BLOCKED_ERROR
                    else "A control page could not be rendered on Accredible's own domains, "
                    "so the real certificate ID was not looked up."
                )
                return _result(Status.UNREACHABLE, reason, controls=controls)
            if reading["names_holder"]:
                return _result(
                    Status.ECHO_PORTAL_REJECTED,
                    "The portal showed the holder's name for a certificate ID that cannot exist, "
                    "so it repeats its input and nothing it shows is believed.",
                    controls=controls,
                )
            if not reading["not_found_message"]:
                return _result(
                    Status.UNREACHABLE,
                    "A control page did not show Accredible's not-found message, so the portal "
                    "no longer behaves as this check expects. Nothing was concluded.",
                    controls=controls,
                )
        _controls_passed_at = time.monotonic()

    address = CREDENTIAL_URL.format(credential_id=credential_id)
    real = _reading(await renderer.render(address), candidate_name)
    shared = {"controls": controls, "controls_reused": fresh, "real": real, "url": address}

    if real["error"] or not real["on_allowed_domain"]:
        reason = (
            BLOCKED_MESSAGE
            if real["error"] == BLOCKED_ERROR
            else "The credential page could not be rendered on Accredible's own domains. "
            "That says nothing about the document."
        )
        return _result(Status.UNREACHABLE, reason, **shared)
    if real["names_holder"] and real["names_issuer"]:
        return _result(
            Status.ISSUER_CONFIRMED,
            "The credential page names the holder and Simplilearn as the issuer, and made-up "
            "certificate IDs show Accredible's not-found message.",
            **shared,
        )
    if real["not_found_message"]:
        return _result(
            Status.NOT_FOUND,
            "Accredible holds no credential at this certificate ID. The ID may have been "
            "misread, or may not be the Accredible ID; this is not a finding against the "
            "document. Search for it on Simplilearn's verification directory.",
            **shared,
        )
    if real["names_issuer"] or real["names_holder"]:
        return _result(
            Status.INCONSISTENCY_DETECTED,
            "The credential page does not name both the holder and Simplilearn. A person "
            "should compare it with the certificate.",
            **shared,
        )
    return _result(
        Status.UNREACHABLE,
        "The page rendered neither a credential nor Accredible's not-found message.",
        **shared,
    )


# ---------------------------------------------------------------------------
# The upload pipeline stage
# ---------------------------------------------------------------------------


async def check_simplilearn(
    verification: DocumentVerification,
    extraction: Extraction,
    renderer: PageRenderer | None = None,
) -> DocumentVerification:
    """Run the Simplilearn check for a certificate that names Simplilearn as its issuer."""
    if os.environ.get(BROWSER_CHECK_ENV, "").strip().lower() not in SWITCHED_ON:
        return verification
    if verification.outcome in (CheckOutcome.CONFIRMED, CheckOutcome.NO_RECORD):
        return verification
    # Simplilearn's own fee invoice names Simplilearn too, and its order number is
    # no credential (src/verification/verify.py).
    if extraction.document_type is DocumentType.PAYMENT_RECEIPT:
        return verification
    organisation = (extraction.value("organization") or "").lower()
    credential_id = (extraction.value("verification_id") or "").strip()
    holder = extraction.value("holder_name") or ""
    if ISSUER_MARKER not in organisation or not holder or not CREDENTIAL_ID.match(credential_id):
        return verification

    result = await verify_simplilearn(credential_id, holder, renderer)
    status = Status(result["status"])
    reason = result["details"]["reason"]
    base = replace(
        verification,
        issuer_name=ISSUER_NAME,
        identifier=credential_id,
        link=IssuerLink(
            url=result["details"].get("url") or VERIFY_DIRECTORY, issuer_name=ISSUER_NAME
        ),
        tier=VerificationTier.ISSUER_CHECKABLE,
    )
    if status is Status.ISSUER_CONFIRMED:
        return replace(
            base,
            tier=VerificationTier.ISSUER_CONFIRMED,
            outcome=CheckOutcome.CONFIRMED,
            outcome_detail=reason,
        )
    if status is Status.UNREACHABLE:
        return replace(base, outcome=CheckOutcome.UNREACHABLE, outcome_detail=reason)
    # NOT_FOUND stays an answer for a person until the template is confirmed against a
    # real certificate; an echo portal and an inconsistency need a person regardless.
    return replace(
        base,
        outcome=CheckOutcome.NO_RECORD
        if status is Status.NOT_FOUND and TEMPLATE_CONFIRMED
        else CheckOutcome.ANSWERED,
        outcome_detail=reason,
        asks_for_a_person=True,
    )
