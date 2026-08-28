"""Tests for the Stage A1 document-type classifier.

Three things are worth a test here and one of them is not the accuracy.

* **The split is honest.** `split_by_template` is the whole reason the reported
  number means anything, so a test asserts no template appears on both sides. If
  that ever breaks, every figure in the report silently becomes the optimistic
  one.
* **The noise model damages what it claims to.** `add_ocr_noise` exists to
  reproduce a specific observed failure. A test pins that it inserts spaces and
  confuses glyphs rather than doing something else that also lowers accuracy.
* **Stage A survives without the model.** The classifier is optional by design;
  a missing checkpoint has to degrade to the phrase table rather than raise on a
  student's upload.

Accuracy itself is measured by `scripts/train_doctype.py` and recorded in
`outputs/runs/`, not asserted here. A threshold in a test would either be so loose
it never fires or so tight it fails on a library upgrade, and neither tells anyone
whether the model is good.
"""

from __future__ import annotations

import random

import pytest

from config import DocTypeConfig
from src.extraction.pipeline import classify, classify_page
from src.extraction.schema import DocumentType
from src.models.doctype.baseline import KeywordBaseline
from src.models.doctype.dataset import (
    CLASSES,
    TEMPLATES,
    add_ocr_noise,
    generate_dataset,
    split_by_template,
)
from src.models.doctype.evaluate import (
    _unique_abbreviations,
    evaluate_classifier,
    render_comparison,
    render_confusion,
)
from src.models.doctype.hybrid import KeywordThenModel, ModelThenKeyword
from src.models.doctype.train import TfidfDocTypeClassifier


@pytest.fixture(scope="module")
def dataset():
    """A small generated dataset, shared across the tests that only read it."""
    return generate_dataset(samples_per_class=40, seed=7)


class TestDataset:
    """The generator and its splits."""

    def test_every_class_has_templates(self):
        """A class with no template would be silently absent from training."""
        missing = [item.value for item in CLASSES if not TEMPLATES.get(item)]
        assert missing == []

    def test_every_class_has_enough_templates_to_hold_two_out(self):
        """Fewer than three templates and the held-out split cannot be built."""
        thin = {
            item.value: len(TEMPLATES[item])
            for item in CLASSES
            if len(TEMPLATES.get(item, ())) < 3
        }
        assert thin == {}

    def test_generated_pages_are_balanced(self, dataset):
        """Balance is by construction; an imbalance here means a template dropped out."""
        counts = set(dataset.class_counts().values())
        assert counts == {40}

    def test_no_unfilled_slots(self, dataset):
        """A template slot with no value would render as a literal brace."""
        offenders = [page.template_id for page in dataset.pages if "{" in page.text]
        assert offenders == []

    def test_split_shares_no_template(self, dataset):
        """The point of the whole exercise: train and test wordings are disjoint."""
        train, test = split_by_template(dataset, held_out_per_class=2, seed=7)
        assert set(train.groups) & set(test.groups) == set()

    def test_split_keeps_every_class_on_both_sides(self, dataset):
        """A class missing from the test set would inflate the macro average."""
        train, test = split_by_template(dataset, held_out_per_class=2, seed=7)
        assert set(train.labels) == set(test.labels)

    def test_split_refuses_when_a_class_is_too_thin(self, dataset):
        """Holding out more templates than a class has must raise, not return empty."""
        with pytest.raises(ValueError, match="template"):
            split_by_template(dataset, held_out_per_class=99, seed=7)


class TestNoise:
    """The OCR damage model."""

    def test_zero_rate_is_a_no_op(self):
        """No noise means no change, so the sweep's first row is the clean number."""
        text = "Certificate number NPTEL26CS41S334900123"
        assert add_ocr_noise(text, 0.0, random.Random(1)) == text

    def test_damage_grows_with_the_rate(self):
        """A higher rate has to damage more, or the sweep measures nothing.

        Similarity rather than a positional character diff: an inserted space
        shifts every later character, so comparing index to index reports a page
        as almost entirely changed at any rate above zero and the comparison
        stops being about the rate.
        """
        from difflib import SequenceMatcher

        text = "Consolidated score 82 percent, roll number NPTEL26CS4100123" * 4

        def similarity(rate: float) -> float:
            # autojunk=False: on a 200+ character sequence the default heuristic
            # treats every frequent character as junk, which on ordinary prose
            # means most of the alphabet, and the ratio stops describing the text.
            damaged = add_ocr_noise(text, rate, random.Random(3))
            return SequenceMatcher(None, text, damaged, autojunk=False).ratio()

        assert similarity(0.02) > similarity(0.20)

    def test_it_inserts_spaces_into_tokens(self):
        """The failure this model exists to reproduce: an identifier split by a space."""
        text = "NPTEL26CS41S334900123 " * 40
        damaged = add_ocr_noise(text, 0.15, random.Random(11))
        assert "  " in damaged or len(damaged.split()) > len(text.split())

    def test_it_confuses_glyphs_rather_than_random_characters(self):
        """Replacements come from the confusion table, not from the alphabet."""
        from src.models.doctype.dataset import CONFUSIONS

        text = "0" * 400
        damaged = add_ocr_noise(text, 0.5, random.Random(5))
        introduced = set(damaged) - {"0", " "}
        assert introduced <= set(CONFUSIONS["0"])


class TestBaseline:
    """The keyword table, as an estimator."""

    def test_it_matches_the_function_it_wraps(self):
        """The baseline has to be the system's actual behaviour, not a copy of it."""
        texts = [
            "This is to certify that the candidate has successfully completed the course",
            "Consolidated score card for the proctored examination",
            "nothing in particular",
        ]
        assert KeywordBaseline().predict(texts) == [classify(text).value for text in texts]

    def test_it_names_the_classes_it_cannot_reach(self):
        """Its recall cap is structural and should be stated, not discovered."""
        unreachable = KeywordBaseline().unreachable_classes
        assert "patent" in unreachable
        assert "mooc_certificate" not in unreachable


class TestModel:
    """The learned classifier and the hybrids."""

    @pytest.fixture(scope="class")
    @classmethod
    def fitted(cls):
        """A TF-IDF model fitted on held-in templates only."""
        data = generate_dataset(samples_per_class=40, seed=3)
        train, test = split_by_template(data, held_out_per_class=2, seed=3)
        model = TfidfDocTypeClassifier(config=DocTypeConfig(samples_per_class=40))
        model.fit(train.texts, train.labels)
        return model, test

    def test_it_predicts_one_label_per_page(self, fitted):
        """A model returning the wrong number of predictions must not score silently."""
        model, test = fitted
        assert len(model.predict(test.texts)) == len(test.texts)

    def test_it_abstains_rather_than_guessing_on_noise(self, fitted):
        """Below the confidence floor the answer is 'unrecognised', not a guess."""
        model, _ = fitted
        model.min_confidence = 0.99  # force abstention
        assert model.predict(["qwerty asdf zxcv"]) == [DocumentType.UNRECOGNISED.value]

    def test_it_beats_the_baseline_on_unseen_templates(self, fitted):
        """The claim the project makes about this model, as a test.

        Deliberately loose: it asserts the ordering, not a threshold. A model that
        stopped beating a dozen hand-written phrases would be a finding, and this
        is where it would surface.
        """
        model, test = fitted
        model.min_confidence = 0.45
        learned = evaluate_classifier(model, test.texts, test.labels)
        keyword = evaluate_classifier(KeywordBaseline(), test.texts, test.labels)
        assert learned.macro_f1 > keyword.macro_f1

    def test_hybrid_rescues_abstentions(self, fitted):
        """The hybrid may only add answers, never remove or change them."""
        model, test = fitted
        model.min_confidence = 0.45
        alone = model.predict(test.texts)
        hybrid = ModelThenKeyword(model).predict(test.texts)
        for before, after in zip(alone, hybrid, strict=True):
            if before != DocumentType.UNRECOGNISED.value:
                assert after == before

    def test_the_two_hybrid_orders_differ_only_where_both_components_fire(self, fitted):
        """The structural property that makes the order a measurable choice.

        Whether the orders agree is data-dependent - on the embedding model's
        held-out set they never disagreed, on this weaker TF-IDF model they do -
        so which one ships is decided by score in `scripts/train_doctype.py`, not
        asserted here. What must always hold is that a disagreement requires both
        components to have produced a confident answer. A difference anywhere else
        would mean one of the wrappers is dropping or inventing a prediction.
        """
        model, test = fitted
        model.min_confidence = 0.45
        abstain = DocumentType.UNRECOGNISED.value

        model_first = ModelThenKeyword(model).predict(test.texts)
        keyword_first = KeywordThenModel(model).predict(test.texts)
        alone_model = model.predict(test.texts)
        alone_keyword = KeywordBaseline().predict(test.texts)

        for index, (first, second) in enumerate(zip(model_first, keyword_first, strict=True)):
            if first != second:
                assert alone_model[index] != abstain
                assert alone_keyword[index] != abstain


class TestEvaluation:
    """The metric and rendering code."""

    def test_confusion_abbreviations_are_unique(self):
        """Two matrix rows sharing a label are read as one class."""
        labels = ("patent", "publication", "undertaking", "unrecognised", "score_card")
        short = _unique_abbreviations(labels)
        assert len(set(short.values())) == len(labels)

    def test_abstention_is_not_scored_as_correct(self):
        """A model that abstains on everything must not look accurate."""

        class AlwaysAbstains:
            name = "abstainer"

            def predict(self, texts):
                return [DocumentType.UNRECOGNISED.value] * len(texts)

        metrics = evaluate_classifier(
            AlwaysAbstains(), ["a", "b"], ["patent", "publication"]
        )
        assert metrics.accuracy == 0.0
        assert metrics.abstention_rate == 1.0

    def test_the_caveat_travels_with_the_table(self):
        """A table copied out of a terminal must carry its caveat with it."""
        metrics = evaluate_classifier(KeywordBaseline(), ["nothing"], ["patent"])
        rendered = render_comparison([metrics], "not reportable")
        assert "not reportable" in rendered

    def test_confusion_renders_without_a_legend_collision(self):
        """The rendered matrix is read by a person; it has to be unambiguous."""
        data = generate_dataset(samples_per_class=8, seed=2)
        metrics = evaluate_classifier(KeywordBaseline(), data.texts, data.labels)
        rendered = render_confusion(metrics)
        legend = rendered.rsplit("legend: ", 1)[1]
        keys = [pair.split("=")[0] for pair in legend.split(", ")]
        assert len(keys) == len(set(keys))


class TestStageAIntegration:
    """Stage A has to work with the model, and has to work without it."""

    def test_classify_page_always_returns_a_decision(self):
        """Whatever the checkpoint situation, a page gets typed."""
        decision = classify_page("has successfully completed the course")
        assert decision.document_type is DocumentType.MOOC_CERTIFICATE
        assert decision.route

    def test_empty_text_abstains(self):
        """An unreadable page is 'unrecognised', never a confident guess."""
        assert classify_page("   ").document_type is DocumentType.UNRECOGNISED

    def test_it_falls_back_when_the_model_is_switched_off(self, monkeypatch):
        """DOCTYPE_MODEL=off pins Stage A to its pre-model behaviour."""
        from src.models.doctype import infer

        monkeypatch.setenv("DOCTYPE_MODEL", "off")
        infer.reset_cache()
        decision = infer.classify_document("this document is an admit card / hall ticket")
        assert decision.route in (infer.ROUTE_KEYWORD, infer.ROUTE_ABSTAINED)

    def test_a_missing_checkpoint_is_not_an_error(self, monkeypatch, tmp_path):
        """A fresh clone has no checkpoint and must still read documents."""
        from src.models.doctype import infer

        monkeypatch.setattr(
            "config.DocTypeConfig.checkpoint_path",
            property(lambda self: tmp_path / "absent.joblib"),
        )
        infer.reset_cache()
        decision = infer.classify_document("has successfully completed the course")
        assert decision.document_type is DocumentType.MOOC_CERTIFICATE
        assert "no checkpoint" in infer.load_failure_reason()
        infer.reset_cache()
