"""Tests for the Stage C course corpus loader, validator and coverage gate.

Two things are asserted beyond ordinary parsing. First, validation reports every
problem in a file rather than the first, because a catalogue arriving with twelve
malformed rows should be fixed in one pass. Second, ``is_metric_grade`` must stay
false while the corpus is synthetic - that gate is what stops a wiring number from
being written into the report as a result.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mapping.corpus import (
    MIN_DESCRIBED_SHARE_FOR_METRICS,
    CorpusValidationError,
    Course,
    CourseCorpus,
    CourseProvenance,
    SyllabusUnit,
    load_corpus,
    normalise_code,
    parse_corpus,
    render_coverage,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "courses_synthetic.json"


@pytest.fixture
def synthetic_corpus() -> CourseCorpus:
    """The hand-written fixture corpus. Not data - see the file's own source note."""
    return load_corpus(FIXTURE_PATH)


def make_payload(*courses: dict) -> dict:
    """Wrap raw course dicts in the corpus envelope."""
    return {"corpus_version": "test", "source": "test", "courses": list(courses)}


MINIMAL_COURSE = {
    "code": "SYN-999",
    "title": "A Course",
    "provenance": "synthetic",
    "learning_outcomes": ["Do the thing"],
}


class TestLoading:
    def test_fixture_loads(self, synthetic_corpus: CourseCorpus) -> None:
        assert len(synthetic_corpus) == 8
        assert synthetic_corpus.corpus_version == "synthetic-0.1"

    def test_codes_are_normalised(self) -> None:
        corpus = parse_corpus(make_payload({**MINIMAL_COURSE, "code": "  syn  999 "}))
        assert corpus.codes == ("SYN 999",)

    def test_by_code_is_case_insensitive(self, synthetic_corpus: CourseCorpus) -> None:
        assert synthetic_corpus.by_code("syn-101").title == "Introduction to Machine Learning"

    def test_by_code_raises_on_miss(self, synthetic_corpus: CourseCorpus) -> None:
        with pytest.raises(KeyError):
            synthetic_corpus.by_code("NOT-A-COURSE")

    def test_units_are_sorted_by_number(self) -> None:
        payload = make_payload(
            {
                **MINIMAL_COURSE,
                "units": [
                    {"number": 3, "title": "Third"},
                    {"number": 1, "title": "First"},
                    {"number": 2, "title": "Second"},
                ],
            }
        )
        corpus = parse_corpus(payload)
        assert [unit.number for unit in corpus.courses[0].units] == [1, 2, 3]

    def test_unit_number_defaults_to_position(self) -> None:
        payload = make_payload({**MINIMAL_COURSE, "units": [{"title": "Only unit"}]})
        assert parse_corpus(payload).courses[0].units[0].number == 1

    def test_missing_file_points_at_the_data_gap(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="data_gaps"):
            load_corpus(tmp_path / "absent.json")

    def test_invalid_json_is_a_corpus_error(self, tmp_path: Path) -> None:
        broken = tmp_path / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        with pytest.raises(CorpusValidationError, match="invalid JSON"):
            load_corpus(broken)


class TestValidation:
    """A malformed catalogue must fail loudly and completely, never partially."""

    def test_every_problem_is_reported_not_only_the_first(self) -> None:
        payload = make_payload(
            {"title": "No code"},
            {"code": "SYN-1"},
            {"code": "SYN-2", "title": "Bad credits", "credits": -3},
        )
        with pytest.raises(CorpusValidationError) as error:
            parse_corpus(payload)
        assert len(error.value.problems) == 3

    def test_duplicate_codes_rejected(self) -> None:
        payload = make_payload(MINIMAL_COURSE, {**MINIMAL_COURSE, "title": "Same code again"})
        with pytest.raises(CorpusValidationError, match="duplicate course code"):
            parse_corpus(payload)

    def test_duplicate_unit_numbers_rejected(self) -> None:
        payload = make_payload(
            {
                **MINIMAL_COURSE,
                "units": [{"number": 1, "title": "A"}, {"number": 1, "title": "B"}],
            }
        )
        with pytest.raises(CorpusValidationError, match="duplicate unit numbers"):
            parse_corpus(payload)

    def test_unknown_provenance_rejected_with_allowed_list(self) -> None:
        payload = make_payload({**MINIMAL_COURSE, "provenance": "vibes"})
        with pytest.raises(CorpusValidationError, match="ums_catalogue"):
            parse_corpus(payload)

    @pytest.mark.parametrize("credits", [0, -1, "four", True])
    def test_bad_credits_rejected(self, credits: object) -> None:
        payload = make_payload({**MINIMAL_COURSE, "credits": credits})
        with pytest.raises(CorpusValidationError, match="credits"):
            parse_corpus(payload)

    def test_bad_is_core_rejected(self) -> None:
        payload = make_payload({**MINIMAL_COURSE, "is_core": "yes"})
        with pytest.raises(CorpusValidationError, match="is_core"):
            parse_corpus(payload)

    def test_units_must_be_a_list(self) -> None:
        payload = make_payload({**MINIMAL_COURSE, "units": {"number": 1, "title": "A"}})
        with pytest.raises(CorpusValidationError, match="'units' must be a list"):
            parse_corpus(payload)

    def test_empty_course_list_rejected(self) -> None:
        with pytest.raises(CorpusValidationError, match="empty"):
            parse_corpus(make_payload())

    def test_non_object_top_level_rejected(self) -> None:
        with pytest.raises(CorpusValidationError, match="top level"):
            parse_corpus([MINIMAL_COURSE])


class TestRetrievalText:
    def test_includes_title_outcomes_and_topics(self, synthetic_corpus: CourseCorpus) -> None:
        text = synthetic_corpus.by_code("SYN-101").retrieval_text()
        assert "Introduction to Machine Learning" in text
        assert "Diagnose overfitting and apply regularisation" in text
        assert "k-means clustering" in text
        assert "Supervised learning foundations" in text

    def test_field_subset_narrows_the_document(self, synthetic_corpus: CourseCorpus) -> None:
        course = synthetic_corpus.by_code("SYN-101")
        assert course.retrieval_text(("title",)) == "Introduction to Machine Learning"

    def test_unknown_field_is_an_error(self, synthetic_corpus: CourseCorpus) -> None:
        with pytest.raises(ValueError, match="unknown retrieval field"):
            synthetic_corpus.by_code("SYN-101").retrieval_text(("prerequisites",))

    def test_documents_align_with_codes(self, synthetic_corpus: CourseCorpus) -> None:
        documents = synthetic_corpus.retrieval_documents()
        assert len(documents) == len(synthetic_corpus.codes)
        assert all(document.strip() for document in documents)


class TestCoverage:
    def test_counts_match_the_fixture(self, synthetic_corpus: CourseCorpus) -> None:
        coverage = synthetic_corpus.coverage()
        assert coverage.course_count == 8
        assert coverage.with_units == 8
        assert coverage.with_outcomes == 8
        assert coverage.described_share == 1.0
        assert coverage.by_provenance == {CourseProvenance.SYNTHETIC.value: 8}

    def test_synthetic_corpus_is_never_metric_grade(self, synthetic_corpus: CourseCorpus) -> None:
        """The gate that stops a wiring number becoming a reported result."""
        coverage = synthetic_corpus.coverage()
        assert coverage.is_metric_grade is False
        assert "synthetic" in coverage.blocking_reason

    def test_real_and_described_corpus_is_metric_grade(self) -> None:
        courses = tuple(
            Course(
                code=f"REAL-{index}",
                title=f"Course {index}",
                units=(SyllabusUnit(number=1, title="Unit", topics=("topic",)),),
                learning_outcomes=("An outcome",),
                provenance=CourseProvenance.HANDBOOK,
            )
            for index in range(5)
        )
        coverage = CourseCorpus(courses=courses).coverage()
        assert coverage.is_metric_grade is True
        assert coverage.blocking_reason == ""

    def test_thin_descriptions_block_metrics(self) -> None:
        described = Course(
            code="REAL-1",
            title="Described",
            learning_outcomes=("An outcome",),
            provenance=CourseProvenance.HANDBOOK,
        )
        bare = tuple(
            Course(code=f"REAL-{index}", title="Bare", provenance=CourseProvenance.HANDBOOK)
            for index in range(2, 5)
        )
        coverage = CourseCorpus(courses=(described, *bare)).coverage()
        assert coverage.described_share < MIN_DESCRIBED_SHARE_FOR_METRICS
        assert coverage.is_metric_grade is False
        assert "syllabus text" in coverage.blocking_reason


class TestRendering:
    def test_synthetic_render_says_not_a_result(self, synthetic_corpus: CourseCorpus) -> None:
        text = render_coverage(synthetic_corpus.coverage())
        assert "Metric-grade: NO" in text
        assert "wiring checks, not results" in text

    def test_empty_corpus_renders_without_dividing_by_zero(self) -> None:
        coverage = CourseCorpus(courses=()).coverage()
        assert render_coverage(coverage) == "Course corpus: empty."
        assert coverage.described_share == 0.0


class TestFixtureIntegrity:
    """The fixture must stay unmistakably synthetic."""

    def test_every_fixture_record_is_marked_synthetic(self) -> None:
        payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        assert all(course["provenance"] == "synthetic" for course in payload["courses"])

    def test_fixture_codes_cannot_pass_for_real_ones(self, synthetic_corpus: CourseCorpus) -> None:
        assert all(code.startswith("SYN-") for code in synthetic_corpus.codes)


def test_normalise_code_collapses_whitespace() -> None:
    assert normalise_code("  cse   275 ") == "CSE 275"
