"""What a printed barcode says, compared with what the page prints beside it.

An admit card, an application form or a hall ticket often carries a barcode. GATE's
is a Code 39 of the enrollment ID. No issuer offers a lookup for one, so a barcode
proves nothing about the issuer, and nothing here says it does.

What it can show is whether the document agrees with itself. A number changed in
the printed text but not in the barcode - or a barcode carried over from another
document - reads differently from the print, and a person should look. A barcode
that reads exactly what the page prints is a small, real fact: the machine-readable
copy and the human-readable copy say the same thing.

So this reports a comparison and never a verdict (design rules §2, rule 2), in the
same shape as the name check across documents: what the barcode reads, what the
page prints, and whether they are the same. It raises no tier and lowers none. A
difference asks for a person; agreement asks for nothing.
"""

from __future__ import annotations

import re
from dataclasses import replace

from src.extraction.qr import PrintedCode
from src.extraction.schema import Extraction
from src.verification.schema import DocumentVerification

# Too short to mean anything when found in a page's text - "12" is in every date.
MIN_COMPARABLE_CHARS = 5

# The printed fields a barcode is most often a copy of, and how to name them.
FIELD_NAMES: dict[str, str] = {
    "verification_id": "the ID printed on it",
    "registration_number": "the registration number printed on it",
}


def _folded(value: str) -> str:
    """Letters and digits only, upper case: how a barcode and a printed number compare."""
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def _printed_field(extraction: Extraction, folded_code: str) -> str:
    """How to name the printed field holding this code, or "" when none does."""
    for name, said in FIELD_NAMES.items():
        if _folded(extraction.value(name) or "") == folded_code:
            return said
    return ""


def compare_barcodes(
    verification: DocumentVerification,
    extraction: Extraction,
    barcodes: tuple[PrintedCode, ...],
    printed_text: str,
) -> DocumentVerification:
    """The verification with one sentence per barcode: does the print agree with it?"""
    notes: list[str] = []
    differs = False
    page = _folded(printed_text)
    read_values = [_folded(extraction.value(name) or "") for name in FIELD_NAMES]

    for code in barcodes:
        folded = _folded(code.text)
        if len(folded) < MIN_COMPARABLE_CHARS:
            continue
        shown = code.text.strip()
        field = _printed_field(extraction, folded)
        if field:
            notes.append(
                f"The barcode printed on this document ({code.symbology}) reads {shown}, "
                f"the same as {field}. That shows the document agrees with itself; it is "
                "not a check with the issuer, which offers no lookup for it."
            )
        elif page and folded in page:
            notes.append(
                f"The barcode printed on this document ({code.symbology}) reads {shown}, "
                "which also appears in the printed text. That shows the document agrees "
                "with itself; it is not a check with the issuer."
            )
        elif page:
            differs = True
            notes.append(
                f"The barcode printed on this document ({code.symbology}) reads {shown}, "
                "which is not printed anywhere on the page. Compare the barcode with the "
                "printed numbers."
            )
        elif any(read_values):
            # A photograph or scan: no text layer, only the fields read off it.
            differs = True
            notes.append(
                f"The barcode printed on this document ({code.symbology}) reads {shown}, "
                "which is not the ID read off the page. Compare the barcode with the "
                "printed numbers."
            )
        else:
            notes.append(
                f"The barcode printed on this document ({code.symbology}) reads {shown}. "
                "No printed text could be read to compare it with."
            )

    if not notes:
        return verification
    return replace(
        verification,
        notes=verification.notes + tuple(notes),
        asks_for_a_person=verification.asks_for_a_person or differs,
    )


__all__ = ["MIN_COMPARABLE_CHARS", "compare_barcodes"]
