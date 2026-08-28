"""Tests for the stand-in corpus and the Stage C fine-tune.

What is worth asserting here is not the retrieval score - that is measured by
`scripts/train_retriever.py` and recorded in `outputs/runs/`. It is the three
properties that decide whether the score means anything:

* **The gate stays shut.** A bigger synthetic corpus must not become reportable
  just by being bigger. If this test ever passes with `is_metric_grade` true on
  generated data, every figure in the Stage C report has silently become a claim.
* **The paraphrase barrier is real.** The whole design rests on query wording
  differing from document wording. If a generator change let the two converge,
  TF-IDF would climb, the comparison would flatter lexical matching, and nothing
  would look wrong.
* **The split holds.** A held-out query that contributed a training pair makes
  the fine-tune's win meaningless.
"""

from __future__ import annotations

import pytest

from src.mapping.achievements import parse_descriptors
from src.mapping.evaluate import evaluate_retrievers, reportability_reasons
from src.mapping.finetune import (
    build_pairs,
    labels_for,
    mine_hard_negatives,
    positives_seen,
    split_by_achievement,
)
from src.mapping.labels import LabelProvenance, Relevance, resolve
from src.mapping.retrieval import TfidfRetriever
from src.mapping.stand_in import (
    AREAS,
    build_corpus,
    build_descriptors_and_labels,
    descriptors_to_json,
)


@pytest.fixture(scope="module")
def stand_in():
    """Corpus, descriptors and resolved labels, built once."""
    corpus = build_corpus(seed=11)
    descriptor_list, label_list = build_descriptors_and_labels(corpus, seed=11)
    descriptors = parse_descriptors(descriptors_to_json(descriptor_list), source="test")
    return corpus, descriptors, resolve(label_list)


class TestCorpus:
    """The generated corpus, and the gate that keeps it honest."""

    def test_it_is_large_enough_to_separate_retrievers(self, stand_in):
        """Eight courses was the problem. Anything this small cannot rank."""
        corpus, _, _ = stand_in
        assert len(corpus) >= 40

    def test_every_record_is_synthetic(self, stand_in):
        """One non-synthetic record here would be a fabricated catalogue entry."""
        corpus, _, _ = stand_in
        assert {course.provenance.value for course in corpus} == {"synthetic"}

    def test_codes_cannot_be_mistaken_for_real_ones(self, stand_in):
        """SYN- prefix, so no generated code collides with a catalogue code."""
        corpus, _, _ = stand_in
        assert all(course.code.startswith("SYN-") for course in corpus)

    def test_the_gate_stays_shut(self, stand_in):
        """Size does not confer reality. This is the test that matters most."""
        corpus, descriptors, labels = stand_in
        assert corpus.coverage().is_metric_grade is False
        reasons = reportability_reasons(corpus, descriptors, labels)
        assert reasons
        assert any("synthetic" in reason for reason in reasons)

    def test_the_label_reason_names_generated_fixtures(self, stand_in):
        """The reason has to say what is actually wrong, not a stale default."""
        corpus, descriptors, labels = stand_in
        reasons = reportability_reasons(corpus, descriptors, labels)
        label_reason = next(reason for reason in reasons if reason.startswith("labels:"))
        assert "generated fixture" in label_reason
        assert "LLM" not in label_reason

    def test_courses_in_an_area_overlap(self, stand_in):
        """Overlap is what produces hard negatives. No overlap, no hard task."""
        corpus, _, _ = stand_in
        first_area = [course for course in corpus if course.code.startswith("SYN-01")]
        topic_sets = [
            {topic for unit in course.units for topic in unit.topics} for course in first_area
        ]
        assert any(
            len(left & right) >= 2
            for index, left in enumerate(topic_sets)
            for right in topic_sets[index + 1 :]
        )


class TestParaphraseBarrier:
    """The property the whole comparison rests on."""

    def test_a_topic_never_states_itself_as_its_own_paraphrase(self):
        """A paraphrase containing the canonical wording defeats the barrier."""
        offenders = [
            (canonical, alternative)
            for area in AREAS
            for canonical, alternatives in area.topics
            for alternative in alternatives
            if canonical in alternative or alternative in canonical
        ]
        assert offenders == []

    def test_queries_do_not_simply_repeat_their_course(self, stand_in):
        """A query sharing most of its course's exact topic strings is a lookup."""
        corpus, descriptors, labels = stand_in
        judgements = labels.qrels()

        for descriptor in list(descriptors)[:20]:
            positives = [
                code
                for code, grade in judgements.get(descriptor.achievement_id, {}).items()
                if grade == int(Relevance.EXACT)
            ]
            if not positives:
                continue
            course = corpus.by_code(positives[0])
            course_topics = {topic for unit in course.units for topic in unit.topics}
            query = descriptor.query_text().lower()
            repeated = sum(1 for topic in course_topics if topic in query)
            assert repeated <= 1, f"{descriptor.achievement_id} repeats {repeated} topics verbatim"

    def test_lexical_retrieval_is_not_trivially_perfect(self, stand_in):
        """If TF-IDF scores near 1.0 the barrier has stopped working.

        A loose bound on purpose. The point is not that TF-IDF must be bad, it is
        that the task must not be solvable by string overlap alone - which is what
        made the eight-course fixture useless.
        """
        corpus, descriptors, labels = stand_in
        report = evaluate_retrievers(
            [TfidfRetriever(corpus)], corpus, descriptors, labels, score_on_all_labels=True
        )
        assert report.metrics[0].precision_at_1 < 0.8


class TestLabels:
    """Graded relevance, and the provenance that keeps it out of a result."""

    def test_every_query_has_exactly_one_full_match(self, stand_in):
        """The generator's contract: one grade-2 course per achievement."""
        _, descriptors, labels = stand_in
        for descriptor in descriptors:
            full = [
                item
                for item in labels.for_achievement(descriptor.achievement_id)
                if item.relevance is Relevance.EXACT
            ]
            assert len(full) == 1

    def test_generated_labels_are_not_evaluation_grade(self, stand_in):
        """They must never silently become the basis of a reported number."""
        _, _, labels = stand_in
        assert all(item.provenance is LabelProvenance.GENERATED for item in labels.labels)
        assert len(labels.evaluation_split()) == 0

    def test_a_real_label_outranks_a_generated_one(self, stand_in):
        """Generated sits below every real provenance, so real data always wins."""
        from src.mapping.labels import PROVENANCE_AUTHORITY

        generated = PROVENANCE_AUTHORITY[LabelProvenance.GENERATED]
        assert all(
            generated < authority
            for provenance, authority in PROVENANCE_AUTHORITY.items()
            if provenance is not LabelProvenance.GENERATED
        )


class TestFinetuneInputs:
    """The split and the mined negatives. Not the training itself."""

    def test_the_query_split_is_disjoint(self, stand_in):
        """A query on both sides makes the fine-tune's win meaningless."""
        _, descriptors, _ = stand_in
        train, test = split_by_achievement(descriptors, test_share=0.25, seed=11)
        assert set(train.ids) & set(test.ids) == set()
        assert len(train) + len(test) == len(descriptors)

    def test_no_held_out_query_reaches_the_training_pairs(self, stand_in):
        """The check the training script asserts, pinned as a test."""
        corpus, descriptors, labels = stand_in
        train, test = split_by_achievement(descriptors, test_share=0.25, seed=11)
        train_labels = labels_for(labels, train)
        negatives = mine_hard_negatives(
            TfidfRetriever(corpus), corpus, train, train_labels, per_positive=2
        )
        pairs = build_pairs(corpus, train, train_labels, negatives)
        assert pairs
        assert {achievement for achievement, _ in positives_seen(pairs)} & set(test.ids) == set()

    def test_a_positive_is_never_mined_as_a_negative(self, stand_in):
        """Training the model to push away a correct answer would be worse than useless."""
        corpus, descriptors, labels = stand_in
        judgements = labels.qrels()
        negatives = mine_hard_negatives(
            TfidfRetriever(corpus), corpus, descriptors, labels, per_positive=4
        )
        for achievement_id, codes in negatives.items():
            positives = {
                code for code, grade in judgements.get(achievement_id, {}).items() if grade > 0
            }
            assert not (set(codes) & positives)

    def test_partial_matches_are_not_trained_as_positives(self, stand_in):
        """Only grade-2 becomes a training positive; a partial is a different answer."""
        corpus, descriptors, labels = stand_in
        negatives = mine_hard_negatives(
            TfidfRetriever(corpus), corpus, descriptors, labels, per_positive=2
        )
        pairs = build_pairs(corpus, descriptors, labels, negatives)
        judgements = labels.qrels()
        for achievement_id, course_code in positives_seen(pairs):
            assert judgements[achievement_id][course_code] == int(Relevance.EXACT)
