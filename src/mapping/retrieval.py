"""Stage C retrievers: the mandatory baselines and the zero-shot encoder.

design rules §3 requires three baselines to be reported before any fine-tuned
result is claimed: random ranking, TF-IDF with cosine similarity, and zero-shot
embeddings with no fine-tuning. All three live here behind one interface so the
comparison table is generated, not assembled by hand.

Random is not a formality. With a corpus of a few hundred courses it fixes the
floor: a Recall@10 that looks respectable in isolation may be barely above chance,
and the only way to know is to measure chance on the same corpus.

Two design points worth stating:

* Vectorisers are fitted on the **corpus** and only transform the query. Fitting on
  the union would let query vocabulary leak into the index - the retrieval-side
  version of fitting a scaler on test data.
* Random is seeded per query, not per run, so a result is reproducible whatever
  order the queries were evaluated in.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from src.mapping.corpus import RETRIEVAL_FIELD_ORDER, CourseCorpus

if TYPE_CHECKING:  # pragma: no cover - typing only
    import numpy as np

logger = logging.getLogger(__name__)

DEFAULT_SEED = 42
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


@dataclass(frozen=True)
class RankedCourse:
    """One retrieved course, with its score and 1-based rank."""

    course_code: str
    score: float
    rank: int


@runtime_checkable
class Retriever(Protocol):
    """Anything that can rank the course corpus against a query string."""

    name: str

    def rank(self, query: str, k: int | None = None) -> tuple[RankedCourse, ...]:
        """Return the top-k courses for this query, best first."""
        ...


def _rank_from_scores(
    codes: tuple[str, ...], scores: np.ndarray, k: int | None
) -> tuple[RankedCourse, ...]:
    """Turn a score vector into a ranking, ties broken by corpus order for determinism."""
    import numpy as np

    limit = len(codes) if k is None else min(k, len(codes))
    # argsort on the negated scores is ascending, so equal scores keep corpus order.
    order = np.argsort(-np.asarray(scores, dtype=float), kind="stable")[:limit]
    return tuple(
        RankedCourse(course_code=codes[index], score=float(scores[index]), rank=position)
        for position, index in enumerate(order, start=1)
    )


class RandomRetriever:
    """The chance floor. Ranks the corpus in an order derived from the query alone.

    Seeding from the query text rather than from call order means the same query
    always produces the same ranking, which keeps a reported random baseline
    reproducible across runs and machines.
    """

    name = "random"

    def __init__(self, corpus: CourseCorpus, seed: int = DEFAULT_SEED) -> None:
        self.codes = corpus.codes
        self.seed = seed

    def rank(self, query: str, k: int | None = None) -> tuple[RankedCourse, ...]:
        """Rank courses in a deterministic pseudo-random order for this query."""
        import numpy as np

        digest = hashlib.blake2b(query.encode("utf-8"), digest_size=8).digest()
        query_seed = (self.seed * 1_000_003 + int.from_bytes(digest, "big")) % (2**32)
        rng = np.random.default_rng(query_seed)
        return _rank_from_scores(self.codes, rng.random(len(self.codes)), k)


class TfidfRetriever:
    """TF-IDF over course documents, cosine similarity against the query.

    The baseline that has to be beaten meaningfully before a learned retriever is
    worth its complexity. If it is not beaten, design rules §3 says report that
    and recommend this.
    """

    name = "tfidf"

    def __init__(
        self,
        corpus: CourseCorpus,
        fields: tuple[str, ...] = RETRIEVAL_FIELD_ORDER,
        ngram_range: tuple[int, int] = (1, 2),
    ) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer

        self.codes = corpus.codes
        self.vectorizer = TfidfVectorizer(
            sublinear_tf=True,  # damps repeated syllabus boilerplate
            stop_words="english",
            ngram_range=ngram_range,
            min_df=1,
        )
        # Fitted on the corpus only. The query is transformed, never fitted on.
        self.document_matrix = self.vectorizer.fit_transform(corpus.retrieval_documents(fields))

    def rank(self, query: str, k: int | None = None) -> tuple[RankedCourse, ...]:
        """Rank courses by cosine similarity between TF-IDF vectors."""
        import numpy as np
        from sklearn.metrics.pairwise import cosine_similarity

        if not query.strip():
            return _rank_from_scores(self.codes, np.zeros(len(self.codes)), k)
        query_vector = self.vectorizer.transform([query])
        scores = cosine_similarity(query_vector, self.document_matrix)[0]
        return _rank_from_scores(self.codes, scores, k)


class EmbeddingRetriever:
    """Off-the-shelf sentence embeddings, cosine similarity, no fine-tuning.

    This is the zero-shot baseline, not the Stage C result. The fine-tuned
    bi-encoder with hard negatives mined from this model's own errors comes later;
    the gap between the two is the thing the ablation table has to show.
    """

    name = "embedding-zeroshot"

    def __init__(
        self,
        corpus: CourseCorpus,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        fields: tuple[str, ...] = RETRIEVAL_FIELD_ORDER,
        device: str | None = None,
        batch_size: int = 32,
    ) -> None:
        self.codes = corpus.codes
        self.model_name = model_name
        self.batch_size = batch_size
        self.name = f"embedding-zeroshot[{model_name.split('/')[-1]}]"
        self.model = _load_model(model_name, device or _preferred_device())
        # Encoded once at construction; queries are encoded per call.
        self.document_embeddings = self.model.encode(
            list(corpus.retrieval_documents(fields)),
            batch_size=batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

    def rank(self, query: str, k: int | None = None) -> tuple[RankedCourse, ...]:
        """Rank courses by cosine similarity between normalised embeddings."""
        import numpy as np

        if not query.strip():
            return _rank_from_scores(self.codes, np.zeros(len(self.codes)), k)
        query_embedding = self.model.encode(
            [query],
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        # Both sides are unit-normalised, so the dot product is the cosine.
        scores = self.document_embeddings @ query_embedding[0]
        return _rank_from_scores(self.codes, scores, k)


def _load_model(model_name: str, device: str):
    """Load the encoder from the local cache first, reaching the network only if it must.

    Left to itself, sentence-transformers contacts Hugging Face on every load to
    check the repository for changes - even when the weights are already cached.
    That is a few hundred milliseconds on a good connection and an indefinite
    stall on a captive-portal campus network, which is exactly where this gets
    demonstrated. The weights do not change between runs, so the check buys
    nothing here and can cost everything.

    A cache miss is still handled: the offline attempt raises, and the second call
    downloads normally. So the first run on a new machine works and every run
    after it is local.
    """
    from sentence_transformers import SentenceTransformer

    try:
        return SentenceTransformer(model_name, device=device, local_files_only=True)
    except Exception:  # noqa: BLE001 - not cached yet, or cache unreadable
        logger.info("%s is not in the local cache; downloading it once.", model_name)
        return SentenceTransformer(model_name, device=device)


def _preferred_device() -> str:
    """Use the GPU when one is available; fall back to CPU without complaint."""
    try:
        import torch
    except ImportError:  # pragma: no cover - torch is a declared dependency
        return "cpu"
    return "cuda" if torch.cuda.is_available() else "cpu"
