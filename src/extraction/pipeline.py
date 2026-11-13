"""The extraction cascade: cheapest route first, every route on this machine.

A document is tried against these routes in order, and the first one that fills
the schema wins:

    cache  ->  known layout  ->  the PDF's own text layer  ->  local OCR

All of them run here and none of them costs anything. A scan or a photograph that
local OCR cannot read is not sent anywhere: it comes back unread, with a flag
asking a person to read it. Because the route taken is recorded on every
extraction, the share of documents each route carries is measured rather than
asserted (design rules §6).

The cascade also decides nothing. It reads values, compares them against what the
student said, and flags the differences. It never overwrites a claim with what it
read, and it never concludes anything about whether a document is genuine
(section 2, rules 2 and 8).
"""

from __future__ import annotations

import io
import logging
import re

from src.extraction import exams, model_read, ocr, pdfium_guard, registry
from src.extraction.ai_marks import ai_mark_flags, read_ai_marks
from src.extraction.cache import ExtractionCache, document_id
from src.extraction.schema import (
    DocumentType,
    ExtractedField,
    Extraction,
    ExtractionRoute,
    empty_fields,
    field_label,
    in_months,
    merge_fields,
    quarantine,
    reads_as_a_label,
    rescale,
)
from src.extraction.security import (
    check_sanity_bounds,
    detect_instruction_patterns,
    scan_active_content,
    validate_upload,
)
from src.extraction.unpacking import one_document
from src.extraction.visual import looks_blank
from src.schemas import Achievement, Flag, FlagKind

logger = logging.getLogger(__name__)

BLANK_PICTURE_MESSAGE = (
    "This picture looks blank: nothing written shows on it. Take the photo again in "
    "good light with the whole page in view, or upload the PDF."
)
AI_MADE_REASON = "the file says an AI tool made it"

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
#
# A date day first ("28 Aug 2025", "28/08/2025", "28th August, 2025") or month first
# ("August 28, 2025", which Infosys Springboard prints). Month first was missing
# until 26 September 2026, so that certificate's date was never read.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE_BODY = (
    r"(\d{1,2}(?:st|nd|rd|th)?[ /\-.][A-Za-z0-9]{2,9},?[ /\-.]\d{2,4}"
    r"|" + _MONTH + r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})"
)
_WEEKDAY = r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?"

# What a course or role title is written in: letters, digits and the marks titles
# carry - "C++", "C#", "Node.js", "AI & ML", "Beginner's Guide", "Python: From Zero
# to Hero". Until 26 September 2026 the class held no "+" or "#", and "Programming
# Using C++" was read, drafted and described as "Programming Using C". A dot counts
# only inside a word and a colon only before more words, so a sentence that ends is
# not read into the title.
_TITLE_CHAR = r"(?:[A-Za-z0-9 /()\-+#&'’]|\.(?=[A-Za-z0-9])|:(?=\s[A-Za-z0-9]))"
# A role, the same without digits: "as a C++ Developer", never "intern from 01/06".
_ROLE_CHAR = r"(?:[A-Za-z /\-+#&'’]|\.(?=[A-Za-z]))"


def tidy_date(value: str) -> str:
    """A date read off a page, in a form the date parser reads.

    "28th August, 2025" -> "28 August 2025"; "Aug. 28, 2025" -> "Aug 28, 2025".
    """
    value = re.sub(r"\s+", " ", value).strip()
    value = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", value, flags=re.IGNORECASE)
    value = re.sub(r"^(\d{1,2}) ([A-Za-z]+),\s*(\d{4})$", r"\1 \2 \3", value)
    value = re.sub(r"^([A-Za-z]{3,9})\.(?=\s)", r"\1", value)
    return re.sub(r"^sept\b", "Sep", value, flags=re.IGNORECASE)


# Letters a PDF font drew as one glyph - "fi", "fl", "ff", "ffi" - come back from
# the text layer as a ligature character or, where the font maps nothing, as
# U+0000: Infosys Springboard's certificate reads "The certi\x00cate is awarded
# to". Mended before anything is matched, or no phrase with "fi" in it matches.
_LIGATURE_CHARACTERS = str.maketrans(
    {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}
)
_UNMAPPED_GLYPH = re.compile(r"[A-Za-z]*\x00[A-Za-z\x00]*")
_LIGATURE_CANDIDATES = ("fi", "fl", "ff", "ffi", "ffl")
# Words a document uses whose missing letters are not "fi", the commonest pair.
_LIGATURE_WORDS = frozenset(
    {
        "affairs", "affiliated", "affiliation", "buffer", "coffee", "conflict", "different",
        "difference", "difficult", "effect", "effective", "effectively", "efficiency",
        "efficient", "effort", "efforts", "flag", "flash", "fleet", "flexible", "flight",
        "floor", "flow", "fluency", "fluent", "flutter", "influence", "influencer",
        "offer", "offered", "offering", "office", "officer", "officers", "official",
        "officially", "offline", "overflow", "reflect", "reflection", "staff", "sufficient",
        "traffic", "workflow", "workflows",
    }
)


def mend_glyphs(text: str) -> str:
    """The text with ligatures a PDF font drew as one glyph written out as letters."""
    text = text.translate(_LIGATURE_CHARACTERS)
    if "\x00" not in text:
        return text

    def mend(match: re.Match[str]) -> str:
        word = match.group(0)
        if not word.strip("\x00"):
            return ""
        for letters in _LIGATURE_CANDIDATES:
            candidate = word.replace("\x00", letters)
            if candidate.lower() in _LIGATURE_WORDS:
                return candidate
        return word.replace("\x00", "fi")

    return _UNMAPPED_GLYPH.sub(mend, text)

# A person's name as printed: one to five tokens, each starting with a capital.
# Requiring the capital per token is what stops the pattern running on past the
# name into the sentence around it - "awarded to John Smith for excellence" ends
# at "Smith", because "for" does not start with one. It also rejects
# "This is to certify that the candidate has..." outright, which is a document
# stating no name rather than a document naming "the candidate".
_NAME_BODY = r"((?-i:[A-Z])[A-Za-z.'\-]{0,20}(?:\s+(?-i:[A-Z])[A-Za-z.'\-]{0,20}){0,4})"

# A whole line that is a person's name: two to five capitalised words. Used only by
# the layout patterns that find a name by where it stands rather than by the words
# before it, which is why it asks for two words - one capitalised word alone on a
# line is as often a heading as a name.
_WHOLE_LINE_NAME = (
    r"((?-i:[A-Z])[A-Za-z.'\-]{1,20}(?:[ \t]+(?-i:[A-Z])[A-Za-z.'\-]{1,20}){1,4})"
)

# Words that make a "name" an organisation, a title or a signatory's post. A layout
# rule finds a name by position, and the line in that position is sometimes
# "Oracle Certified Foundations Associate" or "Lovely Professional University";
# one of these words in it means it is not the holder.
NOT_A_PERSON_WORDS: frozenset[str] = frozenset(
    {
        "academy", "associate", "board", "centre", "center", "certificate",
        "certification", "certified", "college", "committee", "company",
        "corporation", "council", "department", "director", "foundation",
        "foundations", "government", "infrastructure", "institute", "limited",
        "ltd", "ministry", "officer", "president", "private", "professional",
        "pvt", "recognition", "school", "solutions", "technologies", "technology",
        "university",
    }
)


def plausible_person_name(value: str) -> bool:
    """False when a read "name" carries a word only an organisation or a title would."""
    words = {word.strip(".,'-").casefold() for word in value.split()}
    return not (words & NOT_A_PERSON_WORDS)


# A programme written after the name on the same line - "Ishaan Sandhwar B.Tech.CSE"
# when OCR of a small photo joins the name line to the one under it. A name token
# never looks like a degree, so the name ends where one starts.
_DEGREE_TOKEN = re.compile(
    # The short degrees need their dot - "M.A." is a degree, "Ma" is a surname.
    r"^(?:[BM]\.?(?:Tech|Sc|Com|Des|Arch|Pharm)\b.*|[BM]\.(?:A|E|Ed)\b.*|MBA|MCA|BCA|PhD|CSE|ECE|EEE)$",
    re.IGNORECASE,
)


def trim_name(value: str) -> str:
    """The name without a degree or programme that ran on after it."""
    kept: list[str] = []
    for token in value.split():
        if _DEGREE_TOKEN.match(token):
            break
        kept.append(token)
    return " ".join(kept)


_HORIZONTAL_SPACE = re.compile(r"[^\S\n]+")
_LINE_BREAKS = re.compile(r" ?\n[\n ]*")


def clean_role(value: str) -> str:
    """A role or title as read, without the codes and serials a layout prints beside it."""
    value = re.sub(r"\s*[\d\-*+]{5,}\s*(?:\([^)]*\))?\s*", " ", value)
    # A separator the title stopped on is not part of it; "C++" keeps its pluses.
    return re.sub(r"\s+", " ", value).strip().rstrip(" -/(&:").strip()


def collapse_whitespace(text: str) -> str:
    """The text with each whitespace run as one character: a newline if it held one.

    For matching, never for display. Patterns such as ``\\s*\\n?\\s*`` can split a
    long run of whitespace between their parts in every possible way, so a page with
    a few thousand spaces in a row - which a student can upload - made the generic
    reader quadratic and the dossier cubic. With every run one character long there
    is only one way to split it. Both passes are linear: each match either consumes
    its whole run or fails on the first character.
    """
    return _LINE_BREAKS.sub("\n", _HORIZONTAL_SPACE.sub(" ", text))


# "In recognition of successfully participating in Algo Arena 2.0, a 2-day coding
# competition": a competition's certificate names its event after the taking part,
# not after "course". The title read this way says it was taking part -
# "Participation in Algo Arena 2.0" - so neither the student, the reviewer nor the
# research engine reads it as a course completed or a place won.
TAKING_PART_ROLE = (
    r"\bparticipat(?:ing|ed|ion)\s+in[\s:]{1,4}(?:the\s+)?(" + _TITLE_CHAR + r"{3,80})"
)
TAKING_PART_PREFIX = "Participation in "

GENERIC_PATTERNS: dict[str, tuple[str, ...] | str] = {
    # Read so there is something to cross-match; never so anything is concluded
    # from it. The award phrases are the ones that appear across issuers rather
    # than any one provider's wording - a layout with its own is added to the
    # registry instead of guessed at here.
    # Within each field the patterns are tried in order and the first match wins, so
    # the precise ones go first and the broad ones after: a broad pattern placed
    # first answers for every document it happens to match.
    "holder_name": (
        # Form layout: Name on one line, followed by (Full Name of the Applicant / Candidate)
        (
            r"((?-i:[A-Z])[A-Za-z.'\-]{0,20}(?:\s+(?-i:[A-Z])[A-Za-z.'\-]{0,20}){0,4})"
            r"\s*\n?\s*\((?:full\s+)?name\s+of\s+(?:the\s+)?(?:applicant|candidate|student)\)"
        ),
        # Standard certificate award phrases or labelled candidate names:
        (
            r"(?:this\s+is\s+to\s+certify\s+that"
            r"|certificate\s+is\s+(?:hereby\s+)?awarded\s+to"
            r"|(?:awarded|presented|issued)\s+to"
            r"|(?:candidate|applicant|student|holder|participant)(?:'s)?\s+(?:full\s+)?name)"
            r"[\s:]{0,6}" + _NAME_BODY
        ),
        # "Saylor Academy awards / Niyati Mahajan / this certificate of achievement
        # for ...": the issuer awards, the next words are the person.
        r"\bawards[\s:]{1,4}" + _NAME_BODY + r"(?=[ \t]*(?:\n|this\s+certificate))",
        # A name alone on the line under the certificate's title - "Certificate of
        # Recognition" over "Ishaan Sandhwar" on Oracle's certificate, whose "This
        # certifies that the above named" comes after the name, not before it.
        # Two to five capitalised words and nothing else on the line, so "This is
        # to certify that" under a title is never read as a name.
        (
            r"certificate\s+of\s+(?:recognition|appreciation|completion|achievement"
            r"|participation|merit|excellence)[^\n]*\n[ \t]*" + _WHOLE_LINE_NAME + r"[ \t]*$"
        ),
        # The same layout without a title: the name line up to two lines above
        # "the above named", which points back at it.
        (
            r"^[ \t]*"
            + _WHOLE_LINE_NAME
            + r"[ \t]*\n(?:[^\n]*\n){0,2}[^\n]*\bthe\s+above[\s\-]*named\b"
        ),
        # e-Signature : ISHAAN SANDHWAR. Last, because on a certificate the signature
        # line belongs to the official who signed it, not to the person it is about.
        # The name stays on the signature's own line and stops before the "Digital
        # Fingerprint" that forms print after it, on that line or the next.
        (
            r"(?:e-signature|electronic\s+signature)\s*[:\-]\s*"
            r"((?-i:[A-Z])[A-Za-z.'\-]{0,20}"
            r"(?:[ \t]+(?!digital\s+fingerprint)(?-i:[A-Z])[A-Za-z.'\-]{0,20}){0,4})"
        ),
    ),
    "verification_id": (
        # Certificate ID or verification code: the credential's own identifier, so it
        # wins over any other number the page prints. "Certificate Number - LPUAIQD..."
        # puts a dash where most put a colon (7 October 2026).
        (
            r"(?:certificate (?:no|number|id)|verification (?:code|id))[:\s\-–—]{1,4}"
            r"([A-Za-z0-9][A-Za-z0-9\-]{5,})"
        ),
        # Form layout: Enrollment ID on one line, followed by (Enrollment ID / Roll No) on next line
        r"([A-Za-z0-9\-]{5,25})\s*\n?\s*\((?:enrollment\s+id|roll\s+(?:no|number)|registration\s+(?:no|number)|application\s+(?:no|number))\)",
        # Labelled enrollment / roll / application number. A bare "Registration No:"
        # is left out: on an offer letter or an NGO certificate it is the
        # organisation's registration, printed identically on every student's copy,
        # and this field is what the claim ledger matches earlier claims on.
        r"(?:enrollment\s+(?:id|no|number)|roll\s+(?:no|number)|application\s+(?:no|number))[:\s]{1,4}([A-Za-z0-9\-]{5,25})",
        # Transaction reference number (e.g. from payment receipt in form)
        r"Transaction\s+Ref(?:\.\s*No|\s+No)?[^\n]*\n[^\n]*\b([A-Za-z0-9]{8,25})\b",
    ),
    # Money paid *to* the student. A fee the student paid - an application or exam
    # fee - is not a stipend and is not read into this field; the dossier's payment
    # section keeps it (src/extraction/dossier.py).
    "stipend_amount_inr": (
        r"(?:stipend|salary|remuneration)[^\d\n]{0,30}(?:rs\.?|inr|₹)?\s*([\d,]{3,})",
    ),
    "start_date": r"(?:from|start(?:ing)?\s+date|commencing)[:\s]{1,4}" + _DATE_BODY,
    "end_date": r"(?:to|end(?:ing)?\s+date|until|till)[:\s]{1,4}" + _DATE_BODY,
    "duration_months": r"(?:duration|period)[^\d\n]{0,20}(\d{1,2}\s*(?:months?|weeks?))",
    # "the position of Backend Intern" read as "of Backend Intern" until the optional
    # "of" was allowed for; the role is what follows it, not the preposition.
    "role": (
        # "this certificate of achievement for / PRDV200: Communicating with Data"
        (
            r"certificate\s+of\s+(?:achievement|completion|accomplishment|participation)"
            r"\s+for[\s:]{1,4}(" + _TITLE_CHAR + r"{4,80})"
        ),
        (
            r"(?:position|role|designation|as an?)(?:\s+of)?[:\s]{1,4}([A-Za-z]"
            + _ROLE_CHAR
            + r"{4,60})"
        ),
        # "Course Name: Python Programming" reads the value, not the word "Name";
        # "skill development course named" over the course on the next line reads the
        # course, not "named" (LPU's Certificate of Merit, 8 October 2026).
        (
            r"(?:course|certification|program|training|credential)"
            r"(?:\s+(?:name|title|named|titled|called|entitled))?[:\s]{1,4}("
            + _TITLE_CHAR
            + r"{4,80})"
        ),
        r"\b(?:examination|subject|paper)[:\s]{1,4}(" + _TITLE_CHAR + r"{3,60})",
        # Last, so a page naming a course or a position keeps that.
        TAKING_PART_ROLE,
    ),
    # The `[A-Z]` here was doing nothing: these patterns are searched with
    # re.IGNORECASE, which made it match any letter, and a certificate carrying
    # "Verify at https://..." therefore read its organisation as "https". The
    # scoped `(?-i:)` restores the intent - an organisation name starts with a
    # capital - and the lookahead drops a URL even when it is written in capitals.
    # A company genuinely named "HTTPS Systems" is lost to this, which is the right
    # trade: a missing field is UNKNOWN and blocks nothing, while a wrong one is
    # shown to a reviewer as fact.
    "organization": (
        r"\b(Indian\s+Institute\s+of\s+Technology\s+[A-Za-z]+)\b",
        r"\b(National\s+Institute\s+of\s+Technology\s+[A-Za-z]+)\b",
        # Organizing Institute or IIT/NIT/University
        (
            r"(?:organizing\s+institute|university\s+contact)[:\s]{1,4}"
            r"(?!https?\b|www\b)((?-i:[A-Z])[\w &.\-]{3,60})"
        ),
        # "Saylor Academy awards" opening its line: the issuer is who awards. Before
        # the "with" pattern below, which read the same certificate's issuer as
        # "Data" out of "Communicating with Data" on 5 October 2026.
        r"^[ \t]*((?-i:[A-Z])[\w&.\-]{1,30}(?:[ \t]+(?-i:[A-Z])[\w&.\-]{1,30}){0,5})[ \t]+awards\b",
        (
            r"\b(?:at|with|company|organi[sz]ation)[:\s]{1,4}"
            r"(?!https?\b|www\b)"
            r"((?-i:[A-Z])[\w &.\-]{3,60})"
        ),
        # Last resort only. Every student here studies at LPU, so it is printed on
        # their offer letters and certificates as the student's own university; read
        # first, it named LPU as the issuer of all of them.
        r"\b(Lovely\s+Professional\s+University)\b",
    ),
}

# What an exam's application or confirmation page calls itself, and what an admit
# card calls itself. GATE's application form was typed as an admit card until
# 2026-09-22; it is the registration, the admit card comes weeks later, and Duty
# Leave asks for the admit card itself.
APPLICATION_FORM_MARKERS: tuple[str, ...] = (
    "application form",
    "confirmation page",
    "application fee",
    "exam registration",
    "examination form",
)
ADMIT_CARD_TITLES: tuple[str, ...] = ("admit card", "hall ticket")

# What a receipt for a fee the student paid calls itself - the page's own title,
# not a line any payment prints. "Amount paid" and "payment successful" are left
# out: a stipend slip prints them too, and a stipend is paid to the student.
#
# Kept out of TYPE_MARKERS on purpose. That table is the measured baseline
# (src/models/doctype/baseline.py), and the generated pages it was scored on label
# a university fee receipt unrecognised, so adding these there would change the
# numbers the model card reports. They are consulted after it instead
# (`is_payment_receipt`).
RECEIPT_MARKERS: tuple[str, ...] = (
    "payment receipt",
    "fee receipt",
    "order receipt",
    "purchase receipt",
    "receipt for your purchase",
    "tax invoice",
)


def is_payment_receipt(text: str) -> bool:
    """Whether a page calls itself a receipt and the keyword table types it as nothing.

    The second half is what keeps a page's own markers first. A certificate merged
    with its order details, an exam form printing its fee and a bank statement
    listing a payment each keep the type their markers give them; only a page no
    marker claims becomes a receipt.
    """
    lowered = text.lower()
    if not any(marker in lowered for marker in RECEIPT_MARKERS):
        return False
    return classify(text) is DocumentType.UNRECOGNISED


# What a certificate calls itself when it is not a course's: "Certificate of
# Participation" from a coding competition, "of Merit", "of Excellence". Kept out of
# TYPE_MARKERS for the reason the receipt markers are - that table is the measured
# baseline - and consulted only once it and the trained model have both typed the
# page as nothing (`is_titled_certificate`). Until 7 October 2026 such a page came
# back unrecognised, and its checklist row said a person would read it.
CERTIFICATE_TITLE_WORDS: tuple[str, ...] = (
    "participation",
    "merit",
    "excellence",
    "appreciation",
    "recognition",
    "achievement",
    "accomplishment",
    "completion",
    "distinction",
    "honour",
    "honor",
)


def is_titled_certificate(text: str) -> bool:
    """Whether a page titles itself "Certificate of" an award: participation, merit...

    Compared with every space and mark taken out, because OCR runs a title's spaced
    capitals together - "CERTIFICATE / -OFPARTICIPATION" on a coding competition's
    certificate - and a title whose words touch is still its title. Only the whole
    phrase counts: a page that says "certificate" somewhere is not called one.
    """
    squashed = re.sub(r"[^a-z]", "", text.lower())
    return any(f"certificateof{word}" in squashed for word in CERTIFICATE_TITLE_WORDS)


def is_participation_certificate(text: str) -> bool:
    """Whether a page titles itself a certificate of participation, however OCR spaced it."""
    squashed = re.sub(r"[^a-z]", "", text.lower())
    return "certificateofparticipation" in squashed or "participationcertificate" in squashed


def _first_position(text: str, markers: tuple[str, ...]) -> int:
    """Where the earliest of these markers starts in the text, or -1 if none does."""
    found = [text.find(marker) for marker in markers if marker in text]
    return min(found) if found else -1


def exam_form_type(lowered: str) -> DocumentType | None:
    """An exam document's type from what it calls itself first, or None if neither.

    A page is what its title says. An application form rarely names the admit card
    and an admit card sometimes mentions "the application form" in its
    instructions, so the marker that appears first decides, not the one that
    appears at all.
    """
    form = _first_position(lowered, APPLICATION_FORM_MARKERS)
    admit = _first_position(lowered, ADMIT_CARD_TITLES)
    if form >= 0 and (admit < 0 or form < admit):
        return DocumentType.APPLICATION_FORM
    if admit >= 0:
        return DocumentType.ADMIT_CARD
    return None


# Words that identify what a document is, when the layout is unknown. The first type
# with a matching marker wins, so the types whose markers are specific come first and
# the certificate type, whose markers ("this is to certify that") are printed on
# internship and NGO certificates too, comes after them.
TYPE_MARKERS: tuple[tuple[DocumentType, tuple[str, ...]], ...] = (
    (
        DocumentType.INTERNSHIP_OFFER_LETTER,
        ("offer letter", "we are pleased to offer", "internship offer"),
    ),
    (
        DocumentType.INTERNSHIP_COMPLETION,
        (
            "has completed the internship",
            "internship completion",
            "completed his internship",
            "completed her internship",
            "completed their internship",
            "completed an internship",
        ),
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
    (
        DocumentType.MOOC_CERTIFICATE,
        (
            "certificate of completion",
            "has successfully completed",
            "successfully completed",
            "certificate of achievement",
            "certified foundations associate",
            "certified associate",
            "certifies that",
            "this is to certify that",
            "course certificate",
            "completion certificate",
            "proctored certification",
        ),
    ),
    # An exam's application form comes before the admit card in the table, but a
    # page that calls itself an admit card first - one whose instructions mention
    # "the application form" - is still an admit card (see `exam_form_type`).
    (DocumentType.APPLICATION_FORM, APPLICATION_FORM_MARKERS),
    (
        DocumentType.ADMIT_CARD,
        (
            # The exam's own name ("GATE 2025", "Graduate Aptitude Test") is not a
            # marker here: the score card prints it too, and "gate 20" is a substring
            # of "aggregate 20" and "delegate 20".
            "admit card",
            "hall ticket",
            "exam city",
            "examination city",
            "allotted center",
            "examination admit card",
        ),
    ),
    (DocumentType.SCORE_CARD, ("score card", "scorecard", "consolidated score")),
    (DocumentType.UNDERTAKING, ("undertaking", "i hereby declare")),
)


# The most pages whose text layer is read from one upload. Well past any
# certificate, offer letter or statement; the OCR, QR and link readers stop far
# sooner (3 to 6 pages).
MAX_TEXT_PAGES = 40


def read_pdf_text(data: bytes) -> tuple[str, int]:
    """Pull the text layer out of a PDF. Returns the text and the page count."""
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover - declared dependency
        logger.warning("pdfplumber is not installed; no PDF can be read without a model.")
        return "", 0

    try:
        # Whatever the reader unpacks on the way counts against one allowance for
        # the whole file, and a file a reading was stopped on is not parsed a second
        # time (src/extraction/unpacking.py).
        with one_document(data) as allowance, pdfplumber.open(io.BytesIO(data)) as document:
            # Read no further than the cap. A certificate is a page or two; a
            # 10 MB file of two thousand blank pages is minutes of parsing, and
            # every upload slot spent on it is one nobody else has.
            total = len(document.pages)
            pages = []
            for page in document.pages[:MAX_TEXT_PAGES]:
                # Each page has its own count of objects, and gives its objects
                # back once its text is out, so a reading holds one page at a time:
                # a character is about 2 KB by the time it can be read as text.
                allowance.new_page()
                pages.append(mend_glyphs(page.extract_text() or ""))
                page.close()
    except Exception as error:  # pdfplumber raises a variety of parser errors
        logger.warning("Could not parse the PDF: %s", error)
        return "", 0

    if total > MAX_TEXT_PAGES:
        logger.info("Read the first %d of %d pages.", MAX_TEXT_PAGES, total)
    return "\n".join(pages).strip(), total


# The program a PDF names as its maker, as a reviewer is shown it: printable
# characters only and short, because the field is whatever the file's author wrote.
_MAKER_CHARACTERS = re.compile(r"[^A-Za-z0-9 .,()+&/\-]")
MAX_MAKER_CHARS = 60


def pdf_made_with(data: bytes) -> str:
    """The program a PDF names as its maker ("Adobe Illustrator 30.8 (Windows)"), or ""."""
    try:
        import pdfplumber

        with one_document(), pdfplumber.open(io.BytesIO(data)) as document:
            info = document.metadata or {}
    except Exception:  # noqa: BLE001 - a maker that cannot be read is simply not named
        return ""
    for key in ("Creator", "Producer"):
        raw = info.get(key)
        if isinstance(raw, bytes):
            raw = raw.decode("latin-1", errors="replace")
        named = " ".join(_MAKER_CHARACTERS.sub(" ", str(raw or "")).split())[:MAX_MAKER_CHARS]
        if named:
            return named
    return ""


def classify(text: str) -> DocumentType:
    """Identify what a document is from its wording.

    The phrase table, unchanged. It is still the fallback whenever the trained
    classifier is unavailable or abstains, and it is the baseline that classifier
    is measured against (`src/models/doctype/baseline.py`), so it stays exactly as
    it was rather than being quietly improved into something the reported
    comparison no longer describes.
    """
    lowered = text.lower()
    # Disclaimer text (e.g. "validity of the score card", "generation of my gate... score card")
    # refers to future results or legal terms, not the document itself being a score card.
    sanitized_for_score = re.sub(
        r"(?:until the )?validity of the score card"
        r"|after generation of (?:my )?gate.*?score card"
        r"|score card will be issued",
        "",
        lowered,
    )
    for document_type, markers in TYPE_MARKERS:
        search_in = sanitized_for_score if document_type is DocumentType.SCORE_CARD else lowered
        if any(marker in search_in for marker in markers):
            if document_type is DocumentType.APPLICATION_FORM:
                return exam_form_type(lowered) or document_type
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
    if is_payment_receipt(text):
        document_type = DocumentType.PAYMENT_RECEIPT
    elif document_type is DocumentType.UNRECOGNISED and is_titled_certificate(text):
        document_type = DocumentType.MOOC_CERTIFICATE
    route = ROUTE_ABSTAINED if document_type is DocumentType.UNRECOGNISED else ROUTE_KEYWORD
    return TypeDecision(document_type, route, 1.0 if route == ROUTE_KEYWORD else 0.0)


# A certificate's own date: when the course or the work was completed, or the
# certificate issued. Read only on the pages that carry one and only when no "to" or
# "until" date was read - on an offer letter "Issued on" is the letter's own date,
# not when the work ends.
COMPLETION_DATED = frozenset(
    {
        DocumentType.MOOC_CERTIFICATE,
        DocumentType.INTERNSHIP_COMPLETION,
        DocumentType.NGO_CERTIFICATE,
    }
)
COMPLETION_DATE_PATTERNS = (
    # "for successfully completing the course / Programming Using C++ / on August 28,
    # 2025": the first "on <date>" within three lines of "completed".
    (
        r"\bcomplet(?:ed|ing|ion)\b[^\n]{0,160}(?:\n[^\n]{0,160}){0,2}?\bon\s+"
        + _WEEKDAY
        + _DATE_BODY
    ),
    (
        r"(?:date\s+of\s+(?:completion|issue)|completion\s+date|completed\s+on|issued\s+on"
        r"|issue\s+date|awarded\s+on)[:\s]{1,4}" + _WEEKDAY + _DATE_BODY
    ),
)


def completion_date(matchable: str) -> str | None:
    """When a certificate says it was completed or issued, as printed; or None."""
    for pattern in COMPLETION_DATE_PATTERNS:
        match = re.search(pattern, matchable, flags=re.IGNORECASE)
        if match:
            return tidy_date(match.group(1))
    return None


def read_generic(text: str, decision=None) -> dict[str, tuple[str, float, str]]:
    """Read schema fields from an unfamiliar layout using generic patterns.

    `decision` is passed in by `_read_text` so the page is typed once per document
    rather than once per caller - on a sentence-transformer route that is the
    difference between one encode and two.
    """
    found: dict[str, tuple[str, float, str]] = {}
    matchable = collapse_whitespace(text)
    for name, patterns in GENERIC_PATTERNS.items():
        pattern_list = (patterns,) if isinstance(patterns, str) else patterns
        for pattern in pattern_list:
            matches = re.finditer(pattern, matchable, flags=re.IGNORECASE | re.MULTILINE)
            match = next(matches, None)
            if name == "role":
                # "Course Duration: 40 hours" names a field, not the course. The
                # same words further down - "the course Python Basics" - may still
                # carry the title, so the search moves on rather than giving up.
                while (
                    match is not None
                    and match.groups()
                    and reads_as_a_label(clean_role(match.group(1)))
                ):
                    match = next(matches, None)
            if not match or not match.groups():
                continue
            value = match.group(1).strip()
            if name == "holder_name":
                value = trim_name(value)
                if value and not plausible_person_name(value):
                    # "presented to Lovely Professional University" names the host,
                    # not the holder; the next pattern may still find the person.
                    continue
            if value:
                if name == "role":
                    value = clean_role(value)
                    if pattern == TAKING_PART_ROLE and value:
                        value = TAKING_PART_PREFIX + value
                elif name in ("start_date", "end_date"):
                    value = tidy_date(value)
                else:
                    value = re.sub(r"\s+", " ", value).strip()
                found[name] = (value, GENERIC_CONFIDENCE, "generic pattern")
                break

    found = in_months(found)

    decision = decision if decision is not None else classify_page(text)
    if decision.document_type in COMPLETION_DATED and "end_date" not in found:
        completed = completion_date(matchable)
        if completed is not None:
            found["end_date"] = (
                completed, GENERIC_CONFIDENCE, "the date it was completed or issued"
            )
    if decision.document_type in exams.EXAM_DOCUMENT_TYPES:
        # An exam's own page is titled by the exam and the paper, never by what a
        # sentence on it happens to say after "examination" (src/extraction/exams.py).
        holder = found["holder_name"][0] if "holder_name" in found else ""
        read = exams.read_title(matchable, holder)
        if read is not None:
            found["role"] = (read[0], GENERIC_CONFIDENCE, read[1])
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
) -> Extraction:
    """Read one uploaded file, taking the cheapest route that works."""
    cache = cache or ExtractionCache()
    identifier = document_id(data)
    label = redacted_label(filename, identifier)

    cached = cache.get(data)
    if cached is not None:
        return cached
    # How often PDFium could not be asked, before this reading; looked at again
    # where the reading is kept, at the end.
    unanswered = pdfium_guard.helper_counts()["unanswered"]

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

    # What the file says about the tool that made it - the label OpenAI, Google and
    # Adobe write into every picture their AI tools produce (src/extraction/ai_marks.py).
    # A property of the bytes, like the scan above.
    marks = read_ai_marks(data)

    text, page_count = ("", 0)
    if verdict.is_pdf:
        text, page_count = read_pdf_text(data)

    # A photo of nothing - a dark table, a lens cap, a plain wall - is said to be
    # one, and OCR is not run on it. "A person will read it" would be untrue: there
    # is nothing on it for a person to read either.
    blank = not verdict.is_pdf and looks_blank(data)

    extraction: Extraction
    injection_flags: list[Flag] = []
    # The text the fields were read from, and how well it was read, for the model
    # reader below. Empty when nothing on the page could be read.
    read_from = ""
    read_factor = 1.0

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
        read_from = text
    elif not blank and (ocr_result := _try_ocr(data, verdict.detected_kind)) is not None:
        # No text layer, but OCR turned the scan into text on this machine. From
        # here the free patterns read it exactly as they read a digital PDF.
        ocr_text, ocr_confidence, ocr_pages = ocr_result
        injection_flags = detect_instruction_patterns(ocr_text, where=label)
        flags.extend(injection_flags)
        extraction = _read_text(ocr_text, identifier, label, page_count or ocr_pages)
        read_from = ocr_text
        how_read = f"read by OCR at {ocr_confidence:.0%}"

        # No holder's name on a page that should carry one: look again, harder,
        # before anyone is told the name is missing. Same engine, same machine,
        # bigger picture (ocr.read_enlarged).
        if _worth_a_deeper_read(extraction):
            deeper = ocr.read_enlarged(data, verdict.detected_kind)
            if deeper is not None:
                deeper_text, deeper_confidence = deeper
                again = _read_text(
                    ocr_text + "\n" + deeper_text, identifier, label, page_count or ocr_pages
                )
                if again.value("holder_name"):
                    deeper_flags = detect_instruction_patterns(deeper_text, where=label)
                    injection_flags = [*injection_flags, *deeper_flags]
                    flags.extend(deeper_flags)
                    extraction = again
                    read_from = ocr_text + "\n" + deeper_text
                    ocr_confidence = min(ocr_confidence, deeper_confidence)
                    how_read = (
                        f"read by OCR at {ocr_confidence:.0%}, the name on a second, "
                        "enlarged pass"
                    )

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
            evidence=how_read,
        )
        read_factor = ocr_confidence
    else:
        extraction = Extraction(
            document_id=identifier,
            route=ExtractionRoute.FAILED,
            fields=empty_fields(),
            page_count=page_count,
            source_label=label,
        )
        if blank:
            flags.append(
                Flag(
                    kind=FlagKind.MISSING_INPUT,
                    code="BLANK_PICTURE",
                    message=BLANK_PICTURE_MESSAGE,
                    source=label,
                )
            )
        else:
            flags.append(
                Flag(
                    kind=FlagKind.MISSING_INPUT,
                    code="NEEDS_MODEL_READ",
                    message=(
                        "This file is a scan or a photo that could not be read on this "
                        "machine. A person will read it."
                    ),
                    source=label,
                )
            )

    # What the rules left empty on a page they could read - what it is for, who
    # issued it, when - read from the same text by the local model and kept only
    # where the page prints it (src/extraction/model_read.py). Never on a page that
    # addresses its reader: that text is not shown to a model at all.
    if read_from and not injection_flags:
        extraction = model_read.complete(extraction, read_from, factor=read_factor)

    # A document that addresses its reader taints every value taken from it. A
    # pattern looking for "stipend" will read the number straight out of a line
    # telling the system what to set the stipend to - which is exactly what an
    # injected document is built to do. The values are kept and shown, but none of
    # them may be relied on until a person has confirmed them against the page.
    if injection_flags:
        extraction = quarantine(extraction, reason="the document addresses its reader")
    # The same holds for a picture whose own label says an AI tool drew it: the
    # name, the issuer and the date on it were drawn too, so each is shown for
    # checking against the issuer rather than used as read. Not so for a PDF whose
    # label belongs to a picture inside it and whose values came from its own text
    # layer: those words are the PDF's text, not something the picture shows.
    from_text_layer = extraction.route in (ExtractionRoute.TEXT_LAYER, ExtractionRoute.REGISTRY)
    picture_in_pdf = verdict.is_pdf and bool(marks) and all(mark.is_picture for mark in marks)
    if marks and not (picture_in_pdf and from_text_layer):
        extraction = quarantine(extraction, reason=AI_MADE_REASON)

    values = {item.name: item.value for item in extraction.fields}
    flags.extend(check_sanity_bounds(values, where=label))
    flags.extend(
        ai_mark_flags(
            marks,
            printed=values.get("end_date") or values.get("start_date"),
            where=label,
            inside_pdf=verdict.is_pdf,
            pdf_made_with=pdf_made_with(data) if picture_in_pdf else "",
            text_layer=from_text_layer,
        )
    )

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
    # What is kept is handed back for this file ever after. A reading made while
    # PDFium could not be asked - its helper not running, or stopped at the clock
    # on a machine that may only have been busy - says of a scan that nothing here
    # could read it, and would go on saying so once the helper was back. It is
    # given back and not kept, and the next reading of the file tries again. The
    # count is the whole server's, so a reading that lost nothing is now and then
    # not kept either; that costs one more reading and nothing else.
    if pdfium_guard.helper_counts()["unanswered"] == unanswered:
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


# Pages that name the person they are about. A bank statement or an ITR names an
# account holder, but "holder_name" is the certificate's holder, so a second OCR
# pass is never spent looking for it on those.
HOLDER_NAMED_TYPES: frozenset[DocumentType] = frozenset(
    {
        DocumentType.MOOC_CERTIFICATE,
        DocumentType.INTERNSHIP_COMPLETION,
        DocumentType.INTERNSHIP_OFFER_LETTER,
        DocumentType.NGO_CERTIFICATE,
        DocumentType.SCORE_CARD,
        DocumentType.ADMIT_CARD,
        DocumentType.APPLICATION_FORM,
        DocumentType.UNRECOGNISED,
    }
)


def _worth_a_deeper_read(extraction: Extraction) -> bool:
    """True when an OCR read of a page that names its holder found no name."""
    return (
        extraction.document_type in HOLDER_NAMED_TYPES
        and not extraction.value("holder_name")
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
                    f"The {field_label(item.name)} on this document was hard to read. "
                    f"{confirm}"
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
    # A course or completion certificate is also what Recognition of Prior Learning
    # asks for as evidence of learning held outside the University. Found on 26
    # September 2026: an Infosys certificate uploaded on an RPL claim was read
    # correctly and left the packet at "0 of 2 files".
    DocumentType.MOOC_CERTIFICATE: {"ACHIEVEMENT_CERTIFICATE", "PRIOR_LEARNING_EVIDENCE"},
    DocumentType.SCORE_CARD: {"SCORECARD"},
    DocumentType.INTERNSHIP_OFFER_LETTER: {"OFFER_LETTER"},
    DocumentType.INTERNSHIP_COMPLETION: {"ACHIEVEMENT_CERTIFICATE", "PRIOR_LEARNING_EVIDENCE"},
    DocumentType.BANK_STATEMENT: {"BANK_STATEMENT", "STIPEND_PROOF"},
    DocumentType.INCOME_TAX_RETURN: {"ITR"},
    DocumentType.NGO_CERTIFICATE: {"ORG_80G_CERTIFICATE"},
    DocumentType.UNDERTAKING: {"UNDERTAKING"},
    DocumentType.ADMIT_CARD: {"ADMIT_CARD"},
    # Proof of registering for an exam, which is what NPTEL's registration row asks
    # for, and the Attendance benefit's "registration proof for the activity" when
    # the activity is an exam - and not the admit card a Duty Leave packet asks for:
    # that row stays open until the admit card itself arrives.
    DocumentType.APPLICATION_FORM: {"EXAM_REGISTRATION_PROOF", "REGISTRATION_PROOF"},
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

# The types that answer no requirement, on purpose rather than by omission.
# UNRECOGNISED because nothing is known about the page. A payment receipt because
# no published list asks for one: it is read for the amount, which sets a
# certification's fee tier (src/research/receipt.py). Every other type needs an
# entry in the map above, and tests/test_api.py holds both halves of that.
ANSWERS_NO_REQUIREMENT: frozenset[DocumentType] = frozenset(
    {DocumentType.UNRECOGNISED, DocumentType.PAYMENT_RECEIPT}
)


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
