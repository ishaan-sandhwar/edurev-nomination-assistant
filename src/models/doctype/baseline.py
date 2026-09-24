"""The baseline the classifier has to beat: the keyword table already in the code.

`src/extraction/pipeline.py` classifies a page by looking for one of about a dozen
marker phrases. That is the system's current behaviour, it is free, and it is
completely interpretable - so it is the honest baseline, and design rules §13
requires a claim to be measured against one.

Wrapping it as an estimator rather than calling it directly is what makes the
comparison fair: baseline and model go through the same evaluation function, the
same splits, the same noise sweep and the same metric code. A baseline scored by
different machinery is not a baseline.

Two properties of this baseline are worth predicting before the numbers arrive,
because they say what a model would have to be *for*:

* It cannot be wrong in an interesting way on the phrasings it knows. A page
  containing "has successfully completed" is a MOOC certificate and that is that.
* It abstains constantly. Anything phrased differently falls through to
  UNRECOGNISED, which on a 13-class problem caps its recall well below its
  precision. Recall is what a merged packet needs.
"""

from __future__ import annotations

from collections.abc import Sequence

from src.extraction.pipeline import TYPE_MARKERS, classify
from src.extraction.schema import DocumentType
from src.models.doctype.dataset import CLASSES


class KeywordBaseline:
    """The published keyword table, as a fit/predict estimator.

    `fit` accepts and ignores its arguments. It exists so this class can be passed
    anywhere a scikit-learn estimator is expected; there is nothing to learn, and
    pretending otherwise by storing the training data would invite somebody to
    later "improve" the baseline into something that is no longer the system's
    actual current behaviour.
    """

    name = "keyword-baseline"

    def __init__(self) -> None:
        self.classes_ = tuple(document_type.value for document_type, _ in TYPE_MARKERS)

    def fit(self, texts: Sequence[str], labels: Sequence[str]) -> KeywordBaseline:
        """No-op. The keyword table is written by hand, not learned."""
        return self

    def predict(self, texts: Sequence[str]) -> list[str]:
        """Classify each page with the existing marker table."""
        return [classify(text).value for text in texts]

    @property
    def covered_classes(self) -> tuple[str, ...]:
        """Classes the marker table can ever emit.

        Anything outside this set is unreachable for the baseline, which is the
        structural reason its macro recall is capped - useful to state alongside
        the score so the gap is not read as the model being clever.
        """
        return self.classes_

    @property
    def unreachable_classes(self) -> tuple[str, ...]:
        """Classes no marker can produce. These are automatic misses.

        Only the classes the classifier is measured on count. A payment receipt is
        typed after the table (``pipeline.is_payment_receipt``) and is no class in
        the generated set, so it is no miss either.
        """
        covered = set(self.classes_)
        return tuple(
            item.value
            for item in CLASSES
            if item.value not in covered and item is not DocumentType.UNRECOGNISED
        )


__all__ = ["KeywordBaseline"]
