"""Using the trained classifier inside Stage A, and doing without it safely.

This is the only place the rest of the codebase touches the model. Everything
else - extraction, the checklist, the reviewer's worklist - asks
:func:`classify_document` what a page is and gets an answer whether or not a
checkpoint has ever been trained.

Three properties matter more here than accuracy does.

**It always answers.** No checkpoint, no scikit-learn, a corrupt file, a card that
does not match its model: every one of those falls back to the keyword table in
`src/extraction/pipeline.py`, which is what the system did before this model
existed. A missing artefact degrades Stage A to its previous behaviour rather than
breaking an upload a student is waiting on.

**It says how it decided.** The returned :class:`TypeDecision` carries the route -
model, keyword table, or abstention - and the confidence. That string is what
appears as the field's evidence, so a reviewer reading the extraction can see that
a page was typed by a model rather than by a phrase match, and weigh it
accordingly.

**It loads once.** The checkpoint is cached at module level. A packet is a few
dozen pages and reloading a sentence-transformer for each of them would make Stage
A slower than the OCR that feeds it.

What this module must never be read as: a statement about a document's
authenticity. It reports what a page *appears to be* so the right fields are read
from it. Design rules §2, rule 2.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass

from config import DocTypeConfig
from src.extraction.pipeline import classify as classify_by_keyword
from src.extraction.pipeline import exam_form_type, is_payment_receipt, is_titled_certificate
from src.extraction.schema import DocumentType

logger = logging.getLogger(__name__)

# How a page's type was decided, for the evidence string on the field.
ROUTE_MODEL = "model"
ROUTE_KEYWORD = "keyword table"
ROUTE_ABSTAINED = "neither"

_lock = threading.Lock()
_cached_model: object | None = None
_load_attempted = False
_load_failure: str = ""


@dataclass(frozen=True)
class TypeDecision:
    """What a page is, how that was decided, and how sure the decider was."""

    document_type: DocumentType
    route: str
    confidence: float

    @property
    def evidence(self) -> str:
        """The short string shown beside the value in the extraction."""
        if self.route == ROUTE_ABSTAINED:
            return "no marker matched and the model was not confident"
        if self.route == ROUTE_MODEL:
            return f"typed by model at {self.confidence:.0%} confidence"
        return "matched a known marker phrase"


def model_enabled() -> bool:
    """Whether the learned classifier may be used at all.

    `DOCTYPE_MODEL=off` forces the keyword table. This exists so a demonstration,
    a test, or a debugging session can pin Stage A to its pre-model behaviour
    without deleting a checkpoint, and so the difference the model makes can be
    shown live rather than described.
    """
    return os.environ.get("DOCTYPE_MODEL", "").strip().lower() not in ("off", "0", "false")


def _load() -> object | None:
    """Load the checkpoint once. Returns None when there is nothing usable.

    A failure is logged at INFO, not WARNING: running without a trained checkpoint
    is a supported state - it is what every fresh clone does - and a warning on
    every upload would train people to ignore warnings.
    """
    global _cached_model, _load_attempted, _load_failure

    with _lock:
        if _load_attempted:
            return _cached_model
        _load_attempted = True

        path = DocTypeConfig().checkpoint_path
        if not path.exists():
            _load_failure = (
                f"no checkpoint at {path.name}; train one with "
                f"python scripts/train_doctype.py"
            )
            logger.info("Document-type model not loaded: %s", _load_failure)
            return None

        try:
            from src.mlops.registry import load_checkpoint

            checkpoint = load_checkpoint(path)
        except Exception as error:  # noqa: BLE001 - any failure falls back the same way
            _load_failure = f"{type(error).__name__}: {error}"
            logger.info("Document-type model not loaded: %s", _load_failure)
            return None

        _cached_model = checkpoint.model
        logger.info(
            "Document-type model loaded: %s (%s, macro F1 %.3f)",
            checkpoint.metadata.name,
            checkpoint.metadata.digest,
            checkpoint.metadata.metrics.get("macro_f1", float("nan")),
        )
        return _cached_model


def reset_cache() -> None:
    """Forget the loaded model. For tests, and after retraining in a live process."""
    global _cached_model, _load_attempted, _load_failure
    with _lock:
        _cached_model = None
        _load_attempted = False
        _load_failure = ""


def load_failure_reason() -> str:
    """Why the model is not in use, or an empty string when it is."""
    return _load_failure


def classify_document(text: str) -> TypeDecision:
    """Decide what one page is, by model where possible and by phrase match otherwise.

    The keyword table is consulted whenever the model abstains or is unavailable,
    which is the hybrid policy that won the held-out comparison in
    `scripts/train_doctype.py` - measured, not assumed.

    Consulting order is not re-decided here. The checkpoint holds whichever
    ordering won its evaluation, and this function only adds the same keyword
    fallback for the case where no checkpoint loaded at all. Order can matter: on
    the embedding model's held-out set the two components never contradicted each
    other, so the orders scored identically, but the weaker TF-IDF model does
    produce pages where both fire and disagree. Which order wins is therefore a
    measurement, and it is made where the models are measured.
    """
    if not text.strip():
        return TypeDecision(DocumentType.UNRECOGNISED, ROUTE_ABSTAINED, 0.0)

    model = _load() if model_enabled() else None

    if model is not None:
        try:
            predicted = model.predict([text])[0]
            confidence = _confidence(model, text)
        except Exception as error:  # noqa: BLE001 - a broken model must not break an upload
            logger.warning("Document-type model failed on a page, falling back: %s", error)
        else:
            if predicted != DocumentType.UNRECOGNISED.value:
                # An exam application or admit card mentioning future scorecards in a legal
                # disclaimer must never be classified as a score card without marks or scores.
                lowered = text.lower()
                admit_markers = (
                    "application form",
                    "admit card",
                    "hall ticket",
                    "exam city",
                    "examination city",
                    "exam center",
                    "test center",
                    "exam details",
                    "examination details",
                    "application fee",
                    "exam registration",
                )
                score_markers = (
                    "marks obtained",
                    "all india rank",
                    "gate score",
                    "qualifying marks",
                    "percentile",
                    "consolidated score:",
                    "assignment score:",
                )
                has_admit = any(m in lowered for m in admit_markers)
                has_score = any(s in lowered for s in score_markers)
                if has_admit and not has_score:
                    # Which exam document it is follows what the page calls itself
                    # first: GATE's application form is not its admit card.
                    exam_type = exam_form_type(lowered) or DocumentType.ADMIT_CARD
                    return TypeDecision(exam_type, ROUTE_KEYWORD, 1.0)
                if is_payment_receipt(text):
                    # A class the checkpoint was never trained on, so its guess
                    # here means nothing: a receipt it calls a bank statement
                    # would answer the stipend requirement and never set a fee.
                    return TypeDecision(DocumentType.PAYMENT_RECEIPT, ROUTE_KEYWORD, 1.0)

                if confidence >= 0.70:
                    return TypeDecision(DocumentType(predicted), ROUTE_MODEL, confidence)
                # When model confidence is not high (< 70%), prefer known keyword markers
                by_keyword = classify_by_keyword(text)
                if by_keyword is not DocumentType.UNRECOGNISED:
                    return TypeDecision(by_keyword, ROUTE_KEYWORD, 1.0)
                return TypeDecision(DocumentType(predicted), ROUTE_MODEL, confidence)

    by_keyword = classify_by_keyword(text)
    if by_keyword is not DocumentType.UNRECOGNISED:
        return TypeDecision(by_keyword, ROUTE_KEYWORD, 1.0)
    if is_payment_receipt(text):
        return TypeDecision(DocumentType.PAYMENT_RECEIPT, ROUTE_KEYWORD, 1.0)
    if is_titled_certificate(text):
        # "Certificate of Participation" and its kind, which neither the table nor
        # the checkpoint was built on: a competition's certificate is a certificate.
        return TypeDecision(DocumentType.MOOC_CERTIFICATE, ROUTE_KEYWORD, 1.0)

    return TypeDecision(DocumentType.UNRECOGNISED, ROUTE_ABSTAINED, 0.0)


def _confidence(model: object, text: str) -> float:
    """The model's probability for its own prediction, or 0.0 if it cannot say.

    A hybrid wrapper has no probabilities of its own; the number comes from the
    learned component inside it. Returning 0.0 rather than inventing a value keeps
    "the model was confident" from being asserted on a model that never said so.
    """
    inner = getattr(model, "model", model)  # unwrap a hybrid
    predict_proba = getattr(inner, "predict_proba", None)
    if predict_proba is None:
        return 0.0
    try:
        row = predict_proba([text])[0]
        return float(max(row))
    except Exception:  # noqa: BLE001 - confidence is optional, the label is not
        return 0.0


__all__ = [
    "ROUTE_ABSTAINED",
    "ROUTE_KEYWORD",
    "ROUTE_MODEL",
    "TypeDecision",
    "classify_document",
    "load_failure_reason",
    "model_enabled",
    "reset_cache",
]
