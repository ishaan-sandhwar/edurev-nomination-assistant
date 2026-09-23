"""What a document might support, and why.

A student uploads a certificate and does not know which of thirteen portal
categories it belongs under. Answering that is the first thing this system can do
for them, and it has to be done in a particular way: as **options with reasons**,
never as a single answer, and never as a category being ruled out.

Two properties are structural.

**A suggestion always carries its evidence.** ``why`` is not a courtesy - a
student choosing between Internship Beyond Curriculum and Grade Upgradation for
the same completion letter is making a real decision about which benefit to
pursue, and the reason is the whole of what they have to decide on. A ranked list
with no reasons is a list they have to trust.

**Nothing is excluded.** A category that scored nothing is absent from the ranking,
not marked unavailable. The student may still nominate under it - the system
misreading a document must never become the reason someone did not apply
(design rules §2, rule 7).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from src.schemas import Category


class Evidence(str, Enum):
    """Where a suggestion's support came from.

    Ordered by how much can be said about it. A document type read off a known
    certificate layout is a fact; a phrase matched in free text is an inference,
    and the interface should not present the two as though they were the same.
    """

    DOCUMENT_TYPE = "document_type"  # the kind of document it turned out to be
    EXTRACTED_FIELD = "extracted_field"  # a value the document actually carried
    # What the credential on the document is: found on the University's MOOC list,
    # in the researched catalogue of certifications, or by a lookup on this laptop
    # (src/research). A fact about the credential, so it counts as structural.
    RESEARCH = "research"
    # The student's own standing at the seam - a CGPA that meets or misses a
    # category's bar. It ranks; it never removes a category (rule 7).
    STUDENT_RECORD = "student_record"
    # What the Standing Committee accepted before, for documents like this one.
    # A count of decisions people made, so it is a fact - but a fact about other
    # nominations rather than about this document, which is why it ranks below the
    # two above and why its wording always says so (src/learning/precedent.py).
    APPROVED_PRECEDENT = "approved_precedent"
    TEXT_MATCH = "text_match"  # wording in the document resembles the category
    NONE = "none"

    @property
    def is_structural(self) -> bool:
        """True when the support is a fact about the document, not a resemblance."""
        return self in (Evidence.DOCUMENT_TYPE, Evidence.EXTRACTED_FIELD, Evidence.RESEARCH)


@dataclass(frozen=True)
class Reason:
    """One piece of support for one category."""

    evidence: Evidence
    detail: str
    weight: float


@dataclass(frozen=True)
class CategorySuggestion:
    """One category this document might support, with everything behind it."""

    category: Category
    score: float
    reasons: tuple[Reason, ...] = ()

    @property
    def why(self) -> str:
        """The reasons as one line, strongest first."""
        ordered = sorted(self.reasons, key=lambda item: item.weight, reverse=True)
        return "; ".join(item.detail for item in ordered)

    @property
    def is_structurally_supported(self) -> bool:
        """True when at least one reason is a fact about the document."""
        return any(reason.evidence.is_structural for reason in self.reasons)


@dataclass(frozen=True)
class SuggestionSet:
    """Every category one document might support, ranked.

    ``method`` records which approach produced the ranking, because Stage C's rule
    applies here too: a number without the baseline beside it is not a result
    (design rules §13).
    """

    document_id: str
    suggestions: tuple[CategorySuggestion, ...] = ()
    method: str = "rules"
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def top(self) -> CategorySuggestion | None:
        """The best-supported category, or None when nothing matched."""
        return self.suggestions[0] if self.suggestions else None

    def ranked(self, limit: int = 3) -> tuple[CategorySuggestion, ...]:
        """The first ``limit`` suggestions."""
        return self.suggestions[:limit]

    @property
    def is_confident(self) -> bool:
        """True when the leading suggestion rests on a fact rather than a resemblance.

        Used by the interface to decide whether to lead with one category or
        present several evenly. It is never used to hide a category.
        """
        leader = self.top
        return leader is not None and leader.is_structurally_supported

    def line(self) -> str:
        """One line for the console and the report."""
        if not self.suggestions:
            return "Nothing in this document points to a particular category yet."
        names = ", ".join(item.category.value for item in self.ranked())
        return f"Could support: {names} (by {self.method})."
