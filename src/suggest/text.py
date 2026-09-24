"""The two learned routes, for documents whose type was not recognised.

``rules.py`` answers from what a document *is*. These answer from what it *says*,
which is weaker and is meant to be: they exist for the case where the extraction
cascade could not identify the layout, and the wording on the page is the only
signal left.

Both are scored against the same fixtures as the rule route in ``evaluate.py``,
because the interesting question is not whether either works but **where each one
stops working**. A result showing that TF-IDF matches the rule route on recognised
documents and beats it on unrecognised ones is the method-selection argument in
design rules §4 made concrete rather than asserted.

Neither is fitted on the documents. The vectoriser and the encoder both see only
the category descriptions in ``descriptors.py``; a document is transformed, never
fitted on. Fitting on the evaluation documents would leak them into the model and
turn every figure here into a measurement of memory (design rules §13).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import Category
from src.suggest.descriptors import corpus
from src.suggest.schema import CategorySuggestion, Evidence, Reason, SuggestionSet

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

# Below this, a resemblance is too weak to show a student as a suggestion. Set by
# looking at where the fixtures' scores separate, and recorded rather than tuned
# per run: a threshold chosen after seeing the answer is not a threshold.
MIN_TEXT_SCORE = 0.05


@dataclass(frozen=True)
class Scored:
    """One category and how strongly the text resembled it."""

    category: Category
    score: float


def _rank_to_suggestions(
    document_id: str, scored: list[Scored], method: str, detail_prefix: str
) -> SuggestionSet:
    """Turn scored categories into a ranked suggestion set."""
    keep = [item for item in scored if item.score >= MIN_TEXT_SCORE]
    suggestions = tuple(
        CategorySuggestion(
            category=item.category,
            score=round(item.score, 4),
            reasons=(
                Reason(
                    evidence=Evidence.TEXT_MATCH,
                    # In the student's words: the category's name, not its key, and
                    # no similarity score - the ranking already carries that.
                    detail=(
                        f"{detail_prefix} the published rules for "
                        f"{CATEGORY_LABELS.get(item.category, item.category.value)}"
                    ),
                    weight=item.score,
                ),
            ),
        )
        for item in sorted(keep, key=lambda item: (-item.score, item.category.value))
    )
    notes = (
        ()
        if suggestions
        else (
            "The wording on this document does not resemble any published category "
            "strongly enough to suggest one. Choosing a category yourself works "
            "exactly as well.",
        )
    )
    return SuggestionSet(
        document_id=document_id, suggestions=suggestions, method=method, notes=notes
    )


class TfidfSuggester:
    """Term-overlap between the document and each category description.

    The baseline the encoder has to beat. It is not a placeholder: a certificate
    naming NPTEL, or a statement naming an income tax return, overlaps the right
    description on exactly the words that matter, and no embedding is needed to
    see it.
    """

    name = "tfidf"

    def __init__(self) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer

        self._pairs = corpus()
        self._vectorizer = TfidfVectorizer(
            stop_words="english",
            ngram_range=(1, 2),
            sublinear_tf=True,
        )
        # Fitted on the category descriptions only. A document is transformed.
        self._matrix = self._vectorizer.fit_transform(text for _, text in self._pairs)

    def rank(self, text: str) -> list[Scored]:
        """Score every described category against one document's text."""
        from sklearn.metrics.pairwise import cosine_similarity

        if not text.strip():
            return []
        scores = cosine_similarity(self._vectorizer.transform([text]), self._matrix)[0]
        return [
            Scored(category=category, score=float(score))
            for (category, _), score in zip(self._pairs, scores, strict=True)
        ]

    def suggest(self, document_id: str, text: str) -> SuggestionSet:
        """Rank the categories one document's wording resembles."""
        return _rank_to_suggestions(
            document_id, self.rank(text), self.name, "Its wording is close to"
        )


class EmbeddingSuggester:
    """Sentence embeddings, compared by cosine similarity.

    Zero-shot. Nothing is fine-tuned, because there is nothing yet to fine-tune on
    - the labelled set is a few dozen fixtures, and training on it would report the
    fixtures back. This is the same position Stage C is in, for the same reason.
    """

    def __init__(
        self, model_name: str = DEFAULT_EMBEDDING_MODEL, device: str | None = None
    ) -> None:
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.name = f"embedding[{model_name.split('/')[-1]}]"
        self._pairs = corpus()
        self._model = SentenceTransformer(model_name, device=device or _preferred_device())
        self._matrix = self._model.encode(
            [text for _, text in self._pairs], normalize_embeddings=True
        )

    def rank(self, text: str) -> list[Scored]:
        """Score every described category against one document's text."""
        if not text.strip():
            return []
        vector = self._model.encode([text], normalize_embeddings=True)[0]
        scores = self._matrix @ vector
        return [
            Scored(category=category, score=float(score))
            for (category, _), score in zip(self._pairs, scores, strict=True)
        ]

    def suggest(self, document_id: str, text: str) -> SuggestionSet:
        """Rank the categories one document's wording resembles."""
        return _rank_to_suggestions(
            document_id, self.rank(text), self.name, "Its meaning is close to"
        )


class RandomSuggester:
    """A seeded shuffle. The floor every other route is reported against.

    Included for the same reason Stage C includes one: without it, "the encoder
    scored 0.6" is a number with nothing to compare against, and design rules §13
    asks for a baseline beside every model claim.
    """

    name = "random"

    def __init__(self, seed: int = 42) -> None:
        import random

        self._random = random.Random(seed)
        self._categories = [category for category, _ in corpus()]

    def rank(self, text: str) -> list[Scored]:
        """Score every category at random, reproducibly."""
        return [
            Scored(category=category, score=self._random.random())
            for category in self._categories
        ]

    def suggest(self, document_id: str, text: str) -> SuggestionSet:
        """Rank the categories at random."""
        return _rank_to_suggestions(
            document_id, self.rank(text), self.name, "Chosen at random over"
        )


def _preferred_device() -> str:
    """CUDA where it exists, CPU otherwise."""
    try:
        import torch
    except ImportError:  # pragma: no cover - declared dependency
        return "cpu"
    return "cuda" if torch.cuda.is_available() else "cpu"
