"""Tests for category suggestion.

``TestNothingIsExcluded`` is the one that guards the design. A suggester that gets
a document wrong costs a student a click; a suggester that presents a category as
unavailable costs them the nomination. Nothing in this package may ever produce
the second, and the tests check the wording as well as the structure
(design rules §2, rule 7).

``TestWhereEachRouteStops`` asserts the measurement the package exists to make:
the rule route is perfect on documents whose type is known and silent on the rest,
which is precisely the shape that justifies a text route existing at all.
"""

from __future__ import annotations

import pytest

from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.schemas import Category
from src.suggest.descriptors import CATEGORY_TEXT, described_categories
from src.suggest.evaluate import RuleSuggester, compare, render, score
from src.suggest.fixtures import DOCUMENTS, typed, untyped
from src.suggest.rules import DOCUMENT_TYPE_ROUTES, suggest_from_extraction, suggest_from_packet
from src.suggest.text import RandomSuggester, TfidfSuggester


def extraction(
    document_type: DocumentType, fields: dict[str, str] | None = None, confidence: float = 0.95
) -> Extraction:
    """One extraction of a given kind."""
    found = {name: (value, confidence, "test") for name, value in (fields or {}).items()}
    return Extraction(
        document_id="test-doc",
        route=ExtractionRoute.REGISTRY,
        document_type=document_type,
        fields=merge_fields(empty_fields(), found),
    )


class TestRuleRoute:
    """Reading a category off what a document is."""

    def test_a_mooc_certificate_leads_with_the_mooc_category(self) -> None:
        result = suggest_from_extraction(extraction(DocumentType.MOOC_CERTIFICATE))
        assert result.top is not None
        assert result.top.category is Category.NPTEL_MOOC

    def test_one_document_can_support_several_categories(self) -> None:
        # A MOOC certificate is also a prior-learning source and a Grade
        # Upgradation certification. Collapsing that to one would make the choice
        # for the student.
        categories = {
            item.category for item in suggest_from_extraction(
                extraction(DocumentType.MOOC_CERTIFICATE)
            ).suggestions
        }
        assert Category.RECOGNITION_OF_PRIOR_LEARNING in categories
        assert Category.GRADE_UPGRADATION in categories

    def test_every_suggestion_carries_a_reason(self) -> None:
        for document_type in DOCUMENT_TYPE_ROUTES:
            for suggestion in suggest_from_extraction(extraction(document_type)).suggestions:
                assert suggestion.reasons, f"{document_type} produced a reason-free suggestion"
                assert suggestion.why.strip()

    def test_every_reason_reads_plainly(self) -> None:
        """The portal sits inside UMS: a reason names the rule, not this project's files.

        The section each rule comes from is kept beside it in the code
        (src/suggest/rules.py) for anyone checking it against docs/criteria.md.
        """
        for document_type in DOCUMENT_TYPE_ROUTES:
            for suggestion in suggest_from_extraction(extraction(document_type)).suggestions:
                for reason in suggestion.reasons:
                    assert "criteria.md" not in reason.detail
                    assert "§" not in reason.detail

    def test_an_undertaking_identifies_nothing(self) -> None:
        # Every category asks for the same form, so it cannot point at one.
        result = suggest_from_extraction(extraction(DocumentType.UNDERTAKING))
        assert not result.suggestions

    def test_an_unrecognised_document_produces_nothing_from_rules(self) -> None:
        result = suggest_from_extraction(extraction(DocumentType.UNRECOGNISED))
        assert not result.suggestions
        assert result.notes

    def test_a_stipend_field_adds_support_for_internship(self) -> None:
        without = suggest_from_extraction(extraction(DocumentType.UNRECOGNISED))
        with_field = suggest_from_extraction(
            extraction(DocumentType.UNRECOGNISED, {"stipend_amount_inr": "18000"})
        )
        assert not without.suggestions
        assert with_field.top is not None
        assert with_field.top.category is Category.INTERNSHIP_BEYOND_CURRICULUM

    def test_a_duration_alone_does_not_imply_an_internship(self) -> None:
        """The bug this guards: an NPTEL certificate reads "12 week course".

        Treating a duration as an independent signal put Internship Beyond
        Curriculum second on a MOOC certificate, above two categories the document
        genuinely supports. A duration sharpens a reading; it does not create one.
        """
        result = suggest_from_extraction(
            extraction(DocumentType.MOOC_CERTIFICATE, {"duration_months": "3"})
        )
        categories = {item.category for item in result.suggestions}
        assert Category.INTERNSHIP_BEYOND_CURRICULUM not in categories

    def test_a_duration_still_strengthens_an_internship_the_type_supports(self) -> None:
        without = suggest_from_extraction(
            extraction(DocumentType.INTERNSHIP_OFFER_LETTER, {"stipend_amount_inr": "18000"})
        )
        with_duration = suggest_from_extraction(
            extraction(
                DocumentType.INTERNSHIP_OFFER_LETTER,
                {"stipend_amount_inr": "18000", "duration_months": "6"},
            )
        )
        assert without.top is not None and with_duration.top is not None
        assert with_duration.top.score > without.top.score

    def test_a_stipend_alone_does_imply_an_internship(self) -> None:
        """A stipend stands on its own where a duration does not: nothing else pays one."""
        result = suggest_from_extraction(
            extraction(DocumentType.UNRECOGNISED, {"stipend_amount_inr": "18000"})
        )
        assert result.top is not None
        assert result.top.category is Category.INTERNSHIP_BEYOND_CURRICULUM

    def test_a_low_confidence_field_carries_less_weight(self) -> None:
        """A value read off a poor scan points somewhere, but less firmly."""
        confident = suggest_from_extraction(
            extraction(DocumentType.UNRECOGNISED, {"stipend_amount_inr": "18000"}, 0.95)
        )
        uncertain = suggest_from_extraction(
            extraction(DocumentType.UNRECOGNISED, {"stipend_amount_inr": "18000"}, 0.40)
        )
        assert uncertain.top is not None and confident.top is not None
        assert uncertain.top.score < confident.top.score

    def test_a_packet_accumulates_support(self) -> None:
        one = suggest_from_extraction(extraction(DocumentType.INTERNSHIP_OFFER_LETTER))
        packet = suggest_from_packet(
            [
                extraction(DocumentType.INTERNSHIP_OFFER_LETTER),
                extraction(DocumentType.INTERNSHIP_COMPLETION),
            ]
        )
        assert one.top is not None and packet.top is not None
        assert packet.top.category is Category.INTERNSHIP_BEYOND_CURRICULUM
        assert packet.top.score > one.top.score

    def test_a_typed_document_is_marked_confident(self) -> None:
        assert suggest_from_extraction(extraction(DocumentType.PATENT)).is_confident

    def test_an_untyped_document_is_not(self) -> None:
        assert not suggest_from_extraction(extraction(DocumentType.UNRECOGNISED)).is_confident


class TestDescriptors:
    """The text the learned routes compare against."""

    def test_no_descriptor_exists_for_an_unpublished_category(self) -> None:
        # Writing one would be inventing the criteria this project refuses to
        # invent (design rules §13).
        for category in (
            Category.SEMESTER_ABROAD,
            Category.PENDING_SOCIAL_MEDIA_PRESENCE,
            Category.PENDING_CO_CURRICULAR,
            Category.PENDING_EARN_EXTRA_CREDITS,
        ):
            assert category not in CATEGORY_TEXT

    def test_every_documented_category_has_one(self) -> None:
        from src.eligibility.constants import DOCUMENTED_CATEGORIES

        assert set(described_categories()) == set(DOCUMENTED_CATEGORIES)

    def test_the_order_is_stable(self) -> None:
        assert described_categories() == described_categories()


class TestWhereEachRouteStops:
    """The measurement this package exists to make."""

    def test_the_rule_route_is_perfect_where_the_type_is_known(self) -> None:
        result = score(RuleSuggester(), typed(), "type known")
        assert result.top_1 == 1.0
        assert result.coverage == 1.0

    def test_the_rule_route_is_silent_where_it_is_not(self) -> None:
        # Silent rather than wrong. This is the gap a text route fills, and the
        # reason one exists at all.
        result = score(RuleSuggester(), untyped(), "type unknown")
        assert result.coverage == 0.0

    def test_the_text_route_answers_where_the_rules_cannot(self) -> None:
        result = score(TfidfSuggester(), untyped(), "type unknown")
        assert result.coverage == 1.0

    def test_every_route_beats_the_random_floor_overall(self) -> None:
        random_score = score(RandomSuggester(), DOCUMENTS, "all")
        for suggester in (RuleSuggester(), TfidfSuggester()):
            assert score(suggester, DOCUMENTS, "all").top_1 > random_score.top_1

    def test_the_report_refuses_to_call_synthetic_figures_reportable(self) -> None:
        report = compare([RuleSuggester(), TfidfSuggester()])
        assert not report.is_reportable
        assert report.blocking_reasons()

    def test_the_rendered_table_says_so_on_its_face(self) -> None:
        text = render(compare([RuleSuggester()]))
        assert "Reportable: NO" in text
        assert "share an author" in text

    def test_the_blocking_reason_names_the_shared_author_problem(self) -> None:
        """The figure to distrust is a text route near 1.00, and the file says why."""
        from src.suggest.fixtures import BLOCKING_REASON

        assert "share an author" in BLOCKING_REASON
        assert "inflated" in BLOCKING_REASON


class TestNothingIsExcluded:
    """design rules §2, rule 7. A suggestion is an offer, never a gate."""

    FORBIDDEN = (
        "not eligible",
        "cannot apply",
        "do not apply",
        "ineligible",
        "not available",
        "unavailable",
        "rejected",
        "disqualified",
    )

    def every_string(self):
        """Every reader-facing string this package can produce."""
        tfidf = TfidfSuggester()
        for document in DOCUMENTS:
            for result in (
                suggest_from_extraction(document.to_extraction()),
                tfidf.suggest(document.document_id, document.text),
            ):
                yield result.line()
                yield from result.notes
                for suggestion in result.suggestions:
                    yield suggestion.why
                    for reason in suggestion.reasons:
                        yield reason.detail

    def test_no_string_tells_a_student_they_may_not_apply(self) -> None:
        offences = [
            (phrase, text)
            for text in self.every_string()
            for phrase in self.FORBIDDEN
            if phrase in (text or "").lower()
        ]
        assert not offences, f"A suggestion excluded a category: {offences}"

    def test_an_empty_result_invites_the_student_to_choose(self) -> None:
        result = suggest_from_extraction(extraction(DocumentType.UNRECOGNISED))
        assert any("choosing a category yourself" in note.lower() for note in result.notes)

    @pytest.mark.parametrize("document_type", list(DocumentType))
    def test_no_document_type_ever_names_a_category_it_rules_out(
        self, document_type: DocumentType
    ) -> None:
        # The structure carries this, not the wording: there is no "excluded"
        # field to populate, so there is nothing for a later change to fill in.
        result = suggest_from_extraction(extraction(document_type))
        assert not hasattr(result, "excluded")
        assert not hasattr(result, "ineligible")


class TestGradeUpgradationIsConditioned:
    """A completed course is prior learning first and a grade upgradation last.

    criteria.md §8 admits a certification only as the school recommends it (row 5)
    or as a proctored certification with at least B+ already held in the mapped
    course (row 6). The portal's own achievement-type list for the category says
    "Industry Certifications", not certifications at large. So an ordinary platform
    course completion - a free Infosys Springboard course, say - supports prior
    learning and MOOC equivalence outright, and grade upgradation only if a
    condition nobody has checked yet turns out to hold.

    The route is ranked, not removed. Dropping it would decide against the student
    on that unchecked fact, which is the discouragement design rules §2 rule 7
    forbids.
    """

    def suggestions(self) -> list:
        return suggest_from_extraction(extraction(DocumentType.MOOC_CERTIFICATE)).suggestions

    def test_prior_learning_outranks_grade_upgradation(self):
        order = [item.category for item in self.suggestions()]
        assert order.index(Category.RECOGNITION_OF_PRIOR_LEARNING) < order.index(
            Category.GRADE_UPGRADATION
        )

    def test_mooc_equivalence_leads(self):
        assert self.suggestions()[0].category is Category.NPTEL_MOOC

    def test_grade_upgradation_is_still_offered(self):
        """Ranked last is not the same as refused."""
        assert Category.GRADE_UPGRADATION in {item.category for item in self.suggestions()}

    def test_the_reason_names_the_condition_rather_than_the_refusal(self):
        why = next(
            item for item in self.suggestions() if item.category is Category.GRADE_UPGRADATION
        ).why
        assert "proctored" in why.lower()
        assert "recommend" in why.lower()
