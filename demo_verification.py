"""Command-line demonstration of credential provenance on five documents.

Run with:  python demo_verification.py

No network is used. Every line below is produced offline, which is the point:
the committee gets a one-click route to the issuing authority whether or not this
system ever made a request. Set VERIFICATION_LIVE_CHECK=1 to have the answer
fetched before the reviewer arrives instead of when they click.

No document here is real and no profile is a real student.
"""

from __future__ import annotations

from src.env import load as load_env
from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.verification.report import render_packet
from src.verification.verify import verify_packet

CONFIDENT = 0.97
DAMAGED_BY_OCR = 0.62  # below the review threshold: the characters are not settled


def document(
    document_id: str,
    document_type: DocumentType,
    organization: str | None = None,
    verification_id: str | None = None,
    identifier_confidence: float = CONFIDENT,
) -> Extraction:
    """One extraction carrying only the fields provenance reads."""
    found: dict[str, tuple[str, float, str]] = {}
    if organization:
        found["organization"] = (organization, CONFIDENT, "demo")
    if verification_id:
        found["verification_id"] = (verification_id, identifier_confidence, "demo")
    return Extraction(
        document_id=document_id,
        route=ExtractionRoute.REGISTRY,
        document_type=document_type,
        fields=merge_fields(empty_fields(), found),
    )


# Five documents, each chosen for a different thing the system has to get right.
SCENARIOS: list[tuple[str, Extraction, str]] = [
    (
        "A Coursera certificate. The issuer resolves an identifier directly.",
        document("11aa22bb33cc", DocumentType.MOOC_CERTIFICATE, "Coursera", "9XKD2M4TQ7PL"),
        "Certificate of completion. Verify at https://www.coursera.org/verify/9XKD2M4TQ7PL",
    ),
    (
        "An NPTEL certificate. The issuer verifies by search, so a person types it.",
        document("44dd55ee66ff", DocumentType.MOOC_CERTIFICATE, "NPTEL", "NPTEL26CS41S334900123"),
        "Roll No: NPTEL26CS41S334900123. See https://nptel.ac.in/noc",
    ),
    (
        "The same certificate, photographed. OCR split the roll number.",
        document(
            "77gg88hh99ii",
            DocumentType.MOOC_CERTIFICATE,
            "NPTEL",
            "NPTEL26C S41S334900123",
            identifier_confidence=DAMAGED_BY_OCR,
        ),
        "Roll No: NPTEL26C S41S334900123",
    ),
    (
        "A certificate whose printed link is not on the issuer's domain.",
        document("aabbccddeeff", DocumentType.MOOC_CERTIFICATE, "Coursera", "9XKD2M4TQ7PL"),
        "Verify this certificate at https://coursera-verify.example/9XKD2M4TQ7PL",
    ),
    (
        "A community service certificate. No register covers it, and saying so is the answer.",
        document("112233445566", DocumentType.NGO_CERTIFICATE, "Sahyog Welfare Trust"),
        "This is to certify 80 hours of voluntary service.",
    ),
]


def main() -> None:
    """Print the provenance a reviewer would see for each demonstration document."""
    load_env()
    extractions = [item for _, item, _ in SCENARIOS]
    texts = {item.document_id: text for _, item, text in SCENARIOS}

    for caption, extraction, _ in SCENARIOS:
        print(f"\n  {extraction.document_id}  {caption}")

    print()
    print(render_packet(verify_packet(extractions, texts)))


if __name__ == "__main__":
    main()
