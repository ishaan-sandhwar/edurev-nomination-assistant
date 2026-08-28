"""Tests for the Stage C cross-encoder second stage.

The scores a trained reranker produces are measured by
`scripts/train_retriever.py` and recorded in `outputs/runs/`. What is asserted
here is the arrangement around them, because that is where a two-stage pipeline
actually goes wrong:

* **Recall@k cannot improve.** Reranking reorders a set; it does not enlarge one.
  A report showing deep recall rising after reranking is reporting a bug, and this
  is the test that would have caught it.
* **Nothing is dropped.** Candidates below the window keep their first-stage order
  and follow the reranked ones. Truncating instead would silently cap recall at
  the window depth and make the reranker look better on the one metric it cannot
  move.
* **The window is respected.** Only `depth` pairs are ever scored, because the
  whole reason for two stages is that the joint model is too slow to run over a
  catalogue.

The scorer is injected, so these assert the pipeline rather than a checkpoint.
"""

from __future__ import annotations

import pytest

from src.mapping.rerank import CrossEncoderReranker
from src.mapping.retrieval import RankedCourse, TfidfRetriever
from src.mapping.stand_in import build_corpus


class StubScorer:
    """A cross-encoder stand-in whose scores are known in advance.

    Records the pairs it was asked about, which is how the window-size assertion
    is made: the count of scored pairs is the cost the two-stage design exists to
    bound.
    """

    def __init__(self, scores: dict[str, float] | None = None) -> None:
        self.scores = scores or {}
        self.seen: list[tuple[str, str]] = []

    def predict(self, pairs, batch_size: int = 32, show_progress_bar: bool = False):
        """Score by looking up the document text, defaulting to 0."""
        self.seen.extend(pairs)
        return [self.scores.get(document, 0.0) for _, document in pairs]


class ReversingScorer:
    """Scores so that the first stage's order is exactly inverted in the window."""

    def __init__(self) -> None:
        self.calls = 0

    def predict(self, pairs, batch_size: int = 32, show_progress_bar: bool = False):
        """Ascending scores, so the last candidate scores highest."""
        self.calls += 1
        return list(range(len(pairs)))


@pytest.fixture(scope="module")
def corpus():
    """The stand-in corpus, built once."""
    return build_corpus(seed=5)


@pytest.fixture(scope="module")
def first_stage(corpus):
    """TF-IDF as the first stage. Cheap, deterministic, and enough to reorder."""
    return TfidfRetriever(corpus)


class TestOrdering:
    """What reranking does to the ranking."""

    def test_it_reorders_the_window(self, corpus, first_stage):
        """The point of the second stage: the window comes back in a new order."""
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=5, model=ReversingScorer()
        )
        query = "supervised learning and model evaluation"
        before = [item.course_code for item in first_stage.rank(query, k=5)]
        after = [item.course_code for item in reranker.rank(query, k=5)]

        assert set(before) == set(after)
        assert after == list(reversed(before))

    def test_ranks_are_renumbered_from_one(self, corpus, first_stage):
        """A consumer reads `rank`; leaving the first stage's numbers would lie."""
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=5, model=ReversingScorer()
        )
        ranked = reranker.rank("relational schema design", k=8)
        assert [item.rank for item in ranked] == list(range(1, len(ranked) + 1))

    def test_the_tail_keeps_its_first_stage_order(self, corpus, first_stage):
        """Below the window nothing is rescored, so nothing may move."""
        depth = 4
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=depth, model=ReversingScorer()
        )
        query = "training neural networks by gradient descent"
        before = [item.course_code for item in first_stage.rank(query, k=10)]
        after = [item.course_code for item in reranker.rank(query, k=10)]
        assert after[depth:] == before[depth:]

    def test_nothing_is_dropped(self, corpus, first_stage):
        """Truncating to the window would cap recall and flatter the reranker."""
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=3, model=ReversingScorer()
        )
        query = "locking protocols and serialisable schedules"
        assert len(reranker.rank(query, k=12)) == len(first_stage.rank(query, k=12))


class TestCost:
    """The reason there are two stages at all."""

    def test_only_the_window_is_scored(self, corpus, first_stage):
        """A joint model over the whole catalogue is what this design avoids."""
        scorer = StubScorer()
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=6, model=scorer
        )
        reranker.rank("cross validation and holdout resampling", k=20)
        assert len(scorer.seen) == 6

    def test_a_deep_request_does_not_widen_the_window(self, corpus, first_stage):
        """Asking for 50 results must not cost 50 forward passes."""
        scorer = StubScorer()
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=10, model=scorer
        )
        reranker.rank("b tree lookups", k=50)
        assert len(scorer.seen) == 10


class TestRecallInvariance:
    """The property a two-stage report is most likely to get wrong."""

    def test_the_candidate_set_at_the_window_depth_is_unchanged(self, corpus, first_stage):
        """Recall@depth is arithmetically the same before and after reranking.

        Stated as a set comparison rather than a metric so it holds for any
        scorer: reordering cannot add a course that retrieval did not find, so a
        reranker can never improve recall at or below its own depth.
        """
        depth = 10
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=depth, model=ReversingScorer()
        )
        for query in (
            "penalising large weights",
            "atomic units of work",
            "shortest path forwarding",
        ):
            before = {item.course_code for item in first_stage.rank(query, k=depth)}
            after = {item.course_code for item in reranker.rank(query, k=depth)}
            assert before == after


class TestContract:
    """Construction, and the empty cases."""

    def test_it_needs_either_a_path_or_a_model(self, corpus, first_stage):
        """Silently constructing with nothing to score with would fail much later."""
        with pytest.raises(ValueError, match="model_path"):
            CrossEncoderReranker(first_stage=first_stage, corpus=corpus)

    def test_an_empty_first_stage_returns_nothing(self, corpus):
        """No candidates to rerank is not an error."""

        class Empty:
            name = "empty"

            def rank(self, query: str, k: int | None = None) -> tuple[RankedCourse, ...]:
                return ()

        reranker = CrossEncoderReranker(
            first_stage=Empty(), corpus=corpus, depth=5, model=StubScorer()
        )
        assert reranker.rank("anything") == ()

    def test_its_name_records_what_it_reranks(self, corpus, first_stage):
        """A row in the report has to say which first stage produced it."""
        reranker = CrossEncoderReranker(
            first_stage=first_stage, corpus=corpus, depth=5, model=StubScorer()
        )
        assert first_stage.name in reranker.name
        assert reranker.name.startswith("rerank[")
