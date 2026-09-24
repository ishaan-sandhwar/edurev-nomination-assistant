"""The dossier reader: what it reads off an exam form, and what it must not invent.

``src/extraction/dossier.py`` reads the long tail of a form - date of birth, parent,
address, paper, payment - for display beside the page. Two properties are held
here. It still reads the GATE confirmation page it was written for, field for
field; and on a page that is not that form it reads nothing rather than something,
because every value it returns is shown to a reviewer. The timing class holds the
fix for patterns that took minutes on a line of spaces.
"""

from __future__ import annotations

import time

import pytest

from src.extraction.dossier import extract_dossier

# The layout of a GATE application confirmation page, with its values made up.
GATE_FORM = """GATE 2026 Application Form - Confirmation Page
Graduate Aptitude Test in Engineering 2026
Organizing Institute: Indian Institute of Technology Guwahati
G2612345678
(Enrollment ID)
ISHAAN SANDHWAR
(Full Name of the Applicant)
14/03/2004 Male GEN
(D.O.B)
Indian National 98******12 RAJESH KUMAR
(Parent/Guardian Name)
98******34 (Mobile No.)
Communication Address House 12, Model Town
Phagwara, Kapurthala
Punjab 144411
B.Tech
Computer Science and Engineering
GATE Paper Code
CS
Appearing Paper: Computer Science and Information Technology
Exam City 1: Jalandhar
Zone/Scrutiny Code
6KG
Unified Payments 412345678901 14/08/2026 10:22 2000.0 Application Fee
e-Signature: ISHAAN SANDHWAR
Digital Fingerprint: 9f86d081884c7d659a2feaa0c55ad015
"""

# A certificate that is none of that, carrying every word the old patterns caught.
CERTIFICATE = """Certificate of Completion
Candidate must carry this page.
This is to certify that Ishaan Sandhwar completed 3RD module of Python.
Category of award: Merit"""

LINEAR_BUDGET_S = 1.0


class TestTheGateConfirmationPage:
    @pytest.mark.parametrize(
        ("section", "key", "expected"),
        [
            ("identity", "full_name", "ISHAAN SANDHWAR"),
            ("identity", "dob", "14/03/2004"),
            ("identity", "gender", "Male"),
            ("identity", "parent_name", "RAJESH KUMAR"),
            ("identity", "address", "House 12, Model Town Phagwara, Kapurthala Punjab"),
            ("academic", "degree", "B.Tech Computer Science and Engineering"),
            ("examination", "exam_title", "GATE 2026"),
            ("examination", "paper", "Computer Science and Information Technology (CS)"),
            ("security", "zone_code", "6KG"),
            ("security", "enrollment_id", "G2612345678"),
            ("security", "e_signature", "ISHAAN SANDHWAR"),
            ("payment", "transaction_ref", "412345678901"),
            ("payment", "payment_for", "Application Fee"),
        ],
    )
    def test_it_reads(self, section: str, key: str, expected: str) -> None:
        assert extract_dossier(GATE_FORM)[section][key] == expected

    def test_only_the_line_above_the_label_is_the_name(self) -> None:
        text = (
            "Graduate Aptitude Test in Engineering\nISHAAN SANDHWAR\n"
            "(Full Name of the Applicant)"
        )
        assert extract_dossier(text)["identity"]["full_name"] == "ISHAAN SANDHWAR"


class TestAnAmountKeepsItsGrouping:
    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            ("Amount Paid: Rs 12,500", "₹12,500"),
            ("Fee: INR 1,800.00, paid online", "₹1,800.00"),
            ("Paid 425", "₹425"),
        ],
    )
    def test_the_whole_amount_is_read(self, line: str, expected: str) -> None:
        """ "Rs 12,500" was read as "12" beside a receipt reading Rs 12,500."""
        assert extract_dossier(line)["payment"]["fee_amount"] == expected


class TestNothingIsInventedOffAnotherPage:
    def test_a_certificate_yields_no_identity_and_no_token(self) -> None:
        dossier = extract_dossier(CERTIFICATE)
        # Not "must carry this page...", not the category "of", not "3RD".
        assert dossier["identity"] == {}
        assert dossier["security"] == {}


class TestLinearTime:
    @pytest.mark.parametrize(
        "text",
        [
            "Abcde" + " " * 20_000 + "x",
            "Indian" + " " * 20_000 + "x",
            "e-Signature" + " " * 20_000 + "1",
            "Digital Fingerprint" + " " * 20_000 + "x",
            "Amount" + " " * 20_000 + "x",
            "Communication Address" + " " * 20_000 + "x",
            "a " * 10_000,
            "a" * 20_000,
            "upi a " * 3_400,
            "GATE Paper Code " * 1_250,
            ("Abc" + " " * 50) * 400,
        ],
        ids=[
            "spaces",
            "indian-spaces",
            "esig-spaces",
            "fingerprint-spaces",
            "amount-spaces",
            "address-spaces",
            "words",
            "one-token",
            "upi-repeated",
            "paper-code-repeated",
            "spaced-capitals",
        ],
    )
    def test_adversarial_text_reads_in_linear_time(self, text: str) -> None:
        started = time.perf_counter()
        extract_dossier(text)
        assert time.perf_counter() - started < LINEAR_BUDGET_S


class TestTheRowsSayWhatWasDone:
    """A dossier value is a pattern read, and its row says no more than that."""

    def test_rows_carry_the_generic_pattern_confidence(self) -> None:
        from src.extraction.dossier import dossier_to_fields
        from src.extraction.pipeline import GENERIC_CONFIDENCE

        rows = dossier_to_fields(extract_dossier(GATE_FORM))
        assert rows, "the GATE page should yield dossier rows"
        assert {row["confidence"] for row in rows} == {GENERIC_CONFIDENCE}
        assert all(row["evidence"] == "read by a form pattern, not a known layout" for row in rows)
        assert all("ryptograph" not in row["category"] for row in rows)
