"""What a document has already been claimed for, and how that is reported.

`docs/data_gaps.md` §7 sets out the gap this closes. The published criteria do not
say whether one achievement may support more than one benefit - the only reuse
limit anywhere is a per-term application cap on Recognition of Prior Learning
(`criteria.md` §7 item 5). The project notes §4 forbids inventing the missing rule, so
nothing here decides that a second claim is disallowed. It reports that an earlier
one exists, and leaves the rule to the desk that holds it.

Three properties this module is responsible for:

* **This is a lookup, not a prediction.** A match is an equality - on a SHA-256
  content hash, or on a credential identifier the issuer printed. There is no
  score, no threshold, and no false-positive rate to weigh, which is why the
  base-rate argument that keeps the integrity flags modest (design rules §8) does
  not apply here at all.
* **A finding names a document, never a person.** ``PriorUse`` carries whether the
  earlier nomination was the same student's as a boolean and nothing further,
  because "the same student" and "someone else" mean different things to a
  reviewer while neither of them needs a name (design rules §2, rule 8).
* **Nothing here is a verdict.** The wording says a document was used before. It
  never says duplicate, reuse, misuse, or any word that decides the question the
  guide left open (design rules §2, rules 2 and 7).

The ledger holds hashes, identifiers and dates - never pages. Evidence is still
deleted the moment a decision is reached; a hash is not the document, so the §5
retention property is intact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from src.eligibility.constants import CATEGORY_LABELS
from src.schemas import Category

# Below this, an identifier is too short to mean anything on its own: a four-character
# run matches by accident often enough that a match would carry no information.
MIN_CREDENTIAL_LENGTH = 6

_NOT_ALPHANUMERIC = re.compile(r"[^A-Z0-9]")


def normalise_credential(raw: str | None) -> str:
    """Fold a printed credential identifier to its comparable form.

    Issuers print the same identifier with different separators and cases across a
    PDF, a badge page and a wallet export - ``ABC-123-XYZ`` and ``abc123xyz`` are
    one credential. Comparing the folded form is what lets a re-exported file,
    whose bytes differ, still match the claim it already backed.
    """
    if not raw:
        return ""
    folded = _NOT_ALPHANUMERIC.sub("", raw.upper())
    return folded if len(folded) >= MIN_CREDENTIAL_LENGTH else ""


class MatchKind(str, Enum):
    """How an earlier claim was recognised. Both are equalities, not judgements."""

    # Byte-for-byte the same file.
    CONTENT_HASH = "content_hash"
    # A different file carrying the identifier the issuer printed on both - a
    # re-download, a re-export, or a screenshot saved as a PDF.
    CREDENTIAL_ID = "credential_id"


MATCH_LABELS: dict[MatchKind, str] = {
    MatchKind.CONTENT_HASH: "the same file",
    MatchKind.CREDENTIAL_ID: "a different file with the same certificate ID",
}


@dataclass(frozen=True)
class PriorUse:
    """One earlier nomination this document has already been attached to.

    ``outcome`` is the stage that nomination stands at now, not a claim about
    whether the benefit was granted for this document in particular - a nomination
    is accepted as a whole, and which of its pages carried the decision is not
    something this record can know.
    """

    nomination_id: str
    category: str
    outcome: str  # a Stage value
    outcome_label: str  # that stage as a reviewer reads it
    recorded_at: str
    settled_at: str
    matched_on: MatchKind
    same_student: bool

    @property
    def whose(self) -> str:
        """Whose earlier nomination it was, without identifying them."""
        return "this student's own" if self.same_student else "another student's"

    def describe(self) -> str:
        """One sentence a reviewer can act on."""
        try:
            category = CATEGORY_LABELS[Category(self.category)]
        except (KeyError, ValueError):
            category = self.category.replace("_", " ")
        return (
            f"Used before in {self.whose} {category} nomination, as "
            f"{MATCH_LABELS[self.matched_on]}. "
            f"That nomination is {self.outcome_label.lower()}."
        )


# The standing caveat. Printed with every report because the reviewer needs the
# limit of the finding in front of them, not in a policy document elsewhere.
POLICY_NOTE = (
    "No published criterion says whether one achievement may support more than one "
    "benefit. The Division has rejected a repeat use in practice, so this is worth "
    "raising - but it is a record of what has happened, not a rule, and nothing "
    "here is a finding against the document or the student."
)

NO_PRIOR_USE = "No earlier nomination holds this document."


@dataclass(frozen=True)
class ClaimHistory:
    """Every earlier claim found for one document in the packet."""

    document_id: str
    label: str
    uses: tuple[PriorUse, ...] = ()

    @property
    def has_prior_use(self) -> bool:
        """True when at least one earlier nomination holds this document."""
        return bool(self.uses)

    @property
    def settled_uses(self) -> tuple[PriorUse, ...]:
        """Earlier claims that already reached a decision - the ones §7 is about."""
        return tuple(use for use in self.uses if use.settled_at)

    def headline(self) -> str:
        """What to show above the list, or the empty-case sentence."""
        if not self.uses:
            return NO_PRIOR_USE
        count = len(self.uses)
        nominations = "nomination" if count == 1 else "nominations"
        return (
            f"This document is held by {count} earlier {nominations}. "
            "A reviewer decides what that means."
        )


def to_json(histories: list[ClaimHistory]) -> list[dict[str, Any]]:
    """Render the prior-use report for the API, documents that have one first."""
    ordered = sorted(histories, key=lambda item: (not item.has_prior_use, item.label))
    return [
        {
            "document_id": history.document_id,
            "label": history.label,
            "has_prior_use": history.has_prior_use,
            "headline": history.headline(),
            "uses": [
                {
                    "nomination_id": use.nomination_id,
                    "category": use.category,
                    "outcome": use.outcome,
                    "outcome_label": use.outcome_label,
                    "recorded_at": use.recorded_at,
                    "settled_at": use.settled_at,
                    "matched_on": use.matched_on.value,
                    "matched_on_label": MATCH_LABELS[use.matched_on],
                    "same_student": use.same_student,
                    "detail": use.describe(),
                }
                for use in history.uses
            ],
        }
        for history in ordered
    ]
