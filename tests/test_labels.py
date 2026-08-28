"""Tests for the Stage C label store.

The load-and-parse tests are ordinary. The ones that matter are in
``TestEvaluationGrade`` and ``TestConflicts``: an unverified LLM proposal must
never reach an evaluation split, and two sources disagreeing must produce a
reported conflict rather than a quietly chosen winner.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from src.mapping.corpus import CourseCorpus, load_corpus
from src.mapping.labels import (
    LABEL_TARGET,
    LabelProvenance,
    LabelSet,
    LabelValidationError,
    MappingLabel,
    Relevance,
    append_labels,
    load_labels,
    parse_labels,
    render_coverage,
    resolve,
)

FIXTURE_CORPUS = Path(__file__).parent / "fixtures" / "courses_synthetic.json"


def label(
    achievement_id: str = "ach-1",
    course_code: str = "SYN-101",
    relevance: Relevance = Relevance.EXACT,
    provenance: LabelProvenance = LabelProvenance.HAND_LABELLED,
    **extra: object,
) -> MappingLabel:
    """Build a label with sensible defaults, for readable tests."""
    source = extra.pop("source", "")
    if provenance in (LabelProvenance.UMS_MAPPING_TABLE, LabelProvenance.COMMITTEE_APPROVED):
        source = source or "test citation"
    return MappingLabel(
        achievement_id=achievement_id,
        course_code=course_code,
        relevance=relevance,
        provenance=provenance,
        source=str(source),
        **extra,  # type: ignore[arg-type]
    )


def jsonl(*records: dict) -> list[str]:
    """Render dicts as JSONL lines."""
    import json

    return [json.dumps(record) for record in records]


BASE_RECORD = {
    "achievement_id": "ach-1",
    "course_code": "SYN-101",
    "relevance": 2,
    "provenance": "hand_labelled",
}


class TestParsing:
    def test_round_trips_through_jsonl(self, tmp_path: Path) -> None:
        path = tmp_path / "labels.jsonl"
        written = label(labelled_on=date(2026, 8, 25), note="syllabus overlap on units 1-2")
        append_labels(path, [written])
        loaded = load_labels(path)
        assert len(loaded) == 1
        assert loaded.labels[0] == written

    def test_absent_file_is_an_empty_set_not_an_error(self, tmp_path: Path) -> None:
        assert len(load_labels(tmp_path / "nothing.jsonl")) == 0

    def test_blank_and_comment_lines_are_skipped(self) -> None:
        lines = ["", "# a note to the labeller", *jsonl(BASE_RECORD), "   "]
        assert len(parse_labels(lines)) == 1

    def test_course_codes_are_normalised(self) -> None:
        labels = parse_labels(jsonl({**BASE_RECORD, "course_code": " syn-101 "}))
        assert labels.labels[0].course_code == "SYN-101"

    def test_every_problem_is_reported_not_only_the_first(self) -> None:
        lines = jsonl(
            {**BASE_RECORD, "relevance": 7},
            {**BASE_RECORD, "provenance": "vibes"},
            {"course_code": "SYN-101", "relevance": 1, "provenance": "hand_labelled"},
        )
        with pytest.raises(LabelValidationError) as error:
            parse_labels(lines)
        assert len(error.value.problems) == 3

    def test_bad_json_line_is_reported_with_its_number(self) -> None:
        with pytest.raises(LabelValidationError, match="line 2"):
            parse_labels([*jsonl(BASE_RECORD), "{broken"])

    def test_bad_date_rejected(self) -> None:
        with pytest.raises(LabelValidationError, match="labelled_on"):
            parse_labels(jsonl({**BASE_RECORD, "labelled_on": "25-08-2026"}))

    def test_institutional_provenance_must_cite_a_source(self) -> None:
        """A label claiming the UMS table must say where in it."""
        with pytest.raises(LabelValidationError, match="cites none"):
            parse_labels(jsonl({**BASE_RECORD, "provenance": "ums_mapping_table"}))

    def test_institutional_provenance_accepted_with_a_source(self) -> None:
        record = {**BASE_RECORD, "provenance": "ums_mapping_table", "source": "UMS export r42"}
        assert len(parse_labels(jsonl(record))) == 1


class TestResolution:
    def test_later_record_from_the_same_source_wins(self) -> None:
        first = label(relevance=Relevance.PARTIAL)
        corrected = label(relevance=Relevance.EXACT)
        resolved = resolve([first, corrected])
        assert len(resolved) == 1
        assert resolved.labels[0].relevance is Relevance.EXACT

    def test_same_source_relabel_is_a_correction_not_a_conflict(self) -> None:
        resolved = resolve([label(relevance=Relevance.PARTIAL), label(relevance=Relevance.EXACT)])
        assert resolved.conflicts == ()
        assert resolved.superseded_count == 1

    def test_higher_authority_wins_regardless_of_order(self) -> None:
        """A hand label appended after the UMS table must not overwrite it."""
        authoritative = label(
            relevance=Relevance.IRRELEVANT, provenance=LabelProvenance.UMS_MAPPING_TABLE
        )
        later_guess = label(relevance=Relevance.EXACT, provenance=LabelProvenance.HAND_LABELLED)
        resolved = resolve([authoritative, later_guess])
        assert resolved.labels[0].provenance is LabelProvenance.UMS_MAPPING_TABLE
        assert resolved.labels[0].relevance is Relevance.IRRELEVANT

    def test_distinct_pairs_are_kept_apart(self) -> None:
        resolved = resolve([label(course_code="SYN-101"), label(course_code="SYN-102")])
        assert len(resolved) == 2


class TestConflicts:
    def test_disagreement_between_sources_is_reported(self) -> None:
        resolved = resolve(
            [
                label(relevance=Relevance.EXACT, provenance=LabelProvenance.HAND_LABELLED),
                label(
                    relevance=Relevance.IRRELEVANT, provenance=LabelProvenance.UMS_MAPPING_TABLE
                ),
            ]
        )
        assert len(resolved.conflicts) == 1
        described = resolved.conflicts[0].describe()
        assert "ums_mapping_table" in described
        assert "hand_labelled" in described

    def test_agreement_between_sources_is_not_a_conflict(self) -> None:
        resolved = resolve(
            [
                label(provenance=LabelProvenance.HAND_LABELLED),
                label(provenance=LabelProvenance.UMS_MAPPING_TABLE),
            ]
        )
        assert resolved.conflicts == ()

    def test_conflicts_appear_in_the_rendered_summary(self) -> None:
        resolved = resolve(
            [
                label(relevance=Relevance.EXACT, provenance=LabelProvenance.HAND_LABELLED),
                label(
                    relevance=Relevance.PARTIAL, provenance=LabelProvenance.COMMITTEE_APPROVED
                ),
            ]
        )
        text = render_coverage(resolved.coverage(), resolved.conflicts)
        assert "disagreements between sources: 1" in text


class TestEvaluationGrade:
    """Unverified LLM output is triage material, never ground truth."""

    def test_unverified_llm_labels_are_dropped_from_the_evaluation_split(self) -> None:
        labels = LabelSet(
            labels=(
                label(course_code="SYN-101", provenance=LabelProvenance.HAND_LABELLED),
                label(course_code="SYN-102", provenance=LabelProvenance.LLM_PROPOSED),
            )
        )
        split = labels.evaluation_split()
        assert [item.course_code for item in split.labels] == ["SYN-101"]

    def test_verified_llm_labels_survive_the_split(self) -> None:
        labels = LabelSet(
            labels=(label(provenance=LabelProvenance.LLM_PROPOSED_VERIFIED),)
        )
        assert len(labels.evaluation_split()) == 1

    def test_an_all_llm_set_is_not_metric_grade(self) -> None:
        labels = LabelSet(labels=(label(provenance=LabelProvenance.LLM_PROPOSED),))
        coverage = labels.coverage()
        assert coverage.is_metric_grade is False
        assert "unverified" in coverage.blocking_reason

    def test_negatives_only_set_is_not_metric_grade(self) -> None:
        """Nothing to retrieve means no metric, however many labels exist."""
        labels = LabelSet(labels=(label(relevance=Relevance.IRRELEVANT),))
        coverage = labels.coverage()
        assert coverage.is_metric_grade is False
        assert "positive label" in coverage.blocking_reason

    def test_hand_labelled_positives_are_metric_grade(self) -> None:
        assert LabelSet(labels=(label(),)).coverage().is_metric_grade is True


class TestCoverage:
    def test_counts_split_by_provenance_and_relevance(self) -> None:
        labels = LabelSet(
            labels=(
                label(course_code="SYN-101", relevance=Relevance.EXACT),
                label(course_code="SYN-102", relevance=Relevance.PARTIAL),
                label(course_code="SYN-201", relevance=Relevance.IRRELEVANT),
                label(
                    achievement_id="ach-2",
                    course_code="SYN-102",
                    provenance=LabelProvenance.LLM_PROPOSED,
                ),
            )
        )
        coverage = labels.coverage()
        assert coverage.label_count == 4
        assert coverage.achievement_count == 2
        assert coverage.positive_count == 3
        assert coverage.evaluation_grade_count == 3
        assert coverage.unverified_count == 1
        assert coverage.by_relevance == {"EXACT": 2, "PARTIAL": 1, "IRRELEVANT": 1}

    def test_progress_counts_only_evaluation_grade_labels(self) -> None:
        labels = LabelSet(
            labels=tuple(
                label(course_code=f"SYN-{index}", provenance=LabelProvenance.LLM_PROPOSED)
                for index in range(10)
            )
        )
        assert labels.coverage().progress_to_target == 0.0

    def test_progress_is_a_fraction_of_the_stated_target(self) -> None:
        labels = LabelSet(labels=tuple(label(course_code=f"SYN-{i}") for i in range(8)))
        assert labels.coverage().progress_to_target == pytest.approx(8 / LABEL_TARGET)

    def test_empty_set_renders_the_data_gap_not_a_zero(self) -> None:
        text = render_coverage(LabelSet(labels=()).coverage())
        assert "no ground truth" in text
        assert "data_gaps.md item 3" in text


class TestAgainstTheCorpus:
    @pytest.fixture
    def corpus(self) -> CourseCorpus:
        return load_corpus(FIXTURE_CORPUS)

    def test_labels_pointing_at_absent_courses_are_reported(self, corpus: CourseCorpus) -> None:
        labels = LabelSet(labels=(label(course_code="SYN-101"), label(course_code="GHOST-1")))
        assert labels.unknown_courses(corpus) == ("GHOST-1",)

    def test_qrels_are_keyed_for_evaluation(self, corpus: CourseCorpus) -> None:
        labels = LabelSet(
            labels=(
                label(course_code="SYN-101", relevance=Relevance.EXACT),
                label(course_code="SYN-102", relevance=Relevance.PARTIAL),
            )
        )
        assert labels.qrels() == {"ach-1": {"SYN-101": 2, "SYN-102": 1}}
