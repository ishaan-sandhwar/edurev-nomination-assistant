"""Rendering one packet's provenance for a person to read.

The reviewer's question is never "is this real?" - it is "where do I look, and is
it worth my time?". So the badge comes first, the address second, and the caveats
third, which is the order a reviewer actually works in. A packet where everything
is issuer-checkable should be readable in seconds; a packet where nothing is
should say so at the top rather than after five minutes of scrolling.
"""

from __future__ import annotations

from src.verification.schema import DocumentVerification, VerificationTier
from src.verification.verify import summarise

RULE = "-" * 72

# The order documents are listed in. Weakest first: the ones a reviewer has to
# think about should not be buried under the ones they do not.
TIER_ORDER: dict[VerificationTier, int] = {
    VerificationTier.ATTESTED_ONLY: 0,
    VerificationTier.CROSS_DOCUMENT: 1,
    VerificationTier.ISSUER_CHECKABLE: 2,
    VerificationTier.ISSUER_CONFIRMED: 3,
}


def render_one(result: DocumentVerification) -> str:
    """One document's provenance block."""
    lines = [f"[{result.badge}]  document {result.document_id}"]

    if result.link is not None:
        lines.append(f"  Open: {result.link.url}")
        lines.append(f"        {result.link.instruction}")

    if result.printed_link:
        lines.append(f"  Printed on the page: {result.printed_link}")

    for note in result.lines():
        lines.append(f"  - {note}")

    if result.needs_reviewer_attention:
        lines.append("  > Look at this one before relying on it.")

    return "\n".join(lines)


def render_packet(results: list[DocumentVerification]) -> str:
    """The provenance section of a prepared packet, weakest evidence first."""
    if not results:
        return "PROVENANCE\n" + RULE + "\nNo documents to verify."

    ordered = sorted(results, key=lambda item: TIER_ORDER.get(item.tier, 0))
    blocks = [render_one(item) for item in ordered]
    return "\n".join(
        [
            "PROVENANCE",
            RULE,
            summarise(results),
            "",
            "\n\n".join(blocks),
            RULE,
            "Every line above reports what an issuing authority publishes, or that "
            "no authority publishes anything.",
            "Nothing above is a conclusion about a document (design rules section 2, rule 2).",
        ]
    )
