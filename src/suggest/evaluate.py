"""Scoring the routes against each other on the same documents.

The measurement that matters is not which route is best overall. It is **where
each route stops working**, so every figure is reported three times: over all
documents, over the ones whose type the cascade recognised, and over the ones it
did not. A route that wins on the whole set while losing on the half that actually
needs it would look good and be useless.

Metrics, all on a label *set* rather than a single label, because a document can
honestly support several categories:

* **top-1** - the leading suggestion is one the document could support.
* **top-3** - any of the first three is.
* **coverage** - the route produced any suggestion at all. A route that answers
  nothing is not accurate, it is silent, and averaging silence as a miss would
  hide the difference.

Nothing here is fitted on these documents, and nothing may be tuned against them
after reading the numbers. ``is_reportable`` returns False while the fixtures are
synthetic, and the rendered table says so on its own face (design rules §13).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from src.schemas import Category
from src.suggest.fixtures import BLOCKING_REASON, DOCUMENTS, SYNTHETIC, LabelledDocument
from src.suggest.rules import suggest_from_extraction
from src.suggest.schema import SuggestionSet


class Suggester(Protocol):
    """Anything that can rank categories for one document."""

    name: str

    def suggest(self, document_id: str, text: str) -> SuggestionSet:
        """Rank the categories this document could support."""
        ...


class RuleSuggester:
    """The rule route, wrapped so it scores through the same interface.

    It ignores ``text`` entirely, which is the point: it reads what a document
    *is*, and on an unrecognised document it has nothing and says so.
    """

    name = "rules"

    def __init__(self, documents: tuple[LabelledDocument, ...] = DOCUMENTS) -> None:
        self._by_id = {item.document_id: item for item in documents}

    def suggest(self, document_id: str, text: str) -> SuggestionSet:
        """Rank from the document's type and fields."""
        document = self._by_id[document_id]
        return suggest_from_extraction(document.to_extraction())


@dataclass(frozen=True)
class Metrics:
    """How one route did on one slice of the fixture set."""

    route: str
    slice_name: str
    document_count: int
    top_1: float
    top_3: float
    coverage: float
    misses: tuple[str, ...] = ()

    def row(self) -> str:
        """One line of the comparison table."""
        return (
            f"{self.route:<28} {self.slice_name:<14} {self.document_count:>4} "
            f"{self.top_1:>7.2f} {self.top_3:>7.2f} {self.coverage:>9.2f}"
        )


@dataclass(frozen=True)
class Report:
    """Every route on every slice, with the reportability gate attached."""

    metrics: list[Metrics] = field(default_factory=list)
    is_synthetic: bool = SYNTHETIC

    @property
    def is_reportable(self) -> bool:
        """False while any input is invented. Enforced, not remembered."""
        return not self.is_synthetic

    def blocking_reasons(self) -> tuple[str, ...]:
        """Why these numbers may not go in the report as results."""
        return () if self.is_reportable else (BLOCKING_REASON,)

    def best_on(self, slice_name: str, metric: str = "top_1") -> Metrics | None:
        """The strongest route on one slice."""
        candidates = [item for item in self.metrics if item.slice_name == slice_name]
        return max(candidates, key=lambda item: getattr(item, metric), default=None)


def score(
    suggester: Suggester, documents: tuple[LabelledDocument, ...], slice_name: str
) -> Metrics:
    """Score one route over one set of documents."""
    if not documents:
        return Metrics(suggester.name, slice_name, 0, 0.0, 0.0, 0.0)

    hits_1 = 0
    hits_3 = 0
    answered = 0
    misses: list[str] = []

    for document in documents:
        result = suggester.suggest(document.document_id, document.text)
        ranked = [item.category for item in result.ranked(3)]
        if ranked:
            answered += 1
        if ranked and ranked[0] in document.accepts:
            hits_1 += 1
        elif ranked:
            misses.append(f"{document.document_id}: said {ranked[0].value}")
        else:
            misses.append(f"{document.document_id}: no suggestion")
        if any(category in document.accepts for category in ranked):
            hits_3 += 1

    total = len(documents)
    return Metrics(
        route=suggester.name,
        slice_name=slice_name,
        document_count=total,
        top_1=hits_1 / total,
        top_3=hits_3 / total,
        coverage=answered / total,
        misses=tuple(misses),
    )


def compare(
    suggesters: list[Suggester], documents: tuple[LabelledDocument, ...] = DOCUMENTS
) -> Report:
    """Score every route on all three slices."""
    typed = tuple(item for item in documents if item.is_typed)
    untyped = tuple(item for item in documents if not item.is_typed)

    metrics: list[Metrics] = []
    for suggester in suggesters:
        metrics.append(score(suggester, documents, "all"))
        metrics.append(score(suggester, typed, "type known"))
        metrics.append(score(suggester, untyped, "type unknown"))
    return Report(metrics=metrics)


def render(report: Report) -> str:
    """The comparison table, with the gate visible above it."""
    header = (
        f"{'route':<28} {'slice':<14} {'docs':>4} {'top-1':>7} {'top-3':>7} {'coverage':>9}"
    )
    lines = [header, "-" * len(header)]
    lines.extend(item.row() for item in report.metrics)

    lines.append("")
    if report.is_reportable:
        lines.append("Reportable.")
    else:
        lines.append("Reportable: NO. These are wiring checks, not results.")
        lines.extend(f"  - {reason}" for reason in report.blocking_reasons())

    lines.append("")
    lines.append(
        "top-1  the leading suggestion is a category this document could support."
    )
    lines.append("top-3  any of the first three is.")
    lines.append("coverage  the route produced any suggestion at all.")
    lines.append(
        "A document may honestly belong to several categories, so a hit is membership "
        "of the label set, not equality with one label."
    )
    return "\n".join(lines)


def label_summary() -> str:
    """What the fixture set contains, before any route touches it."""
    per_category: dict[Category, int] = {}
    for document in DOCUMENTS:
        for category in document.accepts:
            per_category[category] = per_category.get(category, 0) + 1

    typed_count = sum(1 for item in DOCUMENTS if item.is_typed)
    lines = [
        f"{len(DOCUMENTS)} labelled document(s): "
        f"{typed_count} with a recognised type, {len(DOCUMENTS) - typed_count} without.",
        "Acceptable categories per document: "
        f"{sum(len(item.accepts) for item in DOCUMENTS) / len(DOCUMENTS):.1f} on average.",
        "Documents accepting each category:",
    ]
    for category in sorted(per_category, key=lambda item: item.value):
        lines.append(f"  {category.value:<32} {per_category[category]}")
    return "\n".join(lines)
