"""Tests for the Stage C retrievers and the ranking metrics.

Retriever behaviour is asserted on the synthetic fixtures. The metric maths is
asserted against a stub ranker with a hand-computed expected value, because a
metric verified only through a real retriever is verified against nothing.

The gate tests matter most: a report built on fixtures must come back
``is_reportable == False`` with its reasons, and an unverified LLM label must not
move a single number.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.mapping.achievements import (
    AchievementDescriptor,
    DescriptorProvenance,
    DescriptorSet,
    load_descriptors,
)
from src.mapping.corpus import Course, CourseCorpus, CourseProvenance, SyllabusUnit, load_corpus
from src.mapping.evaluate import (
    RetrievalReport,
    discounted_cumulative_gain,
    evaluate_retriever,
    evaluate_retrievers,
    normalised_dcg,
    render_report,
)
from src.mapping.labels import LabelProvenance, LabelSet, MappingLabel, Relevance, load_labels
from src.mapping.retrieval import (
    RandomRetriever,
    RankedCourse,
    Retriever,
    TfidfRetriever,
)
from src.schemas import Category

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def corpus() -> CourseCorpus:
    return load_corpus(FIXTURES / "courses_synthetic.json")


@pytest.fixture
def descriptors() -> DescriptorSet:
    return load_descriptors(FIXTURES / "achievements_synthetic.json")


@pytest.fixture
def labels() -> LabelSet:
    return load_labels(FIXTURES / "labels_synthetic.jsonl")


class StubRetriever:
    """Returns a fixed ranking, so metric maths can be checked against known input."""

    def __init__(self, order: list[str], name: str = "stub") -> None:
        self.order = order
        self.name = name

    def rank(self, query: str, k: int | None = None) -> tuple[RankedCourse, ...]:
        """Return the fixed order, truncated to k."""
        limit = len(self.order) if k is None else min(k, len(self.order))
        return tuple(
            RankedCourse(course_code=code, score=1.0 / rank, rank=rank)
            for rank, code in enumerate(self.order[:limit], start=1)
        )


def one_descriptor(achievement_id: str = "ach-1") -> DescriptorSet:
    """A minimal descriptor set for metric tests."""
    return DescriptorSet(
        descriptors=(
            AchievementDescriptor(
                achievement_id=achievement_id,
                title="A course about databases",
                category=Category.NPTEL_MOOC,
                description="SQL, normalisation and indexing",
                provenance=DescriptorProvenance.PUBLIC_SYLLABUS,
            ),
        )
    )


def graded_labels(*pairs: tuple[str, Relevance], achievement_id: str = "ach-1") -> LabelSet:
    """Hand-labelled judgements for one achievement."""
    return LabelSet(
        labels=tuple(
            MappingLabel(
                achievement_id=achievement_id,
                course_code=code,
                relevance=relevance,
                provenance=LabelProvenance.HAND_LABELLED,
            )
            for code, relevance in pairs
        )
    )


class TestRandomRetriever:
    def test_same_query_gives_the_same_ranking(self, corpus: CourseCorpus) -> None:
        """Reproducibility: a reported random baseline must not move between runs."""
        first = RandomRetriever(corpus).rank("machine learning")
        second = RandomRetriever(corpus).rank("machine learning")
        assert [item.course_code for item in first] == [item.course_code for item in second]

    def test_different_queries_give_different_rankings(self, corpus: CourseCorpus) -> None:
        retriever = RandomRetriever(corpus)
        assert [item.course_code for item in retriever.rank("machine learning")] != [
            item.course_code for item in retriever.rank("computer networks")
        ]

    def test_a_different_seed_changes_the_ranking(self, corpus: CourseCorpus) -> None:
        assert [item.course_code for item in RandomRetriever(corpus, seed=42).rank("x")] != [
            item.course_code for item in RandomRetriever(corpus, seed=7).rank("x")
        ]

    def test_returns_the_whole_corpus_when_k_is_none(self, corpus: CourseCorpus) -> None:
        assert len(RandomRetriever(corpus).rank("anything")) == len(corpus)

    def test_ranks_are_contiguous_and_one_based(self, corpus: CourseCorpus) -> None:
        ranked = RandomRetriever(corpus).rank("anything", k=4)
        assert [item.rank for item in ranked] == [1, 2, 3, 4]

    def test_k_larger_than_the_corpus_is_clamped(self, corpus: CourseCorpus) -> None:
        assert len(RandomRetriever(corpus).rank("anything", k=500)) == len(corpus)


class TestTfidfRetriever:
    def test_retrieves_the_obvious_match_first(self, corpus: CourseCorpus) -> None:
        retriever = TfidfRetriever(corpus)
        top = retriever.rank("SQL joins, normalisation, BCNF and B+ tree indexing", k=1)
        assert top[0].course_code == "SYN-201"

    def test_scores_are_ordered_descending(self, corpus: CourseCorpus) -> None:
        ranked = TfidfRetriever(corpus).rank("neural networks and backpropagation")
        scores = [item.score for item in ranked]
        assert scores == sorted(scores, reverse=True)

    def test_empty_query_does_not_crash_and_keeps_corpus_order(
        self, corpus: CourseCorpus
    ) -> None:
        """All-zero scores must tie-break stably, not arbitrarily."""
        ranked = TfidfRetriever(corpus).rank("   ")
        assert [item.course_code for item in ranked] == list(corpus.codes)

    def test_query_vocabulary_does_not_enter_the_index(self, corpus: CourseCorpus) -> None:
        """The vectoriser is fitted on the corpus only - a leakage check."""
        retriever = TfidfRetriever(corpus)
        vocabulary = retriever.vectorizer.vocabulary_
        assert "kubernetes" not in vocabulary
        retriever.rank("kubernetes orchestration")
        assert "kubernetes" not in retriever.vectorizer.vocabulary_

    def test_satisfies_the_retriever_protocol(self, corpus: CourseCorpus) -> None:
        assert isinstance(TfidfRetriever(corpus), Retriever)
        assert isinstance(RandomRetriever(corpus), Retriever)


class TestGainMaths:
    def test_dcg_uses_exponential_gain_and_log_discount(self) -> None:
        # (2^2 - 1)/log2(2) + (2^1 - 1)/log2(3) = 3 + 0.63093
        assert discounted_cumulative_gain([2, 1], k=2) == pytest.approx(3.630930, abs=1e-6)

    def test_dcg_truncates_at_k(self) -> None:
        assert discounted_cumulative_gain([2, 1], k=1) == pytest.approx(3.0)

    def test_perfect_ranking_scores_one(self) -> None:
        assert normalised_dcg([2, 1, 0], ideal=[2, 1], k=3) == pytest.approx(1.0)

    def test_demoting_the_best_result_costs_the_expected_amount(self) -> None:
        # grades [0, 2, 1] against ideal [2, 1]: 2.3927893 / 3.6309298
        assert normalised_dcg([0, 2, 1], ideal=[2, 1], k=3) == pytest.approx(0.6590018, abs=1e-6)

    def test_no_positive_judgement_scores_zero_rather_than_dividing_by_zero(self) -> None:
        assert normalised_dcg([0, 0], ideal=[0], k=2) == 0.0


class TestEvaluateRetriever:
    def test_perfect_ranker_scores_one_across_the_board(self) -> None:
        metrics = evaluate_retriever(
            StubRetriever(["SYN-201", "SYN-203", "SYN-101"]),
            one_descriptor(),
            graded_labels(("SYN-201", Relevance.EXACT), ("SYN-203", Relevance.PARTIAL)),
            k_values=(1, 3),
        )
        assert metrics.precision_at_1 == 1.0
        assert metrics.mrr == 1.0
        assert metrics.recall_at_k[3] == 1.0
        assert metrics.ndcg_at_k[3] == pytest.approx(1.0)

    def test_recall_at_one_reflects_how_many_positives_exist(self) -> None:
        """One of two positives found at rank 1 is recall 0.5, not 1.0."""
        metrics = evaluate_retriever(
            StubRetriever(["SYN-201", "SYN-101", "SYN-203"]),
            one_descriptor(),
            graded_labels(("SYN-201", Relevance.EXACT), ("SYN-203", Relevance.PARTIAL)),
            k_values=(1,),
        )
        assert metrics.recall_at_k[1] == pytest.approx(0.5)

    def test_mrr_is_the_reciprocal_of_the_first_hit(self) -> None:
        metrics = evaluate_retriever(
            StubRetriever(["SYN-101", "SYN-102", "SYN-201"]),
            one_descriptor(),
            graded_labels(("SYN-201", Relevance.EXACT)),
            k_values=(3,),
        )
        assert metrics.mrr == pytest.approx(1 / 3)

    def test_a_miss_scores_zero_not_an_error(self) -> None:
        metrics = evaluate_retriever(
            StubRetriever(["SYN-101", "SYN-102"]),
            one_descriptor(),
            graded_labels(("SYN-401", Relevance.EXACT)),
            k_values=(1, 3),
        )
        assert metrics.precision_at_1 == 0.0
        assert metrics.mrr == 0.0
        assert metrics.recall_at_k[3] == 0.0

    def test_achievements_with_no_positive_label_are_skipped_and_counted(self) -> None:
        """Nothing to retrieve is not a retrieval failure."""
        metrics = evaluate_retriever(
            StubRetriever(["SYN-101"]),
            one_descriptor(),
            graded_labels(("SYN-101", Relevance.IRRELEVANT)),
            k_values=(1,),
        )
        assert metrics.query_count == 0
        assert metrics.skipped_count == 1

    def test_unlabelled_achievement_is_skipped(self) -> None:
        metrics = evaluate_retriever(
            StubRetriever(["SYN-101"]), one_descriptor(), LabelSet(labels=()), k_values=(1,)
        )
        assert metrics.skipped_count == 1


class TestReportGate:
    def test_synthetic_inputs_are_not_reportable(
        self, corpus: CourseCorpus, descriptors: DescriptorSet, labels: LabelSet
    ) -> None:
        report = evaluate_retrievers([RandomRetriever(corpus)], corpus, descriptors, labels)
        assert report.is_reportable is False
        assert any("corpus" in reason for reason in report.blocking_reasons)
        assert any("descriptors" in reason for reason in report.blocking_reasons)

    def test_rendered_report_says_the_numbers_are_not_results(
        self, corpus: CourseCorpus, descriptors: DescriptorSet, labels: LabelSet
    ) -> None:
        report = evaluate_retrievers([TfidfRetriever(corpus)], corpus, descriptors, labels)
        assert "Reportable: NO" in render_report(report)
        assert "wiring checks, not results" in render_report(report)

    def test_real_inputs_pass_the_gate(self) -> None:
        courses = CourseCorpus(
            courses=(
                Course(
                    code="REAL-1",
                    title="Databases",
                    units=(SyllabusUnit(number=1, title="SQL", topics=("joins",)),),
                    learning_outcomes=("Write SQL",),
                    provenance=CourseProvenance.HANDBOOK,
                ),
            )
        )
        report = evaluate_retrievers(
            [RandomRetriever(courses)],
            courses,
            one_descriptor(),
            graded_labels(("REAL-1", Relevance.EXACT)),
        )
        assert report.is_reportable is True
        assert report.blocking_reasons == ()
        assert "Reportable: yes" in render_report(report)

    def test_unverified_llm_labels_do_not_move_a_metric(self) -> None:
        """An LLM proposal in the store must leave every number exactly where it was."""
        courses = CourseCorpus(courses=(Course(code="REAL-1", title="Databases"),))
        hand_only = graded_labels(("REAL-1", Relevance.EXACT))
        with_proposal = LabelSet(
            labels=(
                *hand_only.labels,
                MappingLabel(
                    achievement_id="ach-1",
                    course_code="REAL-2",
                    relevance=Relevance.EXACT,
                    provenance=LabelProvenance.LLM_PROPOSED,
                ),
            )
        )
        retriever = StubRetriever(["REAL-2", "REAL-1"])
        clean = evaluate_retrievers([retriever], courses, one_descriptor(), hand_only)
        polluted = evaluate_retrievers([retriever], courses, one_descriptor(), with_proposal)
        assert clean.metrics[0] == polluted.metrics[0]
        assert clean.metrics[0].mrr == pytest.approx(0.5)


class TestReportRendering:
    def test_table_lists_every_retriever(
        self, corpus: CourseCorpus, descriptors: DescriptorSet, labels: LabelSet
    ) -> None:
        report = evaluate_retrievers(
            [RandomRetriever(corpus), TfidfRetriever(corpus)], corpus, descriptors, labels
        )
        text = render_report(report)
        assert "random" in text
        assert "tfidf" in text
        assert "floor" in text

    def test_best_by_picks_the_stronger_retriever(
        self, corpus: CourseCorpus, descriptors: DescriptorSet, labels: LabelSet
    ) -> None:
        report = evaluate_retrievers(
            [RandomRetriever(corpus), TfidfRetriever(corpus)], corpus, descriptors, labels
        )
        best = report.best_by("mrr")
        assert best is not None
        assert best.retriever == "tfidf"

    def test_empty_report_renders_without_error(self) -> None:
        assert render_report(RetrievalReport(metrics=(), k_values=(1,), is_reportable=False)) == (
            "No retrievers evaluated."
        )
