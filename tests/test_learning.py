"""Learning from what the committee decided, and refusing to learn from too little.

This package is the only part of the system that changes with use, which makes it
the part most able to overclaim. Every test here is about a boundary:

* **The vector carries nothing readable.** It outlives the page (design rules §5),
  so a name or a course title in it would be retained content wearing a different
  name. ``TestTheVectorCarriesNoWords`` is the guard.
* **Too little data reports nothing.** Not a weak answer, not a wide interval -
  nothing, with a sentence saying why. A difference from four documents is a
  difference from four documents.
* **Precedent adds and never subtracts.** A ranking that arrives from the rules
  keeps every category it had, at no lower a score. Otherwise the recommendation
  becomes the filter that decides what gets nominated, which is exactly what
  design rules §2 rule 7 forbids.
* **Nothing produces a verdict.** A distance is reported as a named difference
  with what it was compared against beside it, or it is not reported.
"""

from __future__ import annotations

import sqlite3

import pytest

from src.learning.features import FEATURE_VERSION, INK_GRID, profile_document
from src.learning.normality import (
    DEVIATION_THRESHOLD,
    IssuerModel,
    compare,
    describe_cell,
    fit,
    plain_name,
)
from src.learning.precedent import apply_precedent, precedent_reasons
from src.learning.store import (
    MIN_SAMPLES_FOR_NORMALITY,
    MIN_SAMPLES_FOR_PRECEDENT,
    LearningStore,
)
from src.schemas import Category
from src.suggest.schema import CategorySuggestion, Evidence, Reason, SuggestionSet
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, make_pdf

FORBIDDEN = ("fake", "forged", "fraud", "suspicious", "invalid", "tampered", "altered")


@pytest.fixture
def corpus() -> LearningStore:
    """A throwaway corpus on its own in-memory database."""
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    return LearningStore(connection)


def certificate(marker: str = "", ink: int = 0) -> bytes:
    """A certificate that can be varied without changing its shape much."""
    lines = [*NPTEL_CERTIFICATE_TEXT]
    if marker:
        lines.append(marker)
    lines.extend("#" * 60 for _ in range(ink))
    return make_pdf(lines)


def add(
    store: LearningStore,
    index: int,
    category: str = "grade_upgradation",
    outcome: str = "accepted",
    issuer: str = "Oracle",
    document_type: str = "mooc_certificate",
    ink: int = 0,
) -> None:
    """One corpus row from a generated page."""
    body = certificate(marker=f"reference {index:04d}", ink=ink)
    store.record(
        profile=profile_document(body, f"doc{index:04d}"),
        nomination_id=f"nom{index:04d}",
        student_id=f"anon-{index:04d}",
        category=category,
        outcome=outcome,
        document_type=document_type,
        issuer=issuer,
    )


class TestTheVectorCarriesNoWords:
    """It outlives the page, so nothing legible may be in it."""

    def test_every_measurement_is_a_number(self) -> None:
        profile = profile_document(certificate(), "doc-1")
        assert profile.is_usable
        assert all(isinstance(value, float) for value in profile.vector)

    def test_the_names_describe_places_not_content(self) -> None:
        """A feature name is a position or a property, never a field read off the page."""
        profile = profile_document(certificate(), "doc-2")
        for name in profile.names:
            assert not any(
                word in name
                for word in ("name", "roll", "student", "holder", "course", "title", "text")
            ), name

    def test_two_documents_differing_only_in_words_stay_close(self) -> None:
        """Wording moves the vector a little. It does not move it into another shape."""
        first = profile_document(certificate("awarded to A"), "doc-3")
        second = profile_document(certificate("awarded to B"), "doc-4")
        pairs = zip(first.vector, second.vector, strict=True)
        assert max(abs(left - right) for left, right in pairs) < 0.2

    def test_an_unrenderable_page_is_not_an_error(self) -> None:
        profile = profile_document(b"%PDF-1.4 truncated", "doc-5")
        assert profile.is_usable is False
        assert profile.note

    def test_the_producer_string_is_never_stored(self) -> None:
        """It routinely carries an account name (design rules §2, rule 8)."""
        page = certificate().replace(b"/Producer", b"/Producer (Word for A Real Person) /X", 1)
        profile = profile_document(page, "doc-6")
        readings = profile.as_dict()
        assert "producer_bucket" in readings
        assert 0.0 <= readings["producer_bucket"] <= 1.0


class TestTheGridLocatesAChange:
    """The measurement that makes a named difference possible."""

    def test_a_cell_reads_as_somewhere_on_the_page(self) -> None:
        assert "top" in describe_cell(0, 0)
        assert "left" in describe_cell(0, 0)
        assert "bottom" in describe_cell(INK_GRID - 1, INK_GRID - 1)
        assert "right" in describe_cell(INK_GRID - 1, INK_GRID - 1)

    def test_a_measurement_reads_as_a_phrase(self) -> None:
        assert plain_name("ink_5_3").startswith("the ink in")
        assert plain_name("margin_top") == "the top margin"

    def test_extra_ink_moves_the_cells_it_is_in(self) -> None:
        plain = profile_document(certificate(), "doc-7").as_dict()
        marked = profile_document(certificate(ink=6), "doc-8").as_dict()
        moved = [
            name
            for name in plain
            if name.startswith("ink_") and abs(plain[name] - marked[name]) > 0.01
        ]
        assert moved, "adding ink to a page must move some cell"


class TestTooLittleDataReportsNothing:
    """The boundary that keeps this honest."""

    def test_a_model_below_the_floor_is_unusable(self, corpus: LearningStore) -> None:
        for index in range(MIN_SAMPLES_FOR_NORMALITY - 1):
            add(corpus, index)
        names = profile_document(certificate(), "probe").names
        model = fit("Oracle", corpus.vectors_for("Oracle"), names)
        assert model.is_usable is False

    def test_it_says_why_rather_than_reporting_no_differences(self) -> None:
        """'Nothing found' and 'could not look' must never render the same."""
        model = IssuerModel(issuer="Oracle", sample_count=4)
        report = compare(profile_document(certificate(), "probe"), model)
        assert report.was_compared is False
        assert report.has_observations is False
        assert "4 accepted documents" in report.headline()
        assert str(MIN_SAMPLES_FOR_NORMALITY) in report.headline()

    def test_an_unmeasurable_page_is_not_compared(self, corpus: LearningStore) -> None:
        for index in range(MIN_SAMPLES_FOR_NORMALITY + 2):
            add(corpus, index)
        names = profile_document(certificate(), "probe").names
        model = fit("Oracle", corpus.vectors_for("Oracle"), names)
        report = compare(profile_document(b"not a pdf", "bad"), model)
        assert report.was_compared is False


class TestItComparesAndNamesTheDifference:
    """What a reviewer actually reads."""

    @pytest.fixture
    def model(self, corpus: LearningStore) -> IssuerModel:
        for index in range(MIN_SAMPLES_FOR_NORMALITY + 5):
            add(corpus, index, ink=index % 2)  # a little natural spread
        names = profile_document(certificate(), "probe").names
        return fit("Oracle", corpus.vectors_for("Oracle"), names)

    def test_a_page_like_the_others_reports_no_differences(self, model: IssuerModel) -> None:
        report = compare(profile_document(certificate("reference 9999"), "probe"), model)
        assert report.was_compared is True
        assert report.has_observations is False
        assert "measures like" in report.headline()

    def test_a_page_unlike_the_others_names_what_differs(self, model: IssuerModel) -> None:
        report = compare(profile_document(certificate(ink=25), "odd"), model)
        assert report.was_compared is True
        assert report.has_observations is True
        assert all("than on the" in line for line in report.lines())

    def test_every_line_says_what_it_was_compared_against(self, model: IssuerModel) -> None:
        report = compare(profile_document(certificate(ink=25), "odd"), model)
        for line in report.lines():
            assert str(model.sample_count) in line

    def test_the_headline_says_a_difference_is_not_a_finding(self, model: IssuerModel) -> None:
        report = compare(profile_document(certificate(ink=25), "odd"), model)
        assert "not findings" in report.headline()
        assert "Look at the page" in report.headline()

    def test_it_never_calls_a_document_anything(self, model: IssuerModel) -> None:
        report = compare(profile_document(certificate(ink=25), "odd"), model)
        surface = (report.headline() + " " + " ".join(report.lines())).lower()
        for word in FORBIDDEN:
            assert word not in surface, f"{word!r} in the report"

    def test_at_most_three_differences_are_reported(self, model: IssuerModel) -> None:
        report = compare(profile_document(certificate(ink=40), "odd"), model)
        assert len(report.observations) <= 3

    def test_a_measurement_every_document_agrees_on_is_skipped(self) -> None:
        """Zero spread would otherwise divide by zero and flag a one-bit change."""
        flat = [(1.0, 5.0)] * (MIN_SAMPLES_FOR_NORMALITY + 1)
        model = fit("Fixed", flat, ("constant", "spread"))
        assert model.is_usable
        from src.learning.features import DocumentProfile

        probe = DocumentProfile(
            document_id="p", names=("constant", "spread"), vector=(99.0, 5.0)
        )
        assert compare(probe, model).has_observations is False


class TestPrecedentOnlyAdds:
    """design rules §2, rule 7. The recommendation must not become the filter."""

    def _seeded(self, store: LearningStore, count: int, category: str) -> None:
        for index in range(count):
            add(store, index, category=category)

    def test_below_the_floor_there_is_no_precedent(self, corpus: LearningStore) -> None:
        self._seeded(corpus, MIN_SAMPLES_FOR_PRECEDENT - 1, "grade_upgradation")
        assert precedent_reasons(corpus, document_type="mooc_certificate") == {}

    def test_above_it_the_accepted_category_is_offered(self, corpus: LearningStore) -> None:
        self._seeded(corpus, MIN_SAMPLES_FOR_PRECEDENT + 3, "grade_upgradation")
        reasons = precedent_reasons(corpus, document_type="mooc_certificate")
        assert Category.GRADE_UPGRADATION in reasons
        assert reasons[Category.GRADE_UPGRADATION].evidence is Evidence.APPROVED_PRECEDENT

    def test_only_accepted_nominations_count(self, corpus: LearningStore) -> None:
        """A rejection says nothing reliable about where a document belonged."""
        for index in range(MIN_SAMPLES_FOR_PRECEDENT + 3):
            add(corpus, index, category="grade_upgradation", outcome="rejected")
        assert precedent_reasons(corpus, document_type="mooc_certificate") == {}

    def test_no_existing_suggestion_loses_its_place(self, corpus: LearningStore) -> None:
        self._seeded(corpus, MIN_SAMPLES_FOR_PRECEDENT + 3, "grade_upgradation")
        ranking = SuggestionSet(
            document_id="doc",
            suggestions=(
                CategorySuggestion(
                    category=Category.NPTEL_MOOC,
                    score=0.9,
                    reasons=(Reason(Evidence.DOCUMENT_TYPE, "it is a MOOC certificate", 0.9),),
                ),
            ),
            method="rules",
        )
        after = apply_precedent(ranking, corpus, document_type="mooc_certificate")

        before_scores = {item.category: item.score for item in ranking.suggestions}
        after_scores = {item.category: item.score for item in after.suggestions}
        for category, score in before_scores.items():
            assert category in after_scores
            assert after_scores[category] >= score

    def test_precedent_can_introduce_a_category_the_rules_missed(
        self, corpus: LearningStore
    ) -> None:
        """The case it exists for."""
        self._seeded(corpus, MIN_SAMPLES_FOR_PRECEDENT + 3, "grade_upgradation")
        empty = SuggestionSet(document_id="doc", method="rules")
        after = apply_precedent(empty, corpus, document_type="mooc_certificate")
        assert Category.GRADE_UPGRADATION in {item.category for item in after.suggestions}
        assert after.method == "precedent"

    def test_it_cannot_outrank_knowing_what_the_document_is(
        self, corpus: LearningStore
    ) -> None:
        self._seeded(corpus, 40, "grade_upgradation")
        ranking = SuggestionSet(
            document_id="doc",
            suggestions=(
                CategorySuggestion(
                    category=Category.NPTEL_MOOC,
                    score=0.9,
                    reasons=(Reason(Evidence.DOCUMENT_TYPE, "it is a MOOC certificate", 0.9),),
                ),
            ),
            method="rules",
        )
        after = apply_precedent(ranking, corpus, document_type="mooc_certificate")
        assert after.suggestions[0].category is Category.NPTEL_MOOC

    def test_the_note_says_it_is_a_record_not_a_rule(self, corpus: LearningStore) -> None:
        self._seeded(corpus, MIN_SAMPLES_FOR_PRECEDENT + 3, "grade_upgradation")
        after = apply_precedent(
            SuggestionSet(document_id="doc"), corpus, document_type="mooc_certificate"
        )
        joined = " ".join(after.notes)
        assert "not a rule" in joined
        assert "every category is still open" in joined


class TestTheCorpusItself:
    """Storage boundaries."""

    def test_a_document_is_recorded_once_per_nomination(self, corpus: LearningStore) -> None:
        add(corpus, 1)
        add(corpus, 1)
        assert corpus.size() == 1

    def test_vectors_are_only_returned_for_matching_versions(
        self, corpus: LearningStore
    ) -> None:
        """Mixing versions would compare a number against a different definition."""
        for index in range(3):
            add(corpus, index)
        assert corpus.vectors_for("Oracle", version=FEATURE_VERSION)
        assert corpus.vectors_for("Oracle", version=FEATURE_VERSION + 1) == []

    def test_issuers_lists_only_accepted_rows(self, corpus: LearningStore) -> None:
        add(corpus, 1, outcome="accepted")
        add(corpus, 2, outcome="rejected")
        assert corpus.issuers() == {"Oracle": 1}

    def test_deviation_threshold_is_the_conventional_cut(self) -> None:
        """Kept rather than tuned: there is no labelled set to tune it against."""
        assert DEVIATION_THRESHOLD == 3.5
