"""Certificates that carry their issuer's signature inside the QR code.

Most issuers are checked by asking them: a page per credential, a search form, a
mail. Some sign the record instead and print it on the certificate. Infosys
Springboard does this. Its QR code holds a W3C Verifiable Credential signed with
Ed25519Signature2018, and its own page at verify.onwingspan.com checks that
signature in the browser against a key it publishes. No server is asked - which
is why an ordinary phone scanner shows nothing readable and only that page can
read the code.

The record arrives in one of two wrappings, and which one is not a detail worth
guessing at: the signed sample the issuer ships inside its own verification page
is a ZIP holding ``certificate.json``, and the certificate a student actually
downloads carries the JSON bare. This module was written against the sample and
met the real thing afterwards; both are read, and the wrapping changes nothing
about the check.

So this module makes the check the issuer's own page makes, offline:

1. the QR code's raw bytes are read (``src/extraction/qr.py``),
2. the credential is taken out of the ZIP, or read as it stands,
3. the credential and its proof are canonicalised (URDNA2015) and the detached
   JWS is checked against the key the issuer publishes,
4. the name the record was signed for is compared with the name printed on the page.

A signature that checks is the strongest thing any stage in this package can
say: not "the issuer's page answered" but "the issuer signed exactly this
record". It is still a statement about a record, never about a person
(design rules §2, rule 2). A signature that does not check is not reported as a
finding either: keys get replaced and vocabularies move, so it sends a person to
the issuer's page and says nothing more.

Three decisions carry the safety of it.

**The key is pinned, never taken from the credential.** A credential names its
own verification method, and a record signed by anyone can name a key its author
holds. The keys below were read off the issuer's own verification page, and they
are the only ones that count. The issuer is identified by which key the
signature checks against - never by the organisation name read off the page, so
an Infosys offer letter is never mistaken for a Springboard certificate.

**No vocabulary is fetched.** JSON-LD resolves its terms through context
documents named by URL. Fetching them would let a credential choose what its own
words mean, and would make a certificate upload open sockets. The contexts this
check accepts are vendored beside this module; a credential naming any other is
not checked.

**Only signed values are read.** JSON-LD drops every term its context does not
define before canonicalising, so a field can be added to a signed credential
without disturbing the signature. A name is taken only when it appears as a
literal in the canonical form the signature covers.

Proven on 2026-09-17 against the signed sample shipped in the verification page
itself: it checks under the published key, and changing one date stops it
checking. ``scripts/check_signed_qr_vector.py`` repeats that against the live
page, which is also where a rotated key would show up first.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import logging
import os
import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import Enum
from functools import cache
from pathlib import Path
from typing import Any

from src.committee import names
from src.extraction.schema import Extraction
from src.verification.issuers import domain_of
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    IssuerLink,
    LinkOrigin,
    VerificationTier,
)

logger = logging.getLogger(__name__)

# On unless switched off. Unlike the other verification gates this one opens no
# socket and sends nothing anywhere, so there is nothing to protect by default.
SIGNED_QR_ENV = "VERIFICATION_SIGNED_QR_CHECK"
SWITCHED_OFF = frozenset({"0", "false", "no", "off"})

# A certificate's record is a few hundred bytes. The ceiling keeps a crafted ZIP
# from inflating into something the canonicaliser then has to walk.
MAX_CREDENTIAL_BYTES = 64_000
CREDENTIAL_FILENAME = "certificate.json"
ZIP_MAGIC = b"PK\x03\x04"

PROOF_PURPOSE = "assertionMethod"
# The two JWS suites Sunbird RC and DIVOC issue, and the only header each writes:
# detached, unencoded content (RFC 7797) - EdDSA for Ed25519, RSASSA-PSS with
# SHA-256 for RSA. Infosys Springboard signs with the first.
SIGNATURE_HEADERS: dict[str, dict[str, Any]] = {
    "Ed25519Signature2018": {"alg": "EdDSA", "b64": False, "crit": ["b64"]},
    "RsaSignature2018": {"alg": "PS256", "b64": False, "crit": ["b64"]},
}

BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

CONTEXT_DIRECTORY = Path(__file__).parent / "contexts"
PINNED_CONTEXTS: dict[str, str] = {
    "https://www.w3.org/2018/credentials/v1": "credentials-v1.json",
    "https://verify.onwingspan.com/certificate-context.json": "onwingspan-certificate-context.json",
}

# Where a Sunbird credential's subject names its holder and its course, in the
# forms its templates use. Read in order, and only values the signature covers.
HOLDER_FIELDS: tuple[str, ...] = ("name", "issuedTo", "recipientName", "holderName", "studentName")
COURSE_FIELDS: tuple[str, ...] = ("course", "certificate", "event", "trainedOn", "courseName")

# One string literal in canonical N-Quads, and the escapes pyld writes into one.
NQUADS_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')
NQUADS_ESCAPES: dict[str, str] = {"t": "\t", "n": "\n", "r": "\r"}


@dataclass(frozen=True)
class SigningIssuer:
    """An issuer that signs records into its certificates, and the key it publishes."""

    key: str
    name: str
    verify_url: str
    key_source: str
    # The context that marks a credential as written in this issuer's format, so a
    # record whose signature does not check can still be named as that format.
    context_marker: str
    # The domains this issuer verifies on, in the form ``Issuer.domains`` uses.
    # Held here because a signing issuer is deliberately absent from the registry
    # in ``issuers.py``, and without it the address the issuer prints on its own
    # certificate classifies as unrecognised - see ``_printed_link_origin``.
    domains: tuple[str, ...] = ()
    # The published key, in whichever form the issuer publishes it: a raw Ed25519
    # key in base58, or a PEM public key (Ed25519 or RSA).
    public_key_base58: str = ""
    public_key_pem: str = ""


INFOSYS_SPRINGBOARD = SigningIssuer(
    key="infosys_springboard",
    name="Infosys Springboard",
    verify_url="https://verify.onwingspan.com",
    public_key_base58="DaipNW4xaH2bh1XGNNdqjnSYyru3hLnUgTBSfSvmZ2hi",
    key_source="published in the verify.onwingspan.com page bundle, read 2026-09-17",
    context_marker="https://verify.onwingspan.com/certificate-context.json",
    domains=("onwingspan.com",),
)

SIGNING_ISSUERS: tuple[SigningIssuer, ...] = (INFOSYS_SPRINGBOARD,)


class SignatureOutcome(str, Enum):
    """What checking one signed record came to."""

    CHECKS = "checks"
    DOES_NOT_CHECK = "does_not_check"
    # A suite, header or vocabulary this system does not hold. Not a failure of
    # the record: a check this system is not equipped to make.
    CANNOT_CHECK = "cannot_check"


@dataclass(frozen=True)
class SignedRecord:
    """One credential lifted from a QR code, and what its signature came to."""

    outcome: SignatureOutcome
    issuer: SigningIssuer | None = None
    holder_name: str = ""
    course: str = ""
    issued_on: str = ""
    reason: str = ""
    suite: str = ""


def enabled() -> bool:
    """True unless the signed-QR check has been switched off."""
    return os.environ.get(SIGNED_QR_ENV, "1").strip().lower() not in SWITCHED_OFF


def base58_decode(text: str) -> bytes:
    """Bitcoin-alphabet base58 to bytes, keeping leading zero bytes."""
    number = 0
    for character in text:
        position = BASE58_ALPHABET.find(character)
        if position < 0:
            raise ValueError("not a base58 string")
        number = number * 58 + position
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return b"\x00" * (len(text) - len(text.lstrip("1"))) + body


def _base64url_decode(text: str) -> bytes:
    """Unpadded base64url to bytes."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------------------
# Unpacking
# ---------------------------------------------------------------------------


def credential_from_payload(payload: bytes) -> dict[str, Any] | None:
    """The signed record inside one QR payload, or None when it carries none.

    Sunbird zips ``certificate.json`` into the code; a bare JSON payload is
    accepted too. Anything else - an address, a phone scanner's idea of text,
    noise - is not a record, and is not reported as anything.
    """
    raw: bytes | None = None
    if payload.startswith(ZIP_MAGIC):
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                info = archive.getinfo(CREDENTIAL_FILENAME)
                if info.file_size > MAX_CREDENTIAL_BYTES:
                    return None
                raw = archive.read(info)
        except Exception:  # noqa: BLE001 - a malformed archive is not a finding
            return None
    elif payload.lstrip().startswith(b"{"):
        raw = payload

    if raw is None or len(raw) > MAX_CREDENTIAL_BYTES:
        return None
    try:
        credential = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(credential, dict) or not isinstance(credential.get("proof"), dict):
        return None
    return credential


# ---------------------------------------------------------------------------
# Canonicalising and checking
# ---------------------------------------------------------------------------


@cache
def _context_document(filename: str) -> dict[str, Any]:
    """One vendored context, read once."""
    return json.loads((CONTEXT_DIRECTORY / filename).read_text(encoding="utf-8"))


def _load_pinned_context(url: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Serve a vendored context, and refuse every other address rather than fetch it."""
    filename = PINNED_CONTEXTS.get(url)
    if filename is None:
        raise LookupError(f"context not pinned: {url}")
    return {
        "contextUrl": None,
        "documentUrl": url,
        "document": copy.deepcopy(_context_document(filename)),
    }


def _canonical(document: dict[str, Any]) -> str:
    """URDNA2015 canonical N-Quads, resolving pinned contexts only."""
    from pyld import jsonld

    return jsonld.normalize(
        document,
        {
            "algorithm": "URDNA2015",
            "format": "application/n-quads",
            "documentLoader": _load_pinned_context,
        },
    )


def _context_urls(credential: dict[str, Any]) -> list[str]:
    """The context addresses a credential names at its top level."""
    contexts = credential.get("@context")
    if isinstance(contexts, str):
        return [contexts]
    if isinstance(contexts, list):
        return [item for item in contexts if isinstance(item, str)]
    return []


def _issuer_by_format(
    credential: dict[str, Any], issuers: Sequence[SigningIssuer]
) -> SigningIssuer | None:
    """The issuer whose record format this credential is written in, if any."""
    named = set(_context_urls(credential))
    return next((issuer for issuer in issuers if issuer.context_marker in named), None)


def _printed_link_origin(
    current: LinkOrigin, printed_link: str, issuer: SigningIssuer
) -> LinkOrigin:
    """Re-read a printed address once the signing issuer behind it is known.

    ``classify_printed_link`` runs before any of this, and it can only ask the
    registry in ``issuers.py`` - which a signing issuer is deliberately absent
    from. So Infosys Springboard printing its own ``verify.onwingspan.com`` on its
    own certificate came back as an unrecognised domain, and the card said in one
    breath that the issuer had signed the record and that the address the issuer
    printed belonged to nobody it recognised.

    The domain was always registered to this issuer; only the fact was held in
    this module rather than that one. Matching is the registry's own dotted-suffix
    rule, so a sibling domain is not a subdomain, and the answer only ever moves
    towards ISSUER_DOMAIN: a malformed address stays malformed, an absent one
    absent, and nothing here downgrades a link the registry already recognised.
    """
    if current is not LinkOrigin.UNRECOGNISED_DOMAIN:
        return current
    host = domain_of(printed_link)
    if not host:
        return current
    on_issuer = any(host == domain or host.endswith(f".{domain}") for domain in issuer.domains)
    return LinkOrigin.ISSUER_DOMAIN if on_issuer else current


def _signed_literals(canonical_document: str) -> set[str]:
    """Every string value the canonical form - and so the signature - covers."""
    return {
        re.sub(r"\\(.)", lambda escape: NQUADS_ESCAPES.get(escape.group(1), escape.group(1)), raw)
        for raw in NQUADS_LITERAL.findall(canonical_document)
    }


def _signed_value(subject: object, fields: Sequence[str], signed: set[str]) -> str:
    """The first of these subject fields whose value the signature covers."""
    if not isinstance(subject, dict):
        return ""
    for field in fields:
        value = subject.get(field)
        if isinstance(value, dict):
            value = value.get("name")
        if isinstance(value, str) and value.strip() and value in signed:
            return value.strip()
    return ""


def _signature_checks(
    issuer: SigningIssuer, suite: str, signature: bytes, signing_input: bytes
) -> bool:
    """True when this issuer's published key checks the signature under this suite."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    keys: list[Any] = []
    try:
        if issuer.public_key_base58:
            keys.append(Ed25519PublicKey.from_public_bytes(base58_decode(issuer.public_key_base58)))
        if issuer.public_key_pem:
            keys.append(serialization.load_pem_public_key(issuer.public_key_pem.encode("ascii")))
    except (ValueError, TypeError):
        logger.warning("The published key for %s could not be loaded", issuer.key)
        return False

    for key in keys:
        try:
            if suite == "Ed25519Signature2018" and isinstance(key, Ed25519PublicKey):
                key.verify(signature, signing_input)
                return True
            if suite == "RsaSignature2018" and isinstance(key, rsa.RSAPublicKey):
                key.verify(
                    signature,
                    signing_input,
                    padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.AUTO),
                    hashes.SHA256(),
                )
                return True
        except (InvalidSignature, ValueError):
            continue
    return False


def check_signature(
    credential: dict[str, Any], issuers: Sequence[SigningIssuer] | None = None
) -> SignedRecord:
    """Check one credential's Ed25519Signature2018 or RsaSignature2018 proof against held keys.

    The signing input is the JWS header, a dot, then SHA-256 of the canonical
    proof options followed by SHA-256 of the canonical credential - the proof
    canonicalised under the credential's own contexts, as Sunbird's verifier does.
    """
    issuers = SIGNING_ISSUERS if issuers is None else issuers
    in_format = _issuer_by_format(credential, issuers)

    def cannot(reason: str) -> SignedRecord:
        return SignedRecord(SignatureOutcome.CANNOT_CHECK, in_format, reason=reason)

    proof = credential.get("proof")
    suite = str(proof.get("type") or "") if isinstance(proof, dict) else ""
    expected_header = SIGNATURE_HEADERS.get(suite)
    if expected_header is None:
        return cannot("its proof is neither an Ed25519Signature2018 nor an RsaSignature2018")
    if proof.get("proofPurpose") != PROOF_PURPOSE:
        return cannot("its proof is not an assertion")

    jws = proof.get("jws")
    if not isinstance(jws, str) or jws.count(".") != 2:
        return cannot("its proof carries no detached signature")
    encoded_header, detached_payload, encoded_signature = jws.split(".")
    if detached_payload:
        return cannot("its signature is not detached")
    try:
        header = json.loads(_base64url_decode(encoded_header))
        signature = _base64url_decode(encoded_signature)
    except ValueError:
        return cannot("its signature could not be decoded")
    if header != expected_header:
        return cannot(
            f"its signature header is not {expected_header['alg']} over unencoded content"
        )

    if any(url not in PINNED_CONTEXTS for url in _context_urls(credential)):
        # Checked before canonicalising so no loader is ever asked for it.
        return cannot("it names a vocabulary this system does not hold")

    document = {key: value for key, value in credential.items() if key != "proof"}
    options = {key: value for key, value in proof.items() if key != "jws"}
    options["@context"] = credential.get("@context")
    try:
        canonical_document = _canonical(document)
        canonical_options = _canonical(options)
    except ImportError:
        logger.warning("pyld is not installed; signed QR records cannot be checked")
        return cannot("the canonicaliser is not installed")
    except Exception as error:  # noqa: BLE001 - one reason for every canonicalising failure
        logger.info("A signed QR record could not be canonicalised: %s", type(error).__name__)
        return cannot("it could not be canonicalised")

    signing_input = (
        encoded_header.encode("ascii")
        + b"."
        + hashlib.sha256(canonical_options.encode("utf-8")).digest()
        + hashlib.sha256(canonical_document.encode("utf-8")).digest()
    )
    for issuer in issuers:
        if not _signature_checks(issuer, suite, signature, signing_input):
            continue
        signed = _signed_literals(canonical_document)
        subject = credential.get("credentialSubject")
        return SignedRecord(
            SignatureOutcome.CHECKS,
            issuer,
            holder_name=_signed_value(subject, HOLDER_FIELDS, signed),
            course=_signed_value(subject, COURSE_FIELDS, signed),
            issued_on=str(credential.get("issuanceDate") or ""),
            suite=suite,
        )
    return SignedRecord(
        SignatureOutcome.DOES_NOT_CHECK, in_format, reason="no held key checks it", suite=suite
    )


# ---------------------------------------------------------------------------
# The stage
# ---------------------------------------------------------------------------


def read_signed_record(
    payloads: Sequence[bytes], issuers: Sequence[SigningIssuer] | None = None
) -> SignedRecord | None:
    """The one signed record these QR payloads carry, checked, or None for none.

    Separate from ``check_signed_credential`` because two callers want it: that
    function, and ``/api/extract``, which offers the course and date a *checked*
    record names to the claim drafter. Reading it once and handing it to both
    keeps one canonicalisation per upload rather than two.

    A record whose signature checks wins over one that does not, so a page
    carrying a second unreadable code cannot hide a good one.
    """
    records = [
        check_signature(credential, issuers)
        for credential in (credential_from_payload(payload) for payload in payloads)
        if credential is not None
    ]
    if not records:
        return None
    return next((item for item in records if item.outcome is SignatureOutcome.CHECKS), records[0])


def check_signed_credential(
    verification: DocumentVerification,
    extraction: Extraction,
    payloads: Sequence[bytes],
    issuers: Sequence[SigningIssuer] | None = None,
    record: SignedRecord | None = None,
) -> DocumentVerification:
    """Add what a signed QR code proves to one document's verification.

    Additive, like ``router.check_document``: a document whose codes carry no
    signed record is returned unchanged, an issuer's denial is never overturned,
    and a tier is never lowered.

    ``record`` is the already-read record, for a caller that read it itself; left
    out, it is read here.
    """
    if not enabled() or not payloads or verification.outcome is CheckOutcome.NO_RECORD:
        return verification

    record = record if record is not None else read_signed_record(payloads, issuers)
    if record is None:
        return verification
    if record.issuer is None:
        return replace(
            verification,
            notes=verification.notes
            + (
                "The QR code on this page carries a signed record from an issuer this "
                "system holds no key for, so nothing was checked.",
            ),
        )
    return _apply(verification, extraction, record, record.issuer)


def _apply(
    verification: DocumentVerification,
    extraction: Extraction,
    record: SignedRecord,
    issuer: SigningIssuer,
) -> DocumentVerification:
    """The verification after one signed record, worded for the reviewer."""
    already_confirmed = verification.tier is VerificationTier.ISSUER_CONFIRMED
    base = replace(
        verification,
        issuer_name=issuer.name,
        printed_link_origin=_printed_link_origin(
            verification.printed_link_origin, verification.printed_link, issuer
        ),
        link=IssuerLink(url=issuer.verify_url, issuer_name=issuer.name, scans_qr=True),
        tier=VerificationTier.ISSUER_CONFIRMED
        if already_confirmed
        else VerificationTier.ISSUER_CHECKABLE,
        tier_detail=(
            f"{issuer.name} publishes a page that reads this certificate's QR code and "
            "checks the record in it. The link opens that page."
        ),
    )

    if record.outcome is SignatureOutcome.CHECKS:
        printed = extraction.value("holder_name") or ""
        signed_for = record.holder_name
        if (
            signed_for
            and printed
            and names.compare(names.normalise(signed_for), names.normalise(printed)).is_consistent
        ):
            return replace(
                base,
                tier=VerificationTier.ISSUER_CONFIRMED,
                tier_detail=(
                    f"{issuer.name} signed the record this certificate carries, and the "
                    "signature checks. The link opens the issuer's own page, which reads "
                    "the same record from the QR code."
                ),
                outcome=CheckOutcome.CONFIRMED,
                outcome_detail=(
                    f"The record in this certificate's QR code is signed by {issuer.name}, "
                    f"and the signature checks against the key {issuer.name} publishes "
                    "for its own verification page."
                ),
                notes=base.notes
                + (
                    "The name that record was signed for is the name printed on this "
                    f"page. Scanning the code on {issuer.verify_url} shows the same record.",
                ),
            )
        if signed_for and printed:
            note = (
                "The name that record was signed for is written differently from the "
                "name printed on this page. Compare the two before relying on either - "
                f"scanning the code on {issuer.verify_url} shows the signed record."
            )
        elif signed_for:
            note = (
                "No name was read off this page to compare with the name that record "
                f"was signed for. Scan the code on {issuer.verify_url} and compare it there."
            )
        else:
            note = (
                "That record carries no signed name to compare with this page. Scan the "
                f"code on {issuer.verify_url} to read it."
            )
        return replace(
            base,
            outcome=CheckOutcome.ANSWERED,
            outcome_detail=(
                f"The record in this certificate's QR code is signed by {issuer.name}, "
                "and the signature checks. What it names has not been matched to this page."
            ),
            asks_for_a_person=True,
            notes=base.notes + (note,),
        )

    if record.outcome is SignatureOutcome.DOES_NOT_CHECK:
        detail = (
            f"The record in this certificate's QR code is written in {issuer.name}'s "
            f"signed format, but its signature does not check against the key this "
            f"system holds for {issuer.name}. Keys are sometimes replaced, so scan the "
            f"code on {issuer.verify_url} before reading anything into this."
        )
    else:
        detail = (
            f"The record in this certificate's QR code is written in {issuer.name}'s "
            f"signed format, but this system cannot check it: {record.reason}. Scan the "
            f"code on {issuer.verify_url}."
        )
    return replace(base, outcome_detail=detail, asks_for_a_person=True)
