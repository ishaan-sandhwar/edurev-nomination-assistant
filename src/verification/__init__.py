"""Credential provenance - what the issuing authority says, and where to read it.

Never a verdict on a document (design rules §2, rule 2). See ``schema.py``.
"""

from src.verification.issuers import ISSUERS, Issuer, any_registered_issuer, find
from src.verification.live import check, check_packet, live_checking_enabled
from src.verification.schema import (
    CheckOutcome,
    DocumentVerification,
    IssuerLink,
    LinkOrigin,
    VerificationTier,
)
from src.verification.verify import summarise, verify_extraction, verify_packet

__all__ = [
    "ISSUERS",
    "CheckOutcome",
    "DocumentVerification",
    "Issuer",
    "IssuerLink",
    "LinkOrigin",
    "VerificationTier",
    "any_registered_issuer",
    "check",
    "check_packet",
    "find",
    "live_checking_enabled",
    "summarise",
    "verify_extraction",
    "verify_packet",
]
