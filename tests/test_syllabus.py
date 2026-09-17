"""The synthetic syllabus: five clean topics, deterministic, cached, and labelled.

The model is a fake with the local model's interface, so nothing loads weights.
"""

from __future__ import annotations

import pytest

from src.extraction.providers import ProviderReply
from src.mapping import syllabus
from src.mapping.syllabus import (
    INSTRUCTION,
    SYSTEM,
    build_prompt,
    clean_topics,
    synthesize_syllabus,
)

TOPICS = [
    "1. Neural network fundamentals",
    "- Backpropagation and gradient descent",
    "Convolutional neural networks",
    "Sequence models and recurrent networks",
    "Regularisation and hyperparameter tuning.",
]


class FakeModel:
    """Answers with prepared topics and counts how often it was asked."""

    def __init__(self, payload=None, error=None) -> None:
        self.payload = {"topics": TOPICS} if payload is None else payload
        self.error = error
        self.calls: list[tuple[str, str, str | None]] = []

    def fast_model(self) -> str:
        return "fake-qwen"

    def respond(self, system, prompt, schema, model, instruction=None):
        self.calls.append((system, prompt, instruction))
        if self.error:
            raise self.error
        return ProviderReply(payload=self.payload)


class TestCleaning:
    def test_numbering_bullets_and_trailing_stops_are_removed(self) -> None:
        topics = clean_topics(TOPICS)
        assert topics == (
            "Neural network fundamentals",
            "Backpropagation and gradient descent",
            "Convolutional neural networks",
            "Sequence models and recurrent networks",
            "Regularisation and hyperparameter tuning",
        )

    def test_addresses_course_codes_and_repeats_are_dropped(self) -> None:
        raw = [
            "Visit https://example.org",
            "CSE 316 essentials",
            "Linear algebra",
            "linear algebra",
            "Probability",
            "Optimisation",
            "Neural networks",
            "Evaluation metrics",
        ]
        assert clean_topics(raw) == (
            "Linear algebra",
            "Probability",
            "Optimisation",
            "Neural networks",
            "Evaluation metrics",
        )

    def test_fewer_than_five_usable_topics_is_no_syllabus(self) -> None:
        assert clean_topics(["One", "Two", "Three"]) is None
        assert clean_topics("not a list") is None

    def test_an_overlong_topic_is_cut_at_a_word(self) -> None:
        long_topic = " ".join(["word"] * 30)
        topics = clean_topics([long_topic, "a", "b", "c", "d"])
        assert topics is not None and len(topics[0].split()) == syllabus.MAX_TOPIC_WORDS


class TestGeneration:
    def test_five_topics_become_a_query_document_labelled_synthetic(self, tmp_path) -> None:
        result = synthesize_syllabus("Deep Learning  Specialization", FakeModel(), tmp_path)
        assert result.source == "local_model"
        assert len(result.topics) == 5
        assert result.synthetic is True
        assert result.text.startswith("Deep Learning Specialization. Neural network fundamentals;")

    def test_the_prompt_is_fixed_and_carries_only_the_subject(self, tmp_path) -> None:
        model = FakeModel()
        synthesize_syllabus("Deep Learning Specialization", model, tmp_path)
        system, prompt, instruction = model.calls[0]
        assert system == SYSTEM and instruction == INSTRUCTION
        assert (
            prompt
            == build_prompt("Deep Learning Specialization")
            == "Subject: Deep Learning Specialization"
        )

    def test_the_same_title_is_answered_from_the_cache(self, tmp_path) -> None:
        model = FakeModel()
        first = synthesize_syllabus("Deep Learning Specialization", model, tmp_path)
        second = synthesize_syllabus("deep learning specialization", model, tmp_path)
        assert len(model.calls) == 1
        assert second.source == "cache" and second.topics == first.topics

    def test_no_model_leaves_the_title_alone(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from src.committee import local_polish

        monkeypatch.setattr(local_polish, "local_polisher", lambda: None)
        result = synthesize_syllabus("Deep Learning Specialization", None, tmp_path)
        assert result.topics == ()
        assert result.text == "Deep Learning Specialization"
        assert "not available" in result.problem

    def test_a_failing_model_leaves_the_title_alone(self, tmp_path) -> None:
        result = synthesize_syllabus("Deep Learning", FakeModel(error=MemoryError()), tmp_path)
        assert result.text == "Deep Learning" and result.source == "none"

    def test_an_unusable_answer_leaves_the_title_alone(self, tmp_path) -> None:
        result = synthesize_syllabus(
            "Deep Learning", FakeModel(payload={"topics": ["Only one"]}), tmp_path
        )
        assert result.topics == () and "five usable topics" in result.problem

    def test_an_empty_title_asks_nothing(self, tmp_path) -> None:
        model = FakeModel()
        assert synthesize_syllabus("   ", model, tmp_path).problem == "no title was given"
        assert model.calls == []


class TestSwitch:
    def test_expansion_is_off_unless_switched_on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MAPPING_QUERY_EXPANSION", raising=False)
        assert syllabus.expansion_enabled() is False
        monkeypatch.setenv("MAPPING_QUERY_EXPANSION", "1")
        assert syllabus.expansion_enabled() is True
