"""Stage A routing and cost, demonstrated end to end.

    python demo_extraction.py                 # synthetic documents, no API key needed
    python demo_extraction.py data/raw        # every PDF/JPG/PNG in a directory

The point of this script is the last table. design rules §6 claims that most
documents never reach a model; this measures that claim on whatever documents it
is pointed at, rather than asserting it.

Nothing here needs an API key. A document with a text layer is read locally and
never leaves the machine.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from src.env import load as load_env
from src.extraction import ocr
from src.extraction.cache import ExtractionCache
from src.extraction.pipeline import compare_with_claim, extract, supplied_document_codes
from src.extraction.registry import registry_coverage
from src.extraction.schema import Extraction, summarise_cost
from src.extraction.vision import privacy_note, provider_note
from src.schemas import Achievement, Category
from tests.pdf_builder import (
    INJECTED_CERTIFICATE_TEXT,
    NPTEL_CERTIFICATE_TEXT,
    OFFER_LETTER_TEXT,
    make_pdf,
    make_photo,
    make_scan,
)

READABLE_SUFFIXES = {".pdf", ".jpg", ".jpeg", ".png"}

# A certificate that exists only as pixels - no text layer anywhere, which is what
# a phone photograph of a printed certificate actually is. This is the document
# that used to need a paid model call and now does not.
PHOTOGRAPHED_CERTIFICATE = [
    "NPTEL Online Certification",
    "Indian Institute of Technology Madras",
    "Introduction to Machine Learning",
    "12 week course",
    "Roll No NPTEL26CS41S334900123",
]

SYNTHETIC_DOCUMENTS: list[tuple[str, bytes]] = [
    ("nptel_certificate.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT)),
    ("internship_offer_letter.pdf", make_pdf(OFFER_LETTER_TEXT)),
    ("certificate_with_hidden_text.pdf", make_pdf(INJECTED_CERTIFICATE_TEXT)),
    ("photographed_certificate.png", make_photo(PHOTOGRAPHED_CERTIFICATE)),
    ("blank_scan.pdf", make_scan()),
]

# The claim a student would have typed, used to demonstrate mismatch detection.
DEMO_CLAIM = Achievement(
    category=Category.INTERNSHIP_BEYOND_CURRICULUM,
    title="Backend Engineering Internship",
    stipend_amount_inr=25_000.0,
    duration_months=6.0,
)


def section(title: str) -> None:
    """Print a section header."""
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def load_directory(directory: Path) -> list[tuple[str, bytes]]:
    """Read every readable document in a directory."""
    files = sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in READABLE_SUFFIXES
    )
    return [(path.name, path.read_bytes()) for path in files]


def show(extraction: Extraction, claim: Achievement) -> None:
    """Print one document's route, fields and flags."""
    print(f"\n  {extraction.source_label}  [{extraction.route.value}]")
    print(f"    type: {extraction.document_type.value}  pages: {extraction.page_count}")

    if not extraction.present_fields:
        print("    nothing read")
    for item in extraction.present_fields:
        mark = "  needs confirming" if item.needs_review else ""
        print(f"    {item.name:<20} {str(item.value)[:44]:<44} {item.confidence:.2f}{mark}")

    for flag in (*extraction.flags, *compare_with_claim(extraction, claim)):
        print(f"    [{flag.code}] {flag.message}")


def main() -> None:
    """Read a set of documents and report how each was routed."""
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory",
        nargs="?",
        help="a directory of real documents. Omit to use the synthetic set.",
    )
    parser.add_argument(
        "--allow-model",
        action="store_true",
        help="permit the vision model for scans (needs ANTHROPIC_API_KEY)",
    )
    arguments = parser.parse_args()

    if arguments.directory:
        directory = Path(arguments.directory)
        if not directory.is_dir():
            raise SystemExit(f"Not a directory: {directory}")
        documents = load_directory(directory)
        if not documents:
            raise SystemExit(f"No PDF, JPG or PNG files in {directory}")
        print(f"Reading {len(documents)} document(s) from {directory}")
    else:
        documents = SYNTHETIC_DOCUMENTS
        print("Reading the synthetic document set. Pass a directory to use real files.")

    # A throwaway cache, so a demo run never reports a hit it did not earn.
    cache = ExtractionCache(Path(tempfile.mkdtemp(prefix="edurev-demo-")))

    section("What was read")
    extractions = []
    for name, data in documents:
        extraction = extract(data, name, cache=cache, allow_model=arguments.allow_model)
        extractions.append(extraction)
        show(extraction, DEMO_CLAIM)

    section("Routing and cost")
    cost = summarise_cost(extractions)
    print(cost.summary())
    print()
    for route, count in sorted(cost.by_route.items()):
        share = count / cost.document_count
        bar = "#" * round(share * 40)
        print(f"  {route:<14} {count:>3}  {share:>4.0%}  {bar}")

    section("Reading the same packet again")
    repeat = [extract(data, name, cache=cache, allow_model=False) for name, data in documents]
    print(summarise_cost(repeat).summary())
    print(cache.summary())
    print(
        "\nThe second pass is free. During development the same document is reprocessed\n"
        "dozens of times while a pattern is tuned, and that is where the cost would be."
    )

    section("Where this goes next")
    codes = supplied_document_codes(extractions)
    print(f"Checklist entries these documents satisfy: {sorted(codes) or 'none'}")
    print(f"\n{registry_coverage()}")
    print(f"\n{ocr.engine_note()}")
    print(f"\n{provider_note()}")
    print(f"\n{privacy_note()}")
    print(
        "\nNothing here decides anything. Values are read, compared against the claim, and\n"
        "differences are flagged for a person (design rules, section 2)."
    )


if __name__ == "__main__":
    main()
