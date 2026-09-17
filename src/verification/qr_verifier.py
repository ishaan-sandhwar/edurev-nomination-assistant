"""One certificate file in, what the signature in its QR code proves out - offline.

The file-level entry point over ``signed_qr``, for scripts, the demo and any caller
that holds a PDF or an image rather than an upload in the portal. It reads every
QR code on the first pages, unpacks a signed record from the first code that
carries one (a ZIP holding ``certificate.json``, or JSON-LD directly), checks its
Ed25519Signature2018 or RsaSignature2018 proof against keys the caller holds, and
compares the name the record was signed for with the name printed on the page.

It makes no network call. Pages are rendered locally, the JSON-LD vocabularies are
vendored, and when the printed name is not supplied it is read by Stage A with the
model route switched off.

**What ``verified`` means, exactly:** the record's signature is intact under a key
the caller supplied or this system pins. It is not a statement that the document
is genuine - a verdict this system never issues (design rules §2, rule 2) - and a
signature that does not check is reported as an inconsistency for a person, never
as a finding against the document: keys get replaced.

**Keys come from the caller, never from the credential.** A credential names its own
verification method, and a record signed by anyone can name its author's key.

**Not covered:** DigiLocker's issued documents, whose signature travels in the
signed PDF or XML rather than as a credential inside a QR code - a different
mechanism with its own chain of trust.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.committee import names
from src.extraction import qr
from src.extraction.security import validate_upload
from src.verification.signed_qr import (
    SIGNING_ISSUERS,
    SignatureOutcome,
    SignedRecord,
    SigningIssuer,
    check_signature,
    credential_from_payload,
)

logger = logging.getLogger(__name__)

# A certificate is a page or two; this is a ceiling, not an expectation.
MAX_FILE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class ProvidedKey:
    """A verification key the caller holds for one issuer.

    Either ``base58`` (a raw Ed25519 key, as Sunbird publishes it) or ``pem`` (an
    Ed25519 or RSA public key). Never taken from the credential being checked.
    """

    issuer_name: str
    base58: str = ""
    pem: str = ""
    verify_url: str = ""


def _issuers(keys: Sequence[ProvidedKey] | None) -> tuple[SigningIssuer, ...]:
    """The caller's keys as signing issuers, or the pinned ones when none are given."""
    if not keys:
        return SIGNING_ISSUERS
    return tuple(
        SigningIssuer(
            key=f"provided-{index}",
            name=key.issuer_name,
            verify_url=key.verify_url,
            key_source="provided by the caller",
            context_marker="",
            public_key_base58=key.base58,
            public_key_pem=key.pem,
        )
        for index, key in enumerate(keys)
    )


def _read(source: str | Path | bytes) -> tuple[bytes, str]:
    """The file's bytes and a name for it."""
    if isinstance(source, bytes):
        return source, ""
    path = Path(source)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("the file is larger than a certificate should be")
    return path.read_bytes(), path.name


def _printed_holder(data: bytes, filename: str) -> str:
    """The holder name Stage A reads off the page, with the model route off."""
    from src.extraction.pipeline import extract

    try:
        return extract(data, filename=filename, allow_model=False).value("holder_name") or ""
    except Exception as error:  # noqa: BLE001 - an unread page is simply no name
        logger.info("Printed name could not be read: %s", type(error).__name__)
        return ""


def _result(
    verified: bool,
    reason: str,
    signed_name: str = "",
    name_match: bool = False,
    record: SignedRecord | None = None,
) -> dict[str, Any]:
    """The flat result, in the shape callers read."""
    return {
        "verified": verified,
        "signed_name": signed_name,
        "name_match": name_match,
        "reason": reason,
        "issuer": record.issuer.name if record and record.issuer else "",
        "suite": record.suite if record else "",
    }


async def verify_certificate_qr(
    source: str | Path | bytes,
    printed_name: str | None = None,
    public_keys: Sequence[ProvidedKey] | None = None,
    filename: str = "",
) -> dict[str, Any]:
    """Check the signed record in a certificate's QR code against held keys, offline.

    Returns ``{"verified", "signed_name", "name_match", "reason", "issuer", "suite"}``.
    ``printed_name`` is the name Stage A read off the page; when None it is read here.
    """
    try:
        data, source_name = await asyncio.to_thread(_read, source)
    except (OSError, ValueError) as error:
        return _result(False, f"The file could not be read: {error}.")
    name_for_type = filename or source_name

    verdict = validate_upload(data, name_for_type)
    if not verdict.accepted:
        return _result(False, "The file is not a PDF or an image this system reads.")

    payloads = await asyncio.to_thread(qr.read_payloads, data, verdict.detected_kind)
    if not payloads:
        return _result(False, "No QR code could be read from the document.")

    credentials = [
        credential for credential in map(credential_from_payload, payloads) if credential
    ]
    if not credentials:
        return _result(
            False,
            "The QR code carries no signed record - it may be a web address - so there is "
            "no signature to check.",
        )

    issuers = _issuers(public_keys)
    records = [
        await asyncio.to_thread(check_signature, credential, issuers) for credential in credentials
    ]
    record = next((item for item in records if item.outcome is SignatureOutcome.CHECKS), records[0])

    if record.outcome is SignatureOutcome.CANNOT_CHECK:
        return _result(
            False,
            f"The QR record's signature cannot be checked here: {record.reason}.",
            record=record,
        )
    if record.outcome is SignatureOutcome.DOES_NOT_CHECK:
        return _result(
            False,
            "Inconsistency detected: the QR record's signature does not check against the "
            "keys held. Keys are sometimes replaced, so scan the code on the issuer's own "
            "page before reading anything into this.",
            record=record,
        )

    signed_name = record.holder_name
    if not signed_name:
        return _result(
            True,
            "Signature intact, but the record carries no signed name to compare.",
            record=record,
        )

    if printed_name is None:
        printed_name = await asyncio.to_thread(_printed_holder, data, name_for_type)
    if not printed_name.strip():
        return _result(
            True,
            "Signature intact; no name was read from the page to compare with the signed name.",
            signed_name=signed_name,
            record=record,
        )

    agreement = names.compare(names.normalise(signed_name), names.normalise(printed_name))
    if agreement.is_consistent:
        return _result(True, "Signature intact; name matches.", signed_name, True, record)
    return _result(
        True,
        "Signature intact; inconsistency detected: the signed name differs from the name "
        "printed on the page.",
        signed_name,
        False,
        record,
    )
