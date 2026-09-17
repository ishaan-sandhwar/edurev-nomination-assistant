"""The extraction cascade: cheapest route first, model last.

A document is tried against four routes in order, and the first one that fills the
schema wins:

    cache  ->  known layout  ->  the PDF's own text layer  ->  a vision model

The first three are free. Only the fourth costs tokens, and it is reached only by
a document that is genuinely a scan or a photograph. That ordering is the whole of
design rules §6's cost argument, and because the route taken is recorded on
every extraction, the resulting claim is measured rather than asserted.

The cascade also decides nothing. It reads values, compares them against what the
student said, and flags the differences. It never overwrites a claim with what it
read, and it never concludes anything about whether a document is genuine
(section 2, rules 2 and 8).
"""

from __future__ import annotations

import io
import logging
import re

from src.extraction import ocr, registry
from src.extraction.cache import ExtractionCache, document_id
from src.extraction.schema import (
    DocumentType,
    ExtractedField,
    Extraction,
    ExtractionRoute,
    empty_fields,
    in_months,
    merge_fields,
    quarantine,
    rescale,
)
from src.extraction.security import (
    check_sanity_bounds,
    detect_instruction_patterns,
    scan_active_content,
    validate_upload,
)
from src.schemas import Achievement, Flag, FlagKind

logger = logging.getLogger(__name__)

# Below this many characters, a PDF's text layer is treated as absent - some
# scanners embed a few stray glyphs that are not the document's content.
#
# The bar is low because a real certificate is short. An Oracle certificate is a
# name, a title, a date and a credential number: 105 characters, and at the old
# threshold of 120 it was routed to OCR, which read the title back as a broken
# two-word fragment rather than the full "Oracle Data Platform 2025 Certified
# Foundations Associate" the text layer already held. A clean text layer beaten by
# an 85%-confidence scan of the same page is the wrong trade.
MIN_TEXT_LAYER_CHARS = 60

# Confidence for a value read by a generic pattern rather than a known layout.
# Lower than the registry's 0.97, because a generic pattern is a weaker signal - but
# deliberately above the review threshold. A clean offer letter read by pattern is
# usable; if every generic read asked for confirmation, the flags would be noise and
# the ones that matter would be lost among them. Quarantine is what pushes a field
# below the line, and it should mean something when it does.
GENERIC_CONFIDENCE = 0.80

# Patterns tried when the layout is not one the registry knows. Each maps a schema
# field to a regex whose first group is the value.
_DATE_BODY = r"(\d{1,2}[ /\-.][A-Za-z0-9]{2,9}[ /\-.]\d{2,4})"

# A person's name as printed: one to five tokens, each starting with a capital.
# Requiring the capital per token is what stops the pattern running on past the
# name into the sentence around it - "awarded to John Smith for excellence" ends
# at "Smith", because "for" does not start with one. It also rejects
# "This is to certify that the candidate has..." outright, which is a document
# stating no name rather than a document naming "the candidate".
_NAME_BODY = r"((?-i:[A-Z])[A-Za-z.'\-]{0,20}(?:\s+(?-i:[A-Z])[A-Za-z.'\-]{0,20}){0,4})"

GENERIC_PATTERNS: dict[str, str] = {
    # Read so there is something to cross-match; never so anything is concluded
    # from it. The award phrases are the ones that appear across issuers rather
    # than any one provider's wording - a layout with its own is added to the
    # registry instead of guessed at here.
    "holder_name": (
        r"(?:this\s+is\s+to\s+certify\s+that"
        r"|certificate\s+is\s+(?:hereby\s+)?awarded\s+to"
        r"|(?:awarded|presented|issued)\s+to"
        r"|(?:candidate|student|holder|participant)(?:'s)?\s+name)"
        r"[\s:]{0,6}" + _NAME_BODY
    ),
    "stipend_amount_inr": (
        r"(?:stipend|salary|remuneration)[^\d\n]{0,30}(?:rs\.?|inr|₹)?\s*([\d,]{3,})"
    ),
    "start_date": r"(?:from|start(?:ing)?\s+date|commencing)[:\s]{1,4}" + _DATE_BODY,
    "end_date": r"(?:to|end(?:ing)?\s+date|until|till)[:\s]{1,4}" + _DATE_BODY,
    "duration_months": r"(?:duration|period)[^\d\n]{0,20}(\d{1,2}\s*(?:months?|weeks?))",
    # "the position of Backend Intern" read as "of Backend Intern" until the optional
    # "of" was allowed for; the role is what follows it, not the preposition.
    "role": r"(?:position|role|designation|as an?)(?:\s+of)?[:\s]{1,4}([A-Za-z][A-Za-z /\-]{4,60})",
    # The `[A-Z]` here was doing nothing: these patterns are searched with
    # re.IGNORECASE, which made it match any letter, and a certificate carrying
    # "Verify at https://..." therefore read its organisation as "https". The
    # scoped `(?-i:)` restores the intent - an organisation name starts with a
    # capital - and the lookahead drops a URL even when it is written in capitals.
    # A company genuinely named "HTTPS Systems" is lost to this, which is the right
    # trade: a missing field is UNKNOWN and blocks nothing, while a wrong one is
    # shown to a reviewer as fact.
    "organization": (
        r"(?:at|with|company|organi[sz]ation)[:\s]{1,4}"
        r"(?!https?\b|www\b)"
        r"((?-i:[A-Z])[\w &.\-]{3,60})"
    ),
    "verification_id": (
        r"(?:certificate (?:no|number|id)|verification (?:code|id))[:\s]{1,4}([A-Za-z0-9\-]{6,})"
    ),
}

# Words that identify what a document is, when the layout is unknown.
TYPE_MARKERS: tuple[tuple[DocumentType, tuple[str, ...]], ...] = (
    (
        DocumentType.INTERNSHIP_OFFER_LETTER,
        ("offer letter", "we are pleased to offer", "internship offer"),
    ),
    (
        DocumentType.INTERNSHIP_COMPLETION,
        ("completion certificate", "has completed the internship"),
    ),
    (
        DocumentType.BANK_STATEMENT,
        ("statement of account", "account statement", "closing balance"),
    ),
    (
        DocumentType.INCOME_TAX_RETURN,
        ("income tax return", "acknowledgement number", "assessment year"),
    ),
    (DocumentType.NGO_CERTIFICATE, ("80g", "registered under section 80g", "non-governmental")),
    (DocumentType.SCORE_CARD, ("score card", "scorecard", "consolidated score")),
    (DocumentType.UNDERTAKING, ("undertaking", "i hereby declare")),
    (DocumentType.ADMIT_CARD, ("admit card", "hall ticket")),
    (DocumentType.MOOC_CERTIFICATE, ("certificate of completion", "has successfully completed")),
)


def read_pdf_text(data: bytes) -> tuple[str, int]:
    """Pull the text layer out of a PDF. Returns the text and the page count."""
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover - declared dependency
        logger.warning("pdfplumber is not installed; no PDF can be read without a model.")
        return "", 0

    try:
        with pdfplumber.open(io.BytesIO(data)) as document:
            pages = [page.extract_text() or "" for page in document.pages]
    except Exception as error:  # pdfplumber raises a variety of parser errors
        logger.warning("Could not parse the PDF: %s", error)
        return "", 0

    return "\n".join(pages).strip(), len(pages)


def classify(text: str) -> DocumentType:
    """Identify what a document is from its wording.

    The phrase table, unchanged. It is still the fallback whenever the trained
    classifier is unavailable or abstains, and it is the baseline that classifier
    is measured against (`src/models/doctype/baseline.py`), so it stays exactly as
    it was rather than being quietly improved into something the reported
    comparison no longer describes.
    """
    lowered = text.lower()
    for document_type, markers in TYPE_MARKERS:
        if any(marker in lowered for marker in markers):
            return document_type
    return DocumentType.UNRECOGNISED


def classify_page(text: str):
    """What a page is, by trained classifier where one exists and by phrase match otherwise.

    Imported lazily because `src.models.doctype.infer` imports `classify` from this
    module; at module scope the two would import each other. The import failing is
    a supported state - a checkout with no ML dependencies installed still reads
    documents - and falls back to the phrase table.

    Returns a `TypeDecision` (type, route, confidence) rather than a bare type, so
    the evidence string on the extracted field can say which route produced it.
    """
    try:
        from src.models.doctype.infer import classify_document
    except ImportError as error:  # scikit-learn or torch absent
        logger.debug("Document-type model unavailable (%s); using the phrase table.", error)
    else:
        return classify_document(text)

    from src.models.doctype.infer import ROUTE_ABSTAINED, ROUTE_KEYWORD, TypeDecision

    document_type = classify(text)
    route = ROUTE_ABSTAINED if document_type is DocumentType.UNRECOGNISED else ROUTE_KEYWORD
    return TypeDecision(document_type, route, 1.0 if route == ROUTE_KEYWORD else 0.0)


def read_generic(text: str, decision=None) -> dict[str, tuple[str, float, str]]:
    """Read schema fields from an unfamiliar layout using generic patterns.

    `decision` is passed in by `_read_text` so the page is typed once per document
    rather than once per caller - on a sentence-transformer route that is the
    difference between one encode and two.
    """
    found: dict[str, tuple[str, float, str]] = {}
    for name, pattern in GENERIC_PATTERNS.items():
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if not match or not match.groups():
            continue
        value = match.group(1).strip()
        if value:
            found[name] = (value, GENERIC_CONFIDENCE, "generic pattern")
    found = in_months(found)

    decision = decision if decision is not None else classify_page(text)
    if decision.document_type is not DocumentType.UNRECOGNISED:
        # The model's own confidence where it typed the page, the generic
        # confidence where a phrase matched. A page typed at 0.55 should not be
        # shown with the same weight as one carrying "has successfully completed".
        confidence = decision.confidence if decision.confidence > 0 else GENERIC_CONFIDENCE
        found["document_type"] = (
            decision.document_type.value,
            min(confidence, 1.0),
            decision.evidence,
        )
    return found


def extract(
    data: bytes,
    filename: str = "",
    cache: ExtractionCache | None = None,
    allow_model: bool = True,
) -> Extraction:
    """Read one uploaded file, taking the cheapest route that works.

    ``allow_model`` exists so a run can be forced to stay free - useful in tests,
    in CI, and when demonstrating that the text path carries most documents on its
    own.
    """
    cache = cache or ExtractionCache()
    identifier = document_id(data)
    label = redacted_label(filename, identifier)

    cached = cache.get(data)
    if cached is not None:
        return cached

    verdict = validate_upload(data, filename)
    if not verdict.accepted:
        return Extraction(
            document_id=identifier,
            route=ExtractionRoute.FAILED,
            fields=empty_fields(),
            flags=(
                Flag(
                    kind=FlagKind.SANITY_BOUND,
                    code="UPLOAD_REJECTED",
                    message=verdict.reason,
                    source=label,
                ),
            ),
            source_label=label,
        )

    flags: list[Flag] = []
    if verdict.reason:
        # An extension that disagrees with the contents is worth saying out loud.
        flags.append(
            Flag(
                kind=FlagKind.SANITY_BOUND,
                code="EXTENSION_MISMATCH",
                message=verdict.reason,
                source=label,
            )
        )

    # What the file asks a viewer to do, as opposed to what it says. Scanned here
    # rather than at one endpoint so every path that reads a document gets it, and
    # scanned before any of the routes below, because this is a property of the
    # bytes and does not depend on how they were read.
    #
    # It does not rescale confidence the way instruction-shaped text does. An
    # embedded file says nothing about whether the printed date is the printed
    # date; it is a reason to open the page carefully, not a reason to doubt the
    # characters on it.
    flags.extend(scan_active_content(data, verdict.detected_kind, where=label))

    text, page_count = ("", 0)
    if verdict.is_pdf:
        text, page_count = read_pdf_text(data)

    extraction: Extraction
    injection_flags: list[Flag] = []

    # A known certificate layout matching the text layer settles it whatever the
    # length: a fingerprint hitting is far stronger evidence that the text is the
    # document's own than any character count, and reading it here is free and
    # exact where OCR of the same page is neither.
    if len(text) >= MIN_TEXT_LAYER_CHARS or registry.identify(text) is not None:
        # A text layer is read for free, and instruction-shaped text is looked for
        # before any of it is used.
        injection_flags = detect_instruction_patterns(text, where=label)
        flags.extend(injection_flags)
        extraction = _read_text(text, identifier, label, page_count)
    elif (ocr_result := _try_ocr(data, verdict.detected_kind)) is not None:
        # No text layer, but OCR turned the scan into text on this machine. From
        # here the free patterns read it exactly as they read a digital PDF.
        ocr_text, ocr_confidence, ocr_pages = ocr_result
        injection_flags = detect_instruction_patterns(ocr_text, where=label)
        flags.extend(injection_flags)
        extraction = _read_text(ocr_text, identifier, label, page_count or ocr_pages)
        extraction = rescale(
            Extraction(
                document_id=extraction.document_id,
                route=ExtractionRoute.OCR,
                document_type=extraction.document_type,
                fields=extraction.fields,
                flags=extraction.flags,
                page_count=extraction.page_count,
                source_label=label,
            ),
            factor=ocr_confidence,
            evidence=f"read by OCR at {ocr_confidence:.0%}",
        )
    elif allow_model:
        from src.extraction.vision import read_with_model

        extraction = read_with_model(data, kind=verdict.detected_kind, label=label)
        extraction = Extraction(
            document_id=identifier,
            route=extraction.route,
            document_type=extraction.document_type,
            fields=extraction.fields,
            flags=extraction.flags,
            page_count=page_count,
            tokens_used=extraction.tokens_used,
            source_label=label,
        )
        flags.extend(extraction.flags)
    else:
        extraction = Extraction(
            document_id=identifier,
            route=ExtractionRoute.FAILED,
            fields=empty_fields(),
            page_count=page_count,
            source_label=label,
        )
        flags.append(
            Flag(
                kind=FlagKind.MISSING_INPUT,
                code="NEEDS_MODEL_READ",
                message=(
                    "This file carries no text layer and could not be read locally, so it "
                    "is a scan or photograph that needs the vision model - which is "
                    "switched off for this run."
                ),
                source=label,
            )
        )

    # A document that addresses its reader taints every value taken from it. A
    # pattern looking for "stipend" will read the number straight out of a line
    # telling the system what to set the stipend to - which is exactly what an
    # injected document is built to do. The values are kept and shown, but none of
    # them may be relied on until a person has confirmed them against the page.
    if injection_flags:
        extraction = quarantine(extraction, reason="the document addresses its reader")

    values = {item.name: item.value for item in extraction.fields}
    flags.extend(check_sanity_bounds(values, where=label))

    result = Extraction(
        document_id=extraction.document_id,
        route=extraction.route,
        document_type=extraction.document_type,
        fields=extraction.fields,
        flags=tuple(dict.fromkeys(flags)),
        page_count=extraction.page_count,
        tokens_used=extraction.tokens_used,
        source_label=label,
    )
    cache.put(data, result)
    return result


def _read_text(
    text: str, identifier: str, label: str, page_count: int
) -> Extraction:
    """Read schema fields out of text, by known layout where possible.

    Shared by the text-layer and OCR routes: once a document is text, where the
    text came from stops mattering to the patterns.
    """
    known = registry.read_known_layout(text)
    if known is not None:
        layout, found = known
        return Extraction(
            document_id=identifier,
            route=ExtractionRoute.REGISTRY,
            document_type=layout.document_type,
            fields=merge_fields(empty_fields(), found),
            page_count=page_count,
            source_label=label,
        )

    # Typed once here and handed to read_generic, so a model-backed classifier
    # encodes the page a single time.
    decision = classify_page(text)
    return Extraction(
        document_id=identifier,
        route=ExtractionRoute.TEXT_LAYER,
        document_type=decision.document_type,
        fields=merge_fields(empty_fields(), read_generic(text, decision)),
        page_count=page_count,
        source_label=label,
    )


def _try_ocr(data: bytes, kind: str) -> tuple[str, float, int] | None:
    """Read a scan locally. Returns None when OCR is unavailable or unconvincing."""
    if not ocr.available():
        return None

    if kind == "pdf":
        text, confidence, pages = ocr.read_scanned_pdf(data)
    else:
        text, confidence = ocr.read_image(data)
        pages = 1

    if not ocr.is_usable(text, confidence):
        return None
    return ocr.normalise(text), confidence, pages


def redacted_label(filename: str, identifier: str) -> str:
    """A display name safe to show on screen.

    Filenames routinely carry a student's name or registration number, so only the
    extension survives; the document is identified by its content hash instead.
    """
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else "file"
    return f"{identifier}.{suffix}"


# --------------------------------------------------------------------------
# Comparison against the claim
# --------------------------------------------------------------------------

# What an extracted field is checked against on the student's stated claim.
CLAIM_COMPARISONS: tuple[tuple[str, str, str], ...] = (
    ("stipend_amount_inr", "stipend_amount_inr", "stipend"),
    ("duration_months", "duration_months", "duration"),
)


def compare_with_claim(extraction: Extraction, achievement: Achievement) -> list[Flag]:
    """Compare what was read against what the student said.

    A difference is reported and nothing is changed. Silently correcting a claim to
    match a document would hide exactly the disagreement a reviewer needs to see,
    and silently correcting a document to match a claim would be worse
    (design rules §3, Stage A).
    """
    flags: list[Flag] = []

    for field_name, claim_attribute, label in CLAIM_COMPARISONS:
        read_value = numeric(extraction.value(field_name))
        claimed = getattr(achievement, claim_attribute, None)
        if read_value is None or claimed is None:
            continue
        if abs(read_value - float(claimed)) < 0.01:
            continue
        flags.append(
            Flag(
                kind=FlagKind.SANITY_BOUND,
                code="CLAIM_MISMATCH",
                message=(
                    f"The {label} read from this document is {read_value:,.0f}; the claim says "
                    f"{float(claimed):,.0f}. Neither value has been changed. Confirm which is "
                    f"correct."
                ),
                source=extraction.source_label,
            )
        )

    for item in extraction.fields_needing_review:
        # The value is quoted so a reviewer can confirm it without opening the
        # page - except for the holder's name, which is left out. A flag is a
        # warning, and design rules §2 rule 8 keeps a person's name out of one.
        # The name is shown on the reading itself, beside every other field,
        # where it is a value rather than an alarm.
        confirm = (
            "Confirm it before it is relied on."
            if item.name == "holder_name"
            else f"Confirm '{item.value}' before it is relied on."
        )
        flags.append(
            Flag(
                kind=FlagKind.MISSING_INPUT,
                code="LOW_CONFIDENCE",
                message=(
                    f"The {item.name.replace('_', ' ')} field read at "
                    f"{item.confidence:.0%} confidence on this document. {confirm}"
                ),
                source=extraction.source_label,
            )
        )

    return flags


def numeric(raw: str | None) -> float | None:
    """Parse a number out of an extracted string, ignoring currency and separators."""
    if not raw:
        return None
    cleaned = re.sub(r"[^\d.]", "", str(raw))
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


# What a read document satisfies on a checklist. Every code here is one the
# checklist actually publishes - tests/test_checklist.py asserts that, because a
# guessed code fails silently: Stage A reads the document, the checklist never
# hears about it, and the student is told to supply what they already supplied.
#
# The same test asserts the reverse: every code here is in
# ``checklist.MACHINE_READABLE_CODES``. That set is what tells the packet meter
# which requirements an upload can tick off by itself, and it cannot import this
# map without closing a cycle, so the test is what keeps the two in step.
DOCUMENT_TYPE_TO_CHECKLIST_CODES: dict[DocumentType, set[str]] = {
    DocumentType.MOOC_CERTIFICATE: {"ACHIEVEMENT_CERTIFICATE"},
    DocumentType.SCORE_CARD: {"SCORECARD"},
    DocumentType.INTERNSHIP_OFFER_LETTER: {"OFFER_LETTER"},
    DocumentType.INTERNSHIP_COMPLETION: {"ACHIEVEMENT_CERTIFICATE"},
    DocumentType.BANK_STATEMENT: {"BANK_STATEMENT", "STIPEND_PROOF"},
    DocumentType.INCOME_TAX_RETURN: {"ITR"},
    DocumentType.NGO_CERTIFICATE: {"ORG_80G_CERTIFICATE"},
    DocumentType.UNDERTAKING: {"UNDERTAKING"},
    DocumentType.ADMIT_CARD: {"ADMIT_CARD"},
    DocumentType.GEOTAGGED_PHOTO: {"GEOTAGGED_PHOTOS"},
    # Grade Upgradation is the category these two carry: a granted patent or a Q1
    # paper is the top of its ladder. Both were trainable, typed correctly, and
    # then dropped on the floor here - the classifier said "patent", the checklist
    # went on asking for patent proof. That is the whole category's evidence
    # missing its own requirement, and it took the reverse-coverage test to make
    # it visible.
    DocumentType.PUBLICATION: {"PUBLICATION_PROOF"},
    DocumentType.PATENT: {"PATENT_PROOF"},
}


def supplied_document_codes(extractions: list[Extraction]) -> set[str]:
    """Map read documents onto the checklist codes they satisfy.

    This is what closes the loop between Stage A and the document checklist: a
    student who uploaded an offer letter should not still be told to supply one.
    """
    by_type = DOCUMENT_TYPE_TO_CHECKLIST_CODES
    codes: set[str] = set()
    for extraction in extractions:
        codes |= by_type.get(extraction.document_type, set())
    return codes


def field_rows(extraction: Extraction) -> list[dict[str, object]]:
    """The extracted-versus-claimed table, ready for the interface."""
    return [
        {
            "name": item.name,
            "value": item.value,
            "confidence": item.confidence,
            "evidence": item.evidence,
            "needs_review": item.needs_review,
        }
        for item in extraction.fields
        if item.is_present
    ]


__all__ = [
    "Extraction",
    "ExtractedField",
    "compare_with_claim",
    "extract",
    "field_rows",
    "read_pdf_text",
    "supplied_document_codes",
]
