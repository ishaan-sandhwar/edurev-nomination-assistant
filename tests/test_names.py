"""Name cross-match tests.

Two concerns, and the second is the harder one. The comparison has to catch a
packet naming two different people - the gap that let fixtures 08 and 09 read at
0.97 confidence with no flag at all. And it has to stay quiet about the ordinary
ways one person's name is printed differently by two issuers, because a panel
that cries out at "SANDHWAR ISHAAN" against "Ishaan Sandhwar" is a panel a
reviewer stops reading.

Nothing here asserts a verdict, and one test exists purely to prove none is
produced: design rules §2 rule 2 forbids this system concluding a document is
false, and rule 8 keeps a person's name out of a warning.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.committee.names import (
    Agreement,
    NameCrossMatch,
    NameReading,
    compare,
    cross_match,
    normalise,
    read_names,
    to_json,
)
from src.schemas import FlagKind
from tests.sealing import sealed_body
from tests.test_portal import MOOC, sign_in


def reading(
    label: str, printed: str, confidence: float = 0.9, document_type: str = "mooc_certificate"
) -> dict:
    """One stored extraction result carrying a holder name, as the payload holds it."""
    return {
        "source_label": label,
        "document_type": document_type,
        "fields": [
            {"name": "organization", "value": "Somewhere", "confidence": 0.9},
            {"name": "holder_name", "value": printed, "confidence": confidence},
        ],
    }


class TestNormalise:
    """What two spellings of one name have to have in common."""

    def test_case_and_spacing_do_not_survive(self):
        assert normalise("  ISHAAN   SANDHWAR ") == normalise("Ishaan Sandhwar")

    def test_punctuation_becomes_separation(self):
        assert normalise("O'Brien-Smith") == "o brien smith"

    def test_accents_fold_to_their_base_letters(self):
        assert normalise("José Álvarez") == normalise("Jose Alvarez")

    def test_honorifics_are_not_part_of_a_name(self):
        assert normalise("Dr. Priya Menon") == normalise("Priya Menon")
        assert normalise("Shri Ramesh Kumar Jr") == normalise("Ramesh Kumar")

    def test_a_name_that_is_only_an_honorific_normalises_to_nothing(self):
        assert normalise("Mr.") == ""

    def test_empty_input_is_empty_output(self):
        assert normalise("") == ""


class TestCompare:
    """Difference is not disagreement, and only the last of these is one."""

    def test_identical_names_agree(self):
        assert compare(normalise("Ishaan Sandhwar"), normalise("ISHAAN SANDHWAR")) is Agreement.SAME

    def test_surname_printed_first_is_the_same_name(self):
        assert (
            compare(normalise("Sandhwar Ishaan"), normalise("Ishaan Sandhwar"))
            is Agreement.ORDER_DIFFERS
        )

    def test_an_initial_is_the_name_it_opens(self):
        assert (
            compare(normalise("I. Sandhwar"), normalise("Ishaan Sandhwar"))
            is Agreement.INITIALS_MATCH
        )

    def test_a_middle_name_one_issuer_omits_is_not_a_disagreement(self):
        assert (
            compare(normalise("Ishaan Kumar Sandhwar"), normalise("Ishaan Sandhwar"))
            is Agreement.PARTIAL
        )

    def test_two_people_sharing_a_surname_are_two_people(self):
        assert (
            compare(normalise("Ishaan Sandhwar"), normalise("Rohit Sandhwar"))
            is Agreement.DIFFERENT
        )

    def test_an_initial_that_does_not_open_the_name_is_a_difference(self):
        assert (
            compare(normalise("R. Sandhwar"), normalise("Ishaan Sandhwar"))
            is Agreement.DIFFERENT
        )

    def test_entirely_different_names_disagree(self):
        assert (
            compare(normalise("Ishaan Sandhwar"), normalise("Priya Menon"))
            is Agreement.DIFFERENT
        )

    def test_comparison_does_not_depend_on_argument_order(self):
        left, right = normalise("I. Sandhwar"), normalise("Ishaan Sandhwar")
        assert compare(left, right) is compare(right, left)

    def test_an_empty_name_compares_to_nothing(self):
        assert compare("", normalise("Ishaan Sandhwar")) is Agreement.DIFFERENT

    @pytest.mark.parametrize(
        "agreement",
        [Agreement.SAME, Agreement.ORDER_DIFFERS, Agreement.INITIALS_MATCH, Agreement.PARTIAL],
    )
    def test_everything_but_an_outright_difference_is_consistent(self, agreement):
        assert agreement.is_consistent

    def test_a_difference_is_the_only_inconsistent_state(self):
        assert not Agreement.DIFFERENT.is_consistent


class TestReadNames:
    """Lifting the name off what the packet actually stored."""

    def test_a_name_is_read_off_each_stored_reading(self):
        found = read_names([reading("certificate.pdf", "Ishaan Sandhwar")])
        assert [item.printed for item in found] == ["Ishaan Sandhwar"]
        # Named by what the document is, never by the file name it is stored under.
        assert found[0].source_label == "Certificate"

    def test_a_document_carrying_no_name_is_skipped_not_reported_as_a_gap(self):
        blank = {
            "source_label": "statement.pdf",
            "fields": [{"name": "organization", "value": "X"}],
        }
        assert read_names([blank]) == []

    def test_a_payload_saved_before_this_existed_reads_as_no_names(self):
        """An old draft has readings without the field, and must not raise."""
        assert read_names([{"source_label": "old.pdf"}]) == []
        assert read_names(["not a dict"]) == []  # type: ignore[list-item]

    def test_an_uncertain_read_is_kept_but_not_compared(self):
        found = read_names([reading("blurred.pdf", "Ishaan Sandhwar", confidence=0.3)])
        assert found[0].printed == "Ishaan Sandhwar"
        assert not found[0].is_comparable


class TestCrossMatch:
    """The packet-level comparison the Committee does by hand."""

    def test_a_packet_naming_one_person_is_consistent_and_silent(self):
        result = cross_match(
            [
                reading("certificate.pdf", "ISHAAN SANDHWAR"),
                reading("offer.pdf", "Ishaan Sandhwar"),
            ]
        )
        assert result.is_consistent
        assert not result.flags
        assert result.has_anything_to_show

    def test_a_packet_naming_two_people_is_reported(self):
        result = cross_match(
            [
                reading("certificate.pdf", "Ishaan Sandhwar"),
                reading("offer.pdf", "Priya Menon"),
            ]
        )
        assert not result.is_consistent
        assert len(result.disagreements) == 1
        assert len(result.flags) == 1
        assert result.flags[0].code == "NAME_DISAGREEMENT"
        assert result.flags[0].kind is FlagKind.DOCUMENT_INTEGRITY

    def test_a_spelling_difference_is_shown_without_a_flag(self):
        """The whole point: report it, do not warn about it."""
        result = cross_match(
            [
                reading("certificate.pdf", "Sandhwar Ishaan"),
                reading("offer.pdf", "Ishaan Sandhwar"),
            ]
        )
        assert result.is_consistent
        assert not result.flags
        assert len(result.pairs) == 1
        assert result.pairs[0].agreement is Agreement.ORDER_DIFFERS
        assert result.pairs[0].note

    def test_the_students_stated_name_joins_the_comparison(self):
        result = cross_match([reading("certificate.pdf", "Priya Menon")], "Ishaan Sandhwar")
        assert not result.is_consistent
        assert any("what the student stated" in flag.source for flag in result.flags)

    def test_a_stated_name_matching_every_document_raises_nothing(self):
        result = cross_match(
            [
                reading("certificate.pdf", "ISHAAN SANDHWAR"),
                reading("offer.pdf", "I. Sandhwar"),
            ],
            "Ishaan Sandhwar",
        )
        assert result.is_consistent
        assert not result.flags

    def test_an_uncertain_read_is_never_compared_against_a_confident_one(self):
        """A disagreement produced by a bad scan says nothing about the packet."""
        result = cross_match(
            [
                reading("clean.pdf", "Ishaan Sandhwar"),
                reading("blurred.pdf", "Ishoon Sondhwor", confidence=0.2),
            ]
        )
        assert result.is_consistent
        assert not result.flags

    def test_an_empty_packet_is_consistent_and_shows_nothing(self):
        result = cross_match([])
        assert result.is_consistent
        assert not result.has_anything_to_show
        assert not result.flags

    def test_every_pair_is_compared_once(self):
        result = cross_match(
            [
                reading("a.pdf", "Priya Menon"),
                reading("b.pdf", "Ishaan Sandhwar"),
                reading("c.pdf", "Rohit Verma"),
            ]
        )
        assert len(result.pairs) == 3
        assert len(result.flags) == 3


class TestHardRules:
    """design rules §2: no verdict, and no person named in a warning."""

    FORBIDDEN = ("fake", "fraudulent", "forged", "forgery", "falsified", "not genuine")

    def test_no_flag_ever_issues_a_verdict(self):
        result = cross_match(
            [
                reading("certificate.pdf", "Ishaan Sandhwar"),
                reading("offer.pdf", "Priya Menon"),
            ]
        )
        for flag in result.flags:
            lowered = flag.message.lower()
            assert not any(word in lowered for word in self.FORBIDDEN), flag.message

    def test_a_warning_never_carries_a_persons_name(self):
        """Rule 8. The names are on the readings; the flag names the documents."""
        result = cross_match(
            [
                reading("certificate.pdf", "Ishaan Sandhwar"),
                reading("offer.pdf", "Priya Menon"),
            ],
            "Rohit Verma",
        )
        assert result.flags
        for flag in result.flags:
            for name in ("Ishaan", "Sandhwar", "Priya", "Menon", "Rohit", "Verma"):
                assert name not in flag.message, flag.message

    def test_the_difference_is_reported_with_its_ordinary_reason(self):
        """A flag with no innocent reading beside it reads as an accusation."""
        result = cross_match(
            [reading("a.pdf", "Ishaan Sandhwar"), reading("b.pdf", "Priya Menon")]
        )
        assert "comparison, not a finding" in result.flags[0].message

    def test_the_reviewer_can_still_see_both_names(self):
        """Keeping them out of the flag must not mean hiding them."""
        payload = to_json(
            cross_match([reading("a.pdf", "Ishaan Sandhwar"), reading("b.pdf", "Priya Menon")])
        )
        printed = {row["printed"] for row in payload["readings"]}
        assert printed == {"Ishaan Sandhwar", "Priya Menon"}
        assert payload["pairs"][0]["left_printed"] == "Ishaan Sandhwar"


class TestSerialisation:
    """What the reviewer's panel is handed."""

    def test_the_payload_carries_every_reading_and_pair(self):
        payload = to_json(
            cross_match(
                [reading("a.pdf", "Ishaan Sandhwar"), reading("b.pdf", "Sandhwar Ishaan")]
            )
        )
        assert len(payload["readings"]) == 2
        assert len(payload["pairs"]) == 1
        assert payload["pairs"][0]["is_consistent"] is True
        assert payload["is_consistent"] is True
        assert payload["compared"] == 2

    def test_an_empty_comparison_tells_the_panel_to_stay_off_the_screen(self):
        payload = to_json(NameCrossMatch())
        assert payload["has_anything_to_show"] is False
        assert payload["readings"] == []

    def test_the_note_says_it_is_a_comparison_rather_than_a_finding(self):
        assert "never a finding" in to_json(NameCrossMatch())["note"]

    def test_an_uncertain_reading_is_shown_and_marked_uncomparable(self):
        payload = to_json(cross_match([reading("blurred.pdf", "Ishaan Sandhwar", 0.2)]))
        assert payload["readings"][0]["is_comparable"] is False
        assert payload["compared"] == 0


class TestNameReading:
    def test_a_reading_that_normalises_to_nothing_is_not_comparable(self):
        item = NameReading(source_label="a.pdf", printed="Mr.", normalised="", confidence=1.0)
        assert not item.is_comparable


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


class TestOverHttp:
    """What the reviewer's screen is actually served."""

    def _open(self, client: TestClient, readings: list[dict], stated: str = "") -> dict:
        """Save a draft carrying these readings and read it back as the student."""
        headers = sign_in(client, "student", f"anon-names-{id(readings)}")
        body = {
            **MOOC,
            "payload": {"eligibility": [], "packet": {}, "evidence": readings},
            "identity": {"full_name": stated} if stated else {},
        }
        body = sealed_body(client, headers, body)
        created = client.post("/api/nominations", json=body, headers=headers)
        assert created.status_code == 201, created.text
        detail = client.get(f"/api/nominations/{created.json()['id']}", headers=headers)
        assert detail.status_code == 200, detail.text
        return detail.json()

    def test_the_detail_carries_the_comparison(self, client: TestClient) -> None:
        detail = self._open(
            client,
            [reading("a.pdf", "Ishaan Sandhwar"), reading("b.pdf", "ISHAAN SANDHWAR")],
        )
        check = detail["name_check"]
        assert check["is_consistent"] is True
        assert check["compared"] == 2

    def test_a_disagreement_reaches_the_screen(self, client: TestClient) -> None:
        detail = self._open(
            client,
            [reading("a.pdf", "Ishaan Sandhwar"), reading("b.pdf", "Priya Menon")],
        )
        assert detail["name_check"]["is_consistent"] is False
        assert detail["name_check"]["pairs"][0]["agreement"] == "different"

    def test_the_reviewer_gets_one_point_to_tick(self, client: TestClient) -> None:
        detail = self._open(
            client,
            [reading("a.pdf", "Ishaan Sandhwar"), reading("b.pdf", "Priya Menon")],
        )
        codes = [point["code"] for point in detail["verification_points"]]
        assert codes.count("names:packet") == 1

    def test_one_name_alone_offers_no_point_and_shows_nothing_to_compare(
        self, client: TestClient
    ) -> None:
        detail = self._open(client, [reading("a.pdf", "Ishaan Sandhwar")])
        codes = [point["code"] for point in detail["verification_points"]]
        assert "names:packet" not in codes
        assert detail["name_check"]["compared"] == 1

    def test_a_packet_saved_before_this_existed_still_opens(self, client: TestClient) -> None:
        """The reviewer portal renders stored payloads; an old one has no names."""
        detail = self._open(client, [{"source_label": "old.pdf", "fields": []}])
        assert detail["name_check"]["has_anything_to_show"] is False
        assert detail["name_check"]["readings"] == []
