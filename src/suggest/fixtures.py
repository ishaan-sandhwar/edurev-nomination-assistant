"""Labelled documents to score the routes against.

Written by hand, and every one of them is synthetic. That is stated here and
carried through to the report, because a figure measured on invented documents is
a wiring check and not a result - the same gate Stage C enforces on its corpus.

Two things the set is built to expose rather than hide.

**A document can honestly belong to more than one category.** An internship
completion letter supports Internship Beyond Curriculum, and it also supports the
Grade Upgradation row for a full-term placement, and it is also a source of prior
learning. So the label is a *set*, and a route is right when its top suggestion is
in that set. Forcing one right answer per document would measure agreement with
whoever wrote the labels.

**Half the set is deliberately unrecognised.** Those are the documents where the
rule route has nothing to work from, and they are the whole reason the text routes
exist. A fixture set of clean, well-typed certificates would show the rule route
winning everywhere and teach nothing about when to reach for a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.schemas import Category


@dataclass(frozen=True)
class LabelledDocument:
    """One document, its text, and every category it could honestly support."""

    document_id: str
    text: str
    document_type: DocumentType
    accepts: frozenset[Category]
    fields: dict[str, str] | None = None

    @property
    def is_typed(self) -> bool:
        """True when the extraction cascade identified what kind of document it is."""
        return self.document_type is not DocumentType.UNRECOGNISED

    def to_extraction(self) -> Extraction:
        """The extraction the cascade would have produced for this document."""
        found = {
            name: (value, 0.95, "fixture") for name, value in (self.fields or {}).items()
        }
        return Extraction(
            document_id=self.document_id,
            route=ExtractionRoute.REGISTRY if self.is_typed else ExtractionRoute.OCR,
            document_type=self.document_type,
            fields=merge_fields(empty_fields(), found),
        )


C = Category
D = DocumentType

DOCUMENTS: Final[tuple[LabelledDocument, ...]] = (
    # --- typed: the rule route has everything it needs ---------------------
    LabelledDocument(
        "typed-mooc-1",
        "NPTEL Online Certification. This certificate is awarded to a student for "
        "successfully completing the 12 week course Introduction to Machine Learning "
        "with a consolidated score of 78 percent. Indian Institute of Technology Madras.",
        D.MOOC_CERTIFICATE,
        frozenset({C.NPTEL_MOOC, C.RECOGNITION_OF_PRIOR_LEARNING, C.GRADE_UPGRADATION}),
        {"organization": "NPTEL", "verification_id": "NPTEL26CS41S334900123"},
    ),
    LabelledDocument(
        "typed-offer-1",
        "Offer of Internship. We are pleased to offer you the position of Backend "
        "Engineering Intern for a period of six months, with a monthly stipend of "
        "Rs 18,000 payable at the end of each month.",
        D.INTERNSHIP_OFFER_LETTER,
        frozenset({C.INTERNSHIP_BEYOND_CURRICULUM, C.RECOGNITION_OF_PRIOR_LEARNING}),
        {"stipend_amount_inr": "18000", "duration_months": "6"},
    ),
    LabelledDocument(
        "typed-ngo-1",
        "This is to certify that the volunteer completed 96 hours of community service "
        "with our organisation, conducting digital literacy sessions for schoolchildren "
        "in the district over the course of one semester.",
        D.NGO_CERTIFICATE,
        frozenset({C.COMMUNITY_SERVICE}),
    ),
    LabelledDocument(
        "typed-bank-1",
        "Account statement. Consolidated credits from client invoices for the period "
        "April to September total Rs 1,42,500 across eleven transactions.",
        D.BANK_STATEMENT,
        frozenset({C.REVENUE_GENERATION}),
    ),
    LabelledDocument(
        "typed-patent-1",
        "Patent Application Publication. Application number 2026 41 0034512 A. "
        "Title: A system for adaptive irrigation scheduling using soil moisture sensing.",
        D.PATENT,
        frozenset({C.GRADE_UPGRADATION}),
    ),
    LabelledDocument(
        "typed-admit-1",
        "Admit Card. Graduate Aptitude Test in Engineering. Paper: Computer Science and "
        "Information Technology. Report to the examination centre by 08:30 hours.",
        D.ADMIT_CARD,
        frozenset({C.ATTENDANCE_BENEFIT_10_PERCENT, C.DUTY_LEAVE}),
    ),
    # --- unrecognised: only the wording is available ------------------------
    LabelledDocument(
        "loose-revenue-1",
        "Invoice summary for freelance web development work delivered to three clients "
        "this term. Total billed Rs 64,000. Business registration and GST details "
        "attached. This is my own venture and not a family business.",
        D.UNRECOGNISED,
        frozenset({C.REVENUE_GENERATION}),
    ),
    LabelledDocument(
        "loose-community-1",
        "Record of voluntary work: eighty-four hours spent with a registered trust on "
        "tree plantation drives, waste segregation awareness and a community garden, "
        "with geo-tagged photographs of each activity attached.",
        D.UNRECOGNISED,
        frozenset({C.COMMUNITY_SERVICE}),
    ),
    LabelledDocument(
        "loose-project-1",
        "Report on participation in the Smart India Hackathon. Our team built a "
        "prototype for real-time flood alerting and presented it to the neutral panel "
        "at the grand finale, placing second in the software edition.",
        D.UNRECOGNISED,
        frozenset({C.PROJECTS, C.GRADE_UPGRADATION}),
    ),
    LabelledDocument(
        "loose-publication-1",
        "Acceptance notification: your manuscript has been accepted for publication in "
        "a Scopus-indexed Q2 journal. The digital object identifier will be issued on "
        "publication.",
        D.UNRECOGNISED,
        frozenset({C.GRADE_UPGRADATION}),
    ),
    LabelledDocument(
        "loose-rpl-1",
        "IELTS Test Report Form. Overall band score 7.5. Listening 8.0, Reading 7.5, "
        "Writing 7.0, Speaking 7.5. This report is valid for two years from the test date.",
        D.UNRECOGNISED,
        frozenset({C.RECOGNITION_OF_PRIOR_LEARNING}),
    ),
    LabelledDocument(
        "loose-attendance-1",
        "Result card. Combined Defence Services Examination. The candidate has "
        "qualified the written stage and is called for the Services Selection Board "
        "interview on the date shown.",
        D.UNRECOGNISED,
        frozenset({C.ATTENDANCE_BENEFIT_10_PERCENT, C.DUTY_LEAVE, C.GRADE_UPGRADATION}),
    ),
    LabelledDocument(
        "loose-internship-1",
        "To whom it may concern: the student worked with our data engineering team "
        "from January to April, building ingestion pipelines. The engagement was "
        "unpaid and carried out on weekends and outside class hours.",
        D.UNRECOGNISED,
        frozenset({C.INTERNSHIP_BEYOND_CURRICULUM, C.RECOGNITION_OF_PRIOR_LEARNING}),
    ),
    LabelledDocument(
        "loose-duty-leave-1",
        "Invitation to the national round of an inter-university technical event "
        "hosted by an NIRF-ranked institution. Participants must attend in formal "
        "attire and carry their university identity card.",
        D.UNRECOGNISED,
        frozenset({C.DUTY_LEAVE}),
    ),
)

SYNTHETIC: Final[bool] = True

# Two reasons these figures may not be reported, and the second is the one that
# matters. The documents here and the category descriptions in descriptors.py were
# written by the same person, days apart, from the same source. Their vocabulary
# therefore overlaps far more than a real upload's would, which flatters any route
# scoring on term overlap - and the text routes score on exactly that.
#
# The number to distrust is a text route at or near 1.00. It is not evidence that
# the route is accurate; it is evidence that the test set and the corpus share an
# author. Real documents use a student's words, an employer's letterhead and an
# NGO's phrasing, none of which were written with criteria.md open.
BLOCKING_REASON: Final[str] = (
    f"{len(DOCUMENTS)} hand-written synthetic document(s) - fixtures, not data. "
    "Their wording and the category descriptions share an author, so term overlap "
    "is inflated and the text routes score higher here than they will on real uploads."
)


def typed() -> tuple[LabelledDocument, ...]:
    """Documents whose kind the cascade recognised."""
    return tuple(item for item in DOCUMENTS if item.is_typed)


def untyped() -> tuple[LabelledDocument, ...]:
    """Documents whose kind the cascade could not identify."""
    return tuple(item for item in DOCUMENTS if not item.is_typed)
