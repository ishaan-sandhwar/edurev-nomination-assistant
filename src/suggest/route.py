"""Choosing which suggestion route to use, cheapest and strongest first.

The same cascade shape as Stage A extraction, one layer up, and for the same
reason. A document whose type the cascade recognised has already been identified;
asking a model to re-derive that from wording would be replacing an answer with a
guess. The measurement in ``evaluate.py`` bears this out - on typed documents the
rule route scores 1.00 and the encoder 0.50.

    rules  ->  term overlap  ->  nothing, said plainly

The last step matters as much as the first. When neither route can say anything,
the honest output is an empty ranking and a note telling the student that choosing
for themselves works exactly as well. An invented suggestion would be worse than
none: it is the one output that could steer someone into the wrong category with
the system's apparent authority behind it.

The vectoriser is built once and reused. It is fitted on nine short category
descriptions, so building it costs almost nothing - but doing it per upload would
still be doing it per upload.
"""

from __future__ import annotations

import logging

from src.extraction.schema import Extraction
from src.suggest.rules import suggest_from_extraction
from src.suggest.schema import SuggestionSet

logger = logging.getLogger(__name__)

_tfidf = None


def _text_route():
    """The term-overlap suggester, built once.

    Returns None when scikit-learn is unavailable, which degrades the cascade to
    its rule route rather than failing an upload. A student who uploaded a
    certificate should never see an error because a suggestion could not be made.
    """
    global _tfidf
    if _tfidf is None:
        try:
            from src.suggest.text import TfidfSuggester

            _tfidf = TfidfSuggester()
        except Exception as error:  # noqa: BLE001 - any build failure degrades the same way
            logger.warning("No text suggestion route available: %s", type(error).__name__)
            return None
    return _tfidf


def _with_precedent(ranking: SuggestionSet, extraction: Extraction) -> SuggestionSet:
    """Add what the committee has accepted before, when there is enough of it.

    A fourth layer on the cascade, and the only one that improves on its own. It
    adds and never removes: a category the rules put forward keeps its place, and
    precedent can only introduce categories or raise them. The self-fulfilling
    filter that would otherwise follow is designed against in
    src/learning/precedent.py, and rule 7 is why.

    Degrades to the ranking it was given if the corpus is unavailable for any
    reason. A student who uploaded a certificate must never see an error because a
    background improvement could not be consulted.
    """
    try:
        from src.learning.precedent import apply_precedent
        from src.learning.store import get_learning_store

        return apply_precedent(
            ranking,
            get_learning_store(),
            document_type=extraction.document_type.value,
            issuer=extraction.value("organization") or "",
        )
    except Exception as error:  # noqa: BLE001 - any failure degrades to the ranking
        logger.info("No precedent available: %s", type(error).__name__)
        return ranking


def suggest(extraction: Extraction, document_text: str = "") -> SuggestionSet:
    """Rank the categories one document could support, by the strongest route available."""
    from_rules = suggest_from_extraction(extraction)
    if from_rules.suggestions:
        return _with_precedent(from_rules, extraction)

    if not document_text.strip():
        return _with_precedent(from_rules, extraction)

    route = _text_route()
    if route is None:
        return _with_precedent(from_rules, extraction)

    return _with_precedent(route.suggest(extraction.document_id, document_text), extraction)


def reset_cache() -> None:
    """Drop the built vectoriser. For tests that need a cold start."""
    global _tfidf
    _tfidf = None
