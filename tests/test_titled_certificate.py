"""A certificate that titles itself "Certificate of Participation" is a certificate,
and a phone photo is read the right way up.

Both were found on 7 October 2026 on a real upload. A coding competition's
certificate, a PNG that OCR read at 83%, came back "unrecognised": no marker named a
participation certificate, and OCR had run "OF PARTICIPATION" into one word. Its
checklist row then said a person would read it. The same certificate photographed
on a phone - pixels stored on their side, the EXIF orientation saying which way to
turn them - was read sideways, lost half its text and was typed as an NGO
certificate.

Once read, it is a certificate of taking part, and says so: its title is
"Participation in Algo Arena 2.0", and the research engine opens no category for it.
It had opened Recognition of Prior Learning, as for a course.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageOps

from src.committee.draft import Reading, template
from src.extraction import ocr
from src.extraction.cache import ExtractionCache
from src.extraction.pipeline import (
    DOCUMENT_TYPE_TO_CHECKLIST_CODES,
    classify,
    classify_page,
    extract,
    is_titled_certificate,
    read_generic,
)
from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.research.engine import PARTICIPATION_RAISE, research
from src.schemas import Category
from tests.pdf_builder import make_photo

# The page as OCR read it: the title's spaced capitals run together.
OCR_PAGE = "\n".join(
    [
        "CERTIFICATE",
        "-OFPARTICIPATION",
        "The following honor is given to",
        "Test Student",
        "In recognition of successfully participating in Algo Arena 2.0,",
        "a 2-day coding competition organized by Example Org,",
        "scan to check authenticity",
    ]
)

PHOTO_LINES = [
    "CERTIFICATE OF PARTICIPATION",
    "The following honor is given to",
    "Test Student",
    "In recognition of successfully participating in Algo Arena 2.0,",
    "a 2-day coding competition",
]

# EXIF tag 274: which way to turn the stored pixels to show them upright.
ORIENTATION = 0x0112
TURN_CLOCKWISE = 6


def sideways_photo(png: bytes) -> bytes:
    """A JPEG stored as a phone stores a portrait shot: on its side, with the tag."""
    with Image.open(io.BytesIO(png)) as page:
        stored = page.convert("RGB").transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[ORIENTATION] = TURN_CLOCKWISE
    buffer = io.BytesIO()
    stored.save(buffer, format="JPEG", quality=95, exif=exif.tobytes())
    return buffer.getvalue()


def squashed(value: str | None) -> str:
    """A value without its spaces: OCR of the test's small bitmap font splits words."""
    return "".join((value or "").split())


@pytest.fixture
def cache(tmp_path: Path) -> ExtractionCache:
    """A cache in a temporary directory, so tests never touch the real one."""
    return ExtractionCache(tmp_path / "extraction")


class TestTyping:
    """Typed after the measured keyword table, never inside it."""

    def test_a_participation_certificate_is_a_certificate(self) -> None:
        assert is_titled_certificate(OCR_PAGE)
        assert classify_page(OCR_PAGE).document_type is DocumentType.MOOC_CERTIFICATE

    def test_it_answers_the_participation_certificate_row(self) -> None:
        """Attendance Benefit's "Participation certificate" row is this code."""
        codes = DOCUMENT_TYPE_TO_CHECKLIST_CODES[DocumentType.MOOC_CERTIFICATE]
        assert "ACHIEVEMENT_CERTIFICATE" in codes

    @pytest.mark.parametrize(
        "title",
        [
            "Certificate of Merit",
            "CERTIFICATE OF EXCELLENCE",
            "Certificate - of - Appreciation",
            "Certificate of Honour",
        ],
    )
    def test_each_award_title_counts_however_it_is_spaced(self, title: str) -> None:
        assert is_titled_certificate(f"{title}\nfor the inter-college quiz")

    @pytest.mark.parametrize(
        "text",
        [
            "Certificate of Registration\nSociety registration number 1234",
            "A certificate will be issued at the end of the course",
            "Upload your certificate here",
        ],
    )
    def test_a_page_that_only_mentions_a_certificate_is_not_called_one(self, text: str) -> None:
        assert not is_titled_certificate(text)

    def test_the_measured_baseline_is_unchanged(self) -> None:
        """The model card's numbers describe the keyword table, so the titles sit after it."""
        assert classify(OCR_PAGE) is DocumentType.UNRECOGNISED

    def test_a_page_s_own_markers_come_first(self) -> None:
        text = "Internship Offer Letter\nWe are pleased to offer you\nCertificate of Completion"
        assert classify(text) is DocumentType.INTERNSHIP_OFFER_LETTER


class TestTheEvent:
    """A competition's certificate names its event, and that is its title."""

    def test_the_event_it_was_for_is_read(self) -> None:
        assert read_generic(OCR_PAGE)["role"][0] == "Participation in Algo Arena 2.0"

    def test_a_course_named_on_the_page_still_wins(self) -> None:
        text = "Course Name: Python Basics\nfor participating in the summer school"
        assert read_generic(text)["role"][0] == "Python Basics"


class TestPhoneOrientation:
    """OCR sees a photo the way a person does."""

    def test_a_sideways_photo_is_turned_upright(self) -> None:
        photo = sideways_photo(make_photo(["upright"], width=300, line_height=40))
        with Image.open(io.BytesIO(photo)) as image:
            assert image.size == (100, 300)  # stored on its side
            assert ocr.upright(image).size == (300, 100)

    def test_a_tag_that_cannot_be_applied_keeps_the_picture(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(image: Image.Image) -> Image.Image:
            raise ValueError("corrupt orientation")

        monkeypatch.setattr(ImageOps, "exif_transpose", broken)
        with Image.open(io.BytesIO(make_photo(["kept"]))) as image:
            assert ocr.upright(image) is image

    @pytest.mark.skipif(not ocr.available(), reason="OCR dependencies are not installed")
    def test_ocr_is_handed_the_upright_picture(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: dict[str, tuple[int, ...]] = {}

        def capture(frame) -> tuple[str, float]:
            seen["shape"] = frame.shape
            return "", 0.0

        monkeypatch.setattr(ocr, "_run", capture)
        ocr.read_image(sideways_photo(make_photo(["upright"], width=300, line_height=40)))
        assert seen["shape"][:2] == (100, 300)  # rows, columns: wider than tall


@pytest.mark.skipif(not ocr.available(), reason="OCR dependencies are not installed")
class TestEndToEnd:
    """The upload as the portal reads it, for nothing and on this machine."""

    def test_a_participation_certificate_photo_is_read_as_one(self, cache: ExtractionCache) -> None:
        result = extract(make_photo(PHOTO_LINES), "certificate.png", cache=cache)
        assert result.route is ExtractionRoute.OCR
        assert result.document_type is DocumentType.MOOC_CERTIFICATE
        assert squashed(result.value("role")) == "ParticipationinAlgoArena2.0"

    def test_the_same_certificate_from_a_phone_is_read_the_same(
        self, cache: ExtractionCache
    ) -> None:
        photo = sideways_photo(make_photo(PHOTO_LINES))
        result = extract(photo, "IMG_0412.jpg", cache=cache)
        assert result.document_type is DocumentType.MOOC_CERTIFICATE
        assert squashed(result.value("role")) == "ParticipationinAlgoArena2.0"


def certificate(**values: str) -> Extraction:
    """A certificate as Stage A reads one: typed, with the fields given."""
    return Extraction(
        document_id="0123456789ab",
        route=ExtractionRoute.OCR,
        document_type=DocumentType.MOOC_CERTIFICATE,
        fields=merge_fields(
            empty_fields(),
            {name: (value, 0.7, "generic pattern") for name, value in values.items()},
        ),
    )


def never_started(request: object) -> bool:
    """A lookup the test must not begin."""
    raise AssertionError("a certificate of taking part must not be researched as a course")


def find(document: Extraction, text: str = "", **kwargs):
    """Research one document with no learned rows and, unless given, no lookup."""
    kwargs.setdefault("learned", lambda key: None)
    kwargs.setdefault("begin", never_started)
    return research(document, text, **kwargs)


class TestResearch:
    """A certificate of taking part opens no category; a course's still does."""

    def test_taking_part_picks_nothing(self) -> None:
        finding = find(certificate(role="Participation in Algo Arena 2.0"))
        assert finding.pick is None
        assert finding.ranking.suggestions == ()
        assert finding.headline == "Certificate of participation - Algo Arena 2.0"
        assert finding.raises == (PARTICIPATION_RAISE,)

    def test_the_title_on_the_page_is_enough(self) -> None:
        """A PDF carries its words: the title alone marks it, whatever its role says."""
        finding = find(certificate(role="Algo Arena 2.0"), "CERTIFICATE OF PARTICIPATION")
        assert finding.pick is None

    def test_a_course_certificate_still_gets_its_category(self) -> None:
        finding = find(certificate(role="Programming Using C++"), begin=lambda request: False)
        assert finding.pick is not None


class TestDraft:
    def test_the_draft_does_not_call_it_a_course(self) -> None:
        reading = Reading(
            document_type=DocumentType.MOOC_CERTIFICATE.value,
            fields={"role": "Participation in Algo Arena 2.0"},
        )
        draft = template(Category.GRADE_UPGRADATION, [reading])
        assert draft.title == "Participation in Algo Arena 2.0"
        assert draft.description == "Certificate for Participation in Algo Arena 2.0."
