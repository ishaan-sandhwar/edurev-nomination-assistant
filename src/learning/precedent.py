"""Where documents like this one were accepted before.

The other half of what the corpus is for, and the easier half: the labels are real.
A nomination carries a category the student chose, and a decision says how it went,
so "of the accepted nominations backed by an Oracle certificate, nine were Grade
Upgradation and two were Recognition of Prior Learning" is a fact, not a model
output.

It is added to the suggestion cascade rather than replacing it. The measured
comparison in ``src/suggest/evaluate.py`` has the rule route at 1.00 on typed
documents; precedent has nothing to add there and would only dilute it. Where it
earns its place is the case the rules miss entirely - a document type that maps to
no category, or one that maps to several and the committee has consistently
accepted one of them.

**The self-fulfilling filter is the real risk here and it is designed against.**
A system that recommends what was approved before, followed by students who take
the recommendation, produces more approvals in that category and a stronger
recommendation next time - and a category that never gets recommended never gets
nominated under, so it never accumulates precedent, so it never gets recommended.
Three things hold that open, and they are not optional:

1. **Precedent never removes a suggestion and never lowers a score.** It only adds.
   A category the rules put forward stays where the rules put it.
2. **Every category stays selectable.** That is already true of the suggestion
   panel and this changes nothing about it (design rules §2, rule 7).
3. **The reason says it is a precedent, not a rule.** A student reads "eleven
   accepted nominations backed by this kind of document were Grade Upgradation"
   and can disagree with it. They cannot disagree with a bare ranking.

Nothing here is a prediction of approval. It counts what happened.
"""

from __future__ import annotations

import logging

from src.learning.store import MIN_SAMPLES_FOR_PRECEDENT, LearningStore
from src.schemas import Category
from src.suggest.schema import CategorySuggestion, Evidence, Reason, SuggestionSet

logger = logging.getLogger(__name__)

# How much a precedent reason can contribute. Deliberately below the weight the
# rule route gives a document type read off a known layout: what a committee did
# with eleven documents is real evidence, and it is weaker evidence than what this
# document actually is.
PRECEDENT_MAX_WEIGHT = 0.35

# A category has to hold at least this share of the accepted precedent before it
# is worth a sentence. Below it the count is noise dressed as a pattern.
MIN_SHARE = 0.20


def _weight(count: int, total: int) -> float:
    """How strongly this category's precedent should count.

    Scales with share and is capped, so a category holding every accepted
    nomination of this kind still cannot outrank knowing what the document is.
    """
    return PRECEDENT_MAX_WEIGHT * (count / total)


def precedent_reasons(
    store: LearningStore, document_type: str = "", issuer: str = ""
) -> dict[Category, Reason]:
    """One reason per category with enough accepted precedent behind it.

    Returns an empty mapping - not a guess - when the corpus is too small. The
    floor is low because the labels are real, but it is not zero: two accepted
    nominations are an anecdote.
    """
    counts = store.category_counts(document_type=document_type, issuer=issuer)
    total = sum(counts.values())
    if total < MIN_SAMPLES_FOR_PRECEDENT:
        return {}

    described = issuer or document_type.replace("_", " ") or "this kind of document"
    reasons: dict[Category, Reason] = {}
    for name, count in counts.items():
        if count / total < MIN_SHARE:
            continue
        try:
            category = Category(name)
        except ValueError:  # a category retired since the row was written
            logger.info("Precedent row names an unknown category: %s", name)
            continue
        nominations = "nomination" if count == 1 else "nominations"
        reasons[category] = Reason(
            evidence=Evidence.APPROVED_PRECEDENT,
            detail=(
                f"{count} of the {total} accepted {nominations} backed by "
                f"{described} were in this category"
            ),
            weight=_weight(count, total),
        )
    return reasons


def apply_precedent(
    suggestions: SuggestionSet,
    store: LearningStore,
    document_type: str = "",
    issuer: str = "",
) -> SuggestionSet:
    """Add what the committee actually accepted to a ranking, without taking anything away.

    A category already in the ranking gains a reason and its weight. A category
    not in it can be introduced by precedent alone - that is the case this exists
    for, since a document type the rules cannot place is exactly the one whose
    history is worth knowing.
    """
    reasons = precedent_reasons(store, document_type=document_type, issuer=issuer)
    if not reasons:
        return suggestions

    merged: list[CategorySuggestion] = []
    seen: set[Category] = set()
    for item in suggestions.suggestions:
        seen.add(item.category)
        reason = reasons.get(item.category)
        if reason is None:
            merged.append(item)
            continue
        merged.append(
            CategorySuggestion(
                category=item.category,
                score=item.score + reason.weight,
                reasons=(*item.reasons, reason),
            )
        )

    for category, reason in reasons.items():
        if category not in seen:
            merged.append(
                CategorySuggestion(category=category, score=reason.weight, reasons=(reason,))
            )

    merged.sort(key=lambda item: item.score, reverse=True)
    method = (
        f"{suggestions.method}+precedent" if suggestions.suggestions else "precedent"
    )
    return SuggestionSet(
        document_id=suggestions.document_id,
        suggestions=tuple(merged),
        method=method,
        notes=(
            *suggestions.notes,
            "Some of this ranking comes from what the Standing Committee has "
            "accepted before. That is a record of past decisions, not a rule about "
            "this one, and every category is still open to you.",
        ),
    )
