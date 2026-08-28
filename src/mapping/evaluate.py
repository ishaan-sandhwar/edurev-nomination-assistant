"""Ranking metrics for Stage C, and the gate that decides whether they may be reported.

Retrieval quality is measured with Precision@1, Recall@k, MRR and nDCG@k, macro-
averaged over achievements. Macro rather than micro: an achievement with eleven
labelled courses should not count eleven times as much as one with two.

Two honesty properties are built in rather than remembered.

**Unjudged is treated as irrelevant.** With hand-built sparse labels this is the
standard convention, and it *understates* every retriever equally: a genuinely good
course that nobody has labelled scores zero. The bias is toward pessimism and it
falls on all systems alike, so the comparison between them stays fair even while
the absolute numbers are floors. Any absolute figure quoted from this module must
be quoted as a floor.

**Nothing is reportable until every input is.** ``RetrievalReport.is_reportable`` is
the conjunction of the corpus, descriptor and label gates. Numbers computed on a
synthetic fixture are wiring checks; the report says so in its own rendering, so a
figure cannot be lifted out of a console log into a document by accident.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from src.mapping.achievements import DescriptorSet
from src.mapping.corpus import CourseCorpus
from src.mapping.labels import LabelProvenance, LabelSet
from src.mapping.retrieval import Retriever

DEFAULT_K_VALUES = (1, 3, 5, 10)


@dataclass(frozen=True)
class RetrievalMetrics:
    """Macro-averaged ranking metrics for one retriever."""

    retriever: str
    query_count: int  # achievements actually scored
    skipped_count: int  # achievements with no positive label, so nothing to retrieve
    precision_at_1: float
    mrr: float
    recall_at_k: dict[int, float] = field(default_factory=dict)
    ndcg_at_k: dict[int, float] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalReport:
    """Every retriever's metrics, plus whether any of it may be reported."""

    metrics: tuple[RetrievalMetrics, ...]
    k_values: tuple[int, ...]
    is_reportable: bool
    blocking_reasons: tuple[str, ...] = ()

    def best_by(self, metric: str = "mrr") -> RetrievalMetrics | None:
        """The retriever with the highest value of the named scalar metric."""
        if not self.metrics:
            return None
        return max(self.metrics, key=lambda item: getattr(item, metric))


def discounted_cumulative_gain(relevances: list[int], k: int) -> float:
    """DCG@k with exponential gain: sum of (2^rel - 1) / log2(rank + 1)."""
    return sum(
        (2**relevance - 1) / math.log2(rank + 1)
        for rank, relevance in enumerate(relevances[:k], start=1)
    )


def normalised_dcg(relevances: list[int], ideal: list[int], k: int) -> float:
    """nDCG@k. Zero when no positive judgement exists to rank."""
    ideal_gain = discounted_cumulative_gain(sorted(ideal, reverse=True), k)
    if ideal_gain == 0:
        return 0.0
    return discounted_cumulative_gain(relevances, k) / ideal_gain


def evaluate_retriever(
    retriever: Retriever,
    descriptors: DescriptorSet,
    labels: LabelSet,
    k_values: tuple[int, ...] = DEFAULT_K_VALUES,
) -> RetrievalMetrics:
    """Score one retriever over every achievement that has a positive label.

    Achievements with only negative labels are skipped and counted: there is
    nothing for a ranker to find, so including them would drag every metric toward
    zero for a reason that has nothing to do with the retriever.
    """
    judgements = labels.qrels()
    depth = max(k_values)

    precision_at_1: list[float] = []
    reciprocal_ranks: list[float] = []
    recall_sums: dict[int, list[float]] = {k: [] for k in k_values}
    ndcg_sums: dict[int, list[float]] = {k: [] for k in k_values}
    skipped = 0

    for descriptor in descriptors:
        pairs = judgements.get(descriptor.achievement_id, {})
        positive_grades = [grade for grade in pairs.values() if grade > 0]
        if not positive_grades:
            skipped += 1
            continue

        ranked = retriever.rank(descriptor.query_text(), k=depth)
        graded = [pairs.get(item.course_code, 0) for item in ranked]

        precision_at_1.append(1.0 if graded and graded[0] > 0 else 0.0)

        first_hit = next((rank for rank, grade in enumerate(graded, start=1) if grade > 0), 0)
        reciprocal_ranks.append(1.0 / first_hit if first_hit else 0.0)

        for k in k_values:
            found = sum(1 for grade in graded[:k] if grade > 0)
            recall_sums[k].append(found / len(positive_grades))
            ndcg_sums[k].append(normalised_dcg(graded, positive_grades, k))

    def mean(values: list[float]) -> float:
        """Arithmetic mean, zero on an empty list."""
        return sum(values) / len(values) if values else 0.0

    return RetrievalMetrics(
        retriever=retriever.name,
        query_count=len(precision_at_1),
        skipped_count=skipped,
        precision_at_1=mean(precision_at_1),
        mrr=mean(reciprocal_ranks),
        recall_at_k={k: mean(values) for k, values in recall_sums.items()},
        ndcg_at_k={k: mean(values) for k, values in ndcg_sums.items()},
    )


def reportability_reasons(
    corpus: CourseCorpus, descriptors: DescriptorSet, labels: LabelSet
) -> tuple[str, ...]:
    """Every reason the inputs cannot carry a reported number. Empty when they can.

    The label reason is read from the full set rather than the evaluation split
    when the set contains generated fixtures. The split would be empty in that
    case, and an empty split reports "every label is unverified LLM output" - true
    of an empty set and misleading about this one.
    """
    generated = labels.coverage().by_provenance.get(LabelProvenance.GENERATED.value, 0)
    label_reason = (
        labels.coverage().blocking_reason
        if generated
        else labels.evaluation_split().coverage().blocking_reason
    )
    reasons = []
    for name, blocking in (
        ("corpus", corpus.coverage().blocking_reason),
        ("descriptors", descriptors.coverage().blocking_reason),
        ("labels", label_reason),
    ):
        if blocking:
            reasons.append(f"{name}: {blocking}")
    return tuple(reasons)


def evaluate_retrievers(
    retrievers: list[Retriever],
    corpus: CourseCorpus,
    descriptors: DescriptorSet,
    labels: LabelSet,
    k_values: tuple[int, ...] = DEFAULT_K_VALUES,
    score_on_all_labels: bool = False,
) -> RetrievalReport:
    """Score every retriever on the same queries and labels, and gate the result.

    Only the evaluation split of the labels is used by default, so unverified LLM
    proposals can sit in the store without ever reaching a metric.

    `score_on_all_labels` opts a run into scoring against labels the split would
    exclude - which is what the stand-in corpus needs, since its labels are
    generated fixtures and the split of them is empty. It is a deliberate, named
    argument rather than a default because it changes what the numbers rest on.
    It does **not** open the gate: `is_reportable` is computed from the same
    `reportability_reasons`, and a generated label set fails it either way. The
    flag decides whether a run produces numbers at all, never whether they may be
    quoted.
    """
    evaluation_labels = labels if score_on_all_labels else labels.evaluation_split()
    reasons = reportability_reasons(corpus, descriptors, labels)
    metrics = tuple(
        evaluate_retriever(retriever, descriptors, evaluation_labels, k_values)
        for retriever in retrievers
    )
    return RetrievalReport(
        metrics=metrics,
        k_values=k_values,
        is_reportable=not reasons,
        blocking_reasons=reasons,
    )


def render_report(report: RetrievalReport) -> str:
    """Plain-text comparison table across retrievers, with its provenance banner."""
    if not report.metrics:
        return "No retrievers evaluated."

    k_values = report.k_values
    header = ["retriever", "P@1", "MRR"]
    header += [f"R@{k}" for k in k_values]
    header += [f"nDCG@{k}" for k in k_values]

    name_width = max(len("retriever"), max(len(item.retriever) for item in report.metrics))
    column_width = 8

    def row(cells: list[str]) -> str:
        """Format one table row with a wide first column."""
        first, *rest = cells
        return f"{first:<{name_width}}  " + "  ".join(f"{cell:>{column_width}}" for cell in rest)

    lines = [row(header), row(["-" * name_width] + ["-" * column_width] * (len(header) - 1))]
    for item in report.metrics:
        cells = [item.retriever, f"{item.precision_at_1:.3f}", f"{item.mrr:.3f}"]
        cells += [f"{item.recall_at_k[k]:.3f}" for k in k_values]
        cells += [f"{item.ndcg_at_k[k]:.3f}" for k in k_values]
        lines.append(row(cells))

    first = report.metrics[0]
    lines.append("")
    lines.append(
        f"Scored on {first.query_count} achievement(s); "
        f"{first.skipped_count} skipped for having no positive label."
    )
    lines.append("Unjudged courses count as irrelevant, so every figure is a floor.")

    if report.is_reportable:
        lines.append("Reportable: yes.")
    else:
        lines.append("Reportable: NO. These are wiring checks, not results.")
        lines.extend(f"  - {reason}" for reason in report.blocking_reasons)
    return "\n".join(lines)
