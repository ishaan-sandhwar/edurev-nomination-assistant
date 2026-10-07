"""Which Grade Upgradation route a document is, and at what level, read off the page.

This used to live in the browser as a chain of regular expressions, which meant
the portal decided a patent's level from text the server had already read and
could have decided once. It moves here so the answer has one home, is tested, and
arrives with the rest of the finding.

Only what the page states is read. A patent that says "granted" is granted; a
paper that prints no quartile has none here, and the level stays the student's to
choose - a guessed Q1 would promise an O grade the table ties to a fact nobody
checked. Hackathon tier and position are never guessed for the same reason.
"""

from __future__ import annotations

import re

from src.eligibility.matrices import GradeUpCategory
from src.extraction.schema import DocumentType
from src.research.schema import CredentialKind, CredentialProfile

PUBLICATION_WORDS = re.compile(
    r"scopus|ieee|springer|elsevier|\bdoi\b|\bissn\b|\bisbn\b|journal|conference proceeding"
)
PATENT_WORDS = re.compile(r"patent|ipindia|\bwipo\b|inventor")
COPYRIGHT_WORDS = re.compile(r"copyright|design registration|industrial design")
# Technical competitions by the names they go by. Kept to technical ones: the
# table's row is "Technical competition / Hackathon", and a quiz or a dance
# competition is not it.
HACKATHON_WORDS = re.compile(
    r"hackathon|datathon|ideathon|codathon|buildathon|designathon|\bicpc\b"
    r"|coding competition|coding contest|programming contest|coding challenge"
)
ASSESSMENT_WORDS = re.compile(r"\bamcat\b|cocubes?|mercer|\bmettl\b")

LEVEL_CERTIFICATION_INTERNATIONAL = "International, completed"
LEVEL_CERTIFICATION_NATIONAL = "National, completed"


def is_competition(text: str) -> bool:
    """Whether a certificate's own words place it in a technical competition."""
    return bool(HACKATHON_WORDS.search(text))


def publication_level(text: str) -> str:
    """Q1 or Q2 when the page states it, the table's third row for Q3/Q4, else nothing."""
    if re.search(r"\bq1\b|quartile 1\b", text):
        return "Q1"
    if re.search(r"\bq2\b|quartile 2\b", text):
        return "Q2"
    if re.search(r"\bq3\b|\bq4\b|quartile [34]\b|book chapter", text):
        return "Q3 / Q4 / book chapter / conference"
    return ""


def patent_level(text: str) -> str:
    """Granted, Published or Filed - the furthest stage the page states."""
    if re.search(r"\bgranted\b|certificate of grant|grant of patent", text):
        return "Granted"
    if re.search(r"\bpublished\b|publication date|date of publication", text):
        return "Published"
    if re.search(r"\bfiled\b|date of filing|application no", text):
        return "Filed"
    return ""


def certificate_route(profile: CredentialProfile | None) -> tuple[str, str]:
    """The route and level a certificate takes under Grade Upgradation.

    A proctored university MOOC is §8 row 6, whose level is a grade the student
    already holds and no certificate prints. Anything else is row 5, where the
    level is whether the certification is international or national - which the
    catalogue knows from the issuer, and which the student can still change.
    """
    if profile is None:
        return GradeUpCategory.CERTIFICATION.value, ""
    if profile.kind in (CredentialKind.UNIVERSITY_MOOC, CredentialKind.LISTED_MOOC):
        return GradeUpCategory.PROCTORED_CERTIFICATION.value, ""
    level = {
        "international": LEVEL_CERTIFICATION_INTERNATIONAL,
        "national": LEVEL_CERTIFICATION_NATIONAL,
    }.get(profile.origin, "")
    return GradeUpCategory.CERTIFICATION.value, level


def grade_up_route(
    document_type: DocumentType, text: str, profile: CredentialProfile | None = None
) -> tuple[str, str]:
    """(route, level) for Grade Upgradation, from what the document is and says.

    ``text`` is the normalised page. Returns ("", "") when nothing on the page
    places the achievement, which leaves both choices to the student.

    The document's type is trusted before its wording: an NPTEL certificate for a
    course called "Patent Law for Engineers" is a certificate, not a patent.
    Wording decides only for a document whose type came back unrecognised.
    """
    if document_type is DocumentType.PUBLICATION:
        return GradeUpCategory.RESEARCH_PUBLICATION.value, publication_level(text)
    if document_type is DocumentType.PATENT:
        return GradeUpCategory.PATENT.value, patent_level(text)
    if document_type in (
        DocumentType.SCORE_CARD,
        DocumentType.ADMIT_CARD,
        DocumentType.APPLICATION_FORM,
    ):
        # An admit card does not show the exam was qualified, so no level.
        return GradeUpCategory.RECRUITMENT_EXAM.value, ""
    if document_type in (DocumentType.INTERNSHIP_COMPLETION, DocumentType.INTERNSHIP_OFFER_LETTER):
        completed = document_type is DocumentType.INTERNSHIP_COMPLETION or "completion" in text
        return GradeUpCategory.FULL_TERM_INTERNSHIP.value, "Completed" if completed else ""
    if document_type is DocumentType.MOOC_CERTIFICATE or profile is not None:
        # A hackathon or an assessment also arrives as "a certificate"; a credential
        # the catalogue recognised is a credential whatever else the page says.
        if profile is None and HACKATHON_WORDS.search(text):
            return GradeUpCategory.HACKATHON.value, ""
        if profile is None and ASSESSMENT_WORDS.search(text):
            return GradeUpCategory.INDUSTRY_ASSESSMENT.value, "AMCAT, COCUBE or MERCER METTL"
        return certificate_route(profile)

    if PUBLICATION_WORDS.search(text):
        return GradeUpCategory.RESEARCH_PUBLICATION.value, publication_level(text)
    if PATENT_WORDS.search(text):
        return GradeUpCategory.PATENT.value, patent_level(text)
    if COPYRIGHT_WORDS.search(text):
        level = "Published" if re.search(r"published|registered|registration", text) else ""
        return GradeUpCategory.COPYRIGHT_DESIGN.value, level
    if HACKATHON_WORDS.search(text):
        return GradeUpCategory.HACKATHON.value, ""
    if ASSESSMENT_WORDS.search(text):
        return GradeUpCategory.INDUSTRY_ASSESSMENT.value, "AMCAT, COCUBE or MERCER METTL"
    return "", ""


__all__ = [
    "LEVEL_CERTIFICATION_INTERNATIONAL",
    "LEVEL_CERTIFICATION_NATIONAL",
    "certificate_route",
    "grade_up_route",
    "is_competition",
    "patent_level",
    "publication_level",
]
