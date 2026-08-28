"""Measuring the document-type classifier, and rendering the comparison.

Accuracy alone is not enough on this task, for two reasons that are properties of
the problem rather than of any model:

* **The classes are not interchangeable.** Missing an internship completion letter
  removes a checklist requirement a student then never sees; missing a filler page
  costs nothing. Macro-averaged precision and recall, plus the per-class table,
  keep a rare class from being averaged away by a common one.
* **Abstention is a legitimate answer, and it is not a correct one.** A model that
  abstains on everything has perfect precision on the classes it still names.
  `abstention_rate` is reported beside the scores so a cautious model cannot look
  like an accurate one.

The confusion matrix is rendered as text rather than plotted, because it goes into
`experiments.md` and into a report that is read as a document. Which pairs a model
confuses is the finding; a heat map that has to be opened separately is not.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from src.models.doctype.dataset import PageDataset, add_ocr_noise

logger = logging.getLogger(__name__)


class Classifier(Protocol):
    """Anything with a name that can predict a label per page."""

    name: str

    def predict(self, texts: Sequence[str]) -> list[str]:
        """Return one class name per input page."""
        ...


@dataclass(frozen=True)
class ClassifierMetrics:
    """How one classifier did on one evaluation set."""

    model: str
    split: str
    sample_count: int
    accuracy: float
    macro_precision: float
    macro_recall: float
    macro_f1: float
    abstention_rate: float
    per_class: dict[str, dict[str, float]] = field(default_factory=dict)
    confusion: tuple[tuple[int, ...], ...] = ()
    confusion_labels: tuple[str, ...] = ()
    noise_rate: float = 0.0

    def headline(self) -> dict[str, float]:
        """The numbers that go in the summary table and the run record."""
        return {
            "accuracy": self.accuracy,
            "macro_f1": self.macro_f1,
            "macro_precision": self.macro_precision,
            "macro_recall": self.macro_recall,
            "abstention_rate": self.abstention_rate,
        }

    def worst_classes(self, count: int = 3) -> list[tuple[str, float]]:
        """The classes with the lowest F1. Where the next hour of work goes."""
        scored = [(name, scores.get("f1-score", 0.0)) for name, scores in self.per_class.items()]
        return sorted(scored, key=lambda item: item[1])[:count]


def evaluate_classifier(
    model: Classifier,
    texts: Sequence[str],
    labels: Sequence[str],
    split: str = "test",
    noise_rate: float = 0.0,
) -> ClassifierMetrics:
    """Score one classifier on one set of pages.

    `zero_division=0` on the report is deliberate: a class the model never predicts
    scores 0 precision, not an undefined value quietly rendered as 1.0. The
    baseline has several such classes by construction, and hiding them would
    flatter it.
    """
    from sklearn.metrics import confusion_matrix, precision_recall_fscore_support

    predictions = model.predict(list(texts))
    truth = list(labels)

    if len(predictions) != len(truth):  # pragma: no cover - a model contract violation
        raise ValueError(
            f"{model.name} returned {len(predictions)} predictions for {len(truth)} pages"
        )

    accuracy = sum(1 for a, b in zip(predictions, truth, strict=True) if a == b) / max(
        len(truth), 1
    )

    # Every label either side can emit, so the matrix is square and stable across
    # models - two confusion matrices with different row orders cannot be compared.
    label_names = tuple(sorted(set(truth) | set(predictions)))

    precision, recall, f1, support = precision_recall_fscore_support(
        truth, predictions, labels=list(label_names), zero_division=0
    )
    per_class = {
        name: {
            "precision": float(precision[index]),
            "recall": float(recall[index]),
            "f1-score": float(f1[index]),
            "support": float(support[index]),
        }
        for index, name in enumerate(label_names)
    }

    # Macro averages over the classes that actually occur in the truth, so a class
    # the generator did not produce cannot drag the mean down.
    present = [name for name in label_names if per_class[name]["support"] > 0]
    def _mean(key: str) -> float:
        return sum(per_class[name][key] for name in present) / max(len(present), 1)

    abstentions = sum(1 for a, b in zip(predictions, truth, strict=True)
                      if a == "unrecognised" and b != "unrecognised")
    matrix = confusion_matrix(truth, predictions, labels=list(label_names))

    return ClassifierMetrics(
        model=model.name,
        split=split,
        sample_count=len(truth),
        accuracy=accuracy,
        macro_precision=_mean("precision"),
        macro_recall=_mean("recall"),
        macro_f1=_mean("f1-score"),
        abstention_rate=abstentions / max(len(truth), 1),
        per_class=per_class,
        confusion=tuple(tuple(int(cell) for cell in row) for row in matrix),
        confusion_labels=label_names,
        noise_rate=noise_rate,
    )


def cross_validate(model_factory: Any, dataset: PageDataset, folds: int = 5, seed: int = 42):
    """Grouped k-fold scores, so no template straddles a fold boundary.

    `GroupKFold` on the template id rather than `StratifiedKFold` on the label: the
    point of cross-validating here is to estimate variance across *wordings*, and a
    fold split that leaves the same template on both sides estimates variance
    across nothing.
    """
    import numpy as np
    from sklearn.model_selection import GroupKFold

    texts = np.array(dataset.texts, dtype=object)
    labels = np.array(dataset.labels, dtype=object)
    groups = np.array(dataset.groups, dtype=object)

    distinct_groups = len(set(dataset.groups))
    folds = min(folds, distinct_groups)
    splitter = GroupKFold(n_splits=folds)

    scores: list[float] = []
    for train_index, test_index in splitter.split(texts, labels, groups):
        model = model_factory()
        model.fit(texts[train_index].tolist(), labels[train_index].tolist())
        metrics = evaluate_classifier(
            model, texts[test_index].tolist(), labels[test_index].tolist(), split="cv"
        )
        scores.append(metrics.macro_f1)

    mean = sum(scores) / max(len(scores), 1)
    spread = (sum((score - mean) ** 2 for score in scores) / max(len(scores) - 1, 1)) ** 0.5
    return mean, spread, scores


def noise_sweep(
    model: Classifier,
    dataset: PageDataset,
    rates: Sequence[float],
    seed: int = 42,
) -> list[ClassifierMetrics]:
    """Score one classifier across increasing OCR damage.

    The same pages at every rate, re-damaged from the same seed, so the curve shows
    the effect of noise and not the effect of a different sample.
    """
    results = []
    for rate in rates:
        rng = random.Random(seed)
        texts = [add_ocr_noise(page.text, rate, rng) for page in dataset.pages]
        results.append(
            evaluate_classifier(
                model, texts, dataset.labels, split=f"noise={rate:.2f}", noise_rate=rate
            )
        )
    return results


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """A plain aligned table. Same shape as the Stage C report's."""
    widths = [
        max(len(str(header[index])), *(len(str(row[index])) for row in rows))
        if rows
        else len(str(header[index]))
        for index in range(len(header))
    ]
    lines = ["  ".join(str(cell).ljust(widths[index]) for index, cell in enumerate(header))]
    lines.append("  ".join("-" * width for width in widths))
    for row in rows:
        lines.append("  ".join(str(cell).ljust(widths[index]) for index, cell in enumerate(row)))
    return "\n".join(lines)


def render_comparison(results: Sequence[ClassifierMetrics], caveat: str = "") -> str:
    """The model-versus-baseline table.

    The caveat line is printed with the table and not below it in a footnote,
    because a table that is copied out of a terminal takes its caveat with it only
    if the caveat is inside the block.
    """
    rows = [
        [
            item.model,
            item.split,
            f"{item.accuracy:.3f}",
            f"{item.macro_precision:.3f}",
            f"{item.macro_recall:.3f}",
            f"{item.macro_f1:.3f}",
            f"{item.abstention_rate:.3f}",
            str(item.sample_count),
        ]
        for item in results
    ]
    table = _table(
        ["model", "split", "accuracy", "macro P", "macro R", "macro F1", "abstain", "n"],
        rows,
    )
    return f"{table}\n\n{caveat}" if caveat else table


def render_per_class(metrics: ClassifierMetrics) -> str:
    """The per-class table, sorted worst F1 first."""
    rows = [
        [
            name,
            f"{scores['precision']:.3f}",
            f"{scores['recall']:.3f}",
            f"{scores['f1-score']:.3f}",
            f"{int(scores['support'])}",
        ]
        for name, scores in sorted(
            metrics.per_class.items(), key=lambda item: item[1]["f1-score"]
        )
        if scores["support"] > 0
    ]
    return _table(["class", "precision", "recall", "f1", "support"], rows)


def render_confusion(metrics: ClassifierMetrics, width: int = 4) -> str:
    """The confusion matrix as text, rows = truth, columns = prediction.

    Class names are abbreviated to their initials because thirteen full names do
    not fit on a terminal line, and a legend follows so nothing is guessed at.
    """
    labels = metrics.confusion_labels
    abbreviations = _unique_abbreviations(labels)
    short = [abbreviations[name] for name in labels]
    header = " " * (max(len(item) for item in short) + 2) + "".join(
        item.rjust(width) for item in short
    )
    name_width = max(len(item) for item in short) + 2
    lines = [header]
    for index, row in enumerate(metrics.confusion):
        cells = "".join(str(cell).rjust(width) for cell in row)
        lines.append(short[index].ljust(name_width) + cells)
    lines.append("")
    lines.append("legend: " + ", ".join(f"{a}={b}" for a, b in zip(short, labels, strict=True)))
    return "\n".join(lines)


def render_noise_sweep(results: Sequence[ClassifierMetrics]) -> str:
    """The robustness curve as a table: macro F1 against OCR damage."""
    rows = [
        [f"{item.noise_rate:.2f}", f"{item.accuracy:.3f}", f"{item.macro_f1:.3f}",
         f"{item.abstention_rate:.3f}"]
        for item in results
    ]
    return _table(["noise rate", "accuracy", "macro F1", "abstain"], rows)


def _unique_abbreviations(labels: Sequence[str]) -> dict[str, str]:
    """Short, *distinct* labels for the confusion matrix axes.

    Initials alone collide - patent and publication are both "p", undertaking and
    unrecognised are both "u" - and two matrix rows sharing a name is worse than a
    wide matrix, because it is read as a single class and quietly misinterpreted.
    Colliding initials are extended with letters from the class name until they
    separate.
    """
    by_initials: dict[str, list[str]] = {}
    for name in labels:
        initials = "".join(part[0] for part in name.split("_") if part)
        by_initials.setdefault(initials, []).append(name)

    mapping: dict[str, str] = {}
    for initials, names in by_initials.items():
        if len(names) == 1:
            mapping[names[0]] = initials
            continue
        for name in names:
            tail = name.split("_")[-1]
            length = 1
            candidate = initials + tail[1 : 1 + length]
            while candidate in mapping.values() and length < len(tail):
                length += 1
                candidate = initials + tail[1 : 1 + length]
            mapping[name] = candidate
    return mapping


__all__ = [
    "Classifier",
    "ClassifierMetrics",
    "cross_validate",
    "evaluate_classifier",
    "noise_sweep",
    "render_comparison",
    "render_confusion",
    "render_noise_sweep",
    "render_per_class",
]
