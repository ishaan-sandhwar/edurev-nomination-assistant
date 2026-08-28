"""Generating labelled pages to train and measure the document-type classifier.

The institutional packets have not arrived (docs/data_gaps.md §4, item 3: "30-50
redacted sample document packets"), so the pages here are generated. Two design
decisions follow from that, and both are about not fooling ourselves.

**Templates are a group, and the split respects it.** Every page carries the
`template_id` it was rendered from. A random split would put paraphrases of the
same template in train and in test, and the classifier would score near-perfectly
by memorising template tokens. `split_by_template` holds out whole templates
instead, so the test set is phrasings the model has never seen. Both splits are
reported, and the gap between them is the honest measure of how much of the score
is memorisation. A single inflated number would have been easy and worthless.

**Noise is the failure that was actually observed.** The 25 August entry in
`experiments.md` records OCR returning `NPTEL26C S41S334900123` for a roll number:
every character correct, one invented space. `add_ocr_noise` reproduces that class
of damage - character confusions between glyphs that look alike, spaces inserted
inside tokens and dropped between them - rather than random character replacement,
which is not what OCR does. The classifier is then measured across a noise sweep,
because the page it sees in production came through OCR and the number that
matters is the one at the noise level the scans actually carry.

No real document is embedded here. Names, organisations and identifiers are
invented, and none of the identifier formats resolves to a real record - which is
also why nothing in this module may be used to *verify* anything (design rules §2,
rule 2). It exists to teach a classifier what a page looks like, and for nothing
else.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from src.extraction.schema import DocumentType

logger = logging.getLogger(__name__)

# Every document type the classifier decides between. UNRECOGNISED is a real class
# and not an error path: a merged packet carries cover sheets, fee receipts and
# syllabus pages, and a classifier with no way to say "none of these" will assign
# them to whichever certificate they resemble most.
CLASSES: tuple[DocumentType, ...] = (
    DocumentType.MOOC_CERTIFICATE,
    DocumentType.SCORE_CARD,
    DocumentType.INTERNSHIP_OFFER_LETTER,
    DocumentType.INTERNSHIP_COMPLETION,
    DocumentType.BANK_STATEMENT,
    DocumentType.INCOME_TAX_RETURN,
    DocumentType.NGO_CERTIFICATE,
    DocumentType.UNDERTAKING,
    DocumentType.ADMIT_CARD,
    DocumentType.PUBLICATION,
    DocumentType.PATENT,
    DocumentType.GEOTAGGED_PHOTO,
    DocumentType.UNRECOGNISED,
)

# Glyph pairs OCR actually confuses, in both directions. Random character
# replacement would be easier and would train the model against damage it will
# never see.
CONFUSIONS: dict[str, tuple[str, ...]] = {
    "0": ("O", "D"),
    "O": ("0", "Q"),
    "1": ("l", "I"),
    "l": ("1", "I"),
    "I": ("1", "l"),
    "5": ("S",),
    "S": ("5",),
    "8": ("B",),
    "B": ("8",),
    "6": ("G",),
    "G": ("6",),
    "2": ("Z",),
    "Z": ("2",),
    "rn": ("m",),
    "m": ("rn",),
    "cl": ("d",),
}

# --------------------------------------------------------------------------
# Slot vocabularies. Invented, and deliberately not resolvable to any record.
# --------------------------------------------------------------------------

NAMES = (
    "Aarav Menon", "Ishita Rao", "Kabir Sethi", "Meera Nair", "Rohan Bakshi",
    "Ananya Iyer", "Vivaan Chandra", "Tara Bhatia", "Devansh Kohli", "Nikita Prasad",
    "Arjun Vaidya", "Saanvi Rathore", "Yash Deshpande", "Riya Malhotra", "Aditya Grewal",
)

MOOC_PLATFORMS = (
    "NPTEL", "SWAYAM", "Coursera", "edX", "Udemy", "Great Learning", "Simplilearn",
)

MOOC_ISSUERS = (
    "Indian Institute of Technology Madras",
    "Indian Institute of Technology Kharagpur",
    "Indian Institute of Science Bangalore",
    "Amazon Web Services Training and Certification",
    "Microsoft Learn",
    "Cisco Networking Academy",
    "Oracle University",
    "Google Cloud Skills Boost",
)

COURSE_TITLES = (
    "Machine Learning", "Deep Learning", "Data Structures and Algorithms",
    "Cloud Practitioner Essentials", "Database Management Systems",
    "Computer Networks", "Programming in Java", "Introduction to Internet of Things",
    "Artificial Intelligence: Search Methods", "Python for Data Science",
    "Operating Systems", "Cyber Security Essentials", "Generative AI Fundamentals",
)

COMPANIES = (
    "Nexora Systems Private Limited", "Bluecrest Analytics", "Vertex Softworks",
    "Halcyon Data Labs", "Meridian Tech Solutions", "Auralis Informatics",
    "Kestrel Digital Services", "Northwind Cloud Private Limited",
)

BANKS = (
    "State Bank of India", "Punjab National Bank", "HDFC Bank", "ICICI Bank",
    "Axis Bank", "Bank of Baroda", "Kotak Mahindra Bank",
)

NGOS = (
    "Aasha Jyoti Foundation", "Sankalp Seva Trust", "Prayaas Welfare Society",
    "Umeed Charitable Trust", "Nav Disha Foundation",
)

JOURNALS = (
    "International Journal of Computer Applications",
    "Journal of Machine Learning Research",
    "IEEE Access",
    "Springer Lecture Notes in Computer Science",
    "Elsevier Procedia Computer Science",
)

PAPER_TITLES = (
    "A Lightweight Transformer for Edge Inference",
    "Comparative Study of Ensemble Methods for Imbalanced Data",
    "Graph Neural Networks for Traffic Flow Prediction",
    "Federated Learning under Non-IID Client Distributions",
    "Retrieval Augmented Question Answering for Low Resource Languages",
)

EXAMS = (
    "Graduate Aptitude Test in Engineering", "National Eligibility Test",
    "Smart India Hackathon Grand Finale", "ACM ICPC Regionals",
    "Google Kick Start Round C",
)

CITIES = (
    "Jalandhar", "Ludhiana", "Bengaluru", "Pune", "Hyderabad", "Noida", "Chennai",
    "Phagwara", "Mohali", "Gurugram",
)

ROLES = (
    "Software Development Intern", "Data Science Intern", "Machine Learning Intern",
    "Backend Engineering Intern", "Cloud Support Intern", "Research Intern",
)

# Filler pages that belong to no evidence class. These are what UNRECOGNISED is
# for, and getting them wrong is how a fee receipt becomes a stipend proof.
FILLER_SUBJECTS = (
    "Semester Fee Receipt", "Course Syllabus - Unit Plan", "Hostel Allotment Slip",
    "Library Clearance", "Bonafide Certificate Request", "Cover Page",
    "Attendance Summary Sheet", "Time Table - Even Term",
)


@dataclass(frozen=True)
class LabelledPage:
    """One generated page of an evidence packet, and what it is.

    `template_id` is the group key for the leakage-free split, and is carried on
    every page rather than reconstructed later so a split can never be done by
    accident on the wrong key.
    """

    text: str
    document_type: DocumentType
    template_id: str
    noise_rate: float = 0.0

    @property
    def label(self) -> str:
        """The class name, as scikit-learn wants it."""
        return self.document_type.value


@dataclass
class PageDataset:
    """A generated set of pages, with the split helpers that keep it honest."""

    pages: list[LabelledPage] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.pages)

    @property
    def texts(self) -> list[str]:
        """Page text, in order."""
        return [page.text for page in self.pages]

    @property
    def labels(self) -> list[str]:
        """Class name per page, in order."""
        return [page.label for page in self.pages]

    @property
    def groups(self) -> list[str]:
        """Template id per page, for a group-aware split."""
        return [page.template_id for page in self.pages]

    def class_counts(self) -> dict[str, int]:
        """How many pages of each class, for the balance check before training."""
        counts: dict[str, int] = {}
        for page in self.pages:
            counts[page.label] = counts.get(page.label, 0) + 1
        return dict(sorted(counts.items()))

    def template_counts(self) -> dict[str, int]:
        """How many distinct templates per class. Below two, nothing can be held out."""
        seen: dict[str, set[str]] = {}
        for page in self.pages:
            seen.setdefault(page.label, set()).add(page.template_id)
        return {label: len(items) for label, items in sorted(seen.items())}

    def describe(self) -> str:
        """A short report of shape and balance, printed before any training starts."""
        counts = self.class_counts()
        templates = self.template_counts()
        width = max(len(name) for name in counts) if counts else 0
        lines = [
            f"{len(self.pages)} pages, {len(counts)} classes, "
            f"{len(set(self.groups))} templates",
        ]
        for name, count in counts.items():
            lines.append(f"  {name:<{width}}  {count:>4} pages  {templates[name]:>2} templates")
        return "\n".join(lines)


# --------------------------------------------------------------------------
# Templates
#
# Each entry is (template_id, lines). Slots are filled by `_fill`. The ids are
# stable strings because they are the group key of the held-out split - renaming
# one silently changes which pages the model was tested on.
# --------------------------------------------------------------------------

Template = tuple[str, tuple[str, ...]]

TEMPLATES: dict[DocumentType, tuple[Template, ...]] = {
    DocumentType.MOOC_CERTIFICATE: (
        ("mooc.nptel", (
            "{platform} Online Certification",
            "{issuer}",
            "This certificate is awarded to",
            "{name}",
            "for successfully completing the course",
            "{course}",
            "with a consolidated score of {score}%",
            "Roll No: {roll}",
            "{months} week course, {date}",
        )),
        ("mooc.coursera", (
            "COURSE CERTIFICATE",
            "{date}",
            "{name}",
            "has successfully completed the online, non-credit course",
            "{course}",
            "authorized by {issuer} and offered through Coursera",
            "Verify at coursera.org/verify/{code}",
        )),
        ("mooc.aws", (
            "{issuer}",
            "Certificate of Completion",
            "This is to certify that {name} has completed the digital training",
            "{course}",
            "Completion date: {date}",
            "Validation number {code}",
        )),
        ("mooc.oracle", (
            "Oracle Certified Foundations Associate",
            "{name}",
            "has met all requirements for the certification",
            "{course}",
            "Date of completion {date}",
            "Certificate number {code}",
        )),
        ("mooc.plain", (
            "CERTIFICATE OF COMPLETION",
            "Presented to {name}",
            "In recognition of the successful completion of {course}",
            "Issued by {issuer} on {date}",
            "Credential ID {code}",
        )),
        ("mooc.swayam", (
            "SWAYAM - {platform}",
            "Certificate of Successful Completion",
            "Awarded to {name}",
            "Course: {course}",
            "Credit: {credits}   Duration: {months} weeks",
            "Proctored examination held on {date}",
        )),
        ("mooc.microsoft", (
            "{issuer} Certification",
            "{name}",
            "Has successfully demonstrated the skills measured by the exam",
            "{course}",
            "Date achieved {date}",
            "Certification number: {code}",
        )),
        ("mooc.udemy", (
            "Certificate of completion",
            "{course}",
            "Instructor led online course",
            "{name}",
            "Date {date}    Length {hours} total hours",
            "Certificate no: {code}",
        )),
    ),
    DocumentType.SCORE_CARD: (
        ("score.nptel", (
            "{platform} Online Certification - Consolidated Score Card",
            "Course: {course}",
            "Name: {name}    Roll No: {roll}",
            "Assignment score: {sub1}/25",
            "Proctored exam score: {sub2}/75",
            "Consolidated score: {score}/100",
            "Result: Pass with {grade}",
        )),
        ("score.statement", (
            "STATEMENT OF MARKS",
            "{issuer}",
            "Candidate {name}",
            "Registration {roll}",
            "Subject: {course}",
            "Marks obtained {sub1} out of 100",
            "Percentage {score}    Division: First",
        )),
        ("score.grade", (
            "Grade Report",
            "Student: {name}",
            "Programme: Bachelor of Technology",
            "Course code {ccode} - {course}",
            "Credits {credits}    Grade {grade}    Grade points {points}",
            "Cumulative grade point average {cgpa}",
        )),
        ("score.transcript", (
            "ACADEMIC TRANSCRIPT - CONSOLIDATED",
            "Name of the student {name}",
            "Registration number {roll}",
            "Term: {term}",
            "Total credits earned {credits}",
            "CGPA {cgpa} on a 10 point scale",
        )),
        ("score.exam", (
            "Result cum Score Card",
            "{exam}",
            "Candidate name {name}",
            "Roll number {roll}",
            "Total score {sub1}    Qualifying score {sub2}",
            "All India Rank {rank}",
        )),
        ("score.detail", (
            "Detailed Marks Certificate",
            "Issued by {issuer}",
            "{name} bearing enrolment {roll}",
            "Paper: {course}",
            "Internal {sub1}  External {sub2}  Total {score}",
        )),
    ),
    DocumentType.INTERNSHIP_OFFER_LETTER: (
        ("offer.formal", (
            "{org}",
            "{city}",
            "Date: {date}",
            "Dear {name},",
            "We are pleased to offer you the position of {role} with {org}.",
            "Your internship will commence on {date2} for a duration of {months} months.",
            "You will receive a monthly stipend of Rs. {amount}/-",
            "Please sign and return a copy of this letter to confirm acceptance.",
            "Yours sincerely, Head - Talent Acquisition",
        )),
        ("offer.email", (
            "Subject: Internship Offer - {role}",
            "Dear {name},",
            "Congratulations. Following your interview we would like to extend an offer",
            "for the {role} internship at {org}, based at our {city} office.",
            "Start date: {date2}",
            "Duration: {months} months",
            "Stipend: INR {amount} per month",
            "Kindly confirm your acceptance by {date}.",
        )),
        ("offer.letterhead", (
            "OFFER OF INTERNSHIP",
            "Ref: {org}/HR/{year}/{seq}",
            "To, {name}",
            "This has reference to your application for an internship with us.",
            "We are happy to inform you that you have been selected as {role}.",
            "Period of engagement: {months} months from {date2}",
            "Consolidated stipend payable: Rs {amount} per month",
            "This offer is subject to satisfactory verification of your documents.",
        )),
        ("offer.startup", (
            "{org}",
            "Internship Offer Letter",
            "Hi {name},",
            "Welcome aboard. You are joining us as a {role}.",
            "Mode: Work from home    Reporting from {date2}",
            "Tenure {months} months, stipend Rs {amount} monthly",
            "We are excited to have you on the team.",
        )),
        ("offer.appointment", (
            "LETTER OF APPOINTMENT (INTERNSHIP)",
            "{org}, {city}",
            "Name of the intern: {name}",
            "Designation offered: {role}",
            "Commencement {date2}    Completion {date}",
            "Monthly remuneration Rs. {amount}",
            "Terms and conditions of engagement are attached as Annexure A.",
        )),
        ("offer.stipendletter", (
            "Ref no {org}/INT/{seq}",
            "Sub: Confirmation of internship and stipend",
            "Dear {name},",
            "With reference to your selection, this letter confirms your engagement",
            "as {role} for {months} months.",
            "A stipend of Rupees {amount} only will be credited monthly.",
        )),
    ),
    DocumentType.INTERNSHIP_COMPLETION: (
        ("completion.formal", (
            "{org}",
            "TO WHOMSOEVER IT MAY CONCERN",
            "This is to certify that {name} has successfully completed an internship",
            "with {org} as a {role}.",
            "The internship was carried out from {date2} to {date}, a period of {months} months.",
            "During the tenure the conduct was found to be satisfactory.",
            "We wish {name} success in future endeavours.",
        )),
        ("completion.experience", (
            "EXPERIENCE CERTIFICATE",
            "{org}, {city}",
            "This certifies that {name} was engaged with our organisation",
            "in the capacity of {role} for the period {date2} to {date}.",
            "The intern was involved in project work and daily deliverables.",
            "Issued on request of the candidate.",
        )),
        ("completion.relieving", (
            "Internship Completion cum Relieving Letter",
            "Ref {org}/HR/REL/{seq}",
            "Mr/Ms {name} has served as {role} from {date2} until {date}.",
            "All dues have been settled and no company property is outstanding.",
            "We hereby relieve the intern with effect from {date}.",
        )),
        ("completion.certificate", (
            "CERTIFICATE OF INTERNSHIP",
            "Awarded to {name}",
            "For the successful completion of {months} months of internship",
            "in the domain of {domain} at {org}.",
            "Date of issue {date}",
            "Certificate ID {code}",
        )),
        ("completion.short", (
            "{org}",
            "This is to certify that {name} completed the summer internship programme",
            "from {date2} to {date} under the guidance of the engineering team.",
            "Performance rating: Excellent",
        )),
        ("completion.projectbased", (
            "Internship Completion Certificate",
            "Intern: {name}",
            "Organisation: {org}",
            "Project undertaken: {domain} module development",
            "Duration {months} months ending {date}",
            "Mentor sign-off obtained.",
        )),
    ),
    DocumentType.BANK_STATEMENT: (
        ("bank.tabular", (
            "{bank}",
            "Statement of Account",
            "Account Holder: {name}",
            "Account Number: XXXXXXXX{last4}    IFSC: {ifsc}",
            "Statement period {date2} to {date}",
            "Date        Narration                        Debit    Credit    Balance",
            "{date2}    NEFT CR {org} STIPEND              -      {amount}   {balance}",
            "{date}     UPI DR SWIGGY                    {small}     -       {balance2}",
            "Closing balance {balance2}",
        )),
        ("bank.passbook", (
            "PASSBOOK ENTRIES",
            "{bank} - {city} Branch",
            "Customer name {name}",
            "A/C No {last4}xxxx    Type: Savings",
            "Txn date {date2}  Particulars: SALARY/STIPEND CREDIT {org}",
            "Amount credited Rs {amount}",
            "Available balance Rs {balance}",
        )),
        ("bank.mini", (
            "MINI STATEMENT",
            "{bank}",
            "A/c XXXX{last4}",
            "{date2}  CR  {amount}  IMPS-{org}",
            "{date}   DR  {small}   ATM WDL",
            "Balance {balance2}",
            "This is a computer generated statement and does not require signature.",
        )),
        ("bank.summary", (
            "Account Statement Summary",
            "{bank}    Branch: {city}",
            "Name {name}",
            "Total credits during period Rs {amount}",
            "Total debits during period Rs {small}",
            "Opening balance {balance}  Closing balance {balance2}",
        )),
        ("bank.upi", (
            "Transaction Statement",
            "{bank} UPI",
            "Payer {org}    Payee {name}",
            "UTR {utr}",
            "Amount Rs {amount}    Status SUCCESS",
            "Date and time {date} 14:22:07",
        )),
    ),
    DocumentType.INCOME_TAX_RETURN: (
        ("itr.v", (
            "INDIAN INCOME TAX RETURN ACKNOWLEDGEMENT",
            "Assessment Year {ay}",
            "Name {name}    PAN {pan}",
            "Form Number ITR-{itrno}",
            "Gross total income {amount}",
            "Total tax and interest payable {small}",
            "e-Filing Acknowledgement Number {ackno}",
            "Date of filing {date}",
        )),
        ("itr.computation", (
            "Computation of Total Income",
            "Assessee {name}    PAN {pan}    Status: Individual",
            "Assessment Year {ay}    Previous Year {py}",
            "Income from business or profession {amount}",
            "Gross Total Income {amount}",
            "Deductions under Chapter VI-A {small}",
            "Total income rounded off {balance}",
        )),
        ("itr.ack", (
            "Income Tax Department",
            "Acknowledgement Number {ackno}",
            "PAN {pan}    Assessment Year {ay}",
            "Return filed under section 139(1)",
            "Verified electronically on {date}",
            "Taxable income as per return {amount}",
        )),
        ("itr.16", (
            "FORM NO. 16",
            "Certificate under section 203 of the Income-tax Act, 1961",
            "Name and address of the employee {name}",
            "PAN of the deductee {pan}",
            "Assessment Year {ay}",
            "Amount paid or credited {amount}",
            "Tax deducted at source {small}",
        )),
        ("itr.challan", (
            "CHALLAN Deposit of Income Tax",
            "PAN {pan}    Name {name}",
            "Assessment Year {ay}",
            "Type of payment: Self Assessment Tax (300)",
            "Amount in Rs {small}",
            "BSR code {utr}   Challan serial {seq}",
        )),
    ),
    DocumentType.NGO_CERTIFICATE: (
        ("ngo.service", (
            "{ngo}",
            "Registered under the Societies Registration Act, Regn. No. {reg}",
            "CERTIFICATE OF COMMUNITY SERVICE",
            "This is to certify that {name} volunteered with {ngo}",
            "from {date2} to {date}, contributing {hours} hours of service",
            "towards {cause}.",
            "Secretary, {ngo}",
        )),
        ("ngo.80g", (
            "{ngo}",
            "Registered under section 80G of the Income Tax Act",
            "Registration number {reg}",
            "This certifies the voluntary service rendered by {name}",
            "in our {cause} programme during {date}.",
            "Total engagement: {hours} hours across {months} months",
        )),
        ("ngo.appreciation", (
            "CERTIFICATE OF APPRECIATION",
            "Presented by {ngo} to",
            "{name}",
            "in grateful recognition of dedicated voluntary service in",
            "{cause}",
            "Dated {date}    Reg. {reg}",
        )),
        ("ngo.internship", (
            "{ngo} - Social Internship Certificate",
            "Volunteer: {name}",
            "Period {date2} to {date}",
            "Field of work: {cause}",
            "Number of beneficiaries reached: {rank}",
            "Non-governmental organisation registration {reg}",
        )),
        ("ngo.trust", (
            "{ngo} (A Public Charitable Trust)",
            "Trust Registration No {reg}",
            "To whomsoever it may concern",
            "{name} has worked as a volunteer on our {cause} initiative",
            "for {hours} hours during the period ending {date}.",
        )),
    ),
    DocumentType.UNDERTAKING: (
        ("undertaking.declare", (
            "UNDERTAKING",
            "I, {name}, bearing registration number {roll}, do hereby declare",
            "that the information furnished by me in this nomination is true",
            "and correct to the best of my knowledge and belief.",
            "I understand that any discrepancy found may lead to cancellation.",
            "Signature of the student",
            "Date {date}    Place {city}",
        )),
        ("undertaking.selfattest", (
            "SELF DECLARATION CUM UNDERTAKING",
            "I hereby declare that the documents submitted along with this form",
            "are genuine and have been self attested by me.",
            "Name {name}    Registration {roll}",
            "I further undertake to produce the originals for verification as",
            "and when required by the committee.",
            "Date {date}",
        )),
        ("undertaking.nodup", (
            "UNDERTAKING BY THE STUDENT",
            "I, {name}, undertake that the achievement submitted has not been",
            "claimed by me under any other category or in any previous term.",
            "I am aware that the decision of the committee shall be final.",
            "Signature    Date {date}",
        )),
        ("undertaking.parent", (
            "DECLARATION",
            "This is to declare that my ward {name}, registration {roll},",
            "has my consent to participate in the programme.",
            "I hereby declare that the particulars given above are correct.",
            "Signature of parent or guardian    Date {date}",
        )),
        ("undertaking.form", (
            "ANNEXURE - UNDERTAKING FORM",
            "To be filled in by the applicant in his or her own handwriting",
            "I {name} son or daughter of ................. do hereby solemnly",
            "affirm and declare as under.",
            "1. That the enclosed certificates are true copies of the originals.",
            "2. That I shall abide by the rules notified from time to time.",
            "Deponent    {date}",
        )),
    ),
    DocumentType.ADMIT_CARD: (
        ("admit.exam", (
            "ADMIT CARD",
            "{exam}",
            "Candidate Name {name}",
            "Roll Number {roll}    Registration {seq}",
            "Examination Centre: {city} Centre {rank}",
            "Date of examination {date}    Reporting time 08:30 hrs",
            "Candidates must carry a valid photo identity proof.",
        )),
        ("admit.hall", (
            "HALL TICKET",
            "{issuer}",
            "{exam}",
            "Name of candidate {name}",
            "Application number {ackno}",
            "Test date {date}    Shift: Forenoon",
            "Instructions to candidates are printed overleaf.",
        )),
        ("admit.event", (
            "PARTICIPANT ENTRY PASS",
            "{exam}",
            "Participant {name}",
            "Team ID {code}",
            "Venue {city}    Date {date}",
            "This pass must be produced at the registration desk.",
        )),
        ("admit.online", (
            "e-Admit Card - Computer Based Test",
            "{exam}",
            "Candidate {name}    Roll {roll}",
            "Reporting time 07:30    Gate closes 08:30",
            "Centre code {seq}, {city}",
            "Download date {date}",
        )),
        ("admit.university", (
            "EXAMINATION ADMIT CARD",
            "{issuer}",
            "Student name {name}",
            "Registration number {roll}    Term {term}",
            "Permitted to appear in the end term examination commencing {date}",
            "Controller of Examinations",
        )),
    ),
    DocumentType.PUBLICATION: (
        ("pub.journal", (
            "{journal}",
            "Volume {vol}, Issue {issue}, {year}",
            "{paper}",
            "{name}, Department of Computer Science and Engineering",
            "DOI: 10.{doi}/ijca.{year}.{seq}",
            "Received {date2}    Accepted {date}    Published online {date}",
            "Abstract - This paper presents an approach to the problem of",
        )),
        ("pub.acceptance", (
            "Notification of Acceptance",
            "Dear {name},",
            "We are pleased to inform you that your manuscript titled",
            "{paper}",
            "has been accepted for publication in {journal}.",
            "Manuscript ID {code}. Camera ready copy due {date}.",
        )),
        ("pub.conference", (
            "Certificate of Presentation",
            "This is to certify that {name} has presented the paper",
            "{paper}",
            "at the International Conference organised by {issuer} on {date}.",
            "Paper ID {code}",
        )),
        ("pub.scopus", (
            "Indexing Confirmation",
            "Title: {paper}",
            "Author(s): {name}",
            "Source: {journal}, Vol {vol}({issue}), {year}",
            "Indexed in Scopus. EID 2-s2.0-{doi}",
            "Citations to date {rank}",
        )),
        ("pub.preprint", (
            "arXiv:{year}.{seq}v1 [cs.LG]",
            "{paper}",
            "{name}",
            "Submitted on {date}",
            "Abstract: We study the setting in which",
        )),
    ),
    DocumentType.PATENT: (
        ("patent.published", (
            "THE PATENT OFFICE, GOVERNMENT OF INDIA",
            "Patent Application Publication",
            "Application No. {appno} A",
            "Title of the invention: {invention}",
            "Applicant: {name}",
            "Date of filing {date2}    Publication date {date}",
            "International classification G06N 3/08",
        )),
        ("patent.filing", (
            "FORM 1 - APPLICATION FOR GRANT OF PATENT",
            "The Patents Act, 1970",
            "Applicant name {name}",
            "Title {invention}",
            "Application number {appno}",
            "Filing date {date}    Field of invention: Artificial Intelligence",
        )),
        ("patent.grant", (
            "CERTIFICATE OF GRANT OF PATENT",
            "Patent No. {appno}",
            "It is hereby certified that a patent has been granted to",
            "{name}",
            "for the invention titled {invention}",
            "Date of grant {date}. The patent is in force for twenty years.",
        )),
        ("patent.design", (
            "DESIGN REGISTRATION CERTIFICATE",
            "Design number {appno}",
            "Proprietor {name}",
            "Article: {invention}",
            "Date of registration {date}",
            "Registered under the Designs Act, 2000",
        )),
        ("patent.status", (
            "Application Status Report",
            "Application Number {appno}",
            "Applicant {name}",
            "Title of invention {invention}",
            "Current status: Published under section 11A",
            "Publication U/S 11A date {date}",
        )),
    ),
    DocumentType.GEOTAGGED_PHOTO: (
        ("geo.mapcamera", (
            "GPS Map Camera",
            "{city}, Punjab, India",
            "Latitude {lat}  Longitude {lon}",
            "Altitude {alt} m",
            "{date} 10:{minute}:{second} AM GMT +05:30",
            "Note: {cause} drive",
        )),
        ("geo.timestamp", (
            "{city}, India",
            "Lat {lat}, Long {lon}",
            "{date} {hourpart}:{minute}",
            "Captured with GPS enabled camera",
        )),
        ("geo.overlay", (
            "GPS CAMERA",
            "Address: Ward {rank}, {city}, Punjab {pincode}, India",
            "Lat {lat}   Long {lon}",
            "Date {date}   Time {hourpart}:{minute}:{second}",
            "Compass heading {alt} deg",
        )),
        ("geo.field", (
            "Field visit photograph",
            "Location {city} ({lat}, {lon})",
            "Timestamp {date} {hourpart}:{minute} IST",
            "Activity {cause}",
            "Geo tagged image, unedited",
        )),
        ("geo.altimeter", (
            "Lat: {lat}",
            "Long: {lon}",
            "Alt: {alt}m",
            "{city} {pincode}",
            "{date}",
        )),
    ),
    DocumentType.UNRECOGNISED: (
        ("other.receipt", (
            "{issuer}",
            "FEE RECEIPT",
            "Receipt No {seq}    Date {date}",
            "Received from {name}, registration {roll}",
            "Towards term fee for {term}",
            "Amount Rs {amount}    Mode: Online",
        )),
        ("other.syllabus", (
            "Course Handout",
            "{ccode} - {course}",
            "Credits {credits}    Contact hours {hours} per week",
            "Unit I: Foundations and terminology",
            "Unit II: Core algorithms and analysis",
            "Text book: Standard reference, latest edition",
        )),
        ("other.cover", (
            "{subject}",
            "Submitted by {name}",
            "Registration number {roll}",
            "Programme: Bachelor of Technology",
            "Session {year}",
        )),
        ("other.timetable", (
            "TIME TABLE - {term}",
            "Student {name}    Group {rank}",
            "Monday    09:00 {ccode}    11:00 {ccode2}",
            "Tuesday   10:00 {ccode2}   14:00 Laboratory",
            "Room numbers are subject to change without notice.",
        )),
        ("other.clearance", (
            "{subject}",
            "This is to record that {name} bearing {roll} has no outstanding",
            "dues against the library as on {date}.",
            "Issued for administrative purposes only.",
        )),
        ("other.attendance", (
            "Attendance Summary",
            "Student {name}    Registration {roll}",
            "Term {term}",
            "Course {ccode}   Delivered {hours}   Attended {sub1}   Percentage {score}",
            "Attendance is computed as on {date}.",
        )),
    ),
}


def _slot_values(rng: random.Random) -> dict[str, Any]:
    """One consistent set of slot values for a single generated page.

    Built once per page so the same name does not change halfway down a
    certificate, which is exactly the inconsistency the cross-document tier looks
    for and would be a poor thing to teach the classifier as normal.
    """
    year = rng.randint(2023, 2026)
    day, month = rng.randint(1, 28), rng.randint(1, 12)
    day2, month2 = rng.randint(1, 28), rng.randint(1, 12)
    amount = rng.choice([5000, 7500, 10000, 12000, 15000, 25000, 40000, 60000])
    balance = amount + rng.randint(1000, 80000)
    return {
        "name": rng.choice(NAMES),
        "platform": rng.choice(MOOC_PLATFORMS),
        "issuer": rng.choice(MOOC_ISSUERS),
        "course": rng.choice(COURSE_TITLES),
        "org": rng.choice(COMPANIES),
        "bank": rng.choice(BANKS),
        "ngo": rng.choice(NGOS),
        "journal": rng.choice(JOURNALS),
        "paper": rng.choice(PAPER_TITLES),
        "exam": rng.choice(EXAMS),
        "city": rng.choice(CITIES),
        "role": rng.choice(ROLES),
        "subject": rng.choice(FILLER_SUBJECTS),
        "domain": rng.choice(["machine learning", "web development", "data engineering",
                              "cloud infrastructure", "quality assurance"]),
        "cause": rng.choice(["literacy", "blood donation", "tree plantation",
                             "elderly care", "digital literacy", "swachhta"]),
        "invention": rng.choice([
            "A System and Method for Adaptive Traffic Signal Control",
            "Method for Low Power Edge Inference on Embedded Devices",
            "An Apparatus for Automated Soil Nutrient Estimation",
            "System for Secure Document Verification Using Distributed Ledger",
        ]),
        "date": f"{day:02d}/{month:02d}/{year}",
        "date2": f"{day2:02d}/{month2:02d}/{year}",
        "year": year,
        "py": f"{year - 1}-{str(year)[2:]}",
        "ay": f"{year}-{str(year + 1)[2:]}",
        "term": f"Term {rng.randint(1, 8)}",
        "months": rng.randint(1, 12),
        "hours": rng.randint(20, 240),
        "credits": rng.randint(1, 6),
        "score": rng.randint(40, 99),
        "sub1": rng.randint(10, 100),
        "sub2": rng.randint(10, 100),
        "points": rng.randint(4, 10),
        "cgpa": f"{rng.uniform(5.5, 9.9):.2f}",
        "grade": rng.choice(["A", "A+", "B", "B+", "O", "Elite", "Elite + Gold"]),
        "rank": rng.randint(1, 4000),
        "roll": f"{rng.choice(['NPTEL', 'LPU', 'REG'])}{rng.randint(10, 99)}"
                f"CS{rng.randint(1000000, 9999999)}",
        "code": f"{rng.randint(100000, 999999)}-{rng.randint(1000, 9999)}",
        "seq": f"{rng.randint(1000, 99999)}",
        "reg": f"{rng.choice(['S', 'TR', 'REG'])}/{rng.randint(1000, 9999)}/"
               f"{rng.randint(2005, 2022)}",
        "amount": f"{amount:,}",
        "small": f"{rng.randint(200, 4000):,}",
        "balance": f"{balance:,}",
        "balance2": f"{balance - rng.randint(100, 3000):,}",
        "last4": f"{rng.randint(1000, 9999)}",
        "ifsc": f"{rng.choice(['SBIN', 'HDFC', 'ICIC', 'PUNB'])}0{rng.randint(100000, 999999)}",
        "utr": f"{rng.randint(100000000000, 999999999999)}",
        "pan": f"{''.join(rng.choices('ABCDEFGHJKLMNPQRSTUVWXYZ', k=5))}"
               f"{rng.randint(1000, 9999)}{rng.choice('ABCDEFGHJKLMNPQRSTUVWXYZ')}",
        "ackno": f"{rng.randint(100000000000000, 999999999999999)}",
        "itrno": rng.choice([1, 2, 3, 4]),
        "appno": f"{rng.randint(100000, 999999)}/{rng.choice(['DEL', 'MUM', 'CHE', 'KOL'])}/{year}",
        "vol": rng.randint(1, 40),
        "issue": rng.randint(1, 12),
        "doi": f"{rng.randint(1000, 9999)}",
        "ccode": f"CSE{rng.randint(100, 499)}",
        "ccode2": f"MTH{rng.randint(100, 399)}",
        "lat": f"{rng.uniform(8.0, 34.0):.6f}",
        "lon": f"{rng.uniform(68.0, 92.0):.6f}",
        "alt": rng.randint(180, 900),
        "minute": f"{rng.randint(0, 59):02d}",
        "second": f"{rng.randint(0, 59):02d}",
        "hourpart": f"{rng.randint(6, 20):02d}",
        "pincode": rng.randint(110001, 799999),
    }


def _render(lines: Sequence[str], rng: random.Random) -> str:
    """Render a template into one page of text.

    Two variations are applied so the classifier does not learn line count as a
    feature: a random subset of lines may be dropped from the middle of a long
    template, and the page may be joined with single or double newlines the way a
    text layer and an OCR pass differ.
    """
    values = _slot_values(rng)
    rendered = []
    for line in lines:
        try:
            rendered.append(line.format(**values))
        except KeyError as error:
            # A missing slot is a template bug, and one that would otherwise show
            # up as a mysteriously bad class. Fail loudly at generation time.
            raise KeyError(f"template slot {error} has no value in _slot_values") from error

    # Drop at most one middle line from templates long enough to spare it.
    if len(rendered) > 6 and rng.random() < 0.3:
        index = rng.randrange(2, len(rendered) - 1)
        rendered.pop(index)

    separator = "\n" if rng.random() < 0.8 else "\n\n"
    return separator.join(rendered)


def add_ocr_noise(text: str, rate: float, rng: random.Random) -> str:
    """Damage text the way an OCR pass does, at the given per-character rate.

    Three kinds of damage, all observed rather than invented:

    * **Glyph confusion** - a character is replaced by one it looks like. This is
      what turns a certificate number into a different certificate number.
    * **Inserted space** - a space appears inside a token. This is the failure
      recorded on 25 August, where a correct roll number became unlookupable
      because of one space, and it is the reason `src/verification/` declines a
      lookup on a damaged identifier instead of guessing.
    * **Dropped space** - two tokens run together.

    `rate` is per character, so 0.02 is roughly one damaged character in fifty.
    Rates above ~0.2 produce text no OCR would return; the sweep stops there.
    """
    if rate <= 0:
        return text

    out: list[str] = []
    for char in text:
        roll = rng.random()
        if roll < rate * 0.55 and char in CONFUSIONS:
            out.append(rng.choice(CONFUSIONS[char]))
        elif roll < rate * 0.8 and char != "\n":
            # An inserted space, which is the damage that breaks identifiers.
            out.append(char)
            out.append(" ")
        elif roll < rate and char == " ":
            continue  # dropped space, running two tokens together
        else:
            out.append(char)
    return "".join(out)


def generate_dataset(
    samples_per_class: int = 240,
    seed: int = 42,
    noise_rate: float = 0.0,
    classes: Sequence[DocumentType] = CLASSES,
) -> PageDataset:
    """Generate a balanced, labelled set of pages.

    Balanced by construction rather than by resampling afterwards: the class
    balance of a real packet is unknown until the packets arrive, and inventing an
    imbalance would be inventing a fact about the scheme. When the real
    distribution is known this is where it goes, and the change is one argument.
    """
    rng = random.Random(seed)
    pages: list[LabelledPage] = []

    for document_type in classes:
        templates = TEMPLATES.get(document_type)
        if not templates:
            logger.warning("No templates for %s; it will be absent from the dataset.",
                           document_type.value)
            continue
        for index in range(samples_per_class):
            template_id, lines = templates[index % len(templates)]
            text = _render(lines, rng)
            if noise_rate > 0:
                text = add_ocr_noise(text, noise_rate, rng)
            pages.append(
                LabelledPage(
                    text=text,
                    document_type=document_type,
                    template_id=template_id,
                    noise_rate=noise_rate,
                )
            )

    rng.shuffle(pages)
    return PageDataset(pages=pages)


def split_by_template(
    dataset: PageDataset,
    held_out_per_class: int = 2,
    seed: int = 42,
) -> tuple[PageDataset, PageDataset]:
    """Split so that no template appears in both halves.

    This is the split that matters. A random split lets the model see the same
    wording in training and in test, and the score it produces measures memory
    rather than generalisation. Here whole templates are held out per class, so
    the test set is phrasings the model has never read.

    Raises when a class has too few templates to hold any out, because silently
    returning an empty test set for that class would show up as a suspiciously
    good macro average.
    """
    rng = random.Random(seed)
    by_class: dict[str, list[str]] = {}
    for page in dataset.pages:
        templates = by_class.setdefault(page.label, [])
        if page.template_id not in templates:
            templates.append(page.template_id)

    held: set[str] = set()
    for label, templates in by_class.items():
        if len(templates) <= held_out_per_class:
            raise ValueError(
                f"class {label} has {len(templates)} template(s); at least "
                f"{held_out_per_class + 1} are needed to hold {held_out_per_class} out"
            )
        held.update(rng.sample(sorted(templates), held_out_per_class))

    train = PageDataset([page for page in dataset.pages if page.template_id not in held])
    test = PageDataset([page for page in dataset.pages if page.template_id in held])
    return train, test


__all__ = [
    "CLASSES",
    "CONFUSIONS",
    "TEMPLATES",
    "LabelledPage",
    "PageDataset",
    "add_ocr_noise",
    "generate_dataset",
    "split_by_template",
]
