"""Combining the learned classifier with the keyword table it was meant to replace.

Neither component is strictly better than the other and the evaluation says so.
The keyword table is exact on the phrasings it knows and silent on everything
else - high precision where it fires, no recall where it does not. The learned
model generalises to unseen wordings but abstains when its margin is thin.

Those two failure shapes are complementary, so the interesting question is not
"which model wins" but "which order of consultation wins", and that is a question
with an answer rather than an opinion. Both orders are implemented here and both
are measured in `scripts/train_doctype.py`; whichever scores best on the
unseen-template split is what `infer.py` actually uses.

The order matters because it decides who breaks the tie:

* :class:`ModelThenKeyword` trusts the model unless it abstains. It inherits the
  model's generalisation and uses the keyword table only to rescue abstentions.
* :class:`KeywordThenModel` trusts the exact phrase match first. It inherits the
  keyword table's precision on documents that use standard wording, and falls back
  to the model for everything else.

Both abstain if both components do. That is deliberate: an abstention becomes
"unrecognised", which leaves a checklist requirement standing and costs a reviewer
one glance, while a confident wrong type silently removes a requirement a student
then never sees.
"""

from __future__ import annotations

from collections.abc import Sequence

from src.extraction.schema import DocumentType
from src.models.doctype.baseline import KeywordBaseline
from src.models.doctype.evaluate import Classifier

ABSTAIN = DocumentType.UNRECOGNISED.value


class ModelThenKeyword:
    """Ask the model; fall back to the keyword table when it abstains."""

    def __init__(self, model: Classifier, keywords: KeywordBaseline | None = None) -> None:
        self.model = model
        self.keywords = keywords or KeywordBaseline()
        self.name = f"hybrid[{model.name} -> keyword]"

    def fit(self, texts: Sequence[str], labels: Sequence[str]) -> ModelThenKeyword:
        """Fit the learned component. The keyword table has nothing to fit."""
        self.model.fit(texts, labels)  # type: ignore[attr-defined]
        return self

    def predict(self, texts: Sequence[str]) -> list[str]:
        """Model predictions, with keyword predictions filling the abstentions."""
        texts = list(texts)
        primary = self.model.predict(texts)
        # Only the abstained pages are re-read, so the keyword table costs nothing
        # on the pages the model already settled.
        pending = [index for index, label in enumerate(primary) if label == ABSTAIN]
        if not pending:
            return primary
        rescued = self.keywords.predict([texts[index] for index in pending])
        for index, label in zip(pending, rescued, strict=True):
            primary[index] = label
        return primary


class KeywordThenModel:
    """Ask the keyword table; fall back to the model when it finds no marker."""

    def __init__(self, model: Classifier, keywords: KeywordBaseline | None = None) -> None:
        self.model = model
        self.keywords = keywords or KeywordBaseline()
        self.name = f"hybrid[keyword -> {model.name}]"

    def fit(self, texts: Sequence[str], labels: Sequence[str]) -> KeywordThenModel:
        """Fit the learned component."""
        self.model.fit(texts, labels)  # type: ignore[attr-defined]
        return self

    def predict(self, texts: Sequence[str]) -> list[str]:
        """Keyword predictions, with model predictions filling the gaps."""
        texts = list(texts)
        primary = self.keywords.predict(texts)
        pending = [index for index, label in enumerate(primary) if label == ABSTAIN]
        if not pending:
            return primary
        rescued = self.model.predict([texts[index] for index in pending])
        for index, label in zip(pending, rescued, strict=True):
            primary[index] = label
        return primary


__all__ = ["ABSTAIN", "KeywordThenModel", "ModelThenKeyword"]
