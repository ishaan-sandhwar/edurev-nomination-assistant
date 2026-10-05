"""Reading a holder's name that OCR saw but the patterns missed - locally, for nothing.

Found on 2026-09-22 with two real certificates. OCR read the name on both; the
reader did not. CodeXtreme came back with its spaces dropped ("Thiscertificateis
presentedto" over "IshaanSandhwar"), and Oracle prints the name alone under
"Certificate of Recognition" with "the above named" after it. Both are now read on
this machine, by OCR and pattern alone.

``TestRespacing`` - dropped spaces are put back, and nothing else is changed.
``TestLayoutNames`` - a name found by where it stands, and what is refused.
``TestTheDeeperPass`` - an enlarged second OCR pass, only when a name is missing.

Every name here is made up.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.extraction import ocr, pipeline
from src.extraction.cache import ExtractionCache
from src.extraction.pipeline import extract, plausible_person_name, read_generic, trim_name
from src.extraction.schema import ExtractionRoute

RUN_TOGETHER = (
    "LOVELY\nPROFESSIONAL\nUNIVERSITY\nCertificate\nof Appreciation\n"
    "Thiscertificateispresentedto\nAaravMehta\nof\nB.Tech.CSE/IT\n"
    "Departmentwhostood\nTop30PositioninCodeSprint-Javaeventheldat"
)

TITLE_ABOVE = (
    "ORACLE\nUniversity\nOracle Certified Foundations Associate\n"
    "Certificate of Recognition\nAarav Mehta\n"
    "OracleCloud Infrastructure2025CertifiedAi FoundationsAssociate\n"
    "This certifies that theabove named is recognized by Oracle Corporation."
)


class TestRespacing:
    def test_a_known_phrase_gets_its_spaces_back(self) -> None:
        assert "this certificate is presented to" in ocr.respace("Thiscertificateispresentedto")

    def test_a_joined_name_is_split_where_a_capital_follows(self) -> None:
        assert ocr.respace("AaravMehta") == "Aarav Mehta"

    def test_mc_and_mac_names_stay_whole(self) -> None:
        assert ocr.respace("Riya McDonald") == "Riya McDonald"
        assert ocr.respace("Kabir MacLeod") == "Kabir MacLeod"

    def test_lines_keep_their_order(self) -> None:
        repaired = ocr.respace(RUN_TOGETHER).splitlines()
        presented = repaired.index("this certificate is presented to")
        assert repaired.index("Aarav Mehta") == presented + 1

    def test_the_original_text_is_kept_first(self) -> None:
        text = "Thiscertificateispresentedto\nAaravMehta"
        assert ocr.normalise(text).startswith(text)


class TestLayoutNames:
    def test_a_run_together_certificate_names_its_holder(self) -> None:
        assert read_generic(ocr.normalise(RUN_TOGETHER))["holder_name"][0] == "Aarav Mehta"

    def test_a_name_under_the_certificate_title_is_read(self) -> None:
        assert read_generic(ocr.normalise(TITLE_ABOVE))["holder_name"][0] == "Aarav Mehta"

    def test_a_name_above_the_above_named_is_read(self) -> None:
        text = "Aarav Mehta\nCloud Practitioner\nThis certifies that the above named passed."
        assert read_generic(text)["holder_name"][0] == "Aarav Mehta"

    def test_a_sentence_under_a_title_is_not_a_name(self) -> None:
        text = "Certificate of Completion\nThis is to certify that the candidate has completed"
        assert "holder_name" not in read_generic(text)

    def test_an_organisation_in_the_name_position_is_refused(self) -> None:
        text = "Certificate of Recognition\nOracle Certified Foundations Associate\nMay 2026"
        assert "holder_name" not in read_generic(text)

    def test_a_host_university_is_not_the_holder(self) -> None:
        text = "This certificate is presented to Lovely Professional University"
        assert "holder_name" not in read_generic(text)

    @pytest.mark.parametrize(
        ("read", "kept"),
        [
            ("Aarav Mehta B.Tech.CSE", "Aarav Mehta"),
            ("Aarav Mehta BTech", "Aarav Mehta"),
            ("Wei Ma", "Wei Ma"),
            ("A. K. Sharma", "A. K. Sharma"),
        ],
    )
    def test_a_degree_that_ran_on_is_trimmed(self, read: str, kept: str) -> None:
        assert trim_name(read) == kept

    def test_people_are_plausible_and_institutions_are_not(self) -> None:
        assert plausible_person_name("Aarav Mehta")
        assert not plausible_person_name("Lovely Professional University")


def _png() -> bytes:
    """A small real PNG, so the upload passes validation and reaches the OCR route."""
    buffer = io.BytesIO()
    # Marks on it, so it is a page and not a blank frame - a blank picture is not
    # sent to OCR at all (src/extraction/visual.py, looks_blank).
    page = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(page).rectangle((40, 60, 360, 80), fill="black")
    page.save(buffer, format="PNG")
    return buffer.getvalue()


NAMELESS = "Certificate of Appreciation\nfor securing a top 30 position\nin CodeSprint 4.0"


class TestTheDeeperPass:
    @pytest.fixture
    def cache(self, tmp_path: Path) -> ExtractionCache:
        return ExtractionCache(tmp_path / "extraction")

    def test_a_missing_name_gets_a_second_enlarged_look(
        self, cache: ExtractionCache, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        monkeypatch.setattr(pipeline, "_try_ocr", lambda data, kind: (NAMELESS, 0.9, 1))

        def enlarged(data: bytes, kind: str) -> tuple[str, float]:
            calls.append(kind)
            return "This certificate is presented to\nAarav Mehta", 0.8

        monkeypatch.setattr(ocr, "read_enlarged", enlarged)
        result = extract(_png(), "sprint.png", cache=cache)
        assert calls == ["png"]
        assert result.route is ExtractionRoute.OCR
        assert result.value("holder_name") == "Aarav Mehta"
        assert "second, enlarged pass" in result.get("holder_name").evidence
        assert result.tokens_used == 0

    def test_a_name_found_first_time_is_not_looked_for_again(
        self, cache: ExtractionCache, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            pipeline,
            "_try_ocr",
            lambda data, kind: ("This certificate is presented to\nAarav Mehta", 0.9, 1),
        )

        def enlarged(data: bytes, kind: str) -> tuple[str, float]:
            raise AssertionError("the enlarged pass must not run when the name was read")

        monkeypatch.setattr(ocr, "read_enlarged", enlarged)
        result = extract(_png(), "found.png", cache=cache)
        assert result.value("holder_name") == "Aarav Mehta"

    def test_a_second_pass_that_finds_nothing_changes_nothing(
        self, cache: ExtractionCache, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pipeline, "_try_ocr", lambda data, kind: (NAMELESS, 0.9, 1))
        monkeypatch.setattr(ocr, "read_enlarged", lambda data, kind: (NAMELESS, 0.5))
        result = extract(_png(), "still.png", cache=cache)
        assert result.value("holder_name") is None
        organization = result.get("organization")
        assert "enlarged" not in (organization.evidence if organization else "")

    def test_a_page_too_large_to_enlarge_is_not_read_twice(self) -> None:
        assert ocr._enlarged(Image.new("RGB", (4000, 3000), "white")) is None
