"""Achievement-to-course relevance labels: the Stage C ground truth.

No mapping table has been published, so the labels Stage C trains and is measured
on must be built by hand at roughly 30-40 pairs a day toward 800+ (design rules
section 7). That makes labelling the critical path, and it makes label provenance
a first-class field rather than a comment.

Storage is append-only JSONL. A relabel does not overwrite; it is appended and the
later record wins, so the labelling history stays inspectable and a disagreement
between two sources shows up instead of disappearing.

Two rules are enforced here rather than remembered:

* An unverified LLM-proposed label never enters an evaluation split
  (``LabelSet.evaluation_split``). Measuring a retrieval model against labels a
  model wrote is measuring agreement, not accuracy. design rules §6 allows a
  cheap model to *generate* labels; a human verifies before they count.
* Where two sources disagree on the same pair, the higher-authority provenance
  wins **and** the disagreement is reported. It is never silently resolved.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any

from src.mapping.corpus import CourseCorpus, normalise_code

# The target from the project plan. Progress against it is reported, not enforced.
LABEL_TARGET = 800

# Minimum positives (relevance > 0) an achievement needs before its retrieval
# result means anything. One positive gives a metric with no room to be wrong.
MIN_POSITIVES_PER_ACHIEVEMENT = 1


class Relevance(IntEnum):
    """How well a course matches an achievement.

    Graded rather than binary because the benefits are graded: the guide grants CA
    equivalence for partial overlap and full course equivalence only for a course
    the achievement genuinely covers.
    """

    IRRELEVANT = 0
    PARTIAL = 1  # real overlap; supports CA equivalence, not full equivalence
    EXACT = 2  # full course equivalence would be defensible


class LabelProvenance(str, Enum):
    """Where a label came from. Ordered by authority in ``PROVENANCE_AUTHORITY``."""

    UMS_MAPPING_TABLE = "ums_mapping_table"  # the institutional MOOC-to-course table
    COMMITTEE_APPROVED = "committee_approved"  # a past approved nomination mapping
    HAND_LABELLED = "hand_labelled"  # author judgement against published syllabi
    LLM_PROPOSED_VERIFIED = "llm_proposed_verified"  # generated, then human-checked
    LLM_PROPOSED = "llm_proposed"  # generated, unverified - excluded from evaluation
    GENERATED = "generated"  # produced by src/mapping/stand_in.py - a fixture, never a result


# Higher wins when two sources label the same pair differently.
PROVENANCE_AUTHORITY: dict[LabelProvenance, int] = {
    LabelProvenance.UMS_MAPPING_TABLE: 4,
    LabelProvenance.COMMITTEE_APPROVED: 3,
    LabelProvenance.HAND_LABELLED: 2,
    LabelProvenance.LLM_PROPOSED_VERIFIED: 1,
    LabelProvenance.LLM_PROPOSED: 0,
    # Lowest of all, and below unverified LLM output on purpose: an LLM at least
    # read the syllabus, whereas a generated pair is one this repository invented
    # from its own topic taxonomy. A real label must always win over it.
    LabelProvenance.GENERATED: -1,
}

# Provenances a measured result may be computed from.
EVALUATION_GRADE_PROVENANCE = frozenset(
    {
        LabelProvenance.UMS_MAPPING_TABLE,
        LabelProvenance.COMMITTEE_APPROVED,
        LabelProvenance.HAND_LABELLED,
        LabelProvenance.LLM_PROPOSED_VERIFIED,
    }
)


class LabelValidationError(ValueError):
    """Raised once, listing every problem found in a label file."""

    def __init__(self, problems: list[str], source: str = "") -> None:
        self.problems = problems
        where = f" in {source}" if source else ""
        detail = "\n".join(f"  - {problem}" for problem in problems)
        super().__init__(f"{len(problems)} problem(s){where}:\n{detail}")


@dataclass(frozen=True)
class MappingLabel:
    """One judgement: this achievement maps to this course at this relevance."""

    achievement_id: str
    course_code: str
    relevance: Relevance
    provenance: LabelProvenance
    labeller: str = ""  # pseudonymous identifier - never a name or registration number
    labelled_on: date | None = None
    note: str = ""  # why, in one line. The reason a hard negative was hard.
    source: str = ""  # citation for UMS_MAPPING_TABLE and COMMITTEE_APPROVED rows

    @property
    def pair(self) -> tuple[str, str]:
        """The (achievement, course) key this label is a judgement about."""
        return (self.achievement_id, self.course_code)

    @property
    def is_positive(self) -> bool:
        """True when the label asserts a usable mapping."""
        return self.relevance > Relevance.IRRELEVANT

    @property
    def is_evaluation_grade(self) -> bool:
        """True when a reported metric may be computed from this label."""
        return self.provenance in EVALUATION_GRADE_PROVENANCE

    def to_json(self) -> dict[str, Any]:
        """Serialise to one JSONL record."""
        record: dict[str, Any] = {
            "achievement_id": self.achievement_id,
            "course_code": self.course_code,
            "relevance": int(self.relevance),
            "provenance": self.provenance.value,
        }
        if self.labeller:
            record["labeller"] = self.labeller
        if self.labelled_on:
            record["labelled_on"] = self.labelled_on.isoformat()
        if self.note:
            record["note"] = self.note
        if self.source:
            record["source"] = self.source
        return record


@dataclass(frozen=True)
class LabelConflict:
    """Two sources disagreed about one pair. Reported, never silently resolved."""

    achievement_id: str
    course_code: str
    kept: MappingLabel
    discarded: MappingLabel

    def describe(self) -> str:
        """One-line summary for a human reviewer."""
        return (
            f"{self.achievement_id} -> {self.course_code}: "
            f"{self.kept.provenance.value} says {self.kept.relevance.name}, "
            f"{self.discarded.provenance.value} says {self.discarded.relevance.name}. "
            f"Kept the higher-authority source."
        )


@dataclass(frozen=True)
class LabelCoverage:
    """How far labelling has got, and whether the set can carry a reported metric."""

    label_count: int
    achievement_count: int
    positive_count: int
    evaluation_grade_count: int
    unverified_count: int
    achievements_with_positives: int
    by_provenance: dict[str, int] = field(default_factory=dict)
    by_relevance: dict[str, int] = field(default_factory=dict)

    @property
    def progress_to_target(self) -> float:
        """Fraction of the 800-pair target reached, counting evaluation-grade labels."""
        return min(self.evaluation_grade_count / LABEL_TARGET, 1.0)

    @property
    def is_metric_grade(self) -> bool:
        """True when a Stage C number measured on this label set may be reported."""
        return (
            self.evaluation_grade_count > 0
            and self.achievements_with_positives >= MIN_POSITIVES_PER_ACHIEVEMENT
        )

    @property
    def blocking_reason(self) -> str:
        """Why the label set cannot carry a reported metric. Empty when it can."""
        if self.evaluation_grade_count == 0:
            counts = self.by_provenance
            if counts.get(LabelProvenance.GENERATED.value):
                return (
                    f"all {counts[LabelProvenance.GENERATED.value]} label(s) are generated "
                    f"fixtures from src/mapping/stand_in.py, not judgements about any real "
                    f"achievement"
                )
            return "no evaluation-grade labels - every label is unverified LLM output"
        if self.achievements_with_positives < MIN_POSITIVES_PER_ACHIEVEMENT:
            return "no achievement has a positive label to retrieve"
        return ""


@dataclass(frozen=True)
class LabelSet:
    """Resolved labels - one judgement per pair - plus the disagreements behind them."""

    labels: tuple[MappingLabel, ...]
    conflicts: tuple[LabelConflict, ...] = ()
    superseded_count: int = 0  # relabels of the same pair by the same provenance

    def __len__(self) -> int:
        return len(self.labels)

    @property
    def achievement_ids(self) -> tuple[str, ...]:
        """Every achievement carrying at least one label, in first-seen order."""
        seen: dict[str, None] = {}
        for label in self.labels:
            seen.setdefault(label.achievement_id, None)
        return tuple(seen)

    def for_achievement(self, achievement_id: str) -> tuple[MappingLabel, ...]:
        """Every label attached to one achievement."""
        return tuple(label for label in self.labels if label.achievement_id == achievement_id)

    def evaluation_split(self) -> LabelSet:
        """The subset a reported metric may be computed from.

        Drops unverified LLM proposals. They are training and triage material, not
        ground truth: scoring a retriever against them measures agreement with a
        model, not agreement with the committee.
        """
        keep = tuple(label for label in self.labels if label.is_evaluation_grade)
        return LabelSet(labels=keep, conflicts=self.conflicts, superseded_count=0)

    def qrels(self) -> dict[str, dict[str, int]]:
        """Relevance judgements keyed achievement -> course -> grade, for evaluation."""
        judgements: dict[str, dict[str, int]] = defaultdict(dict)
        for label in self.labels:
            judgements[label.achievement_id][label.course_code] = int(label.relevance)
        return dict(judgements)

    def unknown_courses(self, corpus: CourseCorpus) -> tuple[str, ...]:
        """Labelled course codes absent from the corpus - a labelling or corpus error."""
        known = set(corpus.codes)
        return tuple(sorted({label.course_code for label in self.labels} - known))

    def coverage(self) -> LabelCoverage:
        """Progress and metric-readiness summary."""
        positives_by_achievement: Counter[str] = Counter()
        for label in self.labels:
            if label.is_positive:
                positives_by_achievement[label.achievement_id] += 1
        return LabelCoverage(
            label_count=len(self.labels),
            achievement_count=len(self.achievement_ids),
            positive_count=sum(1 for label in self.labels if label.is_positive),
            evaluation_grade_count=sum(1 for label in self.labels if label.is_evaluation_grade),
            unverified_count=sum(1 for label in self.labels if not label.is_evaluation_grade),
            achievements_with_positives=len(positives_by_achievement),
            by_provenance=dict(Counter(label.provenance.value for label in self.labels)),
            by_relevance=dict(Counter(label.relevance.name for label in self.labels)),
        )


def _parse_label(raw: Any, line_number: int, problems: list[str]) -> MappingLabel | None:
    """Build one MappingLabel, appending to ``problems`` instead of raising."""
    where = f"line {line_number}"
    if not isinstance(raw, dict):
        problems.append(f"{where}: expected an object, got {type(raw).__name__}")
        return None

    achievement_id = str(raw.get("achievement_id", "")).strip()
    if not achievement_id:
        problems.append(f"{where}: missing 'achievement_id'")
        return None

    course_code = normalise_code(str(raw.get("course_code", "")))
    if not course_code:
        problems.append(f"{where}: missing 'course_code'")
        return None

    relevance_raw = raw.get("relevance")
    try:
        relevance = Relevance(relevance_raw)
    except ValueError:
        allowed = ", ".join(f"{item.value} ({item.name})" for item in Relevance)
        problems.append(f"{where}: relevance {relevance_raw!r} not one of {allowed}")
        return None

    provenance_raw = str(raw.get("provenance", ""))
    try:
        provenance = LabelProvenance(provenance_raw)
    except ValueError:
        allowed = ", ".join(item.value for item in LabelProvenance)
        problems.append(f"{where}: unknown provenance {provenance_raw!r} (allowed: {allowed})")
        return None

    labelled_on_raw = raw.get("labelled_on")
    labelled_on: date | None = None
    if labelled_on_raw:
        try:
            labelled_on = date.fromisoformat(str(labelled_on_raw))
        except ValueError:
            problems.append(f"{where}: 'labelled_on' must be ISO format, got {labelled_on_raw!r}")
            return None

    citing = provenance in (
        LabelProvenance.UMS_MAPPING_TABLE,
        LabelProvenance.COMMITTEE_APPROVED,
    )
    source = str(raw.get("source", "")).strip()
    if citing and not source:
        problems.append(
            f"{where}: provenance {provenance.value} claims an institutional source "
            f"but cites none - set 'source'"
        )
        return None

    return MappingLabel(
        achievement_id=achievement_id,
        course_code=course_code,
        relevance=relevance,
        provenance=provenance,
        labeller=str(raw.get("labeller", "")).strip(),
        labelled_on=labelled_on,
        note=str(raw.get("note", "")).strip(),
        source=source,
    )


def resolve(records: list[MappingLabel]) -> LabelSet:
    """Collapse an append-only record stream to one label per pair.

    A higher-authority provenance wins over a lower one regardless of order; within
    one provenance the later record wins, which is how a correction is made.

    The two cases are distinguished deliberately. A relabel by the same source is a
    *correction* and is counted in ``superseded_count``. Two different sources
    grading the same pair differently is a *disagreement*, and is surfaced as a
    LabelConflict for a human to settle - the same discipline the rule engine
    applies to contradictions inside the guide.
    """
    kept: dict[tuple[str, str], MappingLabel] = {}
    conflicts: list[LabelConflict] = []
    superseded = 0

    for record in records:
        existing = kept.get(record.pair)
        if existing is None:
            kept[record.pair] = record
            continue

        incoming_authority = PROVENANCE_AUTHORITY[record.provenance]
        existing_authority = PROVENANCE_AUTHORITY[existing.provenance]

        if incoming_authority < existing_authority:
            winner, loser = existing, record
        else:
            winner, loser = record, existing

        kept[record.pair] = winner
        if winner.provenance is loser.provenance:
            superseded += 1
        elif winner.relevance != loser.relevance:
            conflicts.append(
                LabelConflict(
                    achievement_id=record.achievement_id,
                    course_code=record.course_code,
                    kept=winner,
                    discarded=loser,
                )
            )

    return LabelSet(
        labels=tuple(kept.values()),
        conflicts=tuple(conflicts),
        superseded_count=superseded,
    )


def parse_labels(lines: list[str], source: str = "") -> LabelSet:
    """Validate JSONL lines into a resolved LabelSet, reporting every problem at once."""
    problems: list[str] = []
    records: list[MappingLabel] = []

    for line_number, line in enumerate(lines, start=1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as error:
            problems.append(f"line {line_number}: invalid JSON: {error}")
            continue
        label = _parse_label(raw, line_number, problems)
        if label is not None:
            records.append(label)

    if problems:
        raise LabelValidationError(problems, source)

    return resolve(records)


def load_labels(path: str | Path) -> LabelSet:
    """Load and resolve labels from a JSONL file. An absent file is an empty set."""
    path = Path(path)
    if not path.exists():
        return LabelSet(labels=())
    return parse_labels(path.read_text(encoding="utf-8").splitlines(), source=str(path))


def append_labels(path: str | Path, labels: list[MappingLabel]) -> int:
    """Append labels to the JSONL store, creating it if absent. Returns rows written."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for label in labels:
            handle.write(json.dumps(label.to_json(), ensure_ascii=False) + "\n")
    return len(labels)


def render_coverage(coverage: LabelCoverage, conflicts: tuple[LabelConflict, ...] = ()) -> str:
    """Plain-text label progress summary, for the console and the report."""
    if coverage.label_count == 0:
        return (
            "Labels: none yet. Stage C has no ground truth.\n"
            "  The UMS MOOC-to-course mapping table has been requested "
            "(docs/data_gaps.md item 3);\n"
            "  until it arrives, labels are hand-built toward "
            f"{LABEL_TARGET} pairs."
        )

    lines = [
        f"Labels: {coverage.label_count} resolved pairs "
        f"across {coverage.achievement_count} achievements",
        f"  positive (relevance > 0)   {coverage.positive_count:>4}",
        f"  evaluation-grade           {coverage.evaluation_grade_count:>4} "
        f"({coverage.progress_to_target:.0%} of the {LABEL_TARGET} target)",
        f"  unverified LLM proposals   {coverage.unverified_count:>4} "
        f"(excluded from every reported metric)",
        "  provenance:",
    ]
    lines.extend(
        f"    {name:<24} {count:>4}" for name, count in sorted(coverage.by_provenance.items())
    )
    lines.append("  relevance:")
    lines.extend(
        f"    {name:<24} {count:>4}" for name, count in sorted(coverage.by_relevance.items())
    )

    if conflicts:
        lines.append(f"  disagreements between sources: {len(conflicts)}")
        lines.extend(f"    {conflict.describe()}" for conflict in conflicts)

    if coverage.is_metric_grade:
        lines.append("  Metric-grade: yes - Stage C results measured here may be reported.")
    else:
        lines.append(f"  Metric-grade: NO - {coverage.blocking_reason}.")
    return "\n".join(lines)
