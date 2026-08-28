"""Tests for achievement descriptors - the query side of Stage C.

Mirrors tests/test_corpus.py. The distinctive assertion is
``is_externally_verifiable``: it must be true only for public syllabi, because
that split is the reported finding that internship and revenue evidence has no
external source to check against (design rules §10).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.mapping.achievements import (
    AchievementDescriptor,
    DescriptorProvenance,
    DescriptorSet,
    DescriptorValidationError,
    load_descriptors,
    parse_descriptors,
    render_coverage,
)
from src.schemas import Category

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "achievements_synthetic.json"


@pytest.fixture
def descriptors() -> DescriptorSet:
    return load_descriptors(FIXTURE_PATH)


MINIMAL = {
    "achievement_id": "ach-1",
    "title": "An Achievement",
    "category": "nptel_mooc",
    "provenance": "synthetic",
}


def payload(*items: dict) -> dict:
    """Wrap raw descriptor dicts in the file envelope."""
    return {"source": "test", "achievements": list(items)}


class TestLoading:
    def test_fixture_loads(self, descriptors: DescriptorSet) -> None:
        assert len(descriptors) == 6
        assert descriptors.by_id("ach-syn-4").category is Category.INTERNSHIP_BEYOND_CURRICULUM

    def test_by_id_raises_on_miss(self, descriptors: DescriptorSet) -> None:
        with pytest.raises(KeyError):
            descriptors.by_id("nope")

    def test_of_category_filters(self, descriptors: DescriptorSet) -> None:
        moocs = descriptors.of_category(Category.NPTEL_MOOC)
        assert moocs.ids == ("ach-syn-1", "ach-syn-2", "ach-syn-3")

    def test_missing_file_is_an_error(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_descriptors(tmp_path / "absent.json")


class TestValidation:
    def test_every_problem_is_reported_not_only_the_first(self) -> None:
        with pytest.raises(DescriptorValidationError) as error:
            parse_descriptors(
                payload(
                    {"title": "No id", "category": "nptel_mooc"},
                    {"achievement_id": "ach-2", "category": "nptel_mooc"},
                    {"achievement_id": "ach-3", "title": "Bad category", "category": "vibes"},
                )
            )
        assert len(error.value.problems) == 3

    def test_duplicate_ids_rejected(self) -> None:
        with pytest.raises(DescriptorValidationError, match="duplicate achievement_id"):
            parse_descriptors(payload(MINIMAL, {**MINIMAL, "title": "Same id"}))

    def test_unknown_provenance_rejected(self) -> None:
        with pytest.raises(DescriptorValidationError, match="public_syllabus"):
            parse_descriptors(payload({**MINIMAL, "provenance": "guesswork"}))

    def test_topics_must_be_a_list(self) -> None:
        with pytest.raises(DescriptorValidationError, match="syllabus_topics"):
            parse_descriptors(payload({**MINIMAL, "syllabus_topics": "sql, joins"}))

    def test_empty_list_rejected(self) -> None:
        with pytest.raises(DescriptorValidationError, match="empty"):
            parse_descriptors(payload())


class TestQueryText:
    def test_includes_title_provider_description_and_topics(
        self, descriptors: DescriptorSet
    ) -> None:
        text = descriptors.by_id("ach-syn-4").query_text()
        assert "Backend Engineering Internship" in text
        assert "Synthetic Software Company" in text
        assert "normalisation" in text

    def test_field_subset_narrows_the_query(self, descriptors: DescriptorSet) -> None:
        assert descriptors.by_id("ach-syn-1").query_text(("title",)) == (
            "Introduction to Machine Learning"
        )

    def test_unknown_field_is_an_error(self, descriptors: DescriptorSet) -> None:
        with pytest.raises(ValueError, match="unknown query field"):
            descriptors.by_id("ach-syn-1").query_text(("stipend",))


class TestVerifiability:
    """The categories with the largest benefits have the weakest verifiability."""

    def test_public_syllabus_is_externally_verifiable(self) -> None:
        item = AchievementDescriptor(
            achievement_id="ach-1",
            title="NPTEL course",
            category=Category.NPTEL_MOOC,
            provenance=DescriptorProvenance.PUBLIC_SYLLABUS,
        )
        assert item.is_externally_verifiable is True

    @pytest.mark.parametrize(
        "provenance",
        [
            DescriptorProvenance.STUDENT_SUPPLIED,
            DescriptorProvenance.AUTHOR_DOCUMENT,
            DescriptorProvenance.SYNTHETIC,
        ],
    )
    def test_self_supplied_evidence_is_not(self, provenance: DescriptorProvenance) -> None:
        item = AchievementDescriptor(
            achievement_id="ach-1",
            title="Internship",
            category=Category.INTERNSHIP_BEYOND_CURRICULUM,
            provenance=provenance,
        )
        assert item.is_externally_verifiable is False


class TestCoverage:
    def test_synthetic_set_is_never_metric_grade(self, descriptors: DescriptorSet) -> None:
        coverage = descriptors.coverage()
        assert coverage.is_metric_grade is False
        assert "synthetic" in coverage.blocking_reason
        assert "Metric-grade: NO" in render_coverage(coverage)

    def test_title_only_descriptors_block_metrics(self) -> None:
        bare = DescriptorSet(
            descriptors=(
                AchievementDescriptor(
                    achievement_id="ach-1",
                    title="Just a title",
                    category=Category.PROJECTS,
                    provenance=DescriptorProvenance.STUDENT_SUPPLIED,
                ),
            )
        )
        coverage = bare.coverage()
        assert coverage.is_metric_grade is False
        assert "title and nothing else" in coverage.blocking_reason

    def test_described_real_descriptors_pass(self) -> None:
        described = DescriptorSet(
            descriptors=(
                AchievementDescriptor(
                    achievement_id="ach-1",
                    title="An internship",
                    category=Category.INTERNSHIP_BEYOND_CURRICULUM,
                    description="Six months of backend work on reporting services",
                    provenance=DescriptorProvenance.STUDENT_SUPPLIED,
                ),
            )
        )
        assert described.coverage().is_metric_grade is True

    def test_counts_split_by_category_and_provenance(self, descriptors: DescriptorSet) -> None:
        coverage = descriptors.coverage()
        assert coverage.descriptor_count == 6
        assert coverage.described_count == 6
        assert coverage.externally_verifiable_count == 0
        assert coverage.by_category[Category.NPTEL_MOOC.value] == 3

    def test_empty_set_renders_without_error(self) -> None:
        assert render_coverage(DescriptorSet(descriptors=()).coverage()) == (
            "Achievement descriptors: none."
        )
