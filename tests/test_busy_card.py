"""Requests a person waits on wait a bounded time for the one GPU (src/committee).

On 25 October 2026 a hundred students pressing "rewrite my note" and "suggest a
title" together froze every page of the portal for over a minute: each request
waited for the card with no limit, and each held one of the server's worker threads
while it did. Now they wait INTERACTIVE_WAIT_SECONDS, as the analytics assistant and
the document reader already did, and answer without the model.
"""

from __future__ import annotations

import time

import pytest

from src.committee import local_polish, polish
from src.committee.draft import Reading, draft_claim
from src.mapping.syllabus import synthesize_syllabus
from src.schemas import Category

NOTE = "I completed the Applied Machine Learning course online and want it counted."


@pytest.fixture
def busy_card(monkeypatch: pytest.MonkeyPatch):
    """The card held by somebody else's request for the whole test, and a short wait."""
    model = local_polish.LocalPolisher()

    def never(*args, **kwargs):
        raise AssertionError("a busy card was asked anyway")

    monkeypatch.setattr(model, "_respond", never)
    monkeypatch.setattr(local_polish, "local_polisher", lambda: model)
    monkeypatch.setattr(local_polish, "INTERACTIVE_WAIT_SECONDS", 0.2)
    assert local_polish._GENERATE.acquire(timeout=10)
    try:
        yield model
    finally:
        local_polish._GENERATE.release()


def test_a_note_waits_briefly_then_keeps_the_students_words(busy_card) -> None:
    started = time.perf_counter()
    result = polish.polish_note(NOTE)

    assert time.perf_counter() - started < 3
    assert result.english == NOTE
    assert result.rewritten is False
    assert result.error == polish.BUSY


def test_a_busy_card_is_asked_once_not_once_per_attempt(
    busy_card, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asking again would only double the wait."""
    asked: list[float] = []
    real = local_polish.respond_within

    def counted(model, seconds, *args, **kwargs):
        asked.append(seconds)
        return real(model, seconds, *args, **kwargs)

    monkeypatch.setattr(local_polish, "respond_within", counted)
    polish.polish_note(NOTE)

    assert asked == [0.2]


def test_a_title_draft_falls_back_to_the_template(busy_card) -> None:
    reading = Reading(
        document_type="mooc_certificate",
        fields={"role": "Applied Machine Learning", "organization": "Bluepeak Academy"},
    )
    started = time.perf_counter()
    drafted = draft_claim(Category.RECOGNITION_OF_PRIOR_LEARNING, [reading])

    assert time.perf_counter() - started < 3
    assert drafted.source == "template"
    assert "Applied Machine Learning" in drafted.title


def test_widening_a_course_title_leaves_it_as_it_is(busy_card) -> None:
    started = time.perf_counter()
    imagined = synthesize_syllabus("Applied Machine Learning", model=busy_card, cache_dir=None)

    assert time.perf_counter() - started < 3
    assert imagined.topics == ()
    assert imagined.problem == local_polish.BUSY
