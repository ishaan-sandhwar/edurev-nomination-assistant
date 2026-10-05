"""Deep document intelligence and dossier extraction.

Extracts all personal, academic, examination, financial, security, and
generic key-value pairs from any document (admit cards, certificates, forms, transcripts).
"""

from __future__ import annotations

import itertools
import re
from typing import Any

from src.extraction.pipeline import GENERIC_CONFIDENCE, collapse_whitespace
from src.extraction.schema import REVIEW_CONFIDENCE_THRESHOLD

# Every pattern here runs on text a student uploaded, inside the request that
# uploaded it, so none may take more than linear time on it. Two shapes made them
# far worse: a long run of whitespace, which neighbouring `\s*` and `[:\-]?` can
# divide between themselves in every possible way (4,000 spaces held a request for
# 31 s), and an unbounded class that re-reads the rest of a line from every place a
# match could start. So the text is collapsed first - every whitespace run becomes
# one character - and every capture is bounded and kept to one line.
MAX_NAME_CHARS = 60
MAX_LINE_CHARS = 300
# How many degree abbreviations are tried before giving up; each costs one line.
MAX_DEGREE_CANDIDATES = 20

_EXAM_CONTEXT = re.compile(
    r"\b(GRADUATE\s+APTITUDE\s+TEST|GATE\s+\d{4}|ADMIT\s+CARD|HALL\s+TICKET"
    r"|EXAMINATION\s+FORM|CONFIRMATION\s+PAGE)\b",
    re.I,
)
_DEGREE = re.compile(
    r"\b(B\.\s?Tech\.?|B\.E\.?|M\.\s?Tech\.?|BCA|MCA|B\.Sc|M\.Sc|Ph\.?D)", re.I
)
_DEGREE_SUBJECT = re.compile(
    r"(Computer\s+Science[^\n]*|Information\s+Technology|[A-Za-z\s&]{4,35}\s+Engg\.?)", re.I
)


def _name_above(text: str, label: str) -> str:
    """The name printed on the line above a form's label, or "" when there is none.

    Found from the label, which is literal, rather than by a pattern that has to try
    every place a name could start - that one re-read the rest of the line from each
    of them. Only the line directly above counts: the old pattern could run back
    over earlier lines and prefix the name with a heading.
    """
    found = re.search(label, text, re.I)
    if not found:
        return ""
    line = text[text.rfind("\n", 0, found.start()) + 1 : found.start()]
    return re.split(r"[^A-Za-z .'-]", line)[-1].strip(" .'-")[:MAX_NAME_CHARS]


def _line_after(text: str, position: int) -> str:
    """The line that follows the one holding ``position``, cut to MAX_LINE_CHARS."""
    end_of_line = text.find("\n", position)
    if end_of_line < 0:
        return ""
    following = text[end_of_line + 1 : end_of_line + 1 + MAX_LINE_CHARS]
    return following.split("\n", 1)[0]


def extract_dossier(text: str) -> dict[str, Any]:
    """Parse complete structured data sections from text into a rich dossier dictionary."""
    if not text:
        return {}
    text = collapse_whitespace(text)
    has_exam_context = bool(_EXAM_CONTEXT.search(text))

    dossier: dict[str, Any] = {
        "identity": {},
        "academic": {},
        "examination": {},
        "payment": {},
        "security": {},
        "attributes": {},
    }

    # 1. Security & Cryptographic Tokens
    # Digital Fingerprint (MD5 / SHA hex hash)
    fp_match = re.search(r"Digital\s+Fingerprint\s*[:\-]?\s*([a-f0-9]{32,64})", text, re.I)
    if fp_match:
        dossier["security"]["digital_fingerprint"] = fp_match.group(1).strip()

    # e-Signature (cleanly extract name only)
    esig_match = re.search(
        rf"e-Signature\s*[:\-]?\s*([A-Za-z][A-Za-z .'-]{{0,{MAX_NAME_CHARS}}})", text, re.I
    )
    if esig_match:
        esig = re.split(r"\s*Digital\s+Fingerprint", esig_match.group(1), flags=re.I)[0]
        esig = esig.strip()
        if len(esig) >= 3:
            dossier["security"]["e_signature"] = esig

    # Scrutiny / Zone Code
    zone_match = re.search(r"Zone(?:/Scrutiny)?\s*Code\s*\n\s*([A-Za-z0-9]+)", text, re.I)
    if not zone_match and has_exam_context:
        # Unlabelled, a digit and two capitals is only a guess, and only on an exam
        # form is it a guess worth making: on a certificate it reads "3RD" or "1ST"
        # as a security token.
        zone_match = re.search(r"\b([0-9][A-Z]{2})\b", text)
    if zone_match:
        dossier["security"]["zone_code"] = zone_match.group(1).strip()

    # Enrollment ID / Barcode
    enroll_match = re.search(r"([A-Za-z0-9]{5,15})\s*\n\s*\(Enrollment\s+ID\)", text, re.I)
    if not enroll_match:
        enroll_match = re.search(r"Enrollment\s+ID\s*[:\-]?\s*([A-Za-z0-9]{5,15})", text, re.I)
    if enroll_match:
        dossier["security"]["enrollment_id"] = enroll_match.group(1).strip()

    # 2. Personal & Candidate Identity
    full_name = _name_above(text, r"\n\(Full\s+Name\s+of\s+the\s+Applicant\)")
    if not full_name:
        # "Candidate Name", with the word "Name" required and the name itself in
        # capitalised words on one line: "Candidate must carry this page" is not a
        # name, and neither is the sentence on the line after it.
        name_match = re.search(
            r"Candidate(?:'s)?\s+Name\s*[:\-]?\s*"
            r"((?-i:[A-Z])[A-Za-z.'\-]{0,20}(?: (?-i:[A-Z])[A-Za-z.'\-]{0,20}){0,4})",
            text,
            re.I,
        )
        full_name = name_match.group(1).strip() if name_match else ""
    if full_name:
        dossier["identity"]["full_name"] = full_name

    # DOB, Gender, Category
    dob_pat = (
        r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s+(Male|Female|Transgender|Other)\s+"
        r"([A-Za-z0-9_-]+)\s*\n\s*\(D\.O\.B\)"
    )
    dob_m = re.search(dob_pat, text, re.I)
    if dob_m:
        dossier["identity"]["dob"] = dob_m.group(1).strip()
        dossier["identity"]["gender"] = dob_m.group(2).strip()
        dossier["identity"]["category"] = dob_m.group(3).strip()
    else:
        dob_single = re.search(
            r"(?:DOB|Date\s+of\s+Birth)\s*[:\-]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})", text, re.I
        )
        if dob_single:
            dossier["identity"]["dob"] = dob_single.group(1).strip()
        gender_single = re.search(r"(?:Gender|Sex)\s*[:\-]?\s*(Male|Female|Other)", text, re.I)
        if gender_single:
            dossier["identity"]["gender"] = gender_single.group(1).strip()
        # A separator or a line break after the label, so "Category of award" is not
        # read as the category "of".
        cat_single = re.search(
            r"(?:Category)\s*(?:[:\-]|\n)\s*(GEN|OBC|SC|ST|EWS|[A-Za-z0-9_-]+)", text, re.I
        )
        if cat_single:
            dossier["identity"]["category"] = cat_single.group(1).strip()

    # Nationality & Parent Info
    parent_pat = (
        r"(Indian|Foreign)(?:\s+National)?\s+([0-9*+\-]{8,15})\s+"
        rf"([A-Za-z][A-Za-z .'-]{{0,{MAX_NAME_CHARS}}}?)\s*\n"
        r"\s*(?:National\s+)?\(Parent/Guardian"
    )
    parent_m = re.search(parent_pat, text, re.I)
    if parent_m:
        dossier["identity"]["nationality"] = f"{parent_m.group(1).strip()} National"
        dossier["identity"]["parent_mobile"] = parent_m.group(2).strip()
        dossier["identity"]["parent_name"] = re.sub(r"\s+", " ", parent_m.group(3).strip())

    # Candidate Mobile & Email
    mob_m = re.search(r"([0-9*+\-]{8,15})\s*\(Mobile\s+No\.?\)", text, re.I)
    if mob_m:
        dossier["identity"]["mobile"] = mob_m.group(1).strip()

    # Bounded like the standard's own limits (64 local, 253 domain): unbounded, a
    # long run of letters with no "@" was re-scanned from every character.
    email_m = re.search(
        r"([A-Za-z0-9*._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24})", text
    )
    if email_m:
        dossier["identity"]["email"] = email_m.group(1).strip()

    # Communication Address: the rest of the label's line and up to five lines
    # after it, ending where the next section (or the PIN code) begins.
    addr_label = re.search(r"Communication\s+Address", text, re.I)
    if addr_label:
        addr_lines = text[addr_label.end() :].split("\n", 6)[:6]
        addr_tail = "\n".join(addr_lines[1:])
        addr_stop = re.search(r"GATE\s+Exam|Qualification|Payment|\b\d{6}\b", addr_tail, re.I)
        if addr_stop:
            addr_raw = f"{addr_lines[0]}\n{addr_tail[: addr_stop.start()]}"
            addr_clean = re.sub(r"GATE\s+Exam.*", "", addr_raw, flags=re.I | re.DOTALL)
            addr_clean = re.sub(r"GATE\s+Paper\s+Code.*", "", addr_clean, flags=re.I | re.DOTALL)
            addr_clean = re.sub(r"\s+", " ", addr_clean).strip()
            if len(addr_clean) > 10:
                dossier["identity"]["address"] = addr_clean

    # 3. Academic Details: a degree abbreviation, and the branch on the line after it.
    for degree in itertools.islice(_DEGREE.finditer(text), MAX_DEGREE_CANDIDATES):
        subject = _DEGREE_SUBJECT.search(_line_after(text, degree.end()))
        if subject:
            dossier["academic"]["degree"] = f"{degree.group(1).strip()} {subject.group(1).strip()}"
            break

    grad_m = re.search(
        r"Graduated:\s*([A-Za-z]+);\s*Year\s+of\s+Graduation:\s*(\d{4})", text, re.I
    )
    if grad_m:
        dossier["academic"]["graduated_status"] = (
            f"{grad_m.group(1).strip()} (Expected: {grad_m.group(2).strip()})"
        )
        dossier["academic"]["graduation_year"] = grad_m.group(2).strip()

    univ_m = re.search(r"\b(LOVELY\s+PROFESSIONAL\s+UNIVERSITY)\b", text, re.I)
    if univ_m:
        pin_m = re.search(r"(Punjab\s+144411)", text)
        loc = f", {pin_m.group(1).strip()}" if pin_m else ""
        dossier["academic"]["institution"] = f"Lovely Professional University{loc}"

    # 4. Examination & Venues (Only parse if document contains exam markers)
    if has_exam_context:
        exam_pat = r"(GRADUATE\s+APTITUDE\s+TEST\s+IN\s+ENGINEERING\s+\d{4}|GATE\s+\d{4})"
        exam_title_m = re.search(exam_pat, text, re.I)
        if exam_title_m:
            dossier["examination"]["exam_title"] = exam_title_m.group(1).strip()

        org_inst = re.search(r"Organizing\s+Institute\s*[:\-]?\s*([^\n]+)", text, re.I)
        if org_inst:
            dossier["examination"]["organizing_institute"] = org_inst.group(1).strip()

        iit_m = re.search(r"\b(Indian\s+Institute\s+of\s+Technology\s+[A-Za-z]+)\b", text, re.I)
        if iit_m:
            dossier["examination"]["zonal_office"] = f"GATE Office, {iit_m.group(1).strip()}"

        # Paper Code & Subject. The code follows its label closely; the scan is
        # bounded so a label with no code after it does not read to the end.
        code_m = re.search(
            r"GATE\s+Paper\s+Code.{0,200}?\b([A-Z]{2})\b", text, re.I | re.DOTALL
        )
        code_str = code_m.group(1).strip() if code_m else ""
        # The subject stays on its own line; with `\s` in the class it ran on into
        # the next one and read "... Information Technology Exam C".
        subj_m = re.search(
            r"(?:Paper\s+(?:Name|Subject)?|Appearing\s+Paper)[:\s]{1,4}([A-Za-z &]{4,50})",
            text,
            re.I,
        )
        subj_str = re.sub(r"\s+", " ", subj_m.group(1).strip()) if subj_m else ""

        if subj_str and code_str:
            dossier["examination"]["paper"] = f"{subj_str} ({code_str})"
        elif subj_str:
            dossier["examination"]["paper"] = subj_str
        elif code_str:
            dossier["examination"]["paper"] = code_str

        # Exam Cities (Choices 1 to 6)
        cities = re.findall(r"Exam\s+City\s*(\d)\s*:\s*([^\n]+)", text, re.I)
        if cities:
            dossier["examination"]["exam_cities"] = [f"City {c[0]}: {c[1].strip()}" for c in cities]

    # 5. Financial & Payment Details
    pay_pat = (
        r"\b(Unified\s+Payments|Net\s+Banking|Credit\s+Card|Debit\s+Card|UPI)\s+"
        r"([0-9A-Za-z]{1,40})\s+([0-9/A-Za-z, :]{1,60}?)\s+([0-9.]{1,15})\s+"
        r"([A-Za-z\s]{4,30}?)(?:\n|$)"
    )
    pay_row = re.search(pay_pat, text, re.I)
    if pay_row:
        dossier["payment"]["payment_mode"] = pay_row.group(1).strip()
        dossier["payment"]["transaction_ref"] = pay_row.group(2).strip()
        dossier["payment"]["transaction_date"] = pay_row.group(3).strip()
        dossier["payment"]["fee_amount"] = f"₹{pay_row.group(4).strip()}"
        dossier["payment"]["payment_for"] = pay_row.group(5).strip()
    else:
        ref_single = re.search(
            r"Transaction\s+Ref(?:\.\s*No)?\s*[:\-]?\s*([0-9A-Za-z]{6,20})", text, re.I
        )
        if ref_single:
            dossier["payment"]["transaction_ref"] = ref_single.group(1).strip()
        # Digits with their grouping: "Rs 12,500" was read as "₹12".
        amt_single = re.search(
            r"(?:Amount|Fee|Paid)\s*[:\-]?\s*(?:₹|INR|Rs\.?)?\s*([0-9][0-9,]*(?:\.[0-9]{2})?)",
            text,
            re.I,
        )
        if amt_single:
            dossier["payment"]["fee_amount"] = f"₹{amt_single.group(1).strip().rstrip(',')}"

    # 6. Generic Attribute extraction
    for line in text.splitlines():
        line = line.strip()
        if (
            not line
            or len(line) > 120
            or line.startswith("http")
            or "disclaimer" in line.lower()
            or "confirm that" in line.lower()
        ):
            continue
        pair = re.match(r"^([A-Za-z0-9\s/()_-]{3,30})\s*[:=]\s*([^\n]{2,80})$", line)
        if pair:
            key = pair.group(1).strip().lower().replace(" ", "_").replace("/", "_")
            val = pair.group(2).strip()
            if key not in ("http", "https") and len(val) >= 2:
                dossier["attributes"][key] = val

    return dossier


# What each dossier value is called on the page, where its key does not read as
# words by itself. Anything not listed is its key in sentence case: "Exam cities".
DOSSIER_LABELS: dict[str, str] = {
    "dob": "Date of birth",
    "full_name": "Name",
    "parent_name": "Parent's name",
    "parent_mobile": "Parent's mobile",
    "graduated_status": "Status",
    "graduation_year": "Year",
    "organizing_institute": "Held by",
    "exam_title": "Exam",
    "exam_cities": "Exam cities chosen",
    "payment_mode": "Paid by",
    "transaction_ref": "Payment reference",
    "transaction_date": "Payment date",
    "fee_amount": "Fee paid",
    "payment_for": "Paid for",
    "digital_fingerprint": "Security code (printed, not checked)",
    "e_signature": "e-Signature",
    "enrollment_id": "Enrolment number",
    "zone_code": "Zone",
}


def dossier_to_fields(dossier: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert deep dossier dictionary into flat displayable ExtractedField rows for the UI."""
    rows: list[dict[str, Any]] = []

    category_map = {
        "identity": "About the person",
        "academic": "Studies",
        "examination": "Exam",
        "payment": "Fee paid",
        "security": "Printed codes",
    }

    for cat_key, cat_label in category_map.items():
        cat_data = dossier.get(cat_key, {})
        for name, value in cat_data.items():
            if not value:
                continue
            display_val = "\n".join(value) if isinstance(value, list) else str(value)
            # A dossier value is a pattern read off the page, the same kind of signal
            # as Stage A's generic patterns, so it carries the same confidence and the
            # same review rule. It used to say 0.95 - above a known-layout read - and
            # a number the reading cannot back is a label saying more than was done.
            rows.append({
                "name": name,
                "label": DOSSIER_LABELS.get(name, name.replace("_", " ").capitalize()),
                "category": cat_label,
                "value": display_val,
                "confidence": GENERIC_CONFIDENCE,
                "evidence": "read by a form pattern, not a known layout",
                "needs_review": GENERIC_CONFIDENCE < REVIEW_CONFIDENCE_THRESHOLD,
            })

    return rows
