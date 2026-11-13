"""How much a PDF may unpack to, measured before any reader opens it.

A PDF keeps most of what it holds compressed, and a compressed stream does not say
how large it becomes. Ten megabytes of zeros packed with Flate are about ten
gigabytes once unpacked, so a file inside the upload limit can ask for more memory
than this machine has. Neither reader this project uses stops that on its own:

* pdfminer (under pdfplumber, the text layer) calls ``zlib.decompress`` with no
  ceiling. Its fallback for a damaged stream adds to a byte string one input byte
  at a time, its LZW table grows for ever, its run-length decoder builds a Python
  list with eight bytes for every byte of output, and its PNG predictor allocates
  ``/Columns`` zeros before it looks at the data - a 500-byte file declaring two
  thousand million columns is enough (read in pdfminer.six 20260107).
* PDFium (under pypdfium2: drawing a page for OCR, QR codes and links) keeps
  every chunk it inflates until the stream ends. Its one-gibibyte constant trims
  the result afterwards; it does not stop the inflating (read in
  ``core/fxcodec/flate/flatemodule.cpp`` at chromium/7999, the revision
  pypdfium2 5.13 ships). When PDFium runs out of memory the process is ended, not
  given an exception - and that process is the whole server.

So there are three things here, and each is the only one of its kind:

1. ``PDFStream.decode`` is replaced (``install``) by one that unpacks under a
   ceiling at every step. It is the floor: whatever calls pdfminer in this
   process, no stream grows past the limit. Beside it, what pdfminer builds from
   the unpacked bytes is counted too (``Allowance``): sixteen kilobytes of file
   can spell sixteen million characters, and each becomes an object of about two
   kilobytes.
2. ``measure`` unpacks every stream of an uploaded PDF once, under the same
   ceilings, before anything else reads it. ``security.validate_upload`` refuses
   the file on its answer, in a sentence the sender can act on.
3. ``pdfium_guard`` asks ``measure`` again before PDFium is given the bytes, so
   a page that reached the store some other way is still never drawn past a
   limit.

Refusing is said of the file's format, as the megapixel limit on a photograph
is. It says nothing about what the document claims, and nothing about whoever
sent it (design rules §2, rules 2 and 8).

What this does not do, stated here rather than found out later. It bounds what
compression can multiply; it does not bound how long a hostile page takes to
draw. A page can still ask PDFium for work that no size limit sees - forms that
draw forms, a picture codec with its own arithmetic. The answer to that is PDFium
in a process of its own with a memory limit and a clock, which is where it now
runs (``pdfium_guard``, ``pdfium_helper``; design rules §5).
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import threading
import zlib
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import islice
from typing import Any

from pdfminer import settings
from pdfminer.ascii85 import ascii85decode, asciihexdecode
from pdfminer.layout import LTContainer
from pdfminer.lzw import CorruptDataError, LZWDecoder
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfexceptions import PDFException, PDFNotImplementedError
from pdfminer.pdfinterp import LITERAL_IMAGE
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import (
    LITERAL_CRYPT,
    LITERALS_ASCII85_DECODE,
    LITERALS_ASCIIHEX_DECODE,
    LITERALS_CCITTFAX_DECODE,
    LITERALS_DCT_DECODE,
    LITERALS_FLATE_DECODE,
    LITERALS_JBIG2_DECODE,
    LITERALS_JPX_DECODE,
    LITERALS_LZW_DECODE,
    LITERALS_RUNLENGTH_DECODE,
    PDFStream,
    int_value,
    resolve1,
)
from pdfminer.utils import apply_png_predictor, apply_tiff_predictor

logger = logging.getLogger(__name__)

MEGABYTE = 1024 * 1024

# --------------------------------------------------------------------------
# The limits, and where each number comes from
# --------------------------------------------------------------------------

# One stream, after any one of its filters. The largest stream in the PDFs held on
# the development machine on 13 November 2026 was a certificate's full-page
# picture, 3508 x 2481 pixels in colour: 24.9 MB from a 0.21 MB file. 64 MB passes
# an A4 page scanned at 400 dots an inch (46 MB) and an A3 page at 300 (52 MB).
MAX_STREAM_BYTES = 64 * MEGABYTE

# Everything in one file that is not a picture - page contents, fonts, the file's
# own tables - added together. This is the number that matters most, because it is
# what a reader turns into objects: PDFium measured 52 MB of memory for each
# megabyte of small text operators (13 November 2026), so 16 MB is about 0.8 GB at
# the very worst. The largest such stream in the same PDFs was 0.34 MB.
MAX_OTHER_BYTES = 16 * MEGABYTE

# The whole file, pictures included: ten full-page colour pictures at 300 dots an
# inch. It also bounds how long measuring a file can take.
MAX_DOCUMENT_BYTES = 256 * MEGABYTE

# Filters on one stream. Real files use one, or two when the first is a text
# encoding around the second; the PDFs measured used one throughout.
MAX_FILTERS = 4

# Bytes handed to the decoders written in Python (LZW, run-length, and ASCII85,
# which the standard library does in Python), per reading of a file: they cost up
# to a microsecond a byte, so this is a bound on time. A file cannot hold more
# than the upload limit of them to begin with.
MAX_SLOW_BYTES = 12 * MEGABYTE

# pdfminer's PNG predictor allocates this many zeros before reading a row. No
# page is a hundred thousand pixels wide.
MAX_PREDICTOR_COLUMNS = 100_000

# An LZW code is at most twelve bits, so entries past this one cannot be asked
# for. pdfminer goes on adding them.
LZW_TABLE_ENTRIES = 4096

# The most objects listed in one file while measuring it. A forty-page statement
# has a few thousand.
MAX_OBJECTS = 100_000

# Pages whose contents are looked up by name while measuring: as many as the text
# layer is read from (pipeline.MAX_TEXT_PAGES), and far more than PDFium is asked
# to draw.
MAX_CONTENT_PAGES = 40

# The objects pdfminer may build from one page, and from one reading of a file:
# every character, line, rectangle and picture on the page, and every form drawn.
# Measured on 13 November 2026, a character costs 25 microseconds and about 2 KB
# by the time pdfplumber has it as a dictionary, so a page stops at about four
# seconds and 300 MB, and a reading at about fifteen seconds. In the PDFs on the
# development machine the densest page builds 5,292 objects, and the longest
# reading - thirty-seven pages - 43,261.
MAX_PAGE_OBJECTS = 150_000
MAX_READING_OBJECTS = 600_000

# Bytes handed to pdfminer's parsers in one reading, counting a stream each time
# it is asked for. A form drawn a thousand times is unpacked once and parsed a
# thousand times; this is what counts the other nine hundred and ninety-nine.
MAX_SERVED_BYTES = 2 * MAX_OTHER_BYTES

# What the sender is told. One sentence for every limit: which of them a file
# passed is of no use to its sender, and the log line carries it for whoever runs
# the server.
REFUSAL = (
    "This PDF holds far more data than a file of its size normally does, so it "
    "was not opened. Save the page again as an ordinary PDF, or send a photo or "
    "scan of it."
)


class UnpacksTooLarge(Exception):
    """A stream, or a file's streams together, would unpack past a limit.

    Not a ``zlib.error`` and not a pdfminer exception, on purpose: pdfminer catches
    those in places and carries on with the next stream, and carrying on is exactly
    what a limit is there to prevent.
    """


class TooMuchToRead(Exception):
    """One reading asked pdfminer to build, or to parse again, more than a page holds.

    Raised inside pdfminer while it reads a page. pdfplumber wraps it in an
    exception of its own, and the reading that asked for the page treats it as it
    treats any page that cannot be parsed: no text layer.
    """


class _CannotMeasure(Exception):
    """A step that cannot be measured the way PDFium would unpack it."""


# --------------------------------------------------------------------------
# The decoders, each with a ceiling
# --------------------------------------------------------------------------

# Compressed bytes given to zlib in one call. Small, so that when a stream turns
# out to be damaged the stretch that has to be gone over again is short.
INFLATE_STEP = 16 * 1024


def inflate(data: bytes | memoryview, limit: int) -> tuple[bytes, bool]:
    """Unpack a zlib stream, stopping with ``UnpacksTooLarge`` past ``limit`` bytes.

    Returns what was unpacked and whether the stream reached its own end. A
    stream that is cut short or damaged gives everything before the damage, which
    is what PDFium keeps too. pdfminer gives the same for a stream damaged in its
    last three bytes - a wrong checksum, which real certificates have - and nothing
    at all for one damaged earlier.

    Memory is bounded by ``limit``: each call to zlib is told how many bytes are
    still allowed, and not one more is produced.
    """
    limit = max(limit, 0)  # zlib reads a ceiling of nought as no ceiling at all
    unpacker = zlib.decompressobj()
    view = memoryview(data)
    pieces: list[bytes] = []
    kept = 0
    for start in range(0, len(view), INFLATE_STEP):
        chunk = view[start : start + INFLATE_STEP]
        before = unpacker.copy()
        try:
            piece = unpacker.decompress(chunk, limit + 1 - kept)
        except zlib.error:
            # A failed call returns nothing, including what it had unpacked before
            # the damage. The same bytes again from the saved state, one at a
            # time, recover exactly that.
            unpacker = before
            for index in range(len(chunk)):
                try:
                    piece = unpacker.decompress(chunk[index : index + 1], limit + 1 - kept)
                except zlib.error:
                    break
                kept += len(piece)
                pieces.append(piece)
                if kept > limit:
                    raise _past(limit) from None
            return b"".join(pieces), False
        kept += len(piece)
        pieces.append(piece)
        if kept > limit:
            raise _past(limit)
        if unpacker.eof:
            break
    return b"".join(pieces), unpacker.eof


def _past(limit: int) -> UnpacksTooLarge:
    """The exception for a step that would unpack past ``limit`` bytes."""
    return UnpacksTooLarge(f"a stream unpacks past {limit / MEGABYTE:.0f} MB")


class _BoundedLZW(LZWDecoder):
    """pdfminer's LZW decoder with an end to its table and to its output.

    The bit reader and the code table are pdfminer's own, so a stream decodes to
    exactly what it did. Two things differ. Table entries past the last one a
    twelve-bit code can name are dropped as they are added; and the loop here does
    not build the table's printed form for a debug line on every code, which is
    what made one megabyte of codes take minutes.
    """

    def unpacked(self, limit: int) -> bytes:
        """Everything the codes spell, or ``UnpacksTooLarge`` past ``limit`` bytes."""
        output = bytearray()
        while True:
            try:
                code = self.readbits(self.nbits)
            except EOFError:
                break
            try:
                output += self.feed(code)
            except CorruptDataError:
                break
            if len(self.table) > LZW_TABLE_ENTRIES:
                del self.table[LZW_TABLE_ENTRIES:]
            if len(output) > limit:
                raise _past(limit)
        return bytes(output)


def run_length(data: bytes, limit: int) -> bytes:
    """Unpack run-length data, stopping with ``UnpacksTooLarge`` past ``limit`` bytes.

    The format (ISO 32000-1, 7.4.5): a length byte below 128 is followed by that
    many bytes plus one, copied as they are; a length byte above 128 is followed
    by one byte, repeated 257 minus that many times; 128 ends the data. A run cut
    short by the end of the data ends the output there, where pdfminer raises from
    inside its loop.
    """
    output = bytearray()
    position = 0
    size = len(data)
    while position < size:
        length = data[position]
        position += 1
        if length == 128:
            break
        if length < 128:
            output += data[position : position + length + 1]
            position += length + 1
        elif position < size:
            output += data[position : position + 1] * (257 - length)
            position += 1
        if len(output) > limit:
            raise _past(limit)
    return bytes(output)


def _within(data: bytes, limit: int) -> bytes:
    """``data``, or ``UnpacksTooLarge`` when it is longer than ``limit``."""
    if len(data) > limit:
        raise _past(limit)
    return data


# --------------------------------------------------------------------------
# One reading of one document
# --------------------------------------------------------------------------


@dataclass
class Allowance:
    """What one reading of one document may still unpack."""

    left: int
    slow_left: int
    served_left: int
    page_objects_left: int
    objects_left: int
    spent: int = 0
    # Why the reading was stopped, once it has been. It stays set: pdfplumber
    # wraps whatever pdfminer raises in an exception of its own, so the caller
    # asks the allowance, not the exception.
    stopped: str = ""

    def new_page(self) -> None:
        """Start counting a page's objects afresh; the reading's own count goes on."""
        self.page_objects_left = MAX_PAGE_OBJECTS

    def stop(self, why: str) -> None:
        """Remember why this reading was stopped, and let nothing further be unpacked."""
        self.left = 0
        self.stopped = self.stopped or why


_ALLOWANCE: ContextVar[Allowance | None] = ContextVar("unpacking_allowance", default=None)

# The files a reading was stopped on and came to nothing, by SHA-256, with why.
# The same bytes are stopped at the same place every time, and getting there is
# the cost: on 13 November 2026 a file of 2 KB whose forms draw forms took 9.5 s
# to reach the count of a page's objects, and one upload is read three times over
# - for its fields, for the address printed on it, for the pictures on its first
# page - so it held an upload slot for 28 s. The readings after the first, and
# the same file sent again, are not begun.
_STOPPED: OrderedDict[str, str] = OrderedDict()
_STOPPED_LOCK = threading.Lock()
STOPPED_KEPT = 256


@contextmanager
def one_document(data: bytes | None = None) -> Iterator[Allowance]:
    """Everything pdfminer unpacks inside this block counts against one allowance.

    Without it each stream is still held to ``MAX_OTHER_BYTES`` on its own; with
    it, so is their sum. Every place this project opens a PDF with pdfplumber
    does so inside one.

    Given the file's bytes, a reading that is stopped and fails is remembered,
    and the next reading of the same bytes is not begun: ``TooMuchToRead`` is
    raised here, before anything is opened, and the reader that asked takes it
    as it took the first - a file it could not parse. Only a reading that
    failed is remembered: where pdfminer went on past a stream it could not
    unpack, the reading it gave is the one every later reading gives too.
    """
    digest = hashlib.sha256(data).hexdigest() if data is not None else ""
    if digest:
        with _STOPPED_LOCK:
            before = _STOPPED.get(digest, "")
        if before:
            raise TooMuchToRead(f"{before}, as an earlier reading of this file found")
    allowance = Allowance(
        left=MAX_OTHER_BYTES,
        slow_left=MAX_SLOW_BYTES,
        served_left=MAX_SERVED_BYTES,
        page_objects_left=MAX_PAGE_OBJECTS,
        objects_left=MAX_READING_OBJECTS,
    )
    token = _ALLOWANCE.set(allowance)
    failed = False
    try:
        yield allowance
    except BaseException:
        failed = True
        raise
    finally:
        _ALLOWANCE.reset(token)
        if digest and failed and allowance.stopped:
            with _STOPPED_LOCK:
                _STOPPED[digest] = allowance.stopped
                while len(_STOPPED) > STOPPED_KEPT:
                    _STOPPED.popitem(last=False)


def _spend_slow(count: int) -> None:
    """Count ``count`` bytes about to be given to a decoder written in Python."""
    allowance = _ALLOWANCE.get()
    left = MAX_SLOW_BYTES if allowance is None else allowance.slow_left
    if count > left:
        raise UnpacksTooLarge("more LZW, run-length or ASCII85 data than one file holds")
    if allowance is not None:
        allowance.slow_left -= count


def _unpacked(stream: PDFStream, limit: int) -> bytes:
    """One stream's bytes after its filters and predictor, no step larger than ``limit``.

    The order and the meaning of every branch are ``PDFStream.decode``'s. What
    differs: every step has a ceiling; a damaged Flate stream gives what came
    before the damage (``inflate``); and a CCITT fax picture is left packed, as
    JPEG, JBIG2 and JPEG 2000 pictures already are - pdfminer unpacks it with a
    decoder that allocates the declared width before reading anything, and nothing
    in this project reads the result.
    """
    data = stream.rawdata
    assert data is not None
    if stream.decipher:
        assert stream.objid is not None
        assert stream.genno is not None
        data = stream.decipher(stream.objid, stream.genno, data, stream.attrs)
    filters = stream.get_filters()
    if len(filters) > MAX_FILTERS:
        raise UnpacksTooLarge(f"a stream names {len(filters)} filters")
    for name, params in filters:
        if name in LITERALS_FLATE_DECODE:
            data, whole = inflate(data, limit)
            if not whole:
                if settings.STRICT:
                    raise PDFException("Invalid zlib bytes")
                logger.info("A damaged Flate stream was read up to the damage.")
        elif name in LITERALS_LZW_DECODE:
            _spend_slow(len(data))
            data = _BoundedLZW(io.BytesIO(data)).unpacked(limit)
        elif name in LITERALS_ASCII85_DECODE:
            _spend_slow(len(data))
            data = _within(ascii85decode(data), limit)
        elif name in LITERALS_ASCIIHEX_DECODE:
            data = asciihexdecode(data)
        elif name in LITERALS_RUNLENGTH_DECODE:
            _spend_slow(len(data))
            data = run_length(data, limit)
        elif name in _PICTURE_CODECS:
            pass
        elif name == LITERAL_CRYPT:
            raise PDFNotImplementedError("/Crypt filter is unsupported")
        else:
            raise PDFNotImplementedError(f"Unsupported filter: {name!r}")
        data = _unpredicted(params, data)
    # A stream with no filter at all is counted like any other.
    return _within(data, limit)


# Filters that are a picture's own format. The bytes are passed on as they are.
_PICTURE_CODECS = (
    *LITERALS_DCT_DECODE,
    *LITERALS_CCITTFAX_DECODE,
    *LITERALS_JBIG2_DECODE,
    *LITERALS_JPX_DECODE,
)


def _unpredicted(params: Any, data: bytes) -> bytes:
    """Undo a TIFF or PNG predictor, as ``PDFStream.decode`` does, refusing absurd rows."""
    if not params or "Predictor" not in params:
        return data
    predictor = int_value(params["Predictor"])
    if predictor == 1:
        return data
    if predictor != 2 and predictor < 10:
        raise PDFNotImplementedError(f"Unsupported predictor: {predictor!r}")
    colors = int_value(params.get("Colors", 1))
    columns = int_value(params.get("Columns", 1))
    bits = int_value(params.get("BitsPerComponent", 8))
    if columns > MAX_PREDICTOR_COLUMNS:
        raise UnpacksTooLarge(f"a predictor declares {columns} columns")
    if predictor == 2:
        return apply_tiff_predictor(colors, columns, bits, data)
    return apply_png_predictor(predictor, colors, columns, bits, data)


def _decode(stream: PDFStream) -> None:
    """``PDFStream.decode`` with a ceiling. Installed in its place by ``install``."""
    assert stream.data is None and stream.rawdata is not None, str(
        (stream.data, stream.rawdata)
    )
    allowance = _ALLOWANCE.get()
    room = MAX_OTHER_BYTES if allowance is None else allowance.left
    try:
        data = _unpacked(stream, room)
    except UnpacksTooLarge as error:
        if allowance is not None:
            allowance.stop(str(error))
        raise
    if allowance is not None:
        allowance.left -= len(data)
        allowance.spent += len(data)
    stream.data = data
    stream.rawdata = None


def picture_bytes(stream: PDFStream) -> bytes:
    """One picture's bytes, unpacked under the picture ceiling and not kept on the stream.

    ``stream.get_data()`` would hold every picture of a page in memory until the
    document closes, and would count each against the allowance for everything
    that is not a picture.
    """
    if stream.data is not None:
        return stream.data
    return _unpacked(stream, MAX_STREAM_BYTES)


def _get_data(stream: PDFStream) -> bytes:
    """``PDFStream.get_data``, counting what is handed to a parser every time it is.

    Unpacking is counted once, in ``_decode``. Parsing is not done once: a form is
    parsed each time a page draws it, from bytes that were unpacked the first
    time. Inside a reading, every hand-over counts against ``MAX_SERVED_BYTES``.
    """
    if stream.data is None:
        stream.decode()
        assert stream.data is not None
    allowance = _ALLOWANCE.get()
    if allowance is not None:
        allowance.served_left -= len(stream.data)
        if allowance.served_left < 0:
            allowance.stop("the same streams are parsed over and over")
            raise TooMuchToRead(allowance.stopped)
    return stream.data


def _add(container: LTContainer, item: Any) -> None:
    """``LTContainer.add``, counting each object pdfminer builds from a page.

    Everything a page shows arrives here: a character, a line, a picture, a form
    as it is drawn. Inside a reading each one counts against the page and against
    the reading; outside one nothing is counted, and what is left is the one line
    this replaces.
    """
    allowance = _ALLOWANCE.get()
    if allowance is not None:
        allowance.page_objects_left -= 1
        allowance.objects_left -= 1
        if allowance.page_objects_left < 0 or allowance.objects_left < 0:
            allowance.stop("a page builds more objects than a page holds")
            raise TooMuchToRead(allowance.stopped)
    container._objs.append(item)


# pdfminer's own three, kept so a test can show the stand-ins agree with them
# inside the limits, and can pin the source they were written against
# (tests/test_unpacking.py).
PDFMINER_DECODE = PDFStream.decode
PDFMINER_GET_DATA = PDFStream.get_data
PDFMINER_ADD = LTContainer.add


def install() -> None:
    """Put the bounded decoder and the two counters in place of pdfminer's own.

    Safe to call again.
    """
    PDFStream.decode = _decode  # type: ignore[method-assign]
    PDFStream.get_data = _get_data  # type: ignore[method-assign]
    LTContainer.add = _add  # type: ignore[method-assign]


install()


# --------------------------------------------------------------------------
# Measuring a file before anything opens it
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Measure:
    """What measuring one PDF found."""

    # The sentence its sender is shown when the file is refused; empty otherwise.
    refusal: str = ""
    # False when the file's contents could not be listed and unpacked one by one:
    # it needs a password, it is too damaged for the text reader, or it uses a
    # filter whose size cannot be told the way PDFium would unpack it. Such a file
    # is not refused. PDFium is given it only where PDFium can be stopped - in
    # the helper process, never inside the server (``pdfium_guard``).
    listed: bool = True

    @property
    def passed(self) -> bool:
        """Whether every stream was measured and none was past a limit."""
        return not self.refusal and self.listed


# Where a stream's bytes begin: after the keyword and its end of line. PDFium and
# pdfminer both accept a carriage return, a line feed, or the two together.
_STREAM_OPENING = re.compile(rb"(?<!end)stream(?:\r\n|\n|\r)?")

# Unpacked bytes asked of zlib in one call while sweeping, which is also the most
# a damaged stream can go uncounted by.
SWEEP_STEP = 64 * 1024

# The sweep gives up on a file that makes it read this many times the file's own
# length: an ordinary file is read about once.
SWEEP_PASSES = 8


def _swept(data: bytes) -> None:
    """Try every stream in the raw bytes as Flate; raise when one or all are too large.

    This looks at the file the way no parser does: wherever the word ``stream``
    stands, the bytes after it are tried as a zlib stream, whatever the dictionary
    in front says the filter is and whether or not any table lists the object. It
    is what catches a plain Flate stream that the listing below cannot see, and it
    is all it catches - a stream wrapped in a text encoding, or encrypted, is left
    to the listing.
    """
    view = memoryview(data)
    total = 0
    fed_left = SWEEP_PASSES * len(data) + MEGABYTE
    for opening in _STREAM_OPENING.finditer(data):
        unpacker = zlib.decompressobj()
        size = 0
        position = opening.end()
        try:
            while not unpacker.eof and position < len(view):
                chunk = view[position : position + INFLATE_STEP]
                position += len(chunk)
                fed_left -= len(chunk)
                pending: bytes | memoryview = chunk
                # Until the chunk is used up or the stream ends. Past its end zlib
                # goes on reporting the bytes after it as still to be read, so the
                # end has to be asked for by name or this loop never leaves.
                while pending and not unpacker.eof:
                    size += len(unpacker.decompress(pending, SWEEP_STEP))
                    if size > MAX_STREAM_BYTES:
                        raise _past(MAX_STREAM_BYTES)
                    pending = unpacker.unconsumed_tail
                if fed_left < 0:
                    raise UnpacksTooLarge("the file's streams overlap many times over")
        except zlib.error:
            pass  # not Flate, or damaged from here on: what came before is counted
        total += size
        if total > MAX_DOCUMENT_BYTES:
            raise UnpacksTooLarge(
                f"the file unpacks past {MAX_DOCUMENT_BYTES / MEGABYTE:.0f} MB in all"
            )


def _measured(stream: PDFStream) -> int:
    """How many bytes PDFium would have after this stream's filters, at the most.

    The same steps as ``_unpacked`` with three differences, each because the
    question here is what PDFium would do and not what pdfminer does. No predictor
    is undone: it makes nothing larger. ``/Crypt`` is stepped over and the first
    filter that is a picture's own format ends the unpacking, as in PDFium. And a
    step PDFium takes differently from the decoder here - LZW, whose code width it
    reads from a parameter pdfminer ignores, or text encoding with a character out
    of place, which it skips and Python refuses - raises ``_CannotMeasure``, so the
    file is not given to PDFium at all.
    """
    data = stream.rawdata
    assert data is not None
    if stream.decipher:
        assert stream.objid is not None
        assert stream.genno is not None
        data = stream.decipher(stream.objid, stream.genno, data, stream.attrs)
    filters = stream.get_filters()
    if len(filters) > MAX_FILTERS:
        raise UnpacksTooLarge(f"a stream names {len(filters)} filters")
    for name, _params in filters:
        if name in LITERALS_FLATE_DECODE:
            data, _whole = inflate(data, MAX_STREAM_BYTES)
        elif name in LITERALS_RUNLENGTH_DECODE:
            _spend_slow(len(data))
            data = run_length(data, MAX_STREAM_BYTES)
        elif name in LITERALS_ASCII85_DECODE or name in LITERALS_ASCIIHEX_DECODE:
            is_ascii85 = name in LITERALS_ASCII85_DECODE
            if is_ascii85:
                _spend_slow(len(data))
            try:
                unwrapped = ascii85decode(data) if is_ascii85 else asciihexdecode(data)
            except ValueError as error:
                raise _CannotMeasure("text encoding with a character out of place") from error
            data = _within(unwrapped, MAX_STREAM_BYTES)
        elif name in LITERALS_LZW_DECODE:
            raise _CannotMeasure("an LZW stream")
        elif name == LITERAL_CRYPT:
            continue
        else:
            break
    return len(data)


def _object_ids(document: PDFDocument) -> Iterator[int]:
    """Every object number the file's tables list, each once."""
    seen: set[int] = set()
    for table in document.xrefs:
        for object_id in table.get_objids():
            if object_id not in seen:
                seen.add(object_id)
                yield object_id


def _content_ids(document: PDFDocument) -> set[int]:
    """The object numbers of the streams the first pages name as their contents.

    A stream may call itself an image and still be what a page draws from; a
    reader goes by the page, not by the label. These are counted with everything
    that is not a picture, whatever they call themselves.
    """
    found: set[int] = set()
    for page in islice(PDFPage.create_pages(document), MAX_CONTENT_PAGES):
        for part in page.contents:
            object_id = getattr(resolve1(part), "objid", None)
            if object_id is not None:
                found.add(object_id)
    return found


def _listed(data: bytes) -> None:
    """Unpack every stream the file lists, one at a time; raise when a limit is passed."""
    with one_document() as allowance:
        document = PDFDocument(PDFParser(io.BytesIO(data)))
        as_content = _content_ids(document)
        pictures = 0
        others = 0
        for count, object_id in enumerate(_object_ids(document)):
            if count >= MAX_OBJECTS:
                raise _CannotMeasure(f"more than {MAX_OBJECTS} objects")
            try:
                item = document.getobj(object_id)
            except UnpacksTooLarge:
                raise
            except Exception:  # noqa: BLE001 - an object neither reader can fetch holds no stream
                continue
            if not isinstance(item, PDFStream) or item.data is not None:
                # Not a stream; or one pdfminer unpacked on the way here (the
                # file's own tables), which the allowance has counted.
                continue
            size = _measured(item)
            is_picture = (
                item.attrs.get("Subtype") is LITERAL_IMAGE and object_id not in as_content
            )
            if is_picture:
                pictures += size
            else:
                others += size
            if others + allowance.spent > MAX_OTHER_BYTES:
                raise UnpacksTooLarge(
                    "everything but the pictures unpacks past "
                    f"{MAX_OTHER_BYTES / MEGABYTE:.0f} MB"
                )
            if pictures + others + allowance.spent > MAX_DOCUMENT_BYTES:
                raise UnpacksTooLarge(
                    f"the file unpacks past {MAX_DOCUMENT_BYTES / MEGABYTE:.0f} MB in all"
                )
        if allowance.stopped:
            # Raised inside pdfminer and caught there: the allowance remembers.
            raise UnpacksTooLarge(allowance.stopped)


# Measurements already made, by the file's SHA-256. One upload is asked about
# several times - at the door, by the reading, by each use of PDFium - and the
# answer for the same bytes cannot change.
_MEASURES: OrderedDict[str, Measure] = OrderedDict()
_MEASURES_LOCK = threading.Lock()
MEASURES_KEPT = 256

# The first characters of the hash a document is known by everywhere else
# (cache.DOCUMENT_ID_LENGTH), so a log line here can be matched to one there.
_ID_LENGTH = 12


def measure(data: bytes) -> Measure:
    """Whether a PDF's streams stay inside the limits once unpacked.

    The file is looked at twice, because each look has a blind side. The sweep
    reads the raw bytes and trusts no table, but sees only plain Flate. The
    listing uses pdfminer's own reading of the file, so it follows a filter given
    by reference, a chain of filters and a stream that is encrypted - but it sees
    only what the file's tables admit to. A file is refused when either look
    passes a limit.
    """
    digest = hashlib.sha256(data).hexdigest()
    with _MEASURES_LOCK:
        known = _MEASURES.get(digest)
        if known is not None:
            _MEASURES.move_to_end(digest)
            return known

    try:
        _swept(data)
        _listed(data)
        result = Measure()
    except UnpacksTooLarge as error:
        # The document, never the sender: the hash names no one (design rules §2, rule 8).
        logger.warning("PDF %s refused before opening: %s.", digest[:_ID_LENGTH], error)
        result = Measure(refusal=REFUSAL)
    except Exception as error:  # noqa: BLE001 - a file the text reader cannot list
        logger.info(
            "PDF %s could not be listed (%s); it is drawn only where PDFium can be stopped.",
            digest[:_ID_LENGTH],
            type(error).__name__,
        )
        result = Measure(listed=False)

    with _MEASURES_LOCK:
        _MEASURES[digest] = result
        while len(_MEASURES) > MEASURES_KEPT:
            _MEASURES.popitem(last=False)
    return result


def forget_measures() -> None:
    """Drop every remembered measurement and stopped reading. For tests that change a limit."""
    with _MEASURES_LOCK:
        _MEASURES.clear()
    with _STOPPED_LOCK:
        _STOPPED.clear()


__all__ = [
    "MAX_DOCUMENT_BYTES",
    "MAX_OTHER_BYTES",
    "MAX_STREAM_BYTES",
    "REFUSAL",
    "Allowance",
    "Measure",
    "TooMuchToRead",
    "UnpacksTooLarge",
    "forget_measures",
    "inflate",
    "install",
    "measure",
    "one_document",
    "picture_bytes",
    "run_length",
]
