"""The optional layer that actually asks the issuer.

Everything here is switched off by default. ``verify.py`` already produces a
one-click route to the issuing authority without a single request leaving the
machine, and for a committee that is most of the value - the reviewer opens
NPTEL's page and reads NPTEL's answer. This module exists so that a packet can
arrive with that answer already fetched, not so that the system can form an
opinion.

Four properties, in the order they matter:

1. **Off unless asked.** ``VERIFICATION_LIVE_CHECK`` gates every request. An
   institution evaluating this system can run it end to end with no outbound
   traffic at all, which is the same privacy argument the extraction cascade
   makes in design rules §6.
2. **Only addresses this system built.** A URL printed on a student's document is
   displayed and never fetched. Requests go only to ``issuers.py`` entries, whose
   domain is re-checked immediately before the call and again on the response.
   Server-side request forgery is removed as a category rather than defended
   against case by case (design rules §5).
3. **Silence is not an accusation.** A 404 becomes NO_RECORD, whose reviewer-facing
   message names the three innocent readings before anything else. A timeout
   becomes UNREACHABLE, which says nothing about the document. Neither ever
   becomes a verdict (design rules §2, rule 2).
4. **Cached.** The same identifier is checked once. Repeated committee views of the
   same packet cost nothing and put no repeated load on the issuer.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import replace
from pathlib import Path

from src.verification.issuers import BY_KEY, Issuer, find, is_registered_domain
from src.verification.network import BLOCKED_MESSAGE, NetworkResigned, retried
from src.verification.redirects import follow_on_issuer_domains
from src.verification.schema import CheckOutcome, DocumentVerification, VerificationTier

logger = logging.getLogger(__name__)

LIVE_CHECK_ENV = "VERIFICATION_LIVE_CHECK"
CACHE_DIR = Path(os.environ.get("VERIFICATION_CACHE_DIR", ".cache/verification"))

TIMEOUT_SECONDS = 8.0
MAX_REDIRECTS = 3

# What an issuer's answer means. Anything outside these becomes UNREACHABLE,
# because a 500 or a rate limit is a fact about the server, not the credential.
#
# There is no CONFIRMS set any more, and its absence is the point. A 200 was
# treated as a confirmation, and a fabricated Coursera identifier came back
# "issuer-confirmed" - because Coursera serves its "no such certificate" page with
# a 200, as most verification sites do. A status code says the server replied. It
# does not say what it replied with, and nothing here reads the body.
#
# Only a denial is legible from the status line alone: 404 and 410 are the issuer
# saying there is no page for this identifier. Everything else that arrives is
# ANSWERED, which is handed to a person along with the link.
DENIES = frozenset({404, 410})

TRUTHY = frozenset({"1", "true", "yes", "on"})


def live_checking_enabled() -> bool:
    """True only when the operator has switched outbound checking on."""
    return os.environ.get(LIVE_CHECK_ENV, "").strip().lower() in TRUTHY


def _cache_path(issuer_key: str, identifier: str) -> Path:
    """Where one issuer answer is remembered.

    Keyed by issuer and identifier, both of which are credential facts. No student
    identifier, no filename and no document hash enters the path.
    """
    safe = "".join(char if char.isalnum() else "_" for char in identifier)[:64]
    return CACHE_DIR / f"{issuer_key}__{safe}.json"


def _read_cache(issuer_key: str, identifier: str) -> CheckOutcome | None:
    """A previously fetched answer, or None."""
    path = _cache_path(issuer_key, identifier)
    if not path.exists():
        return None
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        return CheckOutcome(stored["outcome"])
    except (OSError, ValueError, KeyError):
        return None


def _write_cache(issuer_key: str, identifier: str, outcome: CheckOutcome) -> None:
    """Remember one issuer answer.

    UNREACHABLE is never stored: a timeout is a fact about one moment, and caching
    it would turn a flaky network into a permanent silence on that credential.
    """
    if outcome is CheckOutcome.UNREACHABLE:
        return
    path = _cache_path(issuer_key, identifier)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"outcome": outcome.value}), encoding="utf-8")
    except OSError as error:  # pragma: no cover - disk problems are not this module's job
        logger.warning("Could not cache a verification result: %s", error)


def _issuer_for(result: DocumentVerification) -> Issuer | None:
    """The registry entry this result was built from."""
    return find(result.issuer_name) or BY_KEY.get(result.issuer_name.strip().lower())


def _fetch(url: str, issuer: Issuer) -> CheckOutcome:
    """Ask the issuer about one address, refusing to leave its domains.

    The domain is checked before the request and again on whatever the response
    finally resolved to, so a redirect cannot carry the request somewhere the
    allowlist never approved.
    """
    if not is_registered_domain(url, issuer):
        logger.warning("Refused to fetch an address outside %s's domains.", issuer.name)
        return CheckOutcome.NOT_ATTEMPTED

    try:
        import httpx
    except ImportError:  # pragma: no cover - declared dependency
        logger.warning("httpx is not installed, so no live verification was attempted.")
        return CheckOutcome.NOT_ATTEMPTED

    try:
        with httpx.Client(
            timeout=TIMEOUT_SECONDS,
            # Followed here, one hop at a time, so no hop leaves the issuer's
            # domains: a redirect to an address inside this network is refused
            # before it is requested, not discarded after (src/verification/redirects.py).
            follow_redirects=False,
            headers={"User-Agent": "EduRev-Nomination-Assistant/verification-check"},
        ) as client:
            response, refused_hop = retried(
                lambda: follow_on_issuer_domains(client.get, url, issuer)
            )
    except NetworkResigned:
        raise
    except Exception as error:  # noqa: BLE001 - any transport failure reads the same
        logger.info("Verification website unreachable: %s", type(error).__name__)
        return CheckOutcome.UNREACHABLE

    final_url = refused_hop or str(response.url)
    if refused_hop or not is_registered_domain(final_url, issuer):
        # The request ended somewhere the allowlist does not cover. Report it as
        # unreachable rather than as a finding: where a redirect goes is the
        # issuer's business, and it says nothing about the credential.
        logger.info("Verification request left %s's domains; treating as unreachable.", issuer.name)
        return CheckOutcome.UNREACHABLE

    if response.status_code in DENIES:
        return CheckOutcome.NO_RECORD
    if response.is_success:
        # The endpoint replied. Whether that reply holds a record is a question
        # about the page's contents, which this system does not read - so it is
        # reported as answered and the reviewer opens the link.
        return CheckOutcome.ANSWERED
    return CheckOutcome.UNREACHABLE


def check(result: DocumentVerification, force: bool = False) -> DocumentVerification:
    """Ask the issuer about one document, if every guard allows it.

    Returns the result unchanged whenever a guard refuses, so a caller can run
    this over a whole packet without deciding which documents qualify.
    """
    if not force and not live_checking_enabled():
        return result
    if not result.may_fetch or result.link is None or not result.identifier:
        return result

    issuer = _issuer_for(result)
    if issuer is None or not issuer.is_fetchable:
        return result

    cached = _read_cache(issuer.key, result.identifier)
    if cached is not None:
        return _applied(result, cached)

    try:
        outcome = _fetch(result.link.url, issuer)
    except NetworkResigned:
        # Not cached: the next check meets a different connection.
        return replace(result, outcome=CheckOutcome.UNREACHABLE, outcome_detail=BLOCKED_MESSAGE)
    _write_cache(issuer.key, result.identifier, outcome)
    return _applied(result, outcome)


def _applied(result: DocumentVerification, outcome: CheckOutcome) -> DocumentVerification:
    """Fold an issuer answer into the result, promoting the tier only on a record.

    A confirmed lookup is the one thing that raises a tier, and it raises it to
    ISSUER_CONFIRMED - which still means "the issuer returned this record", not
    "this document is genuine". Nothing here ever lowers a tier: a lookup that
    found nothing leaves the document exactly where it was, checkable by a person.
    """
    tier = (
        VerificationTier.ISSUER_CONFIRMED
        if outcome is CheckOutcome.CONFIRMED
        else result.tier
    )
    return replace(result, outcome=outcome, tier=tier)


def check_packet(
    results: list[DocumentVerification], force: bool = False
) -> list[DocumentVerification]:
    """Run the issuer check across a prepared packet."""
    return [check(item, force=force) for item in results]
