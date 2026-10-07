"""Testing a recipe so that a portal which repeats its input can never pass.

The naive test - run the recipe with the certificate under review and pass it if
the holder's name appears - is exactly the test a forged certificate passes. A
portal answering "no record found for Asha Verma" carries the name, and so does
any page that echoes a name field back. Save a recipe on that evidence and every
later certificate from the issuer is confirmed on nothing.

So the recipe runs twice. First with a **control**: an identifier shaped like the
real one - letters where it has letters, digits where it has digits - that cannot
belong to anyone. If the holder's name appears for that, the page shows names
regardless of the record, and the recipe fails. Only then, and only where the
portal came from the document itself (its QR code, or an address printed on it) or
sits on a domain carrying the issuer's name, is it run with the real identifier.
It passes when the name appears for the real identifier, not for the control, and
the two pages differ.

A portal that reads QR codes through its own scanner is tested the same way, with
a control *record*: the certificate's own QR code with its numbers and its long
codes - an identifier, a signature - changed and its words, the holder's name among
them, left as they are. A scanner that shows that name for that record is showing
what the code says rather than what the issuer holds, and is not trusted.

Nothing a run reads is kept but what that decision needs: whether the name was
read, whether the identifier was echoed, the domain the page ended on and a hash
of its text. No name, no identifier and no page text is stored.
"""

from __future__ import annotations

import hashlib
import inspect
import re
import secrets
import string
from dataclasses import dataclass
from typing import Any

from src.discovery.page import PortalBrowser, RunRead
from src.discovery.recipe import DiscoveredRecipe, RecipeKind
from src.discovery.safety import host_of, on_domain, registrable_domain
from src.discovery.search import domain_carries_issuer
from src.verification.router import _page_names_the_holder as names_the_holder

ECHO_REASON = (
    "The portal showed the holder's name for a certificate ID that cannot exist, so it "
    "repeats what it is given and a name on it proves nothing. The method was not trusted."
)


@dataclass(frozen=True)
class SandboxOutcome:
    """Whether a recipe earned candidacy, and the evidence without the person."""

    success: bool
    reason: str
    control: dict[str, Any]
    positive: dict[str, Any] | None = None
    screenshot_bytes: bytes | None = None
    # Whether the holder's name is outlined on that picture.
    marked: bool = False


def takes(browser: PortalBrowser, parameter: str) -> bool:
    """Whether this browser's ``run`` accepts a parameter (older doubles take fewer)."""
    try:
        return parameter in inspect.signature(browser.run).parameters
    except (TypeError, ValueError):
        return False


def control_identifier(certificate_id: str) -> str:
    """An identifier with the real one's shape that belongs to nobody."""
    if not certificate_id.strip():
        return "CTRL" + "".join(secrets.choice(string.digits) for _ in range(8))
    while True:
        shaped = "".join(
            secrets.choice(string.digits)
            if character.isdigit()
            else secrets.choice(
                string.ascii_uppercase if character.isupper() else string.ascii_lowercase
            )
            if character.isalpha()
            else character
            for character in certificate_id
        )
        if shaped != certificate_id:
            return shaped


# A run of letters and digits this long is a code - an identifier, a signature, a
# hash - never a word of a name.
LONG_CODE = re.compile(rb"[A-Za-z0-9+/=_-]{16,}")


def control_record(payload: bytes) -> bytes:
    """A QR record shaped like the certificate's that belongs to nobody.

    Every digit and every long code changes; the words - the holder's name, the
    record's own keys - stay. Same length, same shape, so a scanner reads it as a
    record of the same kind and can only answer from what its issuer holds.
    """
    changed = bytearray(payload)
    # A long run with a digit in it is a code; one without is a word, however long
    # ("credentialSubject").
    spans = [
        (match.start(), match.end())
        for match in LONG_CODE.finditer(payload)
        if re.search(rb"[0-9]", match.group())
    ]
    for position, value in enumerate(payload):
        inside = any(start <= position < end for start, end in spans)
        if 0x30 <= value <= 0x39:
            changed[position] = ord(secrets.choice(string.digits))
        elif inside and (0x41 <= value <= 0x5A):
            changed[position] = ord(secrets.choice(string.ascii_uppercase))
        elif inside and (0x61 <= value <= 0x7A):
            changed[position] = ord(secrets.choice(string.ascii_lowercase))
    if bytes(changed) == payload:
        # Nothing changeable: no digits and no codes. Not a record anyone can test.
        return b""
    return bytes(changed)


def summarise(run: RunRead, identifier: str, candidate_name: str, domain: str) -> dict[str, Any]:
    """What one run showed, with nothing that identifies the holder."""
    text = run.text or ""
    return {
        "error": run.error,
        "ended_on": registrable_domain(host_of(run.final_url)) if run.final_url else "",
        "on_portal_domain": bool(run.final_url) and on_domain(run.final_url, domain),
        "names_holder": bool(candidate_name) and names_the_holder(text, candidate_name),
        "echoes_identifier": bool(identifier) and identifier.lower() in text.lower(),
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else "",
    }


async def run_sandbox(
    recipe: DiscoveredRecipe,
    browser: PortalBrowser,
    *,
    issuer_name: str,
    certificate_id: str,
    candidate_name: str,
    source: str,
    qr_payload: bytes = b"",
) -> SandboxOutcome:
    """Control first, then the real identifier where that is allowed."""
    domain = registrable_domain(host_of(recipe.portal_url))
    typed_name = candidate_name if recipe.name_selector else ""
    scanning = recipe.kind is RecipeKind.SCAN
    if scanning and not control_record(qr_payload):
        return SandboxOutcome(
            False,
            "The portal checks QR codes through its own scanner, but this certificate has no "
            "QR record to show it.",
            {},
        )

    control_id = control_identifier(certificate_id)
    shown = {"qr_payload": control_record(qr_payload)} if scanning else {}
    control_run = await browser.run(recipe, control_id, typed_name, **shown)
    control = summarise(control_run, control_id, candidate_name, domain)
    if control["error"]:
        return SandboxOutcome(
            False,
            f"The method could not be run with a control certificate ID: {control['error']}.",
            control,
        )
    if not control["on_portal_domain"]:
        return SandboxOutcome(False, "The control run ended off the portal's own website.", control)
    if control["names_holder"]:
        return SandboxOutcome(False, ECHO_REASON, control)

    # A portal the document itself named - in its QR code or printed as text - is the
    # issuer's own claim about where it verifies, so the real identifier may go to it.
    from_document = source in ("qr", "printed")
    if not (from_document or domain_carries_issuer(host_of(recipe.portal_url), issuer_name)):
        return SandboxOutcome(
            False,
            "The control run passed, but the portal's website does not carry the issuer's "
            "name and the document did not point to it, so the real certificate ID was not "
            "sent. A person should confirm the portal is the issuer's first.",
            control,
        )
    if not (scanning or certificate_id.strip()) or not candidate_name.strip():
        return SandboxOutcome(
            False,
            "The control run passed, but there was no certificate ID and name to test with.",
            control,
        )

    shown = {"qr_payload": qr_payload} if scanning else {}
    if takes(browser, "mark_name"):
        # Outlined on the real run's answer only: the control's page is never kept.
        shown["mark_name"] = candidate_name
    positive_run = await browser.run(recipe, certificate_id, typed_name, **shown)
    positive = summarise(positive_run, certificate_id, candidate_name, domain)
    # The real run's page only. The control run's page is the portal's answer for a
    # made-up identifier, and kept beside this certificate it would read as the
    # portal's answer for it.
    shot = positive_run.screenshot_bytes
    if positive["error"]:
        return SandboxOutcome(
            False,
            f"The method could not be run: {positive['error']}.",
            control,
            positive,
            screenshot_bytes=shot,
        )
    if not positive["on_portal_domain"]:
        return SandboxOutcome(
            False,
            "The run ended off the portal's own website.",
            control,
            positive,
            screenshot_bytes=shot,
        )
    if not positive["names_holder"]:
        return SandboxOutcome(
            False,
            "The portal answered, but the holder's name was not read in the result.",
            control,
            positive,
            screenshot_bytes=shot,
        )
    if positive["text_sha256"] == control["text_sha256"]:
        return SandboxOutcome(
            False,
            "The portal showed the same page for the real and the control certificate ID.",
            control,
            positive,
            screenshot_bytes=shot,
        )
    return SandboxOutcome(
        True,
        "The portal showed the holder's name for the real certificate ID and not for the control.",
        control,
        positive,
        screenshot_bytes=shot,
        marked=positive_run.marked,
    )
