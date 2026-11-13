"""A PDF is measured before it is opened, and unpacked under a ceiling when it is.

A PDF keeps its bytes compressed, and neither reader this project uses stops a
stream that unpacks to gigabytes: pdfminer inflates with no ceiling, and PDFium
keeps every chunk it inflates until the stream ends, then ends the process when
memory runs out (src/extraction/unpacking.py).

Nothing here is a harmful file. Every "too large" case is a few hundred kilobytes
of zeros with the limits brought down a thousandfold for the test, so the largest
thing this suite ever unpacks is smaller than one photograph.
"""

from __future__ import annotations

import base64
import hashlib
import inspect
import io
import logging
import random
import zlib
from pathlib import Path

import pdfminer
import pytest
from fastapi.testclient import TestClient
from pdfminer import ascii85, lzw, pdftypes, runlength, utils
from pdfminer.layout import LTContainer
from pdfminer.lzw import lzwdecode
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import PDFStream, decompress_corrupted
from pdfminer.psparser import LIT
from pdfminer.runlength import rldecode

from src.api.main import app
from src.extraction import links, ocr, pdfium_guard, pdfium_helper, qr, unpacking
from src.extraction.pdfium_guard import page_pictures
from src.extraction.pipeline import extract, read_pdf_text
from src.extraction.schema import ExtractionRoute
from src.extraction.security import validate_upload
from src.extraction.unpacking import (
    REFUSAL,
    UnpacksTooLarge,
    inflate,
    measure,
    one_document,
    picture_bytes,
    run_length,
)
from src.extraction.visual import extract_visual_assets
from src.learning import features
from tests.pdf_builder import (
    NPTEL_CERTIFICATE_TEXT,
    _assemble,
    _content_stream,
    letters,
    make_pages,
    make_pdf,
    make_pdf_with_link,
    make_scan,
    stream_object,
)
from tests.test_portal import create, sign_in

PROJECT = Path(__file__).resolve().parents[1]
KILOBYTE = 1024

# Words a refusal may never use about a document (design rules §2, rule 2).
FORBIDDEN = ("fake", "forged", "fraud", "malicious", "virus", "malware", "attack", "bomb")


# --------------------------------------------------------------------------
# Building the files
# --------------------------------------------------------------------------


def certificate_with(
    *extra: bytes, contents: bytes = b"4 0 R", page_entries: bytes = b""
) -> bytes:
    """The generated NPTEL certificate with further objects, numbered from 6."""
    return _assemble(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents " + contents
            + b" /Resources << /Font << /F1 5 0 R >> >> " + page_entries + b" >>",
            stream_object(_content_stream(NPTEL_CERTIFICATE_TEXT)),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            *extra,
        ]
    )


def zeros(size: int) -> bytes:
    """``size`` zero bytes, packed with Flate: a few hundred bytes for a megabyte."""
    return zlib.compress(b"\x00" * size, 9)


def flate_stream(size: int, entries: bytes = b"") -> bytes:
    """A stream object that unpacks to ``size`` zero bytes."""
    return stream_object(zeros(size), b"/Filter /FlateDecode " + entries)


def picture(size: int) -> bytes:
    """A stream that calls itself an image and unpacks to ``size`` bytes."""
    return flate_stream(size, b"/Type /XObject /Subtype /Image /Width 100 /Height 100")


def lzw_encode(data: bytes) -> bytes:
    """An LZW encoder (the PDF kind, code width changing one code early), for test data."""
    table = {bytes([value]): value for value in range(256)}
    width = 9
    output = bytearray()
    pending = 0
    pending_bits = 0

    def emit(code: int, bits: int) -> None:
        nonlocal pending, pending_bits
        pending = (pending << bits) | code
        pending_bits += bits
        while pending_bits >= 8:
            output.append((pending >> (pending_bits - 8)) & 0xFF)
            pending_bits -= 8
        pending &= (1 << pending_bits) - 1

    emit(256, width)
    current = b""
    next_code = 258
    for byte in data:
        candidate = current + bytes([byte])
        if candidate in table:
            current = candidate
            continue
        emit(table[current], width)
        table[candidate] = next_code
        next_code += 1
        if next_code in (512, 1024, 2048):
            width += 1
        if next_code == 4096:
            emit(256, width)
            table = {bytes([value]): value for value in range(256)}
            next_code, width = 258, 9
        current = bytes([byte])
    if current:
        emit(table[current], width)
    emit(257, width)
    if pending_bits:
        output.append((pending << (8 - pending_bits)) & 0xFF)
    return bytes(output)


def run_length_encode(data: bytes, chooser: random.Random) -> bytes:
    """A run-length encoder, for test data."""
    output = bytearray()
    index = 0
    while index < len(data):
        run = 1
        while index + run < len(data) and data[index + run] == data[index] and run < 128:
            run += 1
        if run >= 2:
            output += bytes([257 - run, data[index]])
            index += run
        else:
            literal = data[index : index + chooser.randrange(1, 129)]
            output += bytes([len(literal) - 1]) + literal
            index += len(literal)
    return bytes(output) + b"\x80"


def mixed_bytes(chooser: random.Random, pieces: int) -> bytes:
    """Runs of one letter and stretches of noise, in turn: what both packers are for."""
    return b"".join(
        chooser.choice(
            [b"A" * chooser.randrange(1, 300), chooser.randbytes(chooser.randrange(1, 200))]
        )
        for _ in range(pieces)
    )


def streams_of(data: bytes) -> list[PDFStream]:
    """Every stream object a PDF lists that pdfminer did not unpack while opening it."""
    document = PDFDocument(PDFParser(io.BytesIO(data)))
    found = []
    for table in document.xrefs:
        for object_id in table.get_objids():
            item = document.getobj(object_id)
            if isinstance(item, PDFStream) and item.data is None:
                found.append(item)
    return found


@pytest.fixture(autouse=True)
def no_remembered_measures():
    """A measurement made under one test's limits is not an answer for the next."""
    unpacking.forget_measures()
    yield
    unpacking.forget_measures()


@pytest.fixture
def small_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limits a thousandfold smaller, so a harmless file can be past one."""
    monkeypatch.setattr(unpacking, "MAX_STREAM_BYTES", 64 * KILOBYTE)
    monkeypatch.setattr(unpacking, "MAX_OTHER_BYTES", 16 * KILOBYTE)
    monkeypatch.setattr(unpacking, "MAX_DOCUMENT_BYTES", 256 * KILOBYTE)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def given(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The size of every file handed to PDFium, whichever way PDFium is being run."""
    seen: list[int] = []
    in_the_helper = pdfium_guard._HELPER.ask
    in_this_process = pdfium_helper.answer

    def watched_helper(ask, data, seconds):
        seen.append(len(data))
        return in_the_helper(ask, data, seconds)

    def watched_process(ask, data):
        seen.append(len(data))
        return in_this_process(ask, data)

    monkeypatch.setattr(pdfium_guard._HELPER, "ask", watched_helper)
    monkeypatch.setattr(pdfium_helper, "answer", watched_process)
    return seen


# --------------------------------------------------------------------------
# What this depends on in pdfminer
# --------------------------------------------------------------------------

# The first sixteen characters of the SHA-256 of each piece of pdfminer.six
# 20260107 that unpacking.py replaces, subclasses, calls or was written to match.
AUDITED = {
    "PDFStream.decode": "3679c846116c9d03",
    "PDFStream.get_data": "ebcc4d47cc76cbd0",
    "LTContainer.add": "a6cbd377e50bc23c",
    "PDFStream.get_filters": "520b221ae16c0216",
    "decompress_corrupted": "6e9ad2f4db31c17e",
    "lzw": "4ae8c9d3ab506ed9",
    "runlength.rldecode": "7d0f584f3876dd45",
    "ascii85": "4a832c5b46887bb9",
    "utils.apply_png_predictor": "74624c1d7c000c66",
    "utils.apply_tiff_predictor": "6a9a03eff6161146",
}


class TestThePdfminerItWasWrittenAgainst:
    def test_the_installed_pdfminer_is_the_one_that_was_read(self) -> None:
        """A pdfminer upgrade that touches any of these fails here, loudly.

        unpacking.py stands in for ``PDFStream.decode``, ``PDFStream.get_data`` and
        ``LTContainer.add``. If pdfminer learns a new filter, or changes what a
        branch does, a stand-in silently stops being the same function. When this
        fails: read the new source beside the stand-in, bring it level, then
        update the hashes.
        """
        now = {
            "PDFStream.decode": unpacking.PDFMINER_DECODE,
            "PDFStream.get_data": unpacking.PDFMINER_GET_DATA,
            "LTContainer.add": unpacking.PDFMINER_ADD,
            "PDFStream.get_filters": pdftypes.PDFStream.get_filters,
            "decompress_corrupted": pdftypes.decompress_corrupted,
            "lzw": lzw,
            "runlength.rldecode": runlength.rldecode,
            "ascii85": ascii85,
            "utils.apply_png_predictor": utils.apply_png_predictor,
            "utils.apply_tiff_predictor": utils.apply_tiff_predictor,
        }
        changed = [
            name
            for name, item in now.items()
            if hashlib.sha256(inspect.getsource(item).encode()).hexdigest()[:16] != AUDITED[name]
        ]
        assert not changed, (
            f"pdfminer.six {pdfminer.__version__} changed {changed}; "
            "audit src/extraction/unpacking.py against it"
        )

    def test_the_stand_ins_are_the_ones_in_place(self) -> None:
        assert PDFStream.decode is unpacking._decode
        assert PDFStream.get_data is unpacking._get_data
        assert LTContainer.add is unpacking._add
        assert unpacking.PDFMINER_DECODE is not unpacking._decode
        assert unpacking.PDFMINER_GET_DATA is not unpacking._get_data
        assert unpacking.PDFMINER_ADD is not unpacking._add

    def test_installing_twice_changes_nothing(self) -> None:
        unpacking.install()
        assert PDFStream.decode is unpacking._decode
        assert PDFStream.get_data is unpacking._get_data
        assert LTContainer.add is unpacking._add


# --------------------------------------------------------------------------
# The decoders
# --------------------------------------------------------------------------


class TestInflate:
    def test_a_whole_stream_comes_back_whole(self) -> None:
        plain = b"certificate of completion " * 4000
        assert inflate(zlib.compress(plain), len(plain)) == (plain, True)

    def test_one_byte_past_the_limit_is_refused(self) -> None:
        plain = b"certificate of completion " * 4000
        with pytest.raises(UnpacksTooLarge):
            inflate(zlib.compress(plain), len(plain) - 1)

    def test_it_stops_at_the_limit_and_not_at_the_end(self) -> None:
        """Two megabytes of zeros, a limit of four kilobytes: nothing near 2 MB is made."""
        packed = zeros(2 * KILOBYTE * KILOBYTE)
        with pytest.raises(UnpacksTooLarge):
            inflate(packed, 4 * KILOBYTE)

    def test_a_limit_of_nothing_is_a_limit(self) -> None:
        """zlib reads a ceiling of nought as none at all. This must not."""
        assert inflate(zlib.compress(b""), 0) == (b"", True)
        with pytest.raises(UnpacksTooLarge):
            inflate(zlib.compress(b"x"), 0)
        with pytest.raises(UnpacksTooLarge):
            inflate(zlib.compress(b"x"), -5)

    def test_a_stream_cut_short_gives_what_pdfminer_gives(self) -> None:
        chooser = random.Random(42)
        plain = bytes(chooser.randrange(256) for _ in range(30_000)) + b"A" * 90_000
        packed = zlib.compress(plain)
        for cut in (len(packed) - 1, len(packed) - 4, len(packed) // 2, 3, 2, 1, 0):
            unpacked, whole = inflate(packed[:cut], 10**9)
            assert not whole
            assert unpacked == decompress_corrupted(packed[:cut]), cut

    def test_a_wrong_checksum_loses_nothing(self) -> None:
        """Real certificates have these. Every byte before the checksum is kept."""
        plain = b"This is to certify that " * 3000
        packed = zlib.compress(plain)
        damaged = packed[:-1] + bytes([packed[-1] ^ 0xFF])
        assert inflate(damaged, 10**9) == (plain, False)
        assert decompress_corrupted(damaged) == plain

    def test_damage_anywhere_never_gives_less_than_pdfminer(self) -> None:
        chooser = random.Random(42)
        words = [b"certificate", b"of", b"completion", b"awarded", b"to"]
        plain = b" ".join(chooser.choice(words) for _ in range(20_000))
        packed = zlib.compress(plain)
        for place in range(10, len(packed) - 10, max(1, len(packed) // 40)):
            damaged = bytearray(packed)
            damaged[place] ^= 0x5A
            unpacked, _whole = inflate(bytes(damaged), 10**9)
            try:
                theirs = decompress_corrupted(bytes(damaged))
            except zlib.error:
                continue  # pdfminer gives nothing here; this gives what came before
            assert unpacked == theirs, place

    def test_bytes_after_the_end_are_not_read_as_more(self) -> None:
        plain = b"page " * 500
        assert inflate(zlib.compress(plain) + b"endstream endobj", len(plain)) == (plain, True)

    def test_what_is_not_flate_unpacks_to_nothing(self) -> None:
        assert inflate(b"\xff\xd8\xff\xe0 a photograph", 100) == (b"", False)
        assert inflate(b"", 100) == (b"", False)


class TestRunLength:
    def test_it_agrees_with_pdfminer(self) -> None:
        chooser = random.Random(42)
        plain = mixed_bytes(chooser, 200)
        packed = run_length_encode(plain, chooser)
        assert run_length(packed, len(plain)) == plain == rldecode(packed)

    def test_one_byte_past_the_limit_is_refused(self) -> None:
        packed = bytes([257 - 128, 0]) * 100 + b"\x80"  # 12,800 zeros from 201 bytes
        assert run_length(packed, 12_800) == b"\x00" * 12_800
        with pytest.raises(UnpacksTooLarge):
            run_length(packed, 12_799)

    def test_the_end_marker_ends_it(self) -> None:
        assert run_length(b"\x01ab\x80\x01cd", 100) == b"ab"

    def test_a_run_cut_short_ends_the_output_there(self) -> None:
        assert run_length(b"\x05ab", 100) == b"ab"
        assert run_length(b"\xfe", 100) == b""
        assert run_length(b"", 100) == b""


class TestLZW:
    def test_it_agrees_with_pdfminer_and_with_the_text(self) -> None:
        chooser = random.Random(42)
        mixed = mixed_bytes(chooser, 120)
        for plain in (b"", b"A", b"ABABABABABAB" * 400, mixed, b"\x00" * 30_000):
            packed = lzw_encode(plain)
            unpacked = unpacking._BoundedLZW(io.BytesIO(packed)).unpacked(10**9)
            assert unpacked == lzwdecode(packed) == plain, len(plain)

    def test_it_stops_at_the_limit(self) -> None:
        packed = lzw_encode(b"\x00" * 300_000)
        assert len(packed) < 2000
        with pytest.raises(UnpacksTooLarge):
            unpacking._BoundedLZW(io.BytesIO(packed)).unpacked(100_000)

    def test_the_table_ends_where_a_code_can_no_longer_reach(self) -> None:
        """Codes with no reset: pdfminer's table grows for ever, this one stops at 4096."""
        chooser = random.Random(42)
        codes = [256] + [chooser.randrange(256) for _ in range(9000)]
        # After the reset the table gains an entry with every code but the first, and
        # the width grows as it reaches 511, 1023 and 2047 entries.
        widths = [9] + [9] * 254 + [10] * 512 + [11] * 1024 + [12] * (9000 - 254 - 512 - 1024)
        bits = "".join(
            format(code, f"0{width}b") for code, width in zip(codes, widths, strict=True)
        )
        bits += "0" * (-len(bits) % 8)
        packed = int(bits, 2).to_bytes(len(bits) // 8, "big")
        decoder = unpacking._BoundedLZW(io.BytesIO(packed))
        unpacked = decoder.unpacked(10**9)
        assert unpacked == lzwdecode(packed)
        assert len(decoder.table) == unpacking.LZW_TABLE_ENTRIES


class TestThePredictor:
    def test_absurd_columns_are_refused_before_anything_is_allocated(self) -> None:
        """A 500-byte file declaring two thousand million columns.

        pdfminer's PNG predictor starts with ``list(b"\\x00" * columns)``: sixteen
        gigabytes of list for this one dictionary, whatever the stream holds.
        """
        stream = PDFStream(
            {
                "Filter": LIT("FlateDecode"),
                "DecodeParms": {"Predictor": 12, "Columns": 2_000_000_000},
            },
            zlib.compress(b"\x00" * 10),
        )
        with pytest.raises(UnpacksTooLarge):
            stream.get_data()

    def test_an_ordinary_predictor_is_undone_as_pdfminer_undoes_it(self) -> None:
        rows = b"".join(b"\x02" + bytes([row] * 5) for row in range(40))  # PNG "Up" rows
        attrs = {
            "Filter": LIT("FlateDecode"),
            "DecodeParms": {"Predictor": 12, "Columns": 5},
        }
        ours = PDFStream(dict(attrs), zlib.compress(rows))
        theirs = PDFStream(dict(attrs), zlib.compress(rows))
        unpacking.PDFMINER_DECODE(theirs)
        assert ours.get_data() == theirs.data
        assert len(ours.get_data()) == 40 * 5


class TestTheDecoderInPlaceOfPdfminers:
    @pytest.mark.parametrize(
        "data",
        [
            make_pdf(NPTEL_CERTIFICATE_TEXT),
            make_pdf_with_link(NPTEL_CERTIFICATE_TEXT, "https://example.org/verify/1"),
            make_scan(),
            certificate_with(
                flate_stream(40 * KILOBYTE),
                stream_object(
                    base64.a85encode(zlib.compress(b"second page " * 900)) + b"~>",
                    b"/Filter [/ASCII85Decode /FlateDecode]",
                ),
                stream_object(zlib.compress(b"text " * 800).hex().encode() + b">",
                              b"/Filter [/ASCIIHexDecode /FlateDecode]"),
                stream_object(lzw_encode(b"ABCABCABD" * 700), b"/Filter /LZWDecode"),
                stream_object(bytes([257 - 100, 65]) * 30 + b"\x80", b"/Filter /RunLengthDecode"),
                stream_object(zlib.compress(b"cut short " * 500)[:-9], b"/Filter /FlateDecode"),
                stream_object(b"no filter at all"),
            ),
        ],
    )
    def test_every_stream_unpacks_to_what_pdfminer_makes_of_it(self, data: bytes) -> None:
        streams = streams_of(data)
        assert streams
        for stream in streams:
            twin = PDFStream(dict(stream.attrs), stream.rawdata, stream.decipher)
            twin.set_objid(stream.objid, stream.genno)
            unpacking.PDFMINER_DECODE(twin)
            assert stream.get_data() == twin.data

    def test_a_fax_picture_is_left_packed(self) -> None:
        """pdfminer unpacks CCITT with a decoder that allocates the declared width first."""
        packed = b"\x00\x01\x02 fax data"
        stream = PDFStream(
            {"Filter": LIT("CCITTFaxDecode"), "DecodeParms": {"Columns": 2_000_000_000}}, packed
        )
        assert stream.get_data() == packed

    def test_more_filters_than_any_file_uses_are_refused(self) -> None:
        stream = PDFStream({"Filter": [LIT("ASCIIHexDecode")] * 5}, b"00>")
        with pytest.raises(UnpacksTooLarge):
            stream.get_data()

    def test_a_stream_alone_is_held_to_the_limit(self, small_limits: None) -> None:
        stream = PDFStream({"Filter": LIT("FlateDecode")}, zeros(20 * KILOBYTE))
        with pytest.raises(UnpacksTooLarge):
            stream.get_data()

    def test_streams_of_one_reading_are_held_to_it_together(self, small_limits: None) -> None:
        """Ten kilobytes each, under the limit; the second takes the reading past it."""
        first = PDFStream({"Filter": LIT("FlateDecode")}, zeros(10 * KILOBYTE))
        second = PDFStream({"Filter": LIT("FlateDecode")}, zeros(10 * KILOBYTE))
        with one_document() as allowance:
            assert len(first.get_data()) == 10 * KILOBYTE
            with pytest.raises(UnpacksTooLarge):
                second.get_data()
            assert allowance.stopped
            # and it stays stopped: nothing further is unpacked in this reading
            third = PDFStream({"Filter": LIT("FlateDecode")}, zlib.compress(b"x"))
            with pytest.raises(UnpacksTooLarge):
                third.get_data()

    def test_the_slow_decoders_are_given_no_more_than_a_file_holds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(unpacking, "MAX_SLOW_BYTES", 100)
        packed = lzw_encode(b"ABCABCABD" * 700)
        assert len(packed) > 100
        with pytest.raises(UnpacksTooLarge):
            PDFStream({"Filter": LIT("LZWDecode")}, packed).get_data()

    def test_a_picture_is_not_kept_on_its_stream(self) -> None:
        stream = PDFStream({"Filter": LIT("FlateDecode")}, zeros(30 * KILOBYTE))
        assert picture_bytes(stream) == b"\x00" * (30 * KILOBYTE)
        assert stream.data is None
        assert stream.rawdata is not None

    def test_a_picture_has_the_picture_ceiling(self, small_limits: None) -> None:
        """Forty kilobytes: past what a page's own streams may be, inside what a picture may."""
        stream = PDFStream({"Filter": LIT("FlateDecode")}, zeros(40 * KILOBYTE))
        with one_document():
            assert len(picture_bytes(stream)) == 40 * KILOBYTE
        with pytest.raises(UnpacksTooLarge):
            picture_bytes(PDFStream({"Filter": LIT("FlateDecode")}, zeros(70 * KILOBYTE)))


# --------------------------------------------------------------------------
# Measuring a file
# --------------------------------------------------------------------------


class TestOrdinaryFilesAreNotTouched:
    @pytest.mark.parametrize(
        "data",
        [
            make_pdf(NPTEL_CERTIFICATE_TEXT),
            make_pdf_with_link(NPTEL_CERTIFICATE_TEXT, "https://example.org/verify/1"),
            make_scan(),
        ],
    )
    def test_a_generated_document_is_measured_and_passes(self, data: bytes) -> None:
        measured = measure(data)
        assert measured.refusal == ""
        assert measured.listed
        assert measured.passed
        assert validate_upload(data, "page.pdf").accepted

    def test_a_full_page_picture_passes(self) -> None:
        """The largest stream in the PDFs on the development machine was this kind:
        a certificate's whole page as one picture, 24.9 MB from a 0.21 MB file."""
        page_picture = 3508 * 2481 * 3
        assert page_picture < unpacking.MAX_STREAM_BYTES
        assert page_picture > unpacking.MAX_OTHER_BYTES

    def test_a_picture_larger_than_a_pages_own_streams_may_be_passes(
        self, small_limits: None
    ) -> None:
        assert measure(certificate_with(picture(40 * KILOBYTE))).passed


class TestAFileThatUnpacksPastALimitIsRefused:
    def test_one_stream_past_the_stream_limit(self, small_limits: None) -> None:
        data = certificate_with(picture(100 * KILOBYTE))
        assert len(data) < 3 * KILOBYTE
        assert measure(data).refusal == REFUSAL

    def test_everything_but_the_pictures_past_its_limit(self, small_limits: None) -> None:
        """Two streams of ten kilobytes: each inside the limit, the two together past it."""
        assert measure(certificate_with(flate_stream(10 * KILOBYTE))).passed
        data = certificate_with(flate_stream(10 * KILOBYTE), flate_stream(10 * KILOBYTE))
        assert measure(data).refusal == REFUSAL

    def test_calling_a_pages_contents_a_picture_changes_nothing(self, small_limits: None) -> None:
        """A reader goes by what the page names as its contents, not by the label."""
        as_picture = certificate_with(picture(40 * KILOBYTE))
        as_contents = certificate_with(picture(40 * KILOBYTE), contents=b"[4 0 R 6 0 R]")
        assert measure(as_picture).passed
        assert measure(as_contents).refusal == REFUSAL

    def test_the_whole_file_past_its_limit(self, small_limits: None) -> None:
        data = certificate_with(*[picture(60 * KILOBYTE) for _ in range(5)])
        assert measure(data).refusal == REFUSAL

    def test_a_stream_wrapped_in_a_text_encoding(self, small_limits: None) -> None:
        """Only the listing sees this one: the raw bytes are letters, not Flate."""
        wrapped = base64.a85encode(zeros(100 * KILOBYTE)) + b"~>"
        data = certificate_with(stream_object(wrapped, b"/Filter [/ASCII85Decode /FlateDecode]"))
        unpacking._swept(data)  # the sweep finds nothing
        assert measure(data).refusal == REFUSAL

    def test_a_stream_packed_twice(self, small_limits: None) -> None:
        """Inside the limit after the first filter, past it after the second."""
        twice = zlib.compress(zeros(100 * KILOBYTE))
        data = certificate_with(stream_object(twice, b"/Filter [/FlateDecode /FlateDecode]"))
        unpacking._swept(data)
        assert measure(data).refusal == REFUSAL

    def test_a_filter_named_by_reference(self, small_limits: None) -> None:
        data = certificate_with(
            stream_object(zeros(100 * KILOBYTE), b"/Filter 7 0 R"), b"/FlateDecode"
        )
        assert measure(data).refusal == REFUSAL

    def test_a_stream_no_table_lists(self, small_limits: None) -> None:
        """Only the sweep sees this one: the file's tables do not admit to it."""
        hidden = b"\n99 0 obj\n" + flate_stream(100 * KILOBYTE) + b"\nendobj\n"
        data = make_pdf(NPTEL_CERTIFICATE_TEXT) + hidden
        unpacking._listed(data)  # the listing finds nothing
        assert measure(data).refusal == REFUSAL

    def test_a_stream_whose_keyword_ends_in_a_bare_carriage_return(
        self, small_limits: None
    ) -> None:
        hidden = b"\n99 0 obj\n<< /Filter /FlateDecode >>\nstream\r" + zeros(100 * KILOBYTE)
        data = make_pdf(NPTEL_CERTIFICATE_TEXT) + hidden + b"\rendstream\nendobj\n"
        assert measure(data).refusal == REFUSAL

    def test_a_damaged_stream_is_counted_up_to_the_damage(self, small_limits: None) -> None:
        """PDFium keeps what it unpacked before the damage, so that is what is counted."""
        packed = zeros(100 * KILOBYTE)
        damaged = packed[:-6] + b"\xff" * 6
        data = certificate_with(stream_object(damaged, b"/Filter /FlateDecode"))
        assert measure(data).refusal == REFUSAL

    def test_more_filters_than_any_file_uses(self) -> None:
        data = certificate_with(
            stream_object(b"00>", b"/Filter [/AHx /AHx /AHx /AHx /AHx]")
        )
        assert measure(data).refusal == REFUSAL

    def test_many_streams_set_one_inside_another_are_given_up_on(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file that makes the sweep read it many times over is not read to the end."""
        monkeypatch.setattr(unpacking, "SWEEP_PASSES", 0)
        monkeypatch.setattr(unpacking, "MEGABYTE", 1)
        body = zlib.compress(b"certificate " * 4000, 0)  # stored, so its bytes are in the open
        data = certificate_with(stream_object(body, b"/Filter /FlateDecode"))
        with pytest.raises(UnpacksTooLarge):
            unpacking._swept(data)


class TestAFileThatCannotBeMeasured:
    def test_an_lzw_stream(self) -> None:
        """PDFium reads LZW's code width from a parameter pdfminer ignores."""
        data = certificate_with(
            stream_object(lzw_encode(b"ABCABCABD" * 700), b"/Filter /LZWDecode")
        )
        measured = measure(data)
        assert measured.refusal == ""
        assert not measured.listed
        assert not measured.passed
        # It is not refused: it is accepted, and its text is read like any other.
        assert validate_upload(data, "old.pdf").accepted
        text, pages = read_pdf_text(data)
        assert "NPTEL" in text and pages == 1

    def test_a_text_encoding_with_a_character_out_of_place(self) -> None:
        """PDFium skips the character and unpacks the rest; Python refuses the stream."""
        data = certificate_with(
            stream_object(b"87cURD]i,\x00\x00\"Ebo80~>", b"/Filter [/ASCII85Decode /FlateDecode]")
        )
        assert not measure(data).listed

    def test_more_objects_than_are_listed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(unpacking, "MAX_OBJECTS", 3)
        measured = measure(make_pdf(NPTEL_CERTIFICATE_TEXT))
        assert measured.refusal == "" and not measured.listed

    def test_bytes_that_only_start_like_a_pdf(self) -> None:
        measured = measure(b"%PDF-1.4\nnot a document at all")
        assert measured.refusal == "" and not measured.listed


class TestTheMeasurementIsRemembered:
    def test_the_same_bytes_are_measured_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[int] = []
        real = unpacking._listed

        def counted(data: bytes) -> None:
            calls.append(len(data))
            real(data)

        monkeypatch.setattr(unpacking, "_listed", counted)
        data = make_pdf(NPTEL_CERTIFICATE_TEXT)
        assert measure(data) is measure(data)
        assert len(calls) == 1

    def test_only_so_many_are_kept(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(unpacking, "MEASURES_KEPT", 2)
        for line in ("one", "two", "three"):
            measure(make_pdf([line]))
        assert len(unpacking._MEASURES) == 2

    def test_the_log_names_the_document_and_nobody(
        self, small_limits: None, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A refusal attaches to a file. Its hash is in the log; no name is (rule 8)."""
        data = certificate_with(picture(100 * KILOBYTE))
        with caplog.at_level(logging.WARNING, logger="src.extraction.unpacking"):
            validate_upload(data, "Asha Verma 12416912.pdf")
        (line,) = [record.getMessage() for record in caplog.records]
        assert hashlib.sha256(data).hexdigest()[:12] in line
        assert "Asha" not in line and "12416912" not in line


# --------------------------------------------------------------------------
# What a refused file is told, and what never opens it
# --------------------------------------------------------------------------


class TestTheRefusal:
    def test_it_is_a_sentence_the_sender_can_act_on(self, small_limits: None) -> None:
        verdict = validate_upload(certificate_with(picture(100 * KILOBYTE)), "cert.pdf")
        assert verdict.accepted is False
        assert verdict.reason == REFUSAL
        assert "Save the page again" in REFUSAL

    def test_it_says_nothing_about_the_document_or_its_sender(self) -> None:
        lowered = REFUSAL.lower()
        for word in FORBIDDEN:
            assert word not in lowered, word

    def test_another_extension_does_not_skip_it(self, small_limits: None) -> None:
        data = certificate_with(picture(100 * KILOBYTE))
        for name in ("cert.png", "cert.jpg", "cert", ""):
            assert validate_upload(data, name).accepted is False, name

    def test_the_reading_is_a_refusal_and_not_a_scan_to_be_read(self, small_limits: None) -> None:
        extraction = extract(certificate_with(picture(100 * KILOBYTE)), filename="cert.pdf")
        assert extraction.route is ExtractionRoute.FAILED
        assert [flag.code for flag in extraction.flags] == ["UPLOAD_REJECTED"]
        assert extraction.flags[0].message == REFUSAL

    def test_a_photograph_is_not_asked_for_a_pdf_parser(self) -> None:
        """The check is for PDFs. A picture is accepted or refused as before."""
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        assert validate_upload(png, "photo.png").accepted
        assert not unpacking._MEASURES


class TestWhatPDFiumIsGiven:
    """A file past the limits reaches PDFium in neither way of running it.

    PDFium draws in a helper process (tests/test_pdfium_helper.py); switched off,
    it draws inside the server as it used to. ``given`` watches both.
    """

    @pytest.fixture(autouse=True)
    def no_ocr_engine(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Stand-ins for the OCR engine: these tests are about what is drawn, not read."""
        monkeypatch.setattr(ocr, "available", lambda: True)
        monkeypatch.setattr(ocr, "_read_page", lambda frame: ("", 0.0))
        monkeypatch.setattr(ocr, "_run", lambda frame: ("", 0.0))

    def read_with_every_reader(self, data: bytes) -> None:
        """Each of the five places that have PDFium draw or walk a PDF."""
        assert qr.read_codes(data, "pdf") is not None
        assert links.read_link_annotations(data, "pdf") == ()
        assert features._render(data, "pdf") is None
        assert ocr.read_scanned_pdf(data) == ("", 0.0, 0)
        assert ocr.read_enlarged(data, "pdf") is None

    @pytest.mark.parametrize("helper", ["1", "0"])
    def test_an_ordinary_file_is_drawn(
        self, helper: str, given: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER", helper)
        assert len(page_pictures(make_scan(), 1, 1.0)) == 1
        assert len(given) == 1

    @pytest.mark.parametrize("helper", ["1", "0"])
    def test_a_refused_file_is_not(
        self, helper: str, small_limits: None, given: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PDFIUM_HELPER", helper)
        data = certificate_with(picture(100 * KILOBYTE))
        with pytest.raises(UnpacksTooLarge):
            page_pictures(data, 1, 1.0)
        self.read_with_every_reader(data)
        assert given == []

    def test_a_file_that_could_not_be_measured_is_drawn_only_in_the_helper(
        self, given: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Inside the server nothing stops PDFium once it has a file. The helper can be stopped."""
        data = certificate_with(
            stream_object(lzw_encode(b"ABCABCABD" * 700), b"/Filter /LZWDecode")
        )
        assert not measure(data).listed

        monkeypatch.setenv("PDFIUM_HELPER", "0")
        with pytest.raises(UnpacksTooLarge):
            page_pictures(data, 1, 1.0)
        assert given == []

        monkeypatch.setenv("PDFIUM_HELPER", "1")
        assert len(page_pictures(data, 1, 1.0)) == 1
        assert len(given) == 1

    def test_no_other_file_of_this_project_opens_pdfium(self) -> None:
        """The helper is the only place PDFium is handed a file, and the guard its only door."""
        openers = [
            path.relative_to(PROJECT).as_posix()
            for folder in ("src", "scripts")
            for path in (PROJECT / folder).rglob("*.py")
            if "PdfDocument(" in path.read_text(encoding="utf-8")
        ]
        assert openers == ["src/extraction/pdfium_helper.py"]
        askers = [
            path.relative_to(PROJECT).as_posix()
            for folder in ("src", "scripts")
            for path in (PROJECT / folder).rglob("*.py")
            if "pdfium_helper.answer(" in path.read_text(encoding="utf-8")
            or "_HELPER.ask(" in path.read_text(encoding="utf-8")
        ]
        assert askers == ["src/extraction/pdfium_guard.py"]


class TestTheReadersUnderTheLimit:
    def test_the_text_layer_stops_at_the_allowance(self, small_limits: None) -> None:
        """A page whose own contents unpack past the limit has no text read from it."""
        big_page = stream_object(
            zlib.compress(_content_stream(NPTEL_CERTIFICATE_TEXT) + b"\n" + b" " * (40 * KILOBYTE)),
            b"/Filter /FlateDecode",
        )
        data = certificate_with(big_page, contents=b"6 0 R")
        assert read_pdf_text(data) == ("", 0)

    def test_the_same_page_inside_the_limit_is_read(self) -> None:
        big_page = stream_object(
            zlib.compress(_content_stream(NPTEL_CERTIFICATE_TEXT) + b"\n" + b" " * (40 * KILOBYTE)),
            b"/Filter /FlateDecode",
        )
        text, pages = read_pdf_text(certificate_with(big_page, contents=b"6 0 R"))
        assert "NPTEL" in text and pages == 1

    def test_the_picture_reader_skips_a_picture_past_the_ceiling(
        self, small_limits: None
    ) -> None:
        """Skipped, as a picture it cannot read always was; the page is still a page."""
        too_big = picture(100 * KILOBYTE)
        data = certificate_with(
            too_big,
            page_entries=b"/Resources << /Font << /F1 5 0 R >> /XObject << /Im1 6 0 R >> >>",
        )
        assert extract_visual_assets(data) == {}


class TestWhatAReadingMayBuild:
    """Unpacked bytes are counted once. What pdfminer makes of them is counted here.

    A character on a page becomes an object of about two kilobytes, so a page of
    a few kilobytes that spells a million of them is the same attack as a stream
    that unpacks to gigabytes, with no compression involved at all.
    """

    def test_a_page_inside_the_limit_is_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        text, pages = read_pdf_text(make_pages([letters(300)]))
        assert text.count("A") == 300 and pages == 1

    def test_a_page_of_more_objects_than_a_page_holds_has_no_text_layer(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        with caplog.at_level(logging.WARNING):
            assert read_pdf_text(make_pages([letters(2000)])) == ("", 0)
        assert "more objects than a page holds" in caplog.text

    def test_one_long_string_is_counted_by_the_character(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One operator, two thousand characters: the count is of what is built."""
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        one_string = b"BT /F1 6 Tf 1 0 0 1 20 700 Tm (" + b"A" * 2000 + b")Tj ET"
        assert len(one_string) < 2100
        assert read_pdf_text(make_pages([one_string])) == ("", 0)

    def test_lines_are_counted_as_letters_are(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        strokes = letters(10) + b" " + b"0 0 m 9 9 l S " * 2000
        assert read_pdf_text(make_pages([strokes])) == ("", 0)

    def test_each_page_has_a_count_of_its_own(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Three hundred letters a page, a limit of five hundred a page: both pages are read."""
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        text, pages = read_pdf_text(make_pages([letters(300), letters(300)]))
        assert text.count("A") == 600 and pages == 2

    def test_a_reading_has_a_count_of_its_own(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(unpacking, "MAX_READING_OBJECTS", 500)
        assert read_pdf_text(make_pages([letters(300), letters(300)])) == ("", 0)

    def test_a_form_drawn_over_and_over_is_counted_each_time(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        data = make_pages([b"/Fm Do " * 2000], forms={"Fm": letters(1)})
        assert read_pdf_text(data) == ("", 0)

    def test_forms_that_draw_forms_are_stopped(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Five forms, each drawing the next ten times: a hundred thousand drawings
        from a file of two kilobytes, and nothing on any of them."""
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 2000)
        forms = {f"F{level}": f"/F{level + 1} Do ".encode() * 10 for level in range(1, 5)}
        forms["F5"] = b""
        data = make_pages([b"/F1 Do " * 10], forms=forms)
        assert len(data) < 3 * KILOBYTE
        with caplog.at_level(logging.WARNING):
            assert read_pdf_text(data) == ("", 0)
        assert "more objects than a page holds" in caplog.text

    def test_a_form_parsed_over_and_over_is_counted_by_its_bytes(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Two kilobytes that draw nothing, drawn two hundred times: few objects, much parsing."""
        monkeypatch.setattr(unpacking, "MAX_SERVED_BYTES", 50 * KILOBYTE)
        data = make_pages([b"/Fm Do " * 200], forms={"Fm": b"q Q " * 500})
        with caplog.at_level(logging.WARNING):
            assert read_pdf_text(data) == ("", 0)
        assert "parsed over and over" in caplog.text

    def test_the_same_file_under_the_real_limits_is_read(self) -> None:
        data = make_pages([letters(40) + b" /Fm Do " * 200], forms={"Fm": b"q Q " * 500})
        text, pages = read_pdf_text(data)
        assert text.count("A") == 40 and pages == 1

    def test_the_picture_reader_is_held_to_the_same_page_count(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        assert extract_visual_assets(make_pages([letters(2000)])) == {}

    def test_a_page_is_let_go_once_it_is_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """One page of objects in memory at a time, not forty."""
        import pdfplumber.page

        closed: list[int] = []
        real = pdfplumber.page.Page.close

        def counted(page) -> None:
            closed.append(page.page_number)
            real(page)

        monkeypatch.setattr(pdfplumber.page.Page, "close", counted)
        read_pdf_text(make_pages([letters(5), letters(5), letters(5)]))
        assert closed[:3] == [1, 2, 3]

    def test_outside_a_reading_nothing_is_counted(self) -> None:
        """The stand-ins do what pdfminer's own two do when no reading is under way."""
        ours = LTContainer((0, 0, 1, 1))
        theirs = LTContainer((0, 0, 1, 1))
        for item in ("a", "b", "c"):
            ours.add(item)
            unpacking.PDFMINER_ADD(theirs, item)
        assert ours._objs == theirs._objs == ["a", "b", "c"]

        packed = zlib.compress(b"page " * 100)
        first = PDFStream({"Filter": LIT("FlateDecode")}, packed)
        second = PDFStream({"Filter": LIT("FlateDecode")}, packed)
        assert first.get_data() == unpacking.PDFMINER_GET_DATA(second) == b"page " * 100
        assert first.get_data() is first.get_data()


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts each time pdfplumber is given a file to open, and lets it."""
    import pdfplumber

    times: list[int] = []
    really_open = pdfplumber.open

    def counted(*args: object, **kwargs: object) -> object:
        times.append(1)
        return really_open(*args, **kwargs)

    monkeypatch.setattr(pdfplumber, "open", counted)
    return times


class TestAFileAReadingWasStoppedOn:
    """The same bytes are stopped at the same place, so they are parsed that far once.

    Getting to the count is the cost. On 13 November 2026 the real server took
    9.5 s to reach it on a file of 2 KB whose forms draw forms, and read the
    upload three times over - for its fields, for the address printed on it, for
    the pictures on its first page: 28 s of an upload slot for each sending.
    """

    def stopped(self, monkeypatch: pytest.MonkeyPatch) -> bytes:
        """A page past a small limit, read once; then the limit is lifted again.

        With the limit back, only the memory of that reading can stop the next.
        """
        dense = make_pages([letters(2000)])
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        assert read_pdf_text(dense) == ("", 0)
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 150_000)
        return dense

    def test_it_is_not_opened_a_second_time(
        self,
        monkeypatch: pytest.MonkeyPatch,
        opened: list[int],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        dense = self.stopped(monkeypatch)
        assert len(opened) == 1
        with caplog.at_level(logging.WARNING):
            assert read_pdf_text(dense) == ("", 0)
        assert len(opened) == 1
        assert "more objects than a page holds, as an earlier reading of this file found" in (
            caplog.text
        )

    def test_the_reader_of_its_pictures_does_not_open_it_either(
        self, monkeypatch: pytest.MonkeyPatch, opened: list[int]
    ) -> None:
        dense = self.stopped(monkeypatch)
        assert extract_visual_assets(dense) == {}
        assert len(opened) == 1

    def test_a_file_of_other_bytes_is_read_as_ever(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.stopped(monkeypatch)
        text, pages = read_pdf_text(make_pages([letters(1999)]))
        assert text.count("A") == 1999 and pages == 1

    def test_a_reading_that_failed_some_other_way_is_tried_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only a count that was passed is a fact about the bytes."""
        import pdfplumber

        page = make_pages([letters(300)])
        really_open = pdfplumber.open
        tries: list[int] = []

        def fails_once(*args: object, **kwargs: object) -> object:
            tries.append(1)
            if len(tries) == 1:
                raise OSError("something that passes")
            return really_open(*args, **kwargs)

        monkeypatch.setattr(pdfplumber, "open", fails_once)
        assert read_pdf_text(page) == ("", 0)
        text, _pages = read_pdf_text(page)
        assert text.count("A") == 300

    def test_a_reading_that_was_not_stopped_leaves_nothing_behind(self) -> None:
        read_pdf_text(make_pages([letters(300)]))
        read_pdf_text(b"%PDF-1.4\nnot a document at all")
        assert not unpacking._STOPPED

    def test_only_so_many_are_remembered(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(unpacking, "STOPPED_KEPT", 2)
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        files = [make_pages([letters(2000 + extra)]) for extra in range(3)]
        for data in files:
            assert read_pdf_text(data) == ("", 0)
        kept = list(unpacking._STOPPED)
        assert kept == [hashlib.sha256(data).hexdigest() for data in files[1:]]

    def test_measuring_a_file_is_not_a_reading_of_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The measure at the door has its own ceilings and remembers its own answers."""
        dense = self.stopped(monkeypatch)
        assert measure(dense).refusal == ""


class TestThroughTheApi:
    def test_an_upload_a_reading_is_stopped_on_is_parsed_once_and_not_three_times(
        self, client: TestClient, opened: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(unpacking, "MAX_PAGE_OBJECTS", 500)
        monkeypatch.setattr(ocr, "available", lambda: False)
        headers = sign_in(client, "student", "anon-unpack-3")
        response = client.post(
            "/api/extract",
            files={"file": ("cert.pdf", make_pages([letters(2600)]), "application/pdf")},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert len(opened) == 1

    def test_an_upload_past_the_limit_comes_back_as_a_refusal(
        self, small_limits: None, client: TestClient, given: list[int]
    ) -> None:
        headers = sign_in(client, "student", "anon-unpack-1")
        response = client.post(
            "/api/extract",
            files={
                "file": ("cert.pdf", certificate_with(picture(100 * KILOBYTE)), "application/pdf")
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        flags = body.get("flags") or body.get("extraction", {}).get("flags") or []
        assert REFUSAL in [flag["message"] for flag in flags]
        assert given == []

    def test_it_cannot_be_attached_to_a_nomination(
        self, small_limits: None, client: TestClient
    ) -> None:
        headers = sign_in(client, "student", "anon-unpack-2")
        nomination_id = create(client, headers)
        response = client.post(
            f"/api/nominations/{nomination_id}/evidence",
            files={
                "file": ("cert.pdf", certificate_with(picture(100 * KILOBYTE)), "application/pdf")
            },
            headers=headers,
        )
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == REFUSAL
