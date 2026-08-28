"""Plain-text rendering of a document checklist.

Wording follows design rules §11: state what the packet needs, mark what is
not yet published as such, and leave the decision with the committee.
"""

from __future__ import annotations

from src.documents.checklist import ChecklistResult, Necessity, Provenance
from src.eligibility.constants import CATEGORY_LABELS

NECESSITY_LABEL: dict[Necessity, str] = {
    Necessity.REQUIRED: "required",
    Necessity.CONDITIONAL: "if applicable",
    Necessity.RECOMMENDED: "recommended",
}


def _entry_line(document, mark: str) -> list[str]:
    """Render one checklist entry, with its condition and caveats beneath it."""
    suffix = f" ({NECESSITY_LABEL[document.necessity]})"
    lines = [f"  {mark} {document.label}{suffix}"]
    if document.condition:
        lines.append(f"        applies when {document.condition}")
    if document.provenance is Provenance.PROVISIONAL:
        lines.append(f"        not published - {document.note}")
    elif document.note:
        lines.append(f"        {document.note}")
    return lines


def render_checklist(result: ChecklistResult) -> str:
    """Render the packet status for one category as an indented text block."""
    label = CATEGORY_LABELS[result.category]
    total = len(result.required)

    if total == 0:
        lines = [f"Document checklist - {label}", "  No checklist is published for this category."]
        lines.extend(f"  [{flag.kind.value}] {flag.message}" for flag in result.flags)
        return "\n".join(lines)

    lines = [
        f"Document checklist - {label}",
        f"  {result.completeness_count} of {total} supplied "
        f"({result.completeness_ratio:.0%} complete)",
        "",
    ]

    if result.supplied:
        lines.append("  Supplied:")
        for document in result.supplied:
            lines.extend(_entry_line(document, "[x]"))
    if result.missing:
        lines.append("  Still needed:")
        for document in result.missing:
            lines.extend(_entry_line(document, "[ ]"))
    if result.not_applicable:
        lines.append("  Not applicable to this achievement:")
        lines.extend(f"    - {document.label}" for document in result.not_applicable)
    if result.flags:
        lines.append("  For committee review:")
        lines.extend(f"    - [{flag.kind.value}] {flag.message}" for flag in result.flags)

    return "\n".join(lines)
