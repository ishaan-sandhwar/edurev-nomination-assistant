"""Achievement descriptors - the query side of Stage C retrieval.

Stage C matches an achievement against the course corpus, so the achievement needs
the same treatment the courses get: a structured record with a stated provenance
and one explicit ``query_text`` method that decides what actually gets embedded.

Provenance matters differently on this side. A published NPTEL or AWS syllabus is
public and available today (design rules §8); an internship description comes
off a student's own offer letter and is self-supplied with no external source to
check it against (section 10). Which of the two a descriptor is changes how much
weight its retrieval result deserves, so the field is recorded rather than assumed.

PII: descriptors carry no student identity. ``achievement_id`` is pseudonymous and
``description`` is the achievement, not the person - names, registration numbers
and contact details are redacted upstream in Stage A (design rules §5).
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from src.schemas import Category

# Query documents are built from these fields in this order, mirroring the corpus
# side so an ablation can change both together.
QUERY_FIELD_ORDER = ("title", "provider", "description", "syllabus_topics", "learning_outcomes")


class DescriptorProvenance(str, Enum):
    """Where an achievement's descriptive text came from."""

    PUBLIC_SYLLABUS = "public_syllabus"  # NPTEL, SWAYAM, AWS, Cisco - externally checkable
    AUTHOR_DOCUMENT = "author_document"  # transcribed from the author's own certificate
    STUDENT_SUPPLIED = "student_supplied"  # self-supplied; no external source exists
    SYNTHETIC = "synthetic"  # fixture for tests and wiring. Never a reported metric.


class DescriptorValidationError(ValueError):
    """Raised once, listing every problem found in a descriptor file."""

    def __init__(self, problems: list[str], source: str = "") -> None:
        self.problems = problems
        where = f" in {source}" if source else ""
        detail = "\n".join(f"  - {problem}" for problem in problems)
        super().__init__(f"{len(problems)} problem(s){where}:\n{detail}")


@dataclass(frozen=True)
class AchievementDescriptor:
    """One achievement, as a retrieval query.

    ``category`` ties the descriptor back to Stage B, so a mapping result can be
    reported next to the eligibility result for the same category.
    """

    achievement_id: str  # pseudonymous - never a registration number
    title: str
    category: Category
    provider: str = ""  # NPTEL, AWS, the host organisation
    description: str = ""
    syllabus_topics: tuple[str, ...] = ()
    learning_outcomes: tuple[str, ...] = ()
    provenance: DescriptorProvenance = DescriptorProvenance.SYNTHETIC
    source_note: str = ""

    @property
    def is_described(self) -> bool:
        """True when the descriptor carries text beyond its title."""
        return bool(self.description or self.syllabus_topics or self.learning_outcomes)

    @property
    def is_externally_verifiable(self) -> bool:
        """True when the descriptive text has a public source to check against.

        Internship and Revenue Generation descriptors are self-supplied, which is
        exactly the pattern noted in design rules §10: the categories with the
        largest benefits have the weakest verifiability.
        """
        return self.provenance is DescriptorProvenance.PUBLIC_SYLLABUS

    def query_text(self, fields: tuple[str, ...] = QUERY_FIELD_ORDER) -> str:
        """The query document for this achievement, built from the named fields."""
        parts: list[str] = []
        for name in fields:
            if name == "title":
                parts.append(self.title)
            elif name == "provider":
                parts.append(self.provider)
            elif name == "description":
                parts.append(self.description)
            elif name == "syllabus_topics":
                parts.extend(self.syllabus_topics)
            elif name == "learning_outcomes":
                parts.extend(self.learning_outcomes)
            else:
                raise ValueError(f"unknown query field: {name!r}")
        return " ".join(part.strip() for part in parts if part.strip())


@dataclass(frozen=True)
class DescriptorSetCoverage:
    """How much of the query side is usable, and whether it may be reported on."""

    descriptor_count: int
    described_count: int
    externally_verifiable_count: int
    by_provenance: dict[str, int] = field(default_factory=dict)
    by_category: dict[str, int] = field(default_factory=dict)

    @property
    def synthetic_count(self) -> int:
        """How many descriptors are fixtures rather than real achievements."""
        return self.by_provenance.get(DescriptorProvenance.SYNTHETIC.value, 0)

    @property
    def is_metric_grade(self) -> bool:
        """True only when a Stage C number measured on these queries may be reported."""
        return (
            self.descriptor_count > 0
            and self.synthetic_count == 0
            and self.described_count == self.descriptor_count
        )

    @property
    def blocking_reason(self) -> str:
        """Why the descriptor set cannot carry a reported metric. Empty when it can."""
        if self.descriptor_count == 0:
            return "no descriptors"
        if self.synthetic_count:
            return f"{self.synthetic_count} synthetic descriptor(s) present - fixtures, not data"
        bare = self.descriptor_count - self.described_count
        if bare:
            return f"{bare} descriptor(s) carry a title and nothing else"
        return ""


@dataclass(frozen=True)
class DescriptorSet:
    """A validated set of achievement descriptors."""

    descriptors: tuple[AchievementDescriptor, ...]
    source: str = ""

    def __len__(self) -> int:
        return len(self.descriptors)

    def __iter__(self):  # noqa: ANN204 - iterating a container needs no annotation here
        return iter(self.descriptors)

    @property
    def ids(self) -> tuple[str, ...]:
        """Descriptor ids in order."""
        return tuple(item.achievement_id for item in self.descriptors)

    def by_id(self, achievement_id: str) -> AchievementDescriptor:
        """Look up one descriptor by its pseudonymous id."""
        for item in self.descriptors:
            if item.achievement_id == achievement_id:
                return item
        raise KeyError(f"descriptor not in set: {achievement_id!r}")

    def of_category(self, category: Category) -> DescriptorSet:
        """The subset belonging to one nomination category."""
        keep = tuple(item for item in self.descriptors if item.category is category)
        return DescriptorSet(descriptors=keep, source=self.source)

    def coverage(self) -> DescriptorSetCoverage:
        """Field-completeness summary, including whether metrics may be reported."""
        return DescriptorSetCoverage(
            descriptor_count=len(self.descriptors),
            described_count=sum(1 for item in self.descriptors if item.is_described),
            externally_verifiable_count=sum(
                1 for item in self.descriptors if item.is_externally_verifiable
            ),
            by_provenance=dict(Counter(item.provenance.value for item in self.descriptors)),
            by_category=dict(Counter(item.category.value for item in self.descriptors)),
        )


def _string_tuple(raw: Any) -> tuple[str, ...]:
    """Clean a list of strings, dropping blanks."""
    return tuple(str(item).strip() for item in raw if str(item).strip())


def _parse_descriptor(
    raw: Any, index: int, problems: list[str]
) -> AchievementDescriptor | None:
    """Build one AchievementDescriptor, appending to ``problems`` instead of raising."""
    where = f"descriptor[{index}]"
    if not isinstance(raw, dict):
        problems.append(f"{where}: expected an object, got {type(raw).__name__}")
        return None

    achievement_id = str(raw.get("achievement_id", "")).strip()
    if not achievement_id:
        problems.append(f"{where}: missing 'achievement_id'")
        return None
    where = achievement_id

    title = str(raw.get("title", "")).strip()
    if not title:
        problems.append(f"{where}: missing 'title'")
        return None

    category_raw = str(raw.get("category", ""))
    try:
        category = Category(category_raw)
    except ValueError:
        problems.append(f"{where}: unknown category {category_raw!r}")
        return None

    provenance_raw = str(raw.get("provenance", DescriptorProvenance.SYNTHETIC.value))
    try:
        provenance = DescriptorProvenance(provenance_raw)
    except ValueError:
        allowed = ", ".join(item.value for item in DescriptorProvenance)
        problems.append(f"{where}: unknown provenance {provenance_raw!r} (allowed: {allowed})")
        return None

    topics_raw = raw.get("syllabus_topics", [])
    outcomes_raw = raw.get("learning_outcomes", [])
    for name, value in (("syllabus_topics", topics_raw), ("learning_outcomes", outcomes_raw)):
        if not isinstance(value, list):
            problems.append(f"{where}: {name!r} must be a list")
            return None

    return AchievementDescriptor(
        achievement_id=achievement_id,
        title=title,
        category=category,
        provider=str(raw.get("provider", "")).strip(),
        description=str(raw.get("description", "")).strip(),
        syllabus_topics=_string_tuple(topics_raw),
        learning_outcomes=_string_tuple(outcomes_raw),
        provenance=provenance,
        source_note=str(raw.get("source_note", "")).strip(),
    )


def parse_descriptors(payload: Any, source: str = "") -> DescriptorSet:
    """Validate a parsed JSON payload into a DescriptorSet, reporting every problem."""
    if not isinstance(payload, dict):
        raise DescriptorValidationError(
            [f"top level must be an object, got {type(payload).__name__}"], source
        )

    raw_items = payload.get("achievements")
    if not isinstance(raw_items, list):
        raise DescriptorValidationError(["'achievements' must be a list"], source)
    if not raw_items:
        raise DescriptorValidationError(["'achievements' is empty"], source)

    problems: list[str] = []
    parsed = [_parse_descriptor(raw, index, problems) for index, raw in enumerate(raw_items)]
    descriptors = [item for item in parsed if item is not None]

    for achievement_id, count in sorted(
        Counter(item.achievement_id for item in descriptors).items()
    ):
        if count > 1:
            problems.append(f"duplicate achievement_id {achievement_id!r} appears {count} times")

    if problems:
        raise DescriptorValidationError(problems, source)

    return DescriptorSet(
        descriptors=tuple(descriptors),
        source=str(payload.get("source", source)).strip(),
    )


def load_descriptors(path: str | Path) -> DescriptorSet:
    """Load and validate achievement descriptors from a JSON file."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"achievement descriptors not found at {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise DescriptorValidationError([f"invalid JSON: {error}"], str(path)) from error
    return parse_descriptors(payload, source=str(path))


def render_coverage(coverage: DescriptorSetCoverage) -> str:
    """Plain-text coverage summary for the query side."""
    if coverage.descriptor_count == 0:
        return "Achievement descriptors: none."

    lines = [
        f"Achievement descriptors: {coverage.descriptor_count}",
        f"  described beyond a title   {coverage.described_count:>4}",
        f"  externally verifiable      {coverage.externally_verifiable_count:>4} "
        f"(public syllabus; the rest are self-supplied)",
        "  provenance:",
    ]
    lines.extend(
        f"    {name:<20} {count:>4}" for name, count in sorted(coverage.by_provenance.items())
    )
    lines.append("  category:")
    lines.extend(
        f"    {name:<20} {count:>4}" for name, count in sorted(coverage.by_category.items())
    )
    if coverage.is_metric_grade:
        lines.append("  Metric-grade: yes.")
    else:
        lines.append(f"  Metric-grade: NO - {coverage.blocking_reason}.")
    return "\n".join(lines)
