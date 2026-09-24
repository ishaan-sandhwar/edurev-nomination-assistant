"""A payment receipt: typed apart from the measured baseline, read for the amount
paid, and set as a certificate's fee only where nothing else knows one.

A receipt proves a payment and nothing else, so these tests also hold it out of
everything that treats a document as a credential: the issuer lookups, discovery,
the badge-link offer, the claim drafter and routing by subject.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.portal import _accepts_badge_link
from src.committee.draft import ClaimDraft, Reading, facts, template
from src.extraction.pipeline import (
    ANSWERS_NO_REQUIREMENT,
    DOCUMENT_TYPE_TO_CHECKLIST_CODES,
    classify,
    classify_page,
    is_payment_receipt,
)
from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.models.doctype.baseline import KeywordBaseline
from src.research.engine import research
from src.research.receipt import NOTE, amount_paid
from src.research.schema import FactSource, Fee
from src.routing.assign import RoutingInput
from src.schemas import Category
from src.verification.schema import VerificationTier
from src.verification.verify import verify_extraction
from tests.pdf_builder import make_pdf

USD_TO_INR = 88.0

RECEIPT_LINES = [
    "Northwind Academy",
    "Payment Receipt",
    "Order Number: NWA-778812",
    "Exam voucher: Advanced Widget Engineering",
    "Subtotal: Rs 10,593",
    "GST (18%): Rs 1,907",
    "Amount Paid: Rs 12,500",
]
RECEIPT_TEXT = "\n".join(RECEIPT_LINES)

# A certificate no catalogue entry knows, so nothing but a receipt can say its fee.
CERTIFICATE_LINES = [
    "Northwind Academy",
    "Certificate of Completion",
    "This is to certify that Test Student",
    "has successfully completed Advanced Widget Engineering",
    "Credential ID: NWA-2026-0001",
]


def reading(document_type: DocumentType, **fields: str) -> Extraction:
    """One extraction of the given type carrying the given fields."""
    found = {name: (value, 0.95, "test") for name, value in fields.items()}
    return Extraction(
        document_id=f"{document_type.value}-test",
        route=ExtractionRoute.REGISTRY,
        document_type=document_type,
        fields=merge_fields(empty_fields(), found),
    )


def find(document: Extraction, text: str = "", **kwargs):
    """Research one document with no lookup and no learned rows."""
    kwargs.setdefault("learned", lambda key: None)
    kwargs.setdefault("begin", lambda request: False)
    return research(document, text, **kwargs)


def fact(finding, label: str):
    """One fact off a finding, or None."""
    return next((item for item in finding.facts if item.label == label), None)


def paid(amount: float, currency: str = "INR") -> Fee:
    """A fee as a receipt sets it."""
    return amount_paid(f"Amount paid: {currency} {amount}", USD_TO_INR) or pytest.fail("unread")


class TestAmountPaid:
    """What a receipt says was paid, read off its own page."""

    def test_the_total_decides_over_the_lines_above_it(self) -> None:
        fee = amount_paid(RECEIPT_TEXT, USD_TO_INR)
        assert fee is not None
        assert (fee.amount, fee.currency, fee.inr) == (12500, "INR", 12500)
        assert fee.note == NOTE
        assert fee.source is FactSource.DOCUMENT

    def test_the_last_total_wins(self) -> None:
        """A receipt lists items first and totals them last; "Subtotal" is not the total."""
        fee = amount_paid("Subtotal Rs 4,237\nTax Rs 763\nTotal Rs 5,000", USD_TO_INR)
        assert fee is not None and fee.amount == 5000

    def test_an_amount_in_the_row_below_its_label(self) -> None:
        fee = amount_paid("Order receipt\nAmount Paid\nRs 5,000\nThank you", USD_TO_INR)
        assert fee is not None and fee.amount == 5000

    def test_dollars_are_converted_at_the_catalogue_rate(self) -> None:
        fee = amount_paid("Order receipt\nTotal: $150.00", USD_TO_INR)
        assert fee is not None
        assert (fee.amount, fee.currency, fee.inr) == (150, "USD", 13200)

    @pytest.mark.parametrize(
        ("line", "amount"),
        [
            ("Amount paid: INR5000", 5000),
            ("Amount paid: Rs.  5,000/-", 5000),
            ("Amount paid: ₹12,829.50", 12829.5),
            ("Total paid: 1,25,000 INR", 125000),
            ("Grand total 5000 rupees", 5000),
        ],
    )
    def test_the_ways_an_amount_is_printed(self, line: str, amount: float) -> None:
        fee = amount_paid(line, USD_TO_INR)
        assert fee is not None and fee.amount == amount

    def test_one_amount_printed_twice_is_what_was_paid(self) -> None:
        fee = amount_paid("Fee receipt\nExam fee Rs 1,000\nReceived Rs 1,000", USD_TO_INR)
        assert fee is not None and fee.amount == 1000

    def test_several_amounts_and_no_total_settle_nothing(self) -> None:
        """A guess among them would set a tier on a number nobody paid."""
        assert amount_paid("Fee receipt\nCourse Rs 4,000\nExam Rs 1,000", USD_TO_INR) is None

    @pytest.mark.parametrize("text", ["", "Payment receipt\nOrder 1234", "Amount paid: Rs 0"])
    def test_nothing_to_read_is_none(self, text: str) -> None:
        assert amount_paid(text, USD_TO_INR) is None


class TestTyping:
    """A receipt is typed after the keyword table, never inside it."""

    def test_a_page_calling_itself_a_receipt_is_one(self) -> None:
        assert is_payment_receipt(RECEIPT_TEXT)
        assert classify_page(RECEIPT_TEXT).document_type is DocumentType.PAYMENT_RECEIPT

    def test_the_measured_baseline_is_unchanged(self) -> None:
        """The model card's numbers describe this table; a receipt marker would move them."""
        assert classify(RECEIPT_TEXT) is DocumentType.UNRECOGNISED
        baseline = KeywordBaseline()
        assert DocumentType.PAYMENT_RECEIPT.value not in baseline.covered_classes
        assert DocumentType.PAYMENT_RECEIPT.value not in baseline.unreachable_classes

    @pytest.mark.parametrize(
        ("text", "kept"),
        [
            (
                "Certificate of Completion\nhas successfully completed Widgets\n"
                "Order receipt no 55",
                DocumentType.MOOC_CERTIFICATE,
            ),
            (
                "GATE 2027 Application Form\nApplication fee: Rs 1,800\nPayment receipt",
                DocumentType.APPLICATION_FORM,
            ),
            (
                "Statement of Account\nPayment receipt ref 123\nClosing balance Rs 5,000",
                DocumentType.BANK_STATEMENT,
            ),
        ],
    )
    def test_a_page_s_own_markers_come_first(self, text: str, kept: DocumentType) -> None:
        assert not is_payment_receipt(text)
        assert classify(text) is kept

    def test_a_stipend_slip_is_not_a_receipt(self) -> None:
        """A payslip prints "amount paid" too, for money paid to the student."""
        slip = "Stipend for June\nAmount paid: Rs 10,000\nPayment successful"
        assert not is_payment_receipt(slip)

    def test_the_type_answers_no_requirement_on_purpose(self) -> None:
        assert DocumentType.PAYMENT_RECEIPT in ANSWERS_NO_REQUIREMENT
        assert DocumentType.PAYMENT_RECEIPT not in DOCUMENT_TYPE_TO_CHECKLIST_CODES


class TestFinding:
    """What the research engine makes of a receipt, and of a fee it sets."""

    def test_a_receipt_says_what_was_paid_and_to_whom(self) -> None:
        finding = find(
            reading(DocumentType.PAYMENT_RECEIPT, organization="Northwind Academy"), RECEIPT_TEXT
        )
        assert finding.kind == "payment_receipt"
        assert finding.headline == "Payment receipt - Rs 12,500"
        assert fact(finding, "Amount paid").value == "Rs 12,500"
        assert fact(finding, "Paid to").value == "Northwind Academy"
        assert finding.pick is None, "a receipt says what a certificate cost, not what to claim"
        assert finding.ranking.suggestions == (), "nor does its wording offer a category"
        assert finding.raises == ()

    def test_an_unread_amount_asks_for_a_clearer_copy(self) -> None:
        finding = find(reading(DocumentType.PAYMENT_RECEIPT), "Payment Receipt\nOrder 1234")
        assert fact(finding, "Amount paid") is None
        assert "could not be read" in finding.raises[0]

    def test_a_receipt_sets_the_fee_nothing_else_knew(self) -> None:
        certificate = reading(
            DocumentType.MOOC_CERTIFICATE,
            organization="Northwind Academy",
            role="Advanced Widget Engineering",
        )
        before = find(certificate, "\n".join(CERTIFICATE_LINES))
        assert before.needs_fee, "an unknown certificate's fee is unknown"

        after = find(certificate, "\n".join(CERTIFICATE_LINES), paid=paid(12500))
        assert not after.needs_fee
        assert fact(after, "Exam fee").value == f"Rs 12,500 - {NOTE}"
        assert fact(after, "Exam fee").source is FactSource.DOCUMENT
        assert fact(after, "Fee tier") is not None
        assert after.kind == before.kind, "what was paid says what it cost, not what it is"

    def test_a_premium_fee_moves_an_industry_certification_up(self) -> None:
        """CompTIA is an industry certification the catalogue holds no fee for."""
        certificate = reading(
            DocumentType.MOOC_CERTIFICATE,
            organization="CompTIA",
            role="CompTIA Security+ ce Certification",
        )
        text = "CompTIA\nhas earned the CompTIA Security+ ce Certification"

        def grade_up(finding) -> float:
            return next(
                item.score
                for item in finding.ranking.suggestions
                if item.category is Category.GRADE_UPGRADATION
            )

        before = find(certificate, text)
        after = find(certificate, text, paid=paid(32000))
        assert before.needs_fee and not after.needs_fee
        assert grade_up(after) > grade_up(before)

    def test_a_fee_the_catalogue_knows_is_never_replaced(self) -> None:
        certificate = reading(
            DocumentType.MOOC_CERTIFICATE, organization="NPTEL", role="Cloud Computing"
        )
        finding = find(certificate, "NPTEL", paid=paid(99999))
        fee = fact(finding, "Exam fee")
        assert fee is not None and NOTE not in fee.value
        assert not finding.needs_fee


class TestKeptApartFromCredentials:
    """A receipt's payee is often a registered issuer; nothing may treat it as one."""

    RECEIPT = reading(
        DocumentType.PAYMENT_RECEIPT,
        organization="Oracle University",
        verification_id="ORD-12345678",
    )

    def test_no_issuer_is_asked_about_a_receipt(self) -> None:
        as_certificate = verify_extraction(
            reading(
                DocumentType.MOOC_CERTIFICATE,
                organization="Oracle University",
                verification_id="ORD-12345678",
            )
        )
        assert as_certificate.issuer_name, "the payee is a registered issuer"

        result = verify_extraction(self.RECEIPT)
        assert result.tier is VerificationTier.CROSS_DOCUMENT
        assert (result.issuer_name, result.identifier, result.link) == ("", "", None)
        assert not result.may_fetch

    def test_no_badge_link_is_asked_for(self) -> None:
        verification = verify_extraction(self.RECEIPT)
        assert not _accepts_badge_link(self.RECEIPT, verification, text="certificate")

    def test_a_receipt_never_names_the_claim(self) -> None:
        receipt = Reading(
            "payment_receipt",
            {"organization": "Oracle University", "role": "Java SE 17 exam voucher"},
        )
        certificate = Reading(
            "mooc_certificate",
            {"role": "Java SE 17 Developer", "issuing_authority": "Oracle"},
        )
        assert template(Category.GRADE_UPGRADATION, [receipt, certificate]).title == (
            "Java SE 17 Developer"
        )
        assert "voucher" not in facts([receipt, certificate])
        assert template(Category.GRADE_UPGRADATION, [receipt]) == ClaimDraft()

    def test_routing_reads_a_receipt_as_administrative(self) -> None:
        """It says what the student paid, not what they know."""
        with_admit_card = RoutingInput(
            "n1", "anon-s", "grade_upgradation", "", ("payment_receipt", "admit_card")
        )
        with_certificate = RoutingInput(
            "n1", "anon-s", "grade_upgradation", "", ("mooc_certificate", "payment_receipt")
        )
        assert with_admit_card.is_administrative
        assert not with_certificate.is_administrative


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def sign_in(client: TestClient, subject_id: str) -> dict[str, str]:
    """A student session's header."""
    response = client.post("/api/session", json={"role": "student", "subject_id": subject_id})
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def upload(client: TestClient, headers: dict[str, str], lines: list[str]) -> dict:
    """One file read through /api/extract."""
    response = client.post(
        "/api/extract",
        files={"file": ("upload.pdf", make_pdf(lines), "application/pdf")},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestEndpoint:
    """GET /api/research/{certificate}?receipt={receipt}."""

    def test_an_upload_reads_a_receipt_as_one(self, client: TestClient) -> None:
        body = upload(client, sign_in(client, "anon-receipt-1"), RECEIPT_LINES)
        assert body["document_type"] == "payment_receipt"
        assert body["checklist_codes"] == []
        assert body["research"]["headline"] == "Payment receipt - Rs 12,500"
        provenance = body["verification"]
        assert provenance["tier"] == "cross_document"
        assert (provenance["issuer"], provenance["link"]) == ("", None)
        assert provenance["accepts_link"] is False

    def test_the_receipt_sets_the_certificate_s_fee(self, client: TestClient) -> None:
        headers = sign_in(client, "anon-receipt-2")
        certificate = upload(client, headers, CERTIFICATE_LINES)
        receipt = upload(client, headers, RECEIPT_LINES)
        assert certificate["research"]["needs_fee"] is True

        response = client.get(
            f"/api/research/{certificate['document_id']}",
            params={"receipt": receipt["document_id"]},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        finding = response.json()["research"]
        assert finding["needs_fee"] is False
        fee = next(item for item in finding["facts"] if item["label"] == "Exam fee")
        assert fee["value"] == f"Rs 12,500 - {NOTE}"

    def test_another_student_s_receipt_is_not_found(self, client: TestClient) -> None:
        owner = sign_in(client, "anon-receipt-3")
        receipt = upload(client, owner, RECEIPT_LINES)
        stranger = sign_in(client, "anon-receipt-4")
        certificate = upload(client, stranger, CERTIFICATE_LINES)
        response = client.get(
            f"/api/research/{certificate['document_id']}",
            params={"receipt": receipt["document_id"]},
            headers=stranger,
        )
        assert response.status_code == 404

    def test_only_a_receipt_can_pay(self, client: TestClient) -> None:
        headers = sign_in(client, "anon-receipt-5")
        certificate = upload(client, headers, CERTIFICATE_LINES)
        response = client.get(
            f"/api/research/{certificate['document_id']}",
            params={"receipt": certificate["document_id"]},
            headers=headers,
        )
        assert response.status_code == 404

    def test_a_receipt_with_no_amount_is_refused_plainly(self, client: TestClient) -> None:
        headers = sign_in(client, "anon-receipt-6")
        certificate = upload(client, headers, CERTIFICATE_LINES)
        # Long enough for the text layer to be read (MIN_TEXT_LAYER_CHARS), with no amount.
        receipt = upload(client, headers, RECEIPT_LINES[:4])
        response = client.get(
            f"/api/research/{certificate['document_id']}",
            params={"receipt": receipt["document_id"]},
            headers=headers,
        )
        assert response.status_code == 422
        assert "could not be read" in response.json()["detail"]
