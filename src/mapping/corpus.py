"""The course corpus Stage C retrieves against.

A benefit is granted in a *mapped course*. No lookup table exists, so Stage C has
to retrieve one - which means the courses must first exist as structured, indexable
records: code, title, credits, core/non-core, syllabus units, learning outcomes
(design rules §3, Stage C).

The catalogue has been requested and has not arrived (docs/data_gaps.md, item 2).
Two consequences are designed into this module rather than worked around:

* Every course carries a ``CourseProvenance``. SYNTHETIC records exist so the
  pipeline can be built and tested before the catalogue lands. They are not data.
* ``CorpusCoverage.is_metric_grade`` is false while any SYNTHETIC record is present
  or while syllabus coverage is thin. No Stage C number goes into the report unless
  that property is true. The honesty is a gate in code, not a habit.

Validation collects every problem and raises once. A half-loaded catalogue that
silently dropped malformed rows would surface later as a retrieval failure and be
misread as a model result.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

# A course with no syllabus units and no learning outcomes carries nothing but its
# title, which is far too thin a document for semantic retrieval. Below this share
# of described courses the corpus is not fit to report numbers from.
MIN_DESCRIBED_SHARE_FOR_METRICS = 0.80

# Retrieval documents are built from these fields in this order. Kept explicit so
# the ablation "title only vs title + outcomes vs everything" is a one-line change.
RETRIEVAL_FIELD_ORDER = ("title", "learning_outcomes", "unit_titles", "unit_topics")


class CourseProvenance(str, Enum):
    """Where a course record came from. Mirrors the checklist provenance discipline."""

    UMS_CATALOGUE = "ums_catalogue"  # exported from the institutional catalogue
    HANDBOOK = "handbook"  # transcribed from the published programme handbook
    AUTHOR_TRANSCRIPT = "author_transcript"  # the author's own enrolled courses
    SYNTHETIC = "synthetic"  # fixture for tests and wiring. Never a reported metric.


class CorpusValidationError(ValueError):
    """Raised once, listing every problem found in a corpus file."""

    def __init__(self, problems: list[str], source: str = "") -> None:
        self.problems = problems
        where = f" in {source}" if source else ""
        detail = "\n".join(f"  - {problem}" for problem in problems)
        super().__init__(f"{len(problems)} problem(s){where}:\n{detail}")


@dataclass(frozen=True)
class SyllabusUnit:
    """One unit of a course syllabus."""

    number: int
    title: str
    topics: tuple[str, ...] = ()


@dataclass(frozen=True)
class Course:
    """One course, as retrieved against.

    ``credits`` and ``is_core`` are optional because a handbook page sometimes
    gives the syllabus without the scheme. A missing field is left missing rather
    than defaulted, so coverage reporting stays truthful.
    """

    code: str
    title: str
    credits: float | None = None
    is_core: bool | None = None
    school: str = ""
    units: tuple[SyllabusUnit, ...] = ()
    learning_outcomes: tuple[str, ...] = ()
    provenance: CourseProvenance = CourseProvenance.SYNTHETIC
    source_note: str = ""

    @property
    def is_described(self) -> bool:
        """True when the course carries text beyond its title."""
        return bool(self.units) or bool(self.learning_outcomes)

    def retrieval_text(self, fields: tuple[str, ...] = RETRIEVAL_FIELD_ORDER) -> str:
        """The indexable document for this course, built from the named fields."""
        parts: list[str] = []
        for name in fields:
            if name == "title":
                parts.append(self.title)
            elif name == "learning_outcomes":
                parts.extend(self.learning_outcomes)
            elif name == "unit_titles":
                parts.extend(unit.title for unit in self.units)
            elif name == "unit_topics":
                parts.extend(topic for unit in self.units for topic in unit.topics)
            else:
                raise ValueError(f"unknown retrieval field: {name!r}")
        return " ".join(part.strip() for part in parts if part.strip())


@dataclass(frozen=True)
class CorpusCoverage:
    """How much of the corpus is usable, and whether it may be reported on."""

    course_count: int
    described_count: int  # courses carrying units or outcomes
    with_units: int
    with_outcomes: int
    with_credits: int
    by_provenance: dict[str, int] = field(default_factory=dict)

    @property
    def described_share(self) -> float:
        """Fraction of courses carrying text beyond a title."""
        return self.described_count / self.course_count if self.course_count else 0.0

    @property
    def synthetic_count(self) -> int:
        """How many records are fixtures rather than catalogue data."""
        return self.by_provenance.get(CourseProvenance.SYNTHETIC.value, 0)

    @property
    def is_metric_grade(self) -> bool:
        """True only when a Stage C number measured on this corpus may be reported."""
        return (
            self.course_count > 0
            and self.synthetic_count == 0
            and self.described_share >= MIN_DESCRIBED_SHARE_FOR_METRICS
        )

    @property
    def blocking_reason(self) -> str:
        """Why the corpus is not metric-grade. Empty when it is."""
        if self.course_count == 0:
            return "corpus is empty"
        if self.synthetic_count:
            return f"{self.synthetic_count} synthetic record(s) present - fixtures, not data"
        if self.described_share < MIN_DESCRIBED_SHARE_FOR_METRICS:
            return (
                f"only {self.described_share:.0%} of courses carry syllabus text "
                f"(floor is {MIN_DESCRIBED_SHARE_FOR_METRICS:.0%})"
            )
        return ""


@dataclass(frozen=True)
class CourseCorpus:
    """A validated set of courses plus where it came from."""

    courses: tuple[Course, ...]
    corpus_version: str = ""
    source: str = ""

    def __len__(self) -> int:
        return len(self.courses)

    def __iter__(self) -> Iterator[Course]:
        return iter(self.courses)

    def by_code(self, code: str) -> Course:
        """Look up one course by code, case-insensitively."""
        wanted = normalise_code(code)
        for course in self.courses:
            if course.code == wanted:
                return course
        raise KeyError(f"course not in corpus: {code!r}")

    @property
    def codes(self) -> tuple[str, ...]:
        """Course codes in corpus order - the index order retrieval scores against."""
        return tuple(course.code for course in self.courses)

    def retrieval_documents(
        self, fields: tuple[str, ...] = RETRIEVAL_FIELD_ORDER
    ) -> tuple[str, ...]:
        """Indexable documents, aligned with ``codes``."""
        return tuple(course.retrieval_text(fields) for course in self.courses)

    def coverage(self) -> CorpusCoverage:
        """Field-completeness summary, including whether metrics may be reported."""
        provenance_counts = Counter(course.provenance.value for course in self.courses)
        return CorpusCoverage(
            course_count=len(self.courses),
            described_count=sum(1 for course in self.courses if course.is_described),
            with_units=sum(1 for course in self.courses if course.units),
            with_outcomes=sum(1 for course in self.courses if course.learning_outcomes),
            with_credits=sum(1 for course in self.courses if course.credits is not None),
            by_provenance=dict(provenance_counts),
        )


def normalise_code(code: str) -> str:
    """Canonical form of a course code: upper case, internal whitespace collapsed."""
    return " ".join(code.split()).upper()


def _parse_unit(raw: Any, course_code: str, index: int, problems: list[str]) -> SyllabusUnit | None:
    """Build one SyllabusUnit, appending to ``problems`` instead of raising."""
    where = f"{course_code} unit[{index}]"
    if not isinstance(raw, dict):
        problems.append(f"{where}: expected an object, got {type(raw).__name__}")
        return None

    title = str(raw.get("title", "")).strip()
    if not title:
        problems.append(f"{where}: missing 'title'")
        return None

    number = raw.get("number", index + 1)
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        problems.append(f"{where}: 'number' must be a positive integer, got {number!r}")
        return None

    topics_raw = raw.get("topics", [])
    if not isinstance(topics_raw, list):
        problems.append(f"{where}: 'topics' must be a list")
        return None
    topics = tuple(str(topic).strip() for topic in topics_raw if str(topic).strip())

    return SyllabusUnit(number=number, title=title, topics=topics)


def _parse_course(raw: Any, index: int, problems: list[str]) -> Course | None:
    """Build one Course, appending to ``problems`` instead of raising."""
    where = f"course[{index}]"
    if not isinstance(raw, dict):
        problems.append(f"{where}: expected an object, got {type(raw).__name__}")
        return None

    code = normalise_code(str(raw.get("code", "")))
    if not code:
        problems.append(f"{where}: missing 'code'")
        return None
    where = code

    title = str(raw.get("title", "")).strip()
    if not title:
        problems.append(f"{where}: missing 'title'")
        return None

    credits = raw.get("credits")
    if credits is not None:
        if isinstance(credits, bool) or not isinstance(credits, (int, float)) or credits <= 0:
            problems.append(f"{where}: 'credits' must be a positive number, got {credits!r}")
            return None
        credits = float(credits)

    is_core = raw.get("is_core")
    if is_core is not None and not isinstance(is_core, bool):
        problems.append(f"{where}: 'is_core' must be true or false, got {is_core!r}")
        return None

    provenance_raw = str(raw.get("provenance", CourseProvenance.SYNTHETIC.value))
    try:
        provenance = CourseProvenance(provenance_raw)
    except ValueError:
        allowed = ", ".join(item.value for item in CourseProvenance)
        problems.append(f"{where}: unknown provenance {provenance_raw!r} (allowed: {allowed})")
        return None

    units_raw = raw.get("units", [])
    if not isinstance(units_raw, list):
        problems.append(f"{where}: 'units' must be a list")
        return None
    parsed_units = [
        _parse_unit(unit_raw, code, position, problems)
        for position, unit_raw in enumerate(units_raw)
    ]
    if any(unit is None for unit in parsed_units):
        return None
    units = tuple(unit for unit in parsed_units if unit is not None)

    numbers = [unit.number for unit in units]
    if len(set(numbers)) != len(numbers):
        problems.append(f"{where}: duplicate unit numbers {sorted(numbers)}")
        return None

    outcomes_raw = raw.get("learning_outcomes", [])
    if not isinstance(outcomes_raw, list):
        problems.append(f"{where}: 'learning_outcomes' must be a list")
        return None
    outcomes = tuple(str(item).strip() for item in outcomes_raw if str(item).strip())

    return Course(
        code=code,
        title=title,
        credits=credits,
        is_core=is_core,
        school=str(raw.get("school", "")).strip(),
        units=tuple(sorted(units, key=lambda unit: unit.number)),
        learning_outcomes=outcomes,
        provenance=provenance,
        source_note=str(raw.get("source_note", "")).strip(),
    )


def parse_corpus(payload: Any, source: str = "") -> CourseCorpus:
    """Validate a parsed JSON payload into a CourseCorpus.

    Raises CorpusValidationError listing every problem, not only the first.
    """
    if not isinstance(payload, dict):
        raise CorpusValidationError(
            [f"top level must be an object, got {type(payload).__name__}"], source
        )

    courses_raw = payload.get("courses")
    if not isinstance(courses_raw, list):
        raise CorpusValidationError(["'courses' must be a list"], source)
    if not courses_raw:
        raise CorpusValidationError(["'courses' is empty"], source)

    problems: list[str] = []
    parsed = [_parse_course(raw, index, problems) for index, raw in enumerate(courses_raw)]
    courses = [course for course in parsed if course is not None]

    for code, count in sorted(Counter(course.code for course in courses).items()):
        if count > 1:
            problems.append(f"duplicate course code {code!r} appears {count} times")

    if problems:
        raise CorpusValidationError(problems, source)

    return CourseCorpus(
        courses=tuple(courses),
        corpus_version=str(payload.get("corpus_version", "")).strip(),
        source=str(payload.get("source", source)).strip(),
    )


def load_corpus(path: str | Path) -> CourseCorpus:
    """Load and validate a course corpus from a JSON file."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"course corpus not found at {path}. The catalogue has been requested "
            f"but not received - see docs/data_gaps.md item 2."
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise CorpusValidationError([f"invalid JSON: {error}"], str(path)) from error
    return parse_corpus(payload, source=str(path))


def render_coverage(coverage: CorpusCoverage) -> str:
    """Plain-text coverage summary, for the console and the report."""
    if coverage.course_count == 0:
        return "Course corpus: empty."

    lines = [
        f"Course corpus: {coverage.course_count} courses",
        f"  with syllabus units           {coverage.with_units:>4}",
        f"  with learning outcomes        {coverage.with_outcomes:>4}",
        f"  with credits                  {coverage.with_credits:>4}",
        f"  described (units or outcomes) {coverage.described_count:>4} "
        f"({coverage.described_share:.0%})",
        "  provenance:",
    ]
    lines.extend(
        f"    {name:<20} {count:>4}" for name, count in sorted(coverage.by_provenance.items())
    )
    if coverage.is_metric_grade:
        lines.append("  Metric-grade: yes - Stage C results measured here may be reported.")
    else:
        lines.append(f"  Metric-grade: NO - {coverage.blocking_reason}.")
        lines.append("  Numbers measured on this corpus are wiring checks, not results.")
    return "\n".join(lines)
