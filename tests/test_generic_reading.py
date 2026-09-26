"""The generic reader's first-match order, and its running time.

Stage A reads an unfamiliar layout with lists of patterns tried in order, and the
first pattern that matches answers for the field. So order is behaviour: a broad
pattern placed ahead of a precise one answers for every page it happens to match.
Each case below is a page a broad-first order misread on 2026-09-21, and what the
page actually says. The type table works the same way, one level up.

The last class is the other half of the same review: the patterns run on text a
student uploaded, inside the request, so none may be slower than linear in it.
"""

from __future__ import annotations

import time

from src.extraction.pipeline import classify, collapse_whitespace, read_generic
from src.extraction.schema import DocumentType
from src.models.doctype.infer import ROUTE_KEYWORD, TypeDecision

# Typing is decided elsewhere; these tests are about the field patterns alone.
UNTYPED = TypeDecision(DocumentType.UNRECOGNISED, ROUTE_KEYWORD, 0.0)
# Far above what a linear read of these inputs takes (milliseconds), and below what
# the broad-first patterns took on them (seconds).
LINEAR_BUDGET_S = 1.0

OFFER_LETTER = (
    "Acme Technologies Pvt Ltd\n"
    "Registration Number: U72900KA2019PTC123456\n"
    "To: Ishaan Sandhwar, B.Tech CSE, Lovely Professional University\n"
    "We are pleased to offer you the position of Backend Intern at Acme Technologies.\n"
    "Stipend: Rs 15,000 per month\n"
    "Certificate ID: ACME-2025-00917"
)


def read(text: str) -> dict[str, str]:
    """Field name to value, as the generic reader reads the text."""
    return {name: value for name, (value, _, _) in read_generic(text, UNTYPED).items()}


class TestWhatAPageIs:
    def test_a_gate_score_card_is_a_score_card(self) -> None:
        text = (
            "GATE 2025 Scorecard\nGraduate Aptitude Test in Engineering\n"
            "Name of Candidate: ISHAAN SANDHWAR\nGATE Score: 612\nAll India Rank: 2100"
        )
        assert classify(text) is DocumentType.SCORE_CARD

    def test_a_gate_application_form_is_an_application_form(self) -> None:
        text = "GATE 2025 Application Form Confirmation Page Graduate Aptitude Test in Engineering"
        assert classify(text) is DocumentType.APPLICATION_FORM

    def test_an_admit_card_that_mentions_the_application_form_is_an_admit_card(self) -> None:
        # What the page calls itself first decides, not a word in its instructions.
        text = (
            "GATE 2027 Admit Card\nName of Candidate: A. Mehta\nExamination Centre: Jalandhar\n"
            "Bring a printout of your application form and a photo ID."
        )
        assert classify(text) is DocumentType.ADMIT_CARD

    def test_an_application_form_that_mentions_the_admit_card_is_a_form(self) -> None:
        text = (
            "GATE 2027 Application Form\nExam City 1: Jalandhar\n2000.0 Application Fee\n"
            "The admit card will be available for download in January."
        )
        assert classify(text) is DocumentType.APPLICATION_FORM

    def test_a_plain_admit_card_is_still_one(self) -> None:
        assert (
            classify("ADMIT CARD\nRoll Number 2210\nReporting time 08:30")
            is DocumentType.ADMIT_CARD
        )

    def test_gate_inside_another_word_is_not_an_exam(self) -> None:
        # "gate 20" is a substring of "delegate 2025" and of "aggregate 20".
        assert classify("Delegate 2025\nNational Youth Conference") is DocumentType.UNRECOGNISED
        assert classify("Aggregate 20 credits earned") is DocumentType.UNRECOGNISED

    def test_an_internship_completion_certificate_is_one(self) -> None:
        text = (
            "This is to certify that Ishaan Sandhwar has successfully completed his "
            "internship at Acme Labs Pvt Ltd from 01 Jun 2025 to 31 Jul 2025."
        )
        assert classify(text) is DocumentType.INTERNSHIP_COMPLETION

    def test_an_80g_certificate_is_an_ngo_certificate(self) -> None:
        text = (
            "This is to certify that Ishaan volunteered with Helping Hands Foundation, "
            "registered under section 80G."
        )
        assert classify(text) is DocumentType.NGO_CERTIFICATE

    def test_a_course_certificate_is_still_a_course_certificate(self) -> None:
        text = (
            "Certificate of Completion\nThis is to certify that Ishaan Sandhwar has "
            "successfully completed Python for Data Science."
        )
        assert classify(text) is DocumentType.MOOC_CERTIFICATE


class TestTheFirstMatchIsThePreciseOne:
    def test_the_students_own_university_is_not_the_issuer(self) -> None:
        assert read(OFFER_LETTER)["organization"].startswith("Acme Technologies")

    def test_lpu_is_still_read_when_nothing_else_names_an_issuer(self) -> None:
        text = "Certificate of Participation\nLovely Professional University\nTech Fest 2026"
        assert read(text)["organization"] == "Lovely Professional University"

    def test_a_certificate_id_wins_over_a_company_registration_number(self) -> None:
        assert read(OFFER_LETTER)["verification_id"] == "ACME-2025-00917"

    def test_an_organisations_registration_number_is_not_a_credential(self) -> None:
        # Printed alike on every volunteer's certificate, it would match each
        # student's claim to every other student's in the claim ledger.
        text = (
            "Helping Hands Foundation\nRegistration No: 4471902\n"
            "This is to certify that Aarav Mehta volunteered."
        )
        assert "verification_id" not in read(text)

    def test_a_forms_own_numbers_are_still_read(self) -> None:
        form = "GATE 2026 Application Form\nG2612345678\n(Enrollment ID)"
        assert read(form)["verification_id"] == "G2612345678"
        assert read("Roll No: NPTEL26CS41S0001")["verification_id"] == "NPTEL26CS41S0001"

    def test_a_fee_the_student_paid_is_not_a_stipend(self) -> None:
        form = "GATE 2026 Application Form\n2000.0 Application Fee"
        assert "stipend_amount_inr" not in read(form)

    def test_a_statement_amount_column_is_not_a_stipend(self) -> None:
        text = "Account Statement\nDate Narration Amount\n01-06-2025 UPI/ZOMATO 349.00"
        assert "stipend_amount_inr" not in read(text)

    def test_a_stipend_is_still_a_stipend(self) -> None:
        assert read(OFFER_LETTER)["stipend_amount_inr"] == "15,000"

    def test_the_signatory_is_not_the_holder(self) -> None:
        text = (
            "This is to certify that Ishaan Sandhwar has completed the Cyber Security "
            "Workshop.\ne-Signature: Rajesh Kumar\nDirector, Training Cell"
        )
        assert read(text)["holder_name"] == "Ishaan Sandhwar"

    def test_a_signed_forms_name_stops_at_its_line(self) -> None:
        on_next_line = "e-Signature: ISHAAN SANDHWAR\nDigital Fingerprint: 9f86d081"
        on_same_line = "e-Signature : ISHAAN SANDHWAR Digital Fingerprint: 9f86d081"
        assert read(on_next_line)["holder_name"] == "ISHAAN SANDHWAR"
        assert read(on_same_line)["holder_name"] == "ISHAAN SANDHWAR"


class TestATitleIsNotALabel:
    """Found on 23 Sep: an LPU CoLab certificate's course title read as "Duration"."""

    def test_a_field_label_is_not_a_title(self) -> None:
        text = "Certificate of Completion\nCourse Duration: 40 hours\nIssued to Asha Verma"
        assert "role" not in read(text)

    def test_the_title_further_down_is_still_found(self) -> None:
        text = (
            "Course Duration: 40 hours\n"
            "This is to certify that Asha Verma has completed the course Python Basics\n"
        )
        assert read(text)["role"] == "Python Basics"

    def test_a_labelled_title_reads_its_value(self) -> None:
        assert read("Course Name: Python Programming\n")["role"] == "Python Programming"
        assert read("Program Title: Data Analytics\n")["role"] == "Data Analytics"

    def test_labels_and_titles_apart(self) -> None:
        from src.extraction.schema import reads_as_a_label

        for label in ("Duration", "Duration 40 Hours", "Start Date", "Certificate No", "", "2024"):
            assert reads_as_a_label(label), label
        for title in (
            "End-to-End Machine Learning",
            "Python Programming",
            "Certificate in Data Science",
            "Programming Using C++",
        ):
            assert not reads_as_a_label(title), title


class TestWhatATitleIsWrittenIn:
    """Found on 26 Sep: "Programming Using C++" was read, drafted and described as
    "Programming Using C" - the title's characters held no "+"."""

    def test_a_title_keeps_its_marks(self) -> None:
        springboard = (
            "The certificate is awarded to\nAsha Verma\nfor successfully completing the course\n"
            "Programming Using C++\non August 28, 2025\n"
        )
        assert read(springboard)["role"] == "Programming Using C++"
        assert read("Course Name: C# Fundamentals\n")["role"] == "C# Fundamentals"
        assert read("Course: Node.js and Express\n")["role"] == "Node.js and Express"
        assert read("Training: AI & ML Bootcamp\n")["role"] == "AI & ML Bootcamp"
        subtitled = read("Course Name: Python: From Zero to Hero\n")["role"]
        assert subtitled == "Python: From Zero to Hero"

    def test_a_role_keeps_them_too(self) -> None:
        role = read("You worked with us as a C++ Developer Intern\n")["role"]
        assert role == "C++ Developer Intern"

    def test_the_end_of_a_sentence_is_not_the_title(self) -> None:
        assert read("Course: Python Basics. Awarded to Asha Verma\n")["role"] == "Python Basics"
        assert read("Course: Data Structures - \n")["role"] == "Data Structures"


class TestGlyphsAFontDrewAsOne:
    def test_an_unmapped_ligature_is_written_out(self) -> None:
        from src.extraction.pipeline import mend_glyphs

        assert mend_glyphs("The certi\x00cate is awarded to") == "The certificate is awarded to"
        assert mend_glyphs("Head O\x00ce, work\x00ow") == "Head Office, workflow"
        assert mend_glyphs("ﬁrst and ﬂow") == "first and flow"
        assert mend_glyphs("a \x00 b") == "a  b"

    def test_a_mended_page_reads_its_phrases(self) -> None:
        text = "The certi\x00cate is awarded to\nAsha Verma\nfor completing"
        from src.extraction.pipeline import mend_glyphs

        assert read(mend_glyphs(text))["holder_name"] == "Asha Verma"


class TestACertificatesOwnDate:
    MOOC = TypeDecision(DocumentType.MOOC_CERTIFICATE, ROUTE_KEYWORD, 0.9)
    OFFER = TypeDecision(DocumentType.INTERNSHIP_OFFER_LETTER, ROUTE_KEYWORD, 0.9)

    def dated(self, text: str, decision: TypeDecision) -> str | None:
        found = read_generic(text, decision).get("end_date")
        return found[0] if found else None

    def test_month_first_after_completing(self) -> None:
        text = "for successfully completing the course\nProgramming Using C++\non August 28, 2025\n"
        assert self.dated(text, self.MOOC) == "August 28, 2025"

    def test_issued_on_with_a_weekday(self) -> None:
        text = "Awarded to Asha Verma\nIssued on: Thursday, August 28, 2025\n"
        assert self.dated(text, self.MOOC) == "August 28, 2025"

    def test_ordinals_and_commas_are_tidied_for_the_parser(self) -> None:
        from src.extraction.pipeline import tidy_date
        from src.extraction.security import parse_date

        assert tidy_date("28th August, 2025") == "28 August 2025"
        assert tidy_date("Aug. 28, 2025") == "Aug 28, 2025"
        for printed in ("August 28, 2025", "28 August 2025", "Aug 28 2025", "Sep 1, 2025"):
            assert parse_date(tidy_date(printed)) is not None, printed

    def test_an_offer_letters_issue_date_is_not_when_the_work_ends(self) -> None:
        text = "Offer of internship\nIssued on: 2 June 2025\nWe are pleased to offer you\n"
        assert self.dated(text, self.OFFER) is None

    def test_a_to_date_is_still_the_end(self) -> None:
        text = "Internship from 1 June 2025 to 31 July 2025. Completed on 5 August 2025."
        assert self.dated(text, self.MOOC) == "31 July 2025"


class TestLinearTime:
    def test_whitespace_collapses_to_one_character_per_run(self) -> None:
        assert collapse_whitespace("a  \t b\r\n\n   c\n") == "a b\nc\n"

    def test_a_long_run_of_whitespace_reads_in_linear_time(self) -> None:
        for text in ("Abcdef" + " " * 20_000 + "(x", "ABCDE12345" + "\n" * 20_000 + "(x"):
            started = time.perf_counter()
            read(text)
            assert time.perf_counter() - started < LINEAR_BUDGET_S

    def test_many_completed_lines_read_in_linear_time(self) -> None:
        mooc = TypeDecision(DocumentType.MOOC_CERTIFICATE, ROUTE_KEYWORD, 0.9)
        text = ("completed the course on and on\n" * 5_000) + "C++" * 2_000
        started = time.perf_counter()
        read_generic(text, mooc)
        assert time.perf_counter() - started < LINEAR_BUDGET_S
