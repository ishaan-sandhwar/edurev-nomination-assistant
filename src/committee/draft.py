"""A title and description for the claim, drafted from what its documents say.

Students typed both from nothing, although the files they had just uploaded
already carry the course, the issuer and the dates. This drafts the two fields
from what Stage A read out of those files, on the local model the note rewriter
already loads, and the student edits them freely. Nothing is stored here: the
draft fills two form fields, and what is submitted is what the student left in
them (design rules §2, rule 3).

The trust model is the note rewriter's, pointed the other way:

* Only fields read from the documents go in, and never the holder's name or a
  credential number. A title does not need them, and a prompt that never holds
  them cannot leak them.
* A draft carrying a number or a web address that is not in those fields is
  discarded for the plain template. The description feeds course suggestion and a
  reviewer reads it, so an invented duration or amount would travel.

There is no hosted-provider route. The facts come from the student's own
documents, and the template is good enough that a company's model is not worth
sending them away for.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from src.committee import local_polish
from src.committee.polish import ungrounded
from src.eligibility.constants import CATEGORY_LABELS
from src.extraction.exams import EXAM_DOCUMENT_TYPES
from src.extraction.pipeline import TAKING_PART_PREFIX
from src.schemas import Category

logger = logging.getLogger(__name__)

MAX_TITLE_CHARS = 90
MAX_DESCRIPTION_CHARS = 500
MAX_READINGS = 12

# "[Company Name]", "<organisation>", "{date}" - what a small model writes when a fact
# is missing. A draft carrying one is thrown away: it would reach a reviewer as if
# the student had forgotten to fill it in.
_PLACEHOLDER = re.compile(r"[\[\]{}<>]")

# How a sentence about a certificate is put together - words the facts need not
# contain. Every other word of a drafted title or description must be in the facts.
# Measured on the RTX 3050 on 8 October 2026, across the author's eight real
# documents: the 3B wrote "Graduate Certificate in Data Science" for a datathon
# certificate whose facts named only its issuer and its date, "an upgrade to" and
# "this grade upgrade certificate" out of the category's name, "Adobe training" for a
# hackathon and "upgrading their programming skills" for a C++ course. None of those
# words was in any fact. "Course", "event" and "training" are not here on purpose:
# each says what kind of achievement it was, and only the documents may say that.
JOINING_WORDS: frozenset[str] = frozenset(
    {
        "a", "achieved", "after", "an", "and", "are", "as", "at", "attended", "awarded",
        "be", "been", "between", "by", "certificate", "certificates", "certification",
        "completed", "completing", "completion", "conducted", "date", "dated",
        "document", "during", "earned", "for", "from", "given", "granted", "had", "has",
        "have", "held", "her", "his", "holder", "in", "is", "issued", "it", "its", "of",
        "offered", "on", "or", "organised", "organized", "participated", "participating",
        "presented", "received", "recognised", "recognition", "recognized", "secured",
        "securing", "student", "that", "the", "their", "this", "to", "was", "were",
        "which", "who", "with",
    }
)


def names_the_subject(description: str, subject: str) -> bool:
    """True when every telling word of ``subject`` is in ``description``."""
    said = set(re.findall(r"[a-z0-9]+", description.lower()))
    telling = {
        word
        for word in re.findall(r"[a-z0-9]+", subject.lower())
        if len(word) >= 3 and word not in JOINING_WORDS
    }
    return telling <= said


def invented_words(drafted: tuple[str, ...], known: str) -> list[str]:
    """Words of a draft that are neither in the facts nor how a sentence is joined."""
    allowed = set(re.findall(r"[a-z0-9]+", known.lower())) | JOINING_WORDS
    return sorted(
        {
            word
            for text in drafted
            for word in re.findall(r"[a-z0-9]+", text.lower())
            if word not in allowed
        }
    )

# What goes into the prompt, in this order. The holder's name and the
# verification identifier are left out on purpose - see the module docstring.
FACT_FIELDS: tuple[str, ...] = (
    "role",
    "organization",
    "issuing_authority",
    "start_date",
    "end_date",
    "duration_months",
    "stipend_amount_inr",
)

DOCUMENT_LABELS: dict[str, str] = {
    # Every certificate is typed mooc_certificate - a course's, a competition's, a
    # taking part - so "course certificate" was true of one of them and wrote
    # "Course certificate for Best Pipeline Position in the AgentIQ DATATHON"
    # (8 October 2026).
    "mooc_certificate": "certificate",
    "score_card": "score card",
    "internship_offer_letter": "internship offer letter",
    "internship_completion": "internship completion certificate",
    "bank_statement": "bank statement",
    "income_tax_return": "income tax return",
    "ngo_certificate": "NGO certificate",
    "undertaking": "undertaking",
    "admit_card": "admit card",
    "application_form": "exam application form",
    "publication": "publication record",
    "patent": "patent document",
    "geotagged_photo": "geo-tagged photograph",
}

# An exam's own documents. Their ``role`` holds the exam and paper ("GATE 2027 -
# Data Science and Artificial Intelligence (DA)", src/extraction/exams.py), and the
# institute on them organises the exam rather than issuing anything.
EXAM_KINDS: frozenset[str] = frozenset(kind.value for kind in EXAM_DOCUMENT_TYPES)

# Certificates, whose ``role`` holds what they were awarded for - a course, an
# event and the place won in it - rather than a job title.
CERTIFICATE_KINDS: frozenset[str] = frozenset({"mooc_certificate"})

# Read for what was paid, never for what was achieved. The payee on a receipt is
# often the certificate's own issuer, so a draft made from one would present the
# receipt as the achievement, "issued by" whoever took the fee.
NOT_AN_ACHIEVEMENT: frozenset[str] = frozenset({"payment_receipt"})

SYSTEM = """You write the title and description of a student's academic benefit claim, \
using only facts read from the documents they uploaded.

Rules:
- Use only the facts given. Do not add topics, skills, course content, results or \
numbers that are not in the facts.
- The title names the achievement itself, for example the course or the role and who \
issued it. At most 12 words.
- Where an exam is given, the title is that exam exactly as given, unchanged.
- The description is one or two plain sentences saying what the achievement is, who \
issued it and when, where those facts are given.
- Never include a person's name.
- Copy dates, amounts and organisation names exactly as they are printed. Do not reformat a \
date: 06/01/2026 stays 06/01/2026.
- If a fact is not given, leave it out. Never write a placeholder such as [Company Name]."""

# Replaces the note rewriter's schema sentence when this module asks the model.
INSTRUCTION = """

Reply with one JSON object and nothing else. No explanation before or after it, no
markdown fence. The object has exactly these two keys:

  "title"        - a string.
  "description"  - a string.

Every key must be present."""

NOTES: dict[str, str] = {
    "local_model": "Written from your documents on this computer. Check it and change anything.",
    "template": "Filled in from your documents. Check it and change anything.",
    "none": "Your documents do not say what the achievement is, so type the title and "
    "description yourself.",
}


@dataclass(frozen=True)
class SignedFacts:
    """The course, issuer and date an issuer signed into a certificate's QR code.

    ``/api/extract`` puts these in its response only for a record whose signature
    checked against a pinned key (``src/verification/signed_qr.py``), and the
    portal hands them straight back when it asks for a draft. So on the way out
    they are verified; on the way back in they are whatever the client sent, the
    same as ``fields`` beside them, and this module treats both the same way.

    That round trip is worth saying plainly rather than dressing up. It gives a
    client no reach it did not have: this drafts two form fields the student then
    edits and can type anything into, nothing here is stored, and the grounding
    check downstream reads the prompt these values are in - so a value invented
    by a client grounds a draft only in that client's own form box. What it must
    never become is a source anything downstream *trusts*; that is why the
    extraction schema stays closed to it (design rules §5) and why these travel
    in their own field rather than as fields Stage A appears to have read.
    """

    issuer: str = ""
    course: str = ""
    issued_on: str = ""


@dataclass(frozen=True)
class Reading:
    """What Stage A read from one uploaded file, as the browser holds it."""

    document_type: str
    fields: dict[str, str]
    # The issuer-signed record from the same file, where it carries one.
    signed: SignedFacts | None = None

    def stated(self) -> dict[str, str]:
        """The fields to draft from: what was printed, with signed values filling gaps.

        Infosys Springboard's certificate prints the holder, the course and the
        date - and no issuer name at all, only a logo and a bare
        ``verify.onwingspan.com``. Stage A reads a name off it and nothing else,
        so the drafter had no subject and no issuer and returned an empty draft,
        and the student typed a title under a certificate the system had just
        confirmed by signature.

        The same QR code that carried that signature carries the course, the
        issuer and the date, and the signature covers them. They fill what the
        page did not print.

        Gaps only, never an override. Where the page printed a value and the
        signed record says something else, that is a difference a person should
        see rather than one this function settles - and the student is looking at
        the printed page while they edit, so a draft that matches it is the one
        they can check.
        """
        stated = dict(self.fields)
        if self.signed is None:
            return stated

        for name, value in (
            ("role", self.signed.course),
            ("organization", self.signed.issuer),
            # The signed date is an instant - "2026-08-02T17:21:49.833Z". The day
            # is the part a title or a description wants; the clock time is noise
            # in a sentence a reviewer reads.
            ("end_date", self.signed.issued_on[:10]),
        ):
            if value.strip() and not (stated.get(name) or "").strip():
                stated[name] = value.strip()
        return stated

    def role_is_a_course(self) -> bool:
        """True when ``role`` holds a course name the signed record supplied."""
        if self.signed is None or not self.signed.course.strip():
            return False
        return not (self.fields.get("role") or "").strip()


@dataclass(frozen=True)
class ClaimDraft:
    """A suggested title and description, and which route wrote them."""

    title: str = ""
    description: str = ""
    # "local_model", "template", or "none" when the documents named nothing.
    source: str = "none"


def _field(reading: Reading, name: str) -> str:
    """One field's text, or "" when it was neither read nor signed."""
    return (reading.stated().get(name) or "").strip()


def _drafted_from(readings: list[Reading]) -> list[Reading]:
    """The readings a claim can be drafted from, in order, at most ``MAX_READINGS``."""
    kept = [reading for reading in readings if reading.document_type not in NOT_AN_ACHIEVEMENT]
    return kept[:MAX_READINGS]


def facts(readings: list[Reading]) -> str:
    """The prompt's fact lines: one per document, fields in a fixed order.

    ``role`` holds a job title on an offer letter and a course name on a
    certificate, and the small model writes the field name it is given: fed
    "role: Database Management System Part - 1" it produced "earned the role of
    'Database Management System Part - 1' certificate". Where a signed record
    supplied that value it is a course, and saying so costs nothing and reads
    better. On any other certificate it is what the certificate was awarded for -
    a course, or an event and the place won in it - and is labelled that way.
    """
    lines = []
    for reading in _drafted_from(readings):
        parts = [f"document: {DOCUMENT_LABELS.get(reading.document_type, 'document')}"]
        for name in FACT_FIELDS:
            value = _field(reading, name)
            if value:
                label = name
                if name == "role" and reading.document_type in EXAM_KINDS:
                    label = "exam"
                elif name == "role" and reading.role_is_a_course():
                    label = "course"
                elif name == "role" and reading.document_type in CERTIFICATE_KINDS:
                    label = "awarded for"
                parts.append(f"{label.replace('_', ' ')}: {value}")
        if len(parts) > 1:
            lines.append("; ".join(parts))
    return "\n".join(lines)


def template(category: Category, readings: list[Reading]) -> ClaimDraft:
    """The plain draft: the first document that names an achievement, no model."""
    for reading in _drafted_from(readings):
        subject = _field(reading, "role")
        issuer = _field(reading, "issuing_authority") or _field(reading, "organization")
        if not subject and not issuer:
            continue
        # A certificate of taking part is not a course's: its title already says what
        # it was ("Participation in Algo Arena 2.0").
        kind = (
            "certificate"
            if subject.startswith(TAKING_PART_PREFIX)
            else DOCUMENT_LABELS.get(reading.document_type, "document")
        )
        title = subject or f"{CATEGORY_LABELS.get(category, category.value)} - {issuer}"
        sentence = kind[0].upper() + kind[1:]
        if subject:
            sentence += f" for {subject}"
        if issuer:
            verb = "organised" if reading.document_type in EXAM_KINDS else "issued"
            sentence += f", {verb} by {issuer}"
        start, end = _field(reading, "start_date"), _field(reading, "end_date")
        if start and end:
            sentence += f", from {start} to {end}"
        elif end or start:
            sentence += f", dated {end or start}"
        return ClaimDraft(
            title=title[:MAX_TITLE_CHARS],
            description=(sentence + ".")[:MAX_DESCRIPTION_CHARS],
            source="template",
        )
    return ClaimDraft()


def draft_claim(category: Category, readings: list[Reading]) -> ClaimDraft:
    """Draft on the local model when it is available, otherwise the plain template."""
    fallback = template(category, readings)
    known = facts(readings)
    if not known:
        return fallback
    polisher = local_polish.local_polisher()
    if polisher is None:
        return fallback

    # The facts alone. Given the category's name as well, the 3B wrote it into the
    # achievement - "an upgrade to the Oracle certification" for Grade Upgradation.
    prompt = f"Facts:\n{known}"
    try:
        # Bounded like every interactive request: a card busy with other people's
        # drafts leaves this one to the template rather than holding a worker thread
        # for minutes (local_polish.INTERACTIVE_WAIT_SECONDS).
        reply = local_polish.respond_within(
            polisher,
            local_polish.INTERACTIVE_WAIT_SECONDS,
            SYSTEM,
            prompt,
            {},
            polisher.fast_model(),
            instruction=INSTRUCTION,
        )
    except Exception as error:  # out of memory, a broken install - the template stands
        logger.warning("Local claim draft failed: %s", error)
        return fallback

    payload = reply.payload if isinstance(reply.payload, dict) else None
    if payload is None:
        return fallback
    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    if (
        not title
        or not description
        or len(title) > MAX_TITLE_CHARS
        or len(description) > MAX_DESCRIPTION_CHARS
    ):
        return fallback
    if _PLACEHOLDER.search(title) or _PLACEHOLDER.search(description):
        logger.info("Discarded a drafted title and description carrying a placeholder.")
        return fallback
    if ungrounded((title, description), prompt):
        logger.info("Discarded a drafted title and description with facts not in the documents.")
        return fallback
    invented = invented_words((title, description), known)
    if invented:
        logger.info(
            "Discarded a drafted title and description using %d word(s) no document gave.",
            len(invented),
        )
        return fallback
    # The description says what the achievement is, which the template always does.
    # The 3B wrote "Awarded by Oracle on May 27, 2026." for an Oracle certification -
    # every word grounded, and the certification itself left out.
    subject = next(
        (_field(reading, "role") for reading in _drafted_from(readings) if _field(reading, "role")),
        "",
    )
    if subject and not names_the_subject(description, subject):
        logger.info("Discarded a drafted description that does not say what was achieved.")
        return fallback
    return ClaimDraft(title=title, description=description, source="local_model")


def to_json(draft: ClaimDraft) -> dict[str, str]:
    """The response body, with the sentence the student is shown beside it."""
    return {
        "title": draft.title,
        "description": draft.description,
        "source": draft.source,
        "note": NOTES[draft.source],
    }


__all__ = [
    "ClaimDraft",
    "INSTRUCTION",
    "Reading",
    "SignedFacts",
    "draft_claim",
    "facts",
    "template",
    "to_json",
]
