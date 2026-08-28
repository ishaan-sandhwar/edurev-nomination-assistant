"""Plain-text rendering of Stage B results, for the CLI and for test readability.

Wording here is user-facing, so it follows design rules §11: the report states
what is required and what is missing. It never advises against applying.
"""

from __future__ import annotations

from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import EligibilityResult, EligibilityStatus, RequirementStatus

STATUS_HEADLINE: dict[EligibilityStatus, str] = {
    EligibilityStatus.ELIGIBLE: "Meets all published criteria",
    EligibilityStatus.NOT_YET_ELIGIBLE: "Not all criteria met yet",
    EligibilityStatus.INDETERMINATE: "More information needed",
    EligibilityStatus.CRITERIA_PENDING: "Criteria not published",
}

STATUS_MARK: dict[RequirementStatus, str] = {
    RequirementStatus.MET: "[met]",
    RequirementStatus.UNMET: "[gap]",
    RequirementStatus.UNKNOWN: "[need]",
    RequirementStatus.NOT_APPLICABLE: "[n/a]",
    RequirementStatus.ADVISORY: "[note]",
}

DISCLAIMER = (
    "This is a preparation aid. It reports published criteria only. Every nomination "
    "is decided by the Standing Committee, the Head of School and the Category "
    "Incharge; nothing here is an approval or a rejection."
)


def render_result(result: EligibilityResult, *, show_all_requirements: bool = True) -> str:
    """Render one category's evaluation as an indented text block."""
    label = CATEGORY_LABELS[result.category]
    lines = [f"{label} - {STATUS_HEADLINE[result.status]}"]

    for requirement in result.requirements:
        if not show_all_requirements and requirement.status is RequirementStatus.NOT_APPLICABLE:
            continue
        mark = STATUS_MARK[requirement.status]
        lines.append(f"  {mark} {requirement.description}")
        if requirement.detail:
            lines.append(f"        {requirement.detail}")

    if result.benefits:
        lines.append("  Benefits available under this category:")
        lines.extend(f"    - {benefit}" for benefit in result.benefits)

    if result.advisories:
        lines.append("  Worth knowing:")
        lines.extend(f"    - {note}" for note in result.advisories)

    if result.flags:
        lines.append("  For committee review:")
        lines.extend(f"    - [{flag.kind.value}] {flag.message}" for flag in result.flags)

    return "\n".join(lines)


def render_summary(results: list[EligibilityResult]) -> str:
    """Render a full Stage B run: a one-line-per-category summary, then the detail."""
    counts: dict[EligibilityStatus, int] = {}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1

    lines = ["ELIGIBILITY SUMMARY", "=" * 60]
    for result in results:
        lines.append(f"  {CATEGORY_LABELS[result.category]:<34} {STATUS_HEADLINE[result.status]}")

    eligible_count = counts.get(EligibilityStatus.ELIGIBLE, 0)
    lines.append("")
    lines.append(f"  {eligible_count} of {len(results)} categories meet all published criteria.")
    lines.append("")
    lines.append("DETAIL")
    lines.append("=" * 60)
    for result in results:
        lines.append(render_result(result))
        lines.append("")

    lines.append(DISCLAIMER)
    return "\n".join(lines)
