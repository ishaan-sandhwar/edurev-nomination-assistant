"""The fixed schema every document extraction returns.

Stage A reads uploaded evidence into one fixed field set (design rules §3).
The schema is closed on purpose: the model returns these fields and nothing else,
which is the second prompt-injection defence in section 5 - a document cannot ask
for a field that does not exist, and it cannot return free text that something
downstream might act on.

Three properties are carried on every extraction and none of them is cosmetic:

* ``route`` records how the value was obtained - from cache, from a known layout,
  from a PDF's own text layer, or from local OCR. It is what makes the cost
  claim in section 6 measurable rather than asserted.
* ``confidence`` travels with each field, so a low-confidence read can be surfaced
  for a human instead of being silently accepted.
* ``document_id`` is a content hash, never a filename. Filenames carry names and
  registration numbers; the hash carries nothing.

Nothing in this module concludes that a document is genuine or false. Extraction
reports what it read and how sure it is. Comparison against the student's claim
produces a flag for a human, never a verdict (section 2, rule 2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from src.schemas import Flag

# A course prints its length in weeks and an internship in months, and the
# duration field is months. Patterns read the unit with the number and `in_months`
# converts it, so a twelve-week course is 2.8 months rather than twelve.
DAYS_PER_MONTH = 30.44


def in_months(found: dict[str, tuple[str, float, str]]) -> dict[str, tuple[str, float, str]]:
    """Express a duration read with its unit ("12 week", "6 months") as months."""
    entry = found.get("duration_months")
    if entry is None:
        return found
    raw, confidence, evidence = entry
    match = re.match(r"\s*(\d+(?:\.\d+)?)\s*(week|month)?", raw, flags=re.IGNORECASE)
    if match is None:
        return found
    amount = float(match.group(1))
    if (match.group(2) or "").lower() == "week":
        amount = amount * 7 / DAYS_PER_MONTH
    return {**found, "duration_months": (f"{round(amount, 1):g}", confidence, evidence)}


# Words a certificate prints as the name of a field rather than as a value. The
# generic role pattern reads what follows "course" or "training", and on a page
# that prints "Course Duration: 40 hours" what follows is "Duration". That is not
# hypothetical: an LPU CoLab certificate read its title as "Duration" on 23
# September 2026, and the research engine then searched the web for a credential
# called "Duration" and kept a price from a page about a different exam.
FIELD_LABEL_WORDS: frozenset[str] = frozenset(
    {
        "code",
        "completion",
        "date",
        "dated",
        "details",
        "duration",
        "fee",
        "fees",
        "grade",
        "hours",
        "hrs",
        "id",
        "issued",
        "marks",
        "mode",
        "name",
        "no",
        "number",
        "period",
        "score",
        "status",
        "title",
        "type",
        "valid",
        "validity",
    }
)
# An ordinary first word that the second word turns into a label: "Start Date",
# "Certificate No", "Certificate of Completion". Kept apart from the list above so
# a real title such as "End-to-End Machine Learning" is not taken for one.
LABEL_OPENERS: frozenset[str] = frozenset(
    {
        "certificate",
        "end",
        "enrollment",
        "enrolment",
        "issue",
        "reference",
        "registration",
        "roll",
        "serial",
        "start",
    }
)
LABEL_CLOSERS: frozenset[str] = frozenset({"date", "id", "no", "number", "code", "of"})
# Words that open the middle of a sentence and never a title. The pattern reading
# what follows "examination" took "as detailed in" from GATE 2027's declaration
# ("...GATE 2027 examination as detailed in the Information Brochure") on 26
# September 2026. Matched on the whole first word, so "In-Memory Databases" is
# still a title. "The" and "A" are left out: "The Joy of Computing using Python"
# is an NPTEL course.
SENTENCE_OPENERS: frozenset[str] = frozenset(
    {
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "if",
        "in",
        "is",
        "may",
        "must",
        "of",
        "on",
        "or",
        "per",
        "shall",
        "that",
        "to",
        "under",
        "was",
        "which",
        "will",
        "with",
    }
)


# Words that introduce a title and are never one on their own: "course named",
# "programme titled". Read alone, "named" became a course's title on 8 October 2026.
# Only the bare word is refused - "Named Entity Recognition" is still a title.
LONE_CONNECTORS: frozenset[str] = frozenset({"called", "entitled", "named", "titled"})


def reads_as_a_label(value: str) -> bool:
    """True when a value read as a title is not one: a field's label or half a sentence.

    "Duration" and "Start Date" are labels; "as detailed in" is the middle of a
    sentence. A title lost to this is a missing field, which blocks nothing; one
    kept is shown to a reviewer as fact and searched for as a credential.
    """
    words = [word.lower() for word in re.findall(r"[A-Za-z]+", value or "")]
    if not words:
        return True
    if words[0] in FIELD_LABEL_WORDS:
        return True
    if len(words) == 1 and words[0] in LONE_CONNECTORS:
        return True
    if value.split()[0].strip("\"'()[],.;:").lower() in SENTENCE_OPENERS:
        return True
    return len(words) >= 2 and words[0] in LABEL_OPENERS and words[1] in LABEL_CLOSERS


# Fields the extractor is allowed to return, in report order. A model reply
# containing anything outside this set is dropped rather than merged.
SCHEMA_FIELDS: tuple[str, ...] = (
    "document_type",
    # Who the document is about, exactly as printed on it. Added because without
    # it there is nothing to cross-match: a packet whose certificate names one
    # person and whose offer letter names another read at full confidence with no
    # flag of any kind, because the name was never lifted off either page. The
    # Standing Committee already does this comparison by hand.
    #
    # It is a value read off a document like any other, and it is never a
    # judgement. Nothing downstream concludes anything from two names differing -
    # see ``src/committee/names.py``, which reports the difference and the
    # ordinary reasons for it, and leaves the question with the reviewer.
    "holder_name",
    "organization",
    "organization_tier",
    "role",
    "start_date",
    "end_date",
    "duration_months",
    "stipend_amount_inr",
    "issuing_authority",
    "verification_id",
)

# What each field is called in a sentence a person reads. The name is for the code.
FIELD_LABELS: dict[str, str] = {
    "document_type": "document type",
    "holder_name": "name",
    "organization": "issuer",
    "organization_tier": "kind of issuer",
    "role": "title",
    "start_date": "start date",
    "end_date": "end date",
    "duration_months": "duration",
    "stipend_amount_inr": "stipend",
    "issuing_authority": "issuing authority",
    "verification_id": "certificate ID",
}


def field_label(name: str) -> str:
    """A field's name inside a sentence: "certificate ID", not "verification_id"."""
    return FIELD_LABELS.get(name, name.replace("_", " "))


# Below this, a field is surfaced for a human rather than used as read.
REVIEW_CONFIDENCE_THRESHOLD = 0.75


class DocumentType(str, Enum):
    """What kind of evidence a file turned out to be."""

    MOOC_CERTIFICATE = "mooc_certificate"
    SCORE_CARD = "score_card"
    INTERNSHIP_OFFER_LETTER = "internship_offer_letter"
    INTERNSHIP_COMPLETION = "internship_completion"
    BANK_STATEMENT = "bank_statement"
    INCOME_TAX_RETURN = "income_tax_return"
    NGO_CERTIFICATE = "ngo_certificate"
    UNDERTAKING = "undertaking"
    ADMIT_CARD = "admit_card"
    # An exam's application or confirmation page: proof of registering, with the
    # fee receipt and the exam-city choices. Not an admit card - that is issued
    # later, and Duty Leave asks for the admit card itself (criteria.md §11).
    APPLICATION_FORM = "application_form"
    PUBLICATION = "publication"
    PATENT = "patent"
    GEOTAGGED_PHOTO = "geotagged_photo"
    # A receipt for a fee the student paid - an exam voucher, a course or programme
    # fee. Never a stipend, which is paid to the student. No published list asks
    # for one; it is read for the amount, which sets a certification's fee tier
    # when nothing else knows it (src/research/receipt.py).
    PAYMENT_RECEIPT = "payment_receipt"
    UNRECOGNISED = "unrecognised"  # read successfully, but the layout is unfamiliar

    @property
    def label(self) -> str:
        """The type as a student or a reviewer reads it."""
        return DOCUMENT_TYPE_LABELS[self]


# What each type is called on the page. The value ("mooc_certificate") is for the
# code; nobody reading the portal should meet it.
DOCUMENT_TYPE_LABELS: dict[DocumentType, str] = {
    DocumentType.MOOC_CERTIFICATE: "Certificate",
    DocumentType.SCORE_CARD: "Score card",
    DocumentType.INTERNSHIP_OFFER_LETTER: "Internship offer letter",
    DocumentType.INTERNSHIP_COMPLETION: "Internship completion certificate",
    DocumentType.BANK_STATEMENT: "Bank statement",
    DocumentType.INCOME_TAX_RETURN: "Income tax return",
    DocumentType.NGO_CERTIFICATE: "NGO certificate",
    DocumentType.UNDERTAKING: "Undertaking form",
    DocumentType.ADMIT_CARD: "Admit card",
    DocumentType.APPLICATION_FORM: "Exam application form",
    DocumentType.PUBLICATION: "Research publication",
    DocumentType.PATENT: "Patent document",
    DocumentType.GEOTAGGED_PHOTO: "Geo-tagged photograph",
    DocumentType.PAYMENT_RECEIPT: "Payment receipt",
    DocumentType.UNRECOGNISED: "Document",
}


def document_label(value: object) -> str:
    """A document type's name on the page, from its value; "Document" for anything else."""
    try:
        return DocumentType(str(value)).label
    except ValueError:
        return DocumentType.UNRECOGNISED.label


class ExtractionRoute(str, Enum):
    """How the values were obtained. Ordered cheapest first.

    The cascade in ``pipeline.py`` tries these in order and stops at the first that
    fills the required fields, so the share of documents never reaching a model is
    a number the system can report about itself (design rules §6).
    """

    CACHE = "cache"  # this exact file has been read before. Free.
    REGISTRY = "registry"  # a known certificate layout, read by pattern. Free.
    TEXT_LAYER = "text_layer"  # the PDF carries its own text. Free.
    OCR = "ocr"  # a scan, read locally. Free, and never leaves the machine.
    # A hosted vision model the project no longer uses. Nothing produces this route
    # now; it stays so readings saved before the switch to local-only still load.
    VISION_MODEL = "vision_model"
    FAILED = "failed"  # nothing could be read; the file reaches a human unparsed.

    @property
    def costs_tokens(self) -> bool:
        """True only for the retired hosted route - the one route that ever cost money."""
        return self is ExtractionRoute.VISION_MODEL


@dataclass(frozen=True)
class ExtractedField:
    """One field read out of a document, with how it was found and how sure we are."""

    name: str
    value: str | None
    confidence: float = 1.0
    evidence: str = ""  # the snippet or region the value came from

    @property
    def needs_review(self) -> bool:
        """True when a person should confirm this value before it is relied on."""
        return self.value is not None and self.confidence < REVIEW_CONFIDENCE_THRESHOLD

    @property
    def is_present(self) -> bool:
        """True when the document actually carried this field."""
        return self.value is not None and self.value.strip() != ""


@dataclass(frozen=True)
class Extraction:
    """Everything Stage A learned from one file."""

    document_id: str  # content hash prefix. Never a filename.
    route: ExtractionRoute
    document_type: DocumentType = DocumentType.UNRECOGNISED
    fields: tuple[ExtractedField, ...] = ()
    flags: tuple[Flag, ...] = ()
    page_count: int = 0
    tokens_used: int = 0
    source_label: str = ""  # a redacted display name, safe to show on screen

    def get(self, name: str) -> ExtractedField | None:
        """One field by name, or None if the extractor did not return it."""
        return next((item for item in self.fields if item.name == name), None)

    def value(self, name: str) -> str | None:
        """The value of one field, or None."""
        found = self.get(name)
        return found.value if found else None

    @property
    def present_fields(self) -> tuple[ExtractedField, ...]:
        """Fields the document actually carried."""
        return tuple(item for item in self.fields if item.is_present)

    @property
    def fields_needing_review(self) -> tuple[ExtractedField, ...]:
        """Fields a person should confirm before they are relied on."""
        return tuple(item for item in self.fields if item.needs_review)

    @property
    def succeeded(self) -> bool:
        """True when at least one field was read."""
        return self.route is not ExtractionRoute.FAILED and bool(self.present_fields)


@dataclass(frozen=True)
class BatchCost:
    """How a set of documents was routed, and what it cost.

    This is the table design rules §6 asks for. It is computed from the routes
    actually taken, so it cannot drift from what the pipeline really did.
    """

    document_count: int
    by_route: dict[str, int] = field(default_factory=dict)
    tokens_used: int = 0

    @property
    def model_calls(self) -> int:
        """How many documents the retired hosted route read. Zero for anything read now."""
        return self.by_route.get(ExtractionRoute.VISION_MODEL.value, 0)

    @property
    def free_share(self) -> float:
        """Fraction of documents handled without a model call."""
        if not self.document_count:
            return 0.0
        return (self.document_count - self.model_calls) / self.document_count

    def summary(self) -> str:
        """One line for the console, the interface and the report."""
        if not self.document_count:
            return "No documents processed."
        return (
            f"{self.document_count - self.model_calls} of {self.document_count} documents "
            f"read without a model call ({self.free_share:.0%}); "
            f"{self.model_calls} model call(s), {self.tokens_used:,} tokens."
        )


def summarise_cost(extractions: list[Extraction]) -> BatchCost:
    """Build the routing and cost summary for a set of extractions."""
    counts: dict[str, int] = {}
    for extraction in extractions:
        counts[extraction.route.value] = counts.get(extraction.route.value, 0) + 1
    return BatchCost(
        document_count=len(extractions),
        by_route=counts,
        tokens_used=sum(item.tokens_used for item in extractions),
    )


def rescale(extraction: Extraction, factor: float, evidence: str = "") -> Extraction:
    """Scale every field's confidence by how well the document itself was read.

    OCR is the case this exists for. A value read cleanly by a pattern is only as
    trustworthy as the characters the pattern matched, so a poor scan has to carry
    that uncertainty forward into the field rather than presenting a pattern match
    as though it came off a text layer.
    """
    scaled = tuple(
        ExtractedField(
            name=item.name,
            value=item.value,
            confidence=round(item.confidence * factor, 3),
            evidence=f"{item.evidence}, {evidence}".strip(", ") if evidence else item.evidence,
        )
        for item in extraction.fields
    )
    return Extraction(
        document_id=extraction.document_id,
        route=extraction.route,
        document_type=extraction.document_type,
        fields=scaled,
        flags=extraction.flags,
        page_count=extraction.page_count,
        tokens_used=extraction.tokens_used,
        source_label=extraction.source_label,
    )


def quarantine(extraction: Extraction, reason: str) -> Extraction:
    """Drop every field on this document below the review threshold.

    Used when a document turns out to contain text addressed to its reader. The
    values are kept - suppressing them would hide what the document actually says -
    but none of them may be relied on until a person has confirmed them against the
    page. A pattern that reads "stipend" will happily read the number out of a
    sentence telling the system what to set the stipend to, so treating the whole
    document as unconfirmed is the only safe response.
    """
    held = tuple(
        ExtractedField(
            name=item.name,
            value=item.value,
            confidence=min(item.confidence, REVIEW_CONFIDENCE_THRESHOLD - 0.01),
            evidence=f"{item.evidence} - unconfirmed: {reason}".strip(" -"),
        )
        for item in extraction.fields
    )
    return Extraction(
        document_id=extraction.document_id,
        route=extraction.route,
        document_type=extraction.document_type,
        fields=held,
        flags=extraction.flags,
        page_count=extraction.page_count,
        tokens_used=extraction.tokens_used,
        source_label=extraction.source_label,
    )


def empty_fields() -> tuple[ExtractedField, ...]:
    """The full schema with every value absent - the starting point for any route."""
    return tuple(ExtractedField(name=name, value=None, confidence=0.0) for name in SCHEMA_FIELDS)


def merge_fields(
    base: tuple[ExtractedField, ...], found: dict[str, tuple[str, float, str]]
) -> tuple[ExtractedField, ...]:
    """Fill named fields into the schema, dropping anything outside it.

    ``found`` maps a field name to (value, confidence, evidence). Names not in
    SCHEMA_FIELDS are discarded rather than merged: a document that asks for a new
    field does not get one (design rules §5, schema-constrained output).
    """
    filled = {item.name: item for item in base}
    for name, (value, confidence, evidence) in found.items():
        if name not in filled:
            continue
        filled[name] = ExtractedField(
            name=name,
            value=value,
            confidence=confidence,
            evidence=evidence,
        )
    return tuple(filled[name] for name in SCHEMA_FIELDS)
