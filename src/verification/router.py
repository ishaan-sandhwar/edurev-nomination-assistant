"""Route one extracted credential to the way its issuer can actually be asked.

Module 1 (extraction) hands this module a flat reading - issuer, candidate name,
identifier, issue date, and whatever the QR code pointed at. This module decides
*how* that issuer can be checked and carries the check out. Issuers differ in kind,
not in degree, and one code path pretending otherwise is how a system ends up
reporting "verified" for an issuer it never contacted:

    A  public URL      the identifier goes in the address and the page is the record
    B  REST API        an authenticated call returns the record as JSON
    C  shared          the issuer will not answer a machine; the holder shares the
                       record and the issuer emails a one-time link to this inbox
    D  web automation  the issuer publishes a form and nothing else

Four properties hold across every handler.

**Nothing here decides whether a document is genuine** (design rules §2, rule 2).
A handler reports what the issuer's own system said, or that it could not be
asked. ``CheckOutcome`` carries no value meaning "false", and none is added: the
strongest negative in the vocabulary is NO_RECORD, which is a statement about a
lookup and has three innocent readings printed alongside it.

**Only addresses this system built, or the issuer printed, are fetched.** A URL is
checked against ``issuers.is_registered_domain`` before the request and again on
whatever the redirect chain lands on. Server-side request forgery is removed as a
category rather than defended against case by case (§5).

**A reply is not an answer.** Most verification sites serve "no such certificate"
with a 200, so a status code alone is never read as confirmation. Handler A reads
the page and looks for the holder's name; a page it cannot interpret is ANSWERED
and goes to a person with the link.

**Every outbound step is off unless switched on.** Like ``live.py``, the network
and mailbox handlers are gated by environment variables, so the system runs end to
end with no outbound traffic at all.

Handlers take their transport as an argument - an HTTP session, an IMAP factory -
so the tests exercise the parsing and the routing without a socket.
"""

from __future__ import annotations

import contextlib
import email
import imaplib
import logging
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from email.message import Message
from enum import Enum
from typing import Any, Protocol

from src.committee import names
from src.extraction.schema import Extraction
from src.verification.issuers import (
    Issuer,
    VerifyMode,
    any_registered_issuer,
    domain_of,
    find,
    is_registered_domain,
)
from src.verification.network import BLOCKED_MESSAGE, NetworkResigned, retried
from src.verification.redirects import follow_on_issuer_domains
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    LinkOrigin,
    VerificationTier,
)

logger = logging.getLogger(__name__)

# Gates, both off by default. The first covers anything that opens a socket to an
# issuer; the second covers the mailbox, which is a separate credential and a
# separate decision.
LIVE_CHECK_ENV = "VERIFICATION_LIVE_CHECK"
MAILBOX_ENV = "VERIFICATION_MAILBOX_CHECK"

HTTP_TIMEOUT_SECONDS = 8.0
MAX_REDIRECTS = 3

# Only a denial is legible from the status line alone. Everything else that
# arrives is read, or handed to a person (see ``live.py`` for the incident that
# established this).
DENIES = frozenset({404, 410})


def _enabled(variable: str) -> bool:
    """True when an environment gate is explicitly switched on."""
    return os.environ.get(variable, "").strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# What travels between the modules
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractedCredential:
    """Module 1's reading of one certificate, as this module needs it.

    Every field is optional because extraction is a cascade and a scan can fail
    to yield any one of them. A handler that needs a field it did not get reports
    NOT_ATTEMPTED naming the field, rather than sending a request built around an
    empty string.
    """

    issuer_name: str = ""
    candidate_name: str = ""
    certificate_id: str = ""
    issue_date: str = ""
    # Whatever the QR code on the page decoded to. Document-supplied, so it is
    # only ever used after ``is_registered_domain`` accepts it.
    qr_url: str = ""

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> ExtractedCredential:
        """Build from the extraction module's JSON, ignoring anything unknown.

        Closed by construction like the extraction schema: an upstream change
        cannot introduce a field the handlers below did not expect.
        """
        known = {"issuer_name", "candidate_name", "certificate_id", "issue_date", "qr_url"}
        return cls(**{
            key: str(value).strip()
            for key, value in (payload or {}).items()
            if key in known and value is not None
        })


class Route(str, Enum):
    """How this issuer can be asked, which is a property of the issuer."""

    PUBLIC_URL = "public_url"  # Handler A
    REST_API = "rest_api"  # Handler B
    SHARED_CREDENTIAL = "shared_credential"  # Handler C
    WEB_AUTOMATION = "web_automation"  # Handler D
    # No route: the issuer is not registered, or publishes nothing to ask.
    NONE = "none"


class Secret(str):
    """A string that does not print itself.

    The one-time password Oracle mails alongside a shared credential is the kind
    of value that ends up in a log because something formatted a dataclass. This
    subclasses ``str`` so callers use it normally, and overrides both reprs so a
    traceback, a log line or an f-string of the containing object shows a mask.
    """

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return "'[redacted]'"

    def __str__(self) -> str:
        return "[redacted]"

    def reveal(self) -> str:
        """The actual value, named so that every use of it is greppable."""
        return str.__str__(self)


@dataclass(frozen=True)
class RouteResult:
    """What one handler found, and how far it got.

    ``outcome`` is about the lookup and never about the document. ``detail`` is
    the sentence a reviewer reads, and ``evidence`` carries whatever the handler
    can show for it - a link to open, a matched name, the issuer's own JSON.
    """

    route: Route
    outcome: CheckOutcome
    issuer_key: str = ""
    issuer_name: str = ""
    url: str = ""
    detail: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def needs_a_person(self) -> bool:
        """True where a reviewer still has to open the link themselves."""
        return self.outcome is not CheckOutcome.CONFIRMED

    def to_json(self) -> dict[str, Any]:
        """The shape the reviewer portal renders. Secrets are never serialised."""
        return {
            "route": self.route.value,
            "outcome": self.outcome.value,
            "issuer_key": self.issuer_key,
            "issuer_name": self.issuer_name,
            "url": self.url,
            "detail": self.detail or self.outcome.message,
            "needs_a_person": self.needs_a_person,
            "evidence": {
                key: ("[redacted]" if isinstance(value, Secret) else value)
                for key, value in self.evidence.items()
            },
        }


# ---------------------------------------------------------------------------
# The routing table
#
# Keyed on ``issuers.py`` keys rather than on printed names, so "AWS Training and
# Certification" and "Amazon Web Services" resolve through one registry and reach
# one route. An issuer absent from this table falls back to its ``VerifyMode``:
# a direct URL is scrapeable, a search form needs a browser.
# ---------------------------------------------------------------------------

ROUTES: dict[str, Route] = {
    "coursera": Route.PUBLIC_URL,
    "udemy": Route.PUBLIC_URL,
    "hackerrank": Route.PUBLIC_URL,
    "doi": Route.PUBLIC_URL,
    # Credly and Accredible publish the badge itself at a per-record address, and
    # that page carries the holder's name - so they are read, not stubbed. They
    # were briefly routed to the REST handler here, which was a downgrade: it
    # traded a check that works for one that needs a partner token nobody has.
    "credly": Route.PUBLIC_URL,
    "accredible": Route.PUBLIC_URL,
    # AWS, Microsoft and Cisco issue *through* Credly. Where the student has the
    # badge identifier, the Credly entry above is the stronger check and the
    # extraction reaches it by issuer name. Their own sites publish only a form,
    # which is Handler D's job.
    "aws": Route.WEB_AUTOMATION,
    "cisco": Route.WEB_AUTOMATION,
    # Oracle will not answer a machine about a credential. CertView lets the
    # holder share it, and the sharing mail is what this system reads.
    "oracle": Route.SHARED_CREDENTIAL,
    # Government registers: a form, a session, and nothing to build an address
    # from.
    "ip_india": Route.WEB_AUTOMATION,
    "income_tax_80g": Route.WEB_AUTOMATION,
    "nptel": Route.WEB_AUTOMATION,
    "swayam": Route.WEB_AUTOMATION,
}


# ---------------------------------------------------------------------------
# Handler A - public URL
# ---------------------------------------------------------------------------


class HttpResponse(Protocol):
    """The part of a ``requests`` response these handlers use."""

    status_code: int
    text: str
    url: str


class HttpSession(Protocol):
    """The part of ``requests.Session`` these handlers use."""

    def get(self, url: str, **kwargs: Any) -> HttpResponse: ...


def _visible_text(html: str) -> str:
    """The words a person would see on the page, with markup and scripts gone.

    BeautifulSoup rather than a regex because the name is being looked for in
    rendered text: "Ishaan<span> </span>Sandhwar" is one name to a reader and two
    tokens to anything working on the raw source.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return " ".join(soup.get_text(separator=" ").split())


def _page_names_the_holder(page_text: str, candidate_name: str) -> bool:
    """True when the page carries the holder's name, however it is written.

    Comparison goes through ``names.normalise`` for the reason the packet
    cross-match does: a page printing "ISHAAN SANDHWAR" and a form holding
    "Ishaan Sandhwar" are the same person, and a check that misses that is a
    check that reports every real certificate as unconfirmed.
    """
    wanted = names.normalise(candidate_name)
    if not wanted:
        return False
    haystack = names.normalise(page_text)
    tokens = wanted.split()
    # Every token present, in order, as whole words. Order matters: a page
    # listing many people should not confirm a name assembled from two of them.
    pattern = r"\b" + r"\W+".join(re.escape(token) for token in tokens) + r"\b"
    if re.search(pattern, haystack):
        return True
    # Surname-first is ordinary on certificates and on issuer pages alike.
    reversed_pattern = r"\b" + r"\W+".join(re.escape(t) for t in reversed(tokens)) + r"\b"
    return bool(re.search(reversed_pattern, haystack))


def _address_names_the_holder(url: str, candidate_name: str) -> bool:
    """True when the address itself carries the holder's name.

    A page opened at such an address may be repeating what it was asked for - a
    search page printing "no results for Ishaan Sandhwar" carries the name exactly
    as a record does. Every address opened here comes from a document, so a name
    in the address is a name the document put there, and a page showing it back
    proves nothing about the issuer's records.
    """
    from urllib.parse import unquote_plus

    return _page_names_the_holder(unquote_plus(url or ""), candidate_name)


def reads_as_the_record(url: str, issuer: Issuer, candidate_name: str) -> str:
    """Why a page at this address may not confirm anything, or "" when it may.

    Two things stop a page carrying the holder's name from standing as the issuer's
    record, and both are facts about the address rather than about the page: the
    address has a shape the issuer uses for something other than one certificate,
    or it carries the holder's name for the page to repeat.
    """
    if not issuer.is_record_address(url):
        return (
            f"The address is on {issuer.name}'s website but is not shaped like one of "
            f"{issuer.name}'s certificate pages, so a name on it is not read as a record."
        )
    if _address_names_the_holder(url, candidate_name):
        return (
            "The address itself carries the holder's name, so the page could be "
            "repeating it back. A name on that page is not read as a record."
        )
    return ""


def handle_public_url(
    credential: ExtractedCredential,
    issuer: Issuer,
    session: HttpSession | None = None,
) -> RouteResult:
    """Handler A. Open the issuer's record page and look for the holder's name.

    The address is built from the registry, or taken from the QR code when the
    issuer printed one on the page - an address the issuer supplied beats one this
    system guessed. Either way it must sit on a registered domain before anything
    is fetched, and again after redirects.
    """
    result = _result_for(Route.PUBLIC_URL, issuer)

    if not credential.certificate_id and not credential.qr_url:
        return _with(
            result,
            CheckOutcome.NOT_ATTEMPTED,
            "No certificate ID was read from the document, so there is "
            "nothing to look up. The issuer's verification page is linked below.",
            url=issuer.url_for(""),
        )

    url = _address_for(credential, issuer)
    if not url and issuer.mode is VerifyMode.QR_ONLY and not credential.qr_url:
        return _with(
            result,
            CheckOutcome.NOT_ATTEMPTED,
            f"{issuer.name} publishes each certificate's page only at the address in "
            "its QR code, and no code was read from this file. Scanning the code on "
            "the certificate opens that page.",
        )
    if not url:
        return _with(
            result,
            CheckOutcome.NOT_ATTEMPTED,
            "The address on the document is not on a domain this issuer owns, so "
            "it was not opened. It is shown to the reviewer as printed.",
            evidence={"printed_url": credential.qr_url, "domain": domain_of(credential.qr_url)},
        )

    result = _with(result, CheckOutcome.NOT_ATTEMPTED, "", url=url)

    if not _enabled(LIVE_CHECK_ENV):
        return _with(
            result,
            CheckOutcome.NOT_ATTEMPTED,
            "Live checking is switched off. The link below opens the issuer's own "
            "record for this certificate ID.",
            url=url,
        )

    if session is None:  # pragma: no cover - exercised with an injected session
        import requests

        session = requests.Session()

    try:
        response, refused_hop = retried(
            lambda: follow_on_issuer_domains(
                lambda address: session.get(
                    address,
                    timeout=HTTP_TIMEOUT_SECONDS,
                    allow_redirects=False,
                    headers={"Accept": "text/html"},
                ),
                url,
                issuer,
            )
        )
    except NetworkResigned:
        return _with(result, CheckOutcome.UNREACHABLE, BLOCKED_MESSAGE, url=url)
    except Exception as error:  # noqa: BLE001 - every transport failure reads alike
        logger.warning("Issuer lookup failed for %s: %s", issuer.key, type(error).__name__)
        return _with(
            result,
            CheckOutcome.UNREACHABLE,
            "The issuer's site could not be reached. That is a fact about the "
            "network, not about the document.",
            url=url,
        )

    # Where the redirect chain ended is where the body actually came from.
    landed = refused_hop or getattr(response, "url", url) or url
    if refused_hop or not is_registered_domain(landed, issuer):
        return _with(
            result,
            CheckOutcome.UNREACHABLE,
            "The lookup was redirected off the issuer's own domains, so the reply "
            "was discarded and nothing was read from it.",
            url=url,
            evidence={"redirected_to": domain_of(landed)},
        )

    if response.status_code in DENIES:
        return _with(result, CheckOutcome.NO_RECORD, CheckOutcome.NO_RECORD.message, url=url)

    if response.status_code >= 400:
        return _with(
            result,
            CheckOutcome.UNREACHABLE,
            f"The issuer's site answered {response.status_code}. That is a fact "
            "about the server, not about the credential.",
            url=url,
        )

    page_text = _visible_text(response.text)
    # Both ends of the redirect chain: the address the document supplied, and the
    # one the page was actually served from.
    refusal = reads_as_the_record(url, issuer, credential.candidate_name) or reads_as_the_record(
        landed, issuer, credential.candidate_name
    )
    if refusal and _page_names_the_holder(page_text, credential.candidate_name):
        return _with(result, CheckOutcome.ANSWERED, refusal, url=url)
    if _page_names_the_holder(page_text, credential.candidate_name):
        return _with(
            result,
            CheckOutcome.CONFIRMED,
            "The issuer's page for this certificate ID carries the holder's name.",
            url=url,
            evidence={"matched_name": credential.candidate_name},
        )

    # The page replied and this system could not read a confirmation in it. Not a
    # denial: most issuers serve their "no such certificate" page with a 200, and
    # so do pages that render the name in JavaScript this fetch never executed.
    return _with(
        result,
        CheckOutcome.ANSWERED,
        CheckOutcome.ANSWERED.message,
        url=url,
        evidence={"name_sought": credential.candidate_name},
    )


def _address_for(credential: ExtractedCredential, issuer: Issuer) -> str:
    """The one address to open, and where it came from.

    Order of preference, and the reason for it: an address the issuer printed on
    the certificate beats one this system assembled from a template, because the
    issuer knows where its own record lives. For the thirteen registered issuers
    that publish only a search form, it is also the *only* per-record address
    that exists.

    A printed address on a domain the issuer does not own is not used at all -
    ``qr.py`` reports that mismatch to a reviewer; here it simply loses to the
    built address, or to nothing when there is no identifier to build one from.
    """
    printed = credential.qr_url.strip()
    if printed and is_registered_domain(printed, issuer):
        return printed
    if issuer.mode is VerifyMode.QR_ONLY:
        return ""  # nothing printed in text builds this issuer's address
    return issuer.url_for(credential.certificate_id) if credential.certificate_id else ""


# ---------------------------------------------------------------------------
# Handler C - closed system, shared by the holder
# ---------------------------------------------------------------------------

# Oracle's CertView mail. Matched on the sending domain rather than on a display
# name, which anything can set.
CERTVIEW_SENDER_DOMAINS: tuple[str, ...] = ("oracle.com", "mail.oracle.com")

# The password travels in the body as a labelled value. Deliberately narrow: a
# greedy pattern lifts half a sentence and puts it in front of a reviewer as a
# credential.
PASSWORD_PATTERN = re.compile(
    r"(?:password|pass\s?code|access\s+code)\s*(?:is|:|-)?\s*([A-Za-z0-9!@#$%^&*_+=-]{6,40})",
    re.IGNORECASE,
)
URL_PATTERN = re.compile(r"https?://[^\s<>\"')\]]+[^\s<>\"')\].,;:]", re.IGNORECASE)

MAILBOX_HOST_ENV = "CERTVIEW_IMAP_HOST"
MAILBOX_USER_ENV = "CERTVIEW_IMAP_USER"
MAILBOX_PASSWORD_ENV = "CERTVIEW_IMAP_PASSWORD"
MAILBOX_FOLDER_ENV = "CERTVIEW_IMAP_FOLDER"
SEARCH_WINDOW_DAYS = 30


class Mailbox(Protocol):
    """The part of ``imaplib.IMAP4_SSL`` this handler uses."""

    def login(self, user: str, password: str) -> Any: ...
    def select(self, mailbox: str, readonly: bool = ...) -> Any: ...
    def search(self, charset: Any, *criteria: str) -> tuple[str, list[bytes]]: ...
    def fetch(self, message_id: bytes, parts: str) -> tuple[str, list[Any]]: ...
    def close(self) -> Any: ...
    def logout(self) -> Any: ...


def _body_text(message: Message) -> str:
    """Every readable part of one mail, plain text preferred, HTML stripped.

    Both are read because CertView's mail is multipart and the link is not always
    in the part a naive reader picks first. Attachments are skipped: nothing this
    handler needs arrives as one, and opening them would widen the surface for no
    gain.
    """
    chunks: list[str] = []
    for part in message.walk() if message.is_multipart() else [message]:
        if part.get_content_maintype() == "multipart":
            continue
        if part.get_filename():
            continue
        content_type = part.get_content_type()
        if content_type not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        charset = part.get_content_charset() or "utf-8"
        text = payload.decode(charset, errors="replace")
        chunks.append(_visible_text(text) if content_type == "text/html" else text)
    return "\n".join(chunks)


def _sender_domain(message: Message) -> str:
    """The domain a mail came from, lowercased, or empty if unparseable."""
    _, address = email.utils.parseaddr(message.get("From", ""))
    return address.rsplit("@", 1)[-1].lower() if "@" in address else ""


def _links_on(text: str, issuer: Issuer) -> list[str]:
    """Addresses in the mail that sit on the issuer's own domains.

    A mail is untrusted input like any other document. Every link is filtered
    through the same allowlist the fetchers use, so a forwarded or spoofed mail
    cannot put an arbitrary address in front of a reviewer as the issuer's.
    """
    return [url for url in URL_PATTERN.findall(text) if is_registered_domain(url, issuer)]


def parse_certview_mail(
    raw_message: bytes,
    credential: ExtractedCredential,
    issuer: Issuer,
) -> dict[str, Any] | None:
    """Read one CertView mail, or None when it is not about this credential.

    Returns the link, the one-time password as a ``Secret``, and what tied the
    mail to this document. Nothing is concluded here - a link and a password are
    what a reviewer needs to open the issuer's own record and read it themselves.
    """
    message = email.message_from_bytes(raw_message)
    domain = _sender_domain(message)
    known_sender = any(
        domain == known or domain.endswith(f".{known}") for known in CERTVIEW_SENDER_DOMAINS
    )
    if not known_sender:
        return None

    text = _body_text(message)
    if not text:
        return None

    # Tie the mail to this document before reading anything out of it. A mailbox
    # holding thirty shared credentials must not answer about the wrong one.
    matched_on = ""
    if credential.certificate_id and credential.certificate_id.lower() in text.lower():
        matched_on = "certificate ID"
    elif credential.candidate_name and _page_names_the_holder(text, credential.candidate_name):
        matched_on = "holder name"
    if not matched_on:
        return None

    links = _links_on(text, issuer)
    if not links:
        return None

    password = PASSWORD_PATTERN.search(text)
    return {
        "url": links[0],
        "password": Secret(password.group(1)) if password else None,
        "matched_on": matched_on,
        "received_at": message.get("Date", ""),
        "subject": message.get("Subject", ""),
    }


def handle_shared_credential(
    credential: ExtractedCredential,
    issuer: Issuer,
    connect: Callable[[], Mailbox] | None = None,
) -> RouteResult:
    """Handler C. Read the issuer's sharing mail out of this system's own inbox.

    Oracle publishes no lookup a machine may use. What it does publish is
    CertView, where the holder shares their record and Oracle mails a one-time
    link and password to the address the holder nominated. That mail is the only
    channel, so this handler reads it - from an inbox this system owns, with
    credentials that live in the environment and are never stored.

    The mailbox is opened read-only. Nothing is marked seen, moved or deleted: a
    verification step that mutates an inbox is one that cannot be run twice, and
    the mail is the institution's record of the share, not this system's scratch
    space.
    """
    result = _result_for(Route.SHARED_CREDENTIAL, issuer)
    waiting = (
        "Oracle publishes no lookup this system may use. Ask the student to share "
        "the credential from Oracle CertView to this system's address; the sharing "
        "mail carries a link and a one-time password, and it is read automatically "
        "when it arrives."
    )

    if not _enabled(MAILBOX_ENV):
        return _with(result, CheckOutcome.NOT_ATTEMPTED, waiting, url=issuer.url_for(""))

    host = os.environ.get(MAILBOX_HOST_ENV, "").strip()
    user = os.environ.get(MAILBOX_USER_ENV, "").strip()
    secret = os.environ.get(MAILBOX_PASSWORD_ENV, "")
    if not (host and user and secret):
        logger.warning("Mailbox check is on but %s/%s/%s are not all set",
                       MAILBOX_HOST_ENV, MAILBOX_USER_ENV, MAILBOX_PASSWORD_ENV)
        return _with(result, CheckOutcome.NOT_ATTEMPTED, waiting, url=issuer.url_for(""))

    if connect is None:  # pragma: no cover - exercised with an injected mailbox
        def connect() -> Mailbox:
            return imaplib.IMAP4_SSL(host)

    folder = os.environ.get(MAILBOX_FOLDER_ENV, "INBOX")
    mailbox: Mailbox | None = None
    try:
        mailbox = connect()
        mailbox.login(user, secret)
        mailbox.select(folder, readonly=True)
        found = _search_mailbox(mailbox, credential, issuer)
    except Exception as error:  # noqa: BLE001 - one message for every failure
        logger.warning("Mailbox lookup failed: %s", type(error).__name__)
        return _with(
            result,
            CheckOutcome.UNREACHABLE,
            "The mailbox could not be read. That is a fact about this system's "
            "own inbox and says nothing about the document.",
            url=issuer.url_for(""),
        )
    finally:
        _close_quietly(mailbox)

    if found is None:
        return _with(result, CheckOutcome.NOT_ATTEMPTED, waiting, url=issuer.url_for(""))

    return _with(
        result,
        # The issuer sent a record for this credential to an address the holder
        # nominated. What the record says is on the page, and a person opens it -
        # this handler has not read the credential itself.
        CheckOutcome.ANSWERED,
        "Oracle has shared this credential with this system. Open the link below "
        "and enter the one-time password to read Oracle's own record.",
        url=found["url"],
        evidence={
            "password": found["password"],
            "matched_on": found["matched_on"],
            "received_at": found["received_at"],
        },
    )


def _search_mailbox(
    mailbox: Mailbox,
    credential: ExtractedCredential,
    issuer: Issuer,
) -> dict[str, Any] | None:
    """Newest first, the first mail that is about this credential.

    Scoped by sender and by date. An unbounded search over a long-lived inbox
    gets slower every term, and a mail older than the window cannot be about a
    share the student has just been asked to make.
    """
    since = (date.today() - timedelta(days=SEARCH_WINDOW_DAYS)).strftime("%d-%b-%Y")
    status, data = mailbox.search(None, "FROM", "oracle.com", "SINCE", since)
    if status != "OK" or not data or not data[0]:
        return None

    for message_id in reversed(data[0].split()):
        status, payload = mailbox.fetch(message_id, "(RFC822)")
        if status != "OK" or not payload:
            continue
        raw = _raw_of(payload)
        if raw is None:
            continue
        parsed = parse_certview_mail(raw, credential, issuer)
        if parsed:
            return parsed
    return None


def _raw_of(payload: Iterable[Any]) -> bytes | None:
    """The message bytes out of imaplib's nested fetch reply."""
    for part in payload:
        if isinstance(part, tuple) and len(part) > 1 and isinstance(part[1], bytes):
            return part[1]
        if isinstance(part, bytes) and part.startswith(b"From"):
            return part
    return None


def _close_quietly(mailbox: Mailbox | None) -> None:
    """Close and log out, swallowing the failures that only matter to the server."""
    if mailbox is None:
        return
    for step in (mailbox.close, mailbox.logout):
        # A failed close or logout changes nothing this handler cares about: the
        # read already happened and the connection dies with the process.
        with contextlib.suppress(Exception):
            step()


# ---------------------------------------------------------------------------
# Handlers B and D - structure in place, transport not written
#
# Both are stubs and both say so in their result rather than raising. A handler
# that raises takes a packet down; a handler that reports NOT_ATTEMPTED leaves the
# reviewer with the issuer's link, which is what they had before this system
# existed and is never worse than nothing.
# ---------------------------------------------------------------------------


def handle_rest_api(
    credential: ExtractedCredential,
    issuer: Issuer,
    client: Any = None,
) -> RouteResult:
    """Handler B. Ask a badge platform's API about this identifier.

    To fill in: an authenticated GET on the issuer's badge endpoint with the key
    from the environment, then read ``state``/``revoked_at`` and the recipient
    name out of the JSON. Two things to keep when it is written - the key never
    reaches a log or a payload, and a 200 carrying ``{"data": []}`` is NO_RECORD
    rather than CONFIRMED.
    """
    return _with(
        _result_for(Route.REST_API, issuer),
        CheckOutcome.NOT_ATTEMPTED,
        "This issuer answers over an authenticated API, which this build does not "
        "call yet. The link below is the issuer's own page for this credential.",
        url=issuer.url_for(credential.certificate_id),
    )


def handle_web_automation(
    credential: ExtractedCredential,
    issuer: Issuer,
    check: Callable[..., tuple[CheckOutcome, str]] | None = None,
) -> RouteResult:
    """Handler D. Drive the issuer's search form in a real browser.

    Twelve registered issuers publish a form and nothing else. This is the only
    automatic route that reaches them, and ``browser.py`` holds the recipe per
    issuer and every guard around it - one headless page that can talk to nobody
    but the issuer, a cache, and failure paths that all end in UNREACHABLE or
    ANSWERED so a stale selector can never report a real credential as absent.

    With the browser gate off - which is the default - this reports what it always
    reported: here is the form, here is what to type.
    """
    result = _result_for(Route.WEB_AUTOMATION, issuer)
    url = issuer.url_for(credential.certificate_id)

    if check is None:
        from src.verification.browser import check_form as check

    outcome, detail = check(
        issuer,
        credential.certificate_id,
        credential.candidate_name,
        _page_names_the_holder,
    )

    if outcome is CheckOutcome.NOT_ATTEMPTED:
        return _with(
            result,
            CheckOutcome.NOT_ATTEMPTED,
            detail
            or (
                "This issuer publishes a search form and no address that can be "
                "built. A reviewer opens the form below and types the certificate ID."
            ),
            url=url,
            evidence={"identifier_to_type": credential.certificate_id},
        )

    return _with(
        result,
        outcome,
        detail,
        url=url,
        evidence={"identifier_to_type": credential.certificate_id},
    )


# ---------------------------------------------------------------------------
# The router
# ---------------------------------------------------------------------------


class VerificationRouter:
    """Send one extracted credential to the handler its issuer can answer through.

    Handlers are held in a dict rather than in a chain of ifs so that adding an
    issuer is an entry in ``ROUTES`` and adding a *kind* of issuer is one entry
    here. Transports are injected at construction, which is what lets the whole
    thing be tested without a socket or a mailbox.
    """

    def __init__(
        self,
        session: HttpSession | None = None,
        connect: Callable[[], Mailbox] | None = None,
        api_client: Any = None,
        browser: Any = None,
    ) -> None:
        self._session = session
        self._connect = connect
        self._api_client = api_client
        self._browser = browser

    # -- routing -----------------------------------------------------------

    @staticmethod
    def route_for(issuer: Issuer | None) -> Route:
        """Which handler an issuer belongs to.

        The table first, then the issuer's own mode: a direct URL can be opened
        and read, a search form needs a browser. An unregistered issuer has no
        route at all, which is reported rather than guessed at.
        """
        if issuer is None:
            return Route.NONE
        if issuer.key in ROUTES:
            return ROUTES[issuer.key]
        if issuer.mode is VerifyMode.QR_ONLY:
            # The QR code's address is read like any public record page. With no
            # code there is no address, and the handler says so instead of guessing.
            return Route.PUBLIC_URL
        return Route.PUBLIC_URL if issuer.is_fetchable else Route.WEB_AUTOMATION

    @staticmethod
    def resolve_issuer(credential: ExtractedCredential) -> Issuer | None:
        """The registry entry this reading refers to, by name and by printed link.

        Two readings, and the stronger one wins rather than the first one.

        The printed link is not only a fallback for a mangled issuer name. Several
        vendors issue their credentials *through* a badge platform and say so on
        the page: SAP, ISC2 and Google Cloud all carry ``credly.com`` or
        ``credential.net`` among their registered domains. Resolving such a
        certificate to the vendor sends it to a search form, when the badge link
        printed on it leads to a per-record page that can simply be read.

        So a link belonging to a fetchable issuer beats a name that resolves to a
        form-only one. A name that is already fetchable keeps its place - nothing
        here overrides a good answer with another good answer.
        """
        named = find(credential.issuer_name)
        by_link = (
            any_registered_issuer(credential.qr_url) if credential.qr_url.strip() else None
        )
        stronger_by_link = (
            by_link is not None
            and by_link.is_fetchable
            and (named is None or not named.is_fetchable)
        )
        return by_link if stronger_by_link else (named or by_link)

    # -- dispatch ----------------------------------------------------------

    def verify(self, payload: dict[str, Any] | ExtractedCredential) -> RouteResult:
        """Route one extracted credential and carry out its check."""
        credential = (
            payload
            if isinstance(payload, ExtractedCredential)
            else ExtractedCredential.from_json(payload)
        )
        issuer = self.resolve_issuer(credential)
        route = self.route_for(issuer)

        if issuer is None or route is Route.NONE:
            return RouteResult(
                route=Route.NONE,
                outcome=CheckOutcome.NOT_ATTEMPTED,
                issuer_name=credential.issuer_name,
                detail=(
                    "This issuer is not in the register, so no verification route "
                    "is known for it. The document is read on its own terms and "
                    "checked against the rest of the packet."
                ),
            )

        if route is Route.PUBLIC_URL:
            return handle_public_url(credential, issuer, self._session)
        if route is Route.SHARED_CREDENTIAL:
            return handle_shared_credential(credential, issuer, self._connect)
        if route is Route.REST_API:
            return handle_rest_api(credential, issuer, self._api_client)
        return handle_web_automation(credential, issuer, self._browser)


# ---------------------------------------------------------------------------
# The seam into the rest of the system
#
# ``verify.py`` decides offline what can be checked and where. ``live.py`` asks
# the six issuers that publish a per-record address, reads the status line, and
# caches the answer. This function runs after both and does the two things
# neither can:
#
#   * reads the page ``live.py`` deliberately does not read, so an ANSWERED can
#     become a CONFIRMED when the issuer's own page carries the holder's name;
#   * takes the routes that are not a fetch at all - Oracle's shared credential
#     arriving by mail - which no amount of fetching would ever reach.
#
# Additive by construction. A document ``live.py`` already CONFIRMED or denied is
# returned untouched, so nothing this adds can weaken an answer already given.
# ---------------------------------------------------------------------------


def credential_from(
    verification: DocumentVerification, extraction: Extraction
) -> ExtractedCredential:
    """The router's flat input, assembled from what the earlier stages produced.

    The holder name comes off the page rather than from anything the student
    typed. That is the whole basis of Handler A's check: a page carrying the name
    printed on the document is the issuer agreeing with the document.
    """
    return ExtractedCredential(
        issuer_name=verification.issuer_name,
        candidate_name=extraction.value("holder_name") or "",
        certificate_id=verification.identifier,
        issue_date=extraction.value("issue_date") or "",
        # The link printed on the page - by QR or in text - but only once
        # `verify.py` has established it sits on the issuer's own domain. The
        # handler checks it again before fetching; passing an unrecognised domain
        # this far would mean the check was the only thing standing between a
        # document and an arbitrary address.
        #
        # An address that arrived whole first - the QR code's, a link printed on the
        # page, or one the student gave - because `verify.py` chose it over a built
        # one. It used to be dropped here: this read only the text layer's link, so a
        # certificate whose address exists only in its code - every scan, and every
        # Unstop and Examly certificate - reached the handler with no address at all.
        qr_url=(
            verification.link.url
            if verification.link is not None and verification.link.is_given_whole
            else verification.printed_link
            if verification.printed_link_origin is LinkOrigin.ISSUER_DOMAIN
            else ""
        ),
    )


def check_document(
    verification: DocumentVerification,
    extraction: Extraction,
    session: HttpSession | None = None,
    connect: Callable[[], Mailbox] | None = None,
) -> DocumentVerification:
    """Finish the check ``live.py`` started, by whichever route this issuer allows.

    Returns the verification unchanged wherever there is nothing to add, so a
    caller runs this over a whole packet without deciding which documents qualify.
    """
    # An identifier nobody trusts is not looked up - by a machine or by a person -
    # until the characters have been confirmed against the page. ``verify.py``
    # already decided that; this follows it rather than second-guessing it.
    if not verification.identifier_confirmed:
        return verification

    # Already settled by the status line. Nothing here overturns a denial, and a
    # confirmation needs no second opinion.
    if verification.outcome in (CheckOutcome.CONFIRMED, CheckOutcome.NO_RECORD):
        return verification

    # Already opened in a browser, which read the page this fetch would read - after
    # its script had run - and kept a picture of it (src/verification/capture.py).
    # A plain fetch adds a second request to the issuer and nothing else, except the
    # chance of a note saying the page could not be read beside a picture of it.
    if verification.capture is not None:
        return verification

    credential = credential_from(verification, extraction)
    issuer = VerificationRouter.resolve_issuer(credential)
    route = VerificationRouter.route_for(issuer)
    if issuer is None or route is Route.NONE:
        return verification

    if route is Route.PUBLIC_URL:
        result = handle_public_url(credential, issuer, session)
    elif route is Route.SHARED_CREDENTIAL:
        result = handle_shared_credential(credential, issuer, connect)
    elif route is Route.WEB_AUTOMATION:
        result = handle_web_automation(credential, issuer)
    else:
        # Handler B has no transport. Its stub carries a link the reviewer already
        # has from ``verify.py``, so adding it would only repeat the panel.
        return verification

    if result.outcome is CheckOutcome.NOT_ATTEMPTED:
        return verification

    # A confirmed lookup is the one thing that raises a tier, exactly as it does
    # in `live.py`. Without this the panel contradicts itself: the badge still
    # reads "checkable - nobody has opened it yet" above a note saying the
    # issuer's own page carries the holder's name. Nothing here ever lowers a
    # tier, and ISSUER_CONFIRMED still means "the issuer returned this record",
    # never "this document is genuine" (design rules §2, rule 2).
    tier = (
        VerificationTier.ISSUER_CONFIRMED
        if result.outcome is CheckOutcome.CONFIRMED
        else verification.tier
    )
    return replace(
        verification,
        outcome=result.outcome,
        tier=tier,
        notes=verification.notes + (result.detail,),
    )


def check_packet(
    verifications: list[DocumentVerification],
    extractions: dict[str, Extraction],
    session: HttpSession | None = None,
    connect: Callable[[], Mailbox] | None = None,
) -> list[DocumentVerification]:
    """Run the routed check across a prepared packet, keyed by document id."""
    return [
        check_document(item, extractions[item.document_id], session, connect)
        if item.document_id in extractions
        else item
        for item in verifications
    ]


# ---------------------------------------------------------------------------
# Small shared builders, kept last because they carry no argument of their own
# ---------------------------------------------------------------------------


def _result_for(route: Route, issuer: Issuer) -> RouteResult:
    """An empty result already carrying who it is about."""
    return RouteResult(
        route=route,
        outcome=CheckOutcome.NOT_ATTEMPTED,
        issuer_key=issuer.key,
        issuer_name=issuer.name,
    )


def _with(
    result: RouteResult,
    outcome: CheckOutcome,
    detail: str,
    url: str = "",
    evidence: dict[str, Any] | None = None,
) -> RouteResult:
    """The same result with an outcome on it. Frozen in, frozen out."""
    return RouteResult(
        route=result.route,
        outcome=outcome,
        issuer_key=result.issuer_key,
        issuer_name=result.issuer_name,
        url=url or result.url,
        detail=detail,
        evidence={**result.evidence, **(evidence or {})},
    )
