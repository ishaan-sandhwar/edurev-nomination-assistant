"""Fitting the document-type classifier, and the two models that were tried.

Both models are deliberately small. The task is 13-way classification of a page
of mostly formulaic text, the packets that would justify something larger have not
arrived, and a model whose training run cannot be repeated on the author's laptop
in under a minute is a model nobody will retrain when the real data lands.

**`TfidfDocTypeClassifier`** - word and character n-grams into logistic
regression, inside one scikit-learn `Pipeline`. The pipeline is not decoration:
fitting the vectoriser outside it and transforming the test set with the same
fitted object is the standard way this task leaks, and a `Pipeline` inside
`cross_val_score` cannot do it. Character n-grams are there for the OCR noise -
a word-level model loses a token when a space is inserted into it, a character
model mostly does not.

**`EmbeddingDocTypeClassifier`** - the same linear head over sentence-transformer
embeddings, which is what the GPU is for and what tells us whether the lexical
model is leaving anything on the table. It is optional at import time so that
Stage A can classify a page on a machine with no torch installed.

Both abstain. `min_confidence` turns a low-margin prediction into UNRECOGNISED
rather than a confident guess, because the consumer of this label is a checklist
that tells a student which document is missing: a page silently mistyped as an
offer letter removes a real requirement from that list, while an abstention leaves
it in place and costs one manual glance. The two errors are not interchangeable,
which is the same argument design rules §8 makes about the descoped integrity
classifier.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from config import DocTypeConfig
from src.extraction.schema import DocumentType

logger = logging.getLogger(__name__)

# Below this maximum class probability the classifier declines to name a type.
# Chosen as "the model is barely above a coin flip between its top two classes"
# rather than tuned on the test set, which would make the reported number
# optimistic by exactly the amount it was tuned by.
DEFAULT_MIN_CONFIDENCE = 0.45


class TfidfDocTypeClassifier:
    """Word + character n-grams into a linear model, with an abstention rule."""

    def __init__(
        self,
        config: DocTypeConfig | None = None,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
    ) -> None:
        self.config = config or DocTypeConfig()
        self.min_confidence = min_confidence
        self.name = "tfidf-logreg"
        self.pipeline = build_tfidf_pipeline(self.config)

    def fit(self, texts: Sequence[str], labels: Sequence[str]) -> TfidfDocTypeClassifier:
        """Fit the vectorisers and the classifier together."""
        self.pipeline.fit(list(texts), list(labels))
        return self

    def predict(self, texts: Sequence[str]) -> list[str]:
        """Predict a class per page, abstaining below `min_confidence`."""
        probabilities = self.pipeline.predict_proba(list(texts))
        classes = list(self.pipeline.classes_)
        predictions = []
        for row in probabilities:
            best = int(row.argmax())
            if row[best] < self.min_confidence:
                predictions.append(DocumentType.UNRECOGNISED.value)
            else:
                predictions.append(classes[best])
        return predictions

    def predict_proba(self, texts: Sequence[str]) -> Any:
        """Raw class probabilities, for the calibration and abstention analysis."""
        return self.pipeline.predict_proba(list(texts))

    @property
    def classes_(self) -> list[str]:
        """Classes the fitted model can emit."""
        return list(self.pipeline.classes_)


class EmbeddingDocTypeClassifier:
    """Sentence-transformer embeddings into the same linear head.

    Kept structurally identical to the TF-IDF model - same head, same abstention,
    same interface - so the comparison isolates the representation. Two models that
    differed in three ways at once would not tell us which way mattered.
    """

    def __init__(
        self,
        config: DocTypeConfig | None = None,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
        device: str | None = None,
    ) -> None:
        self.config = config or DocTypeConfig()
        self.min_confidence = min_confidence
        self.device = device
        self.name = f"embedding-logreg[{self.config.embedding_model.split('/')[-1]}]"
        self._encoder = None
        self._head = None

    @staticmethod
    def available() -> bool:
        """True when sentence-transformers is importable."""
        try:
            import sentence_transformers  # noqa: F401
        except ImportError:
            return False
        return True

    def _encoder_model(self):
        """Load the encoder once, on first use."""
        if self._encoder is None:
            from sentence_transformers import SentenceTransformer

            from config import preferred_device

            device = self.device or preferred_device()
            logger.info("Loading %s on %s", self.config.embedding_model, device)
            self._encoder = SentenceTransformer(self.config.embedding_model, device=device)
        return self._encoder

    def _encode(self, texts: Sequence[str]):
        """Embed a batch of pages."""
        return self._encoder_model().encode(
            list(texts),
            batch_size=self.config.embedding_batch_size,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )

    def fit(self, texts: Sequence[str], labels: Sequence[str]) -> EmbeddingDocTypeClassifier:
        """Embed the training pages and fit the linear head on the embeddings."""
        from sklearn.linear_model import LogisticRegression

        features = self._encode(texts)
        self._head = LogisticRegression(
            C=self.config.inverse_regularisation,
            max_iter=self.config.max_iterations,
            random_state=self.config.seed,
        )
        self._head.fit(features, list(labels))
        return self

    def predict(self, texts: Sequence[str]) -> list[str]:
        """Predict a class per page, abstaining below `min_confidence`."""
        if self._head is None:
            raise RuntimeError("fit() has not been called on this classifier.")
        probabilities = self._head.predict_proba(self._encode(texts))
        classes = list(self._head.classes_)
        predictions = []
        for row in probabilities:
            best = int(row.argmax())
            if row[best] < self.min_confidence:
                predictions.append(DocumentType.UNRECOGNISED.value)
            else:
                predictions.append(classes[best])
        return predictions

    def predict_proba(self, texts: Sequence[str]) -> Any:
        """Raw class probabilities."""
        if self._head is None:
            raise RuntimeError("fit() has not been called on this classifier.")
        return self._head.predict_proba(self._encode(texts))

    @property
    def classes_(self) -> list[str]:
        """Classes the fitted head can emit."""
        if self._head is None:
            return []
        return list(self._head.classes_)

    def __getstate__(self) -> dict[str, Any]:
        """Pickle the head and the encoder's *name*, never the encoder itself.

        A serialised SentenceTransformer would put ~90 MB of weights inside every
        checkpoint, weights that are already in the Hugging Face cache and that
        Stage C loads anyway. Storing the name keeps the checkpoint small and keeps
        one copy of the encoder in memory when both stages run in the same process.
        """
        state = self.__dict__.copy()
        state["_encoder"] = None
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        """Restore, leaving the encoder to load lazily on first use."""
        self.__dict__.update(state)
        self._encoder = None


def build_tfidf_pipeline(config: DocTypeConfig):
    """The scikit-learn pipeline: word n-grams + character n-grams -> logistic regression.

    `FeatureUnion` rather than one vectoriser with both settings, because the two
    views want different minimum document frequencies and different vocabulary
    caps, and collapsing them would mean tuning one at the other's expense.
    """
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, Pipeline

    word_view = TfidfVectorizer(
        analyzer="word",
        ngram_range=config.word_ngram_range,
        min_df=config.min_document_frequency,
        max_features=config.max_features,
        sublinear_tf=True,
        lowercase=True,
    )
    # Character n-grams survive an inserted space; word n-grams do not. This is the
    # feature that carries the model through the noise sweep.
    char_view = TfidfVectorizer(
        analyzer="char_wb",
        ngram_range=config.char_ngram_range,
        min_df=config.min_document_frequency,
        max_features=config.max_features,
        sublinear_tf=True,
        lowercase=True,
    )

    return Pipeline(
        [
            ("features", FeatureUnion([("word", word_view), ("char", char_view)])),
            (
                "classifier",
                LogisticRegression(
                    C=config.inverse_regularisation,
                    max_iter=config.max_iterations,
                    random_state=config.seed,
                    class_weight="balanced",
                ),
            ),
        ]
    )


def train_doctype(
    texts: Sequence[str],
    labels: Sequence[str],
    config: DocTypeConfig | None = None,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> TfidfDocTypeClassifier:
    """Fit the TF-IDF classifier on the given pages. Returns the fitted model."""
    config = config or DocTypeConfig()
    model = TfidfDocTypeClassifier(config=config, min_confidence=min_confidence)
    logger.info("Fitting %s on %d pages", model.name, len(texts))
    return model.fit(texts, labels)


__all__ = [
    "DEFAULT_MIN_CONFIDENCE",
    "EmbeddingDocTypeClassifier",
    "TfidfDocTypeClassifier",
    "build_tfidf_pipeline",
    "train_doctype",
]
