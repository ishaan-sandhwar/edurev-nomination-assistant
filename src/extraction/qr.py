"""Reading the QR code a certificate carries, and why it is worth the trouble.

Most issuers publish verification one of two ways. A few give a per-record
address - Coursera's ``/verify/{id}`` - and those can be built from an identifier
and opened directly. The rest publish a **search form**: Oracle, NPTEL, AWS,
Microsoft, Cisco. There is no address to build for those, so the strongest thing
`src/verification/` could offer was "here is the form, type this in", and nothing
could be checked without a person.

That limit is a limit of *building* an address. It is not a limit on *having* one,
because the issuer very often prints one on the certificate itself, as a QR code.
Decoding it turns a search-form issuer into a direct address for that one
document - and the address did not come from us guessing, it came from the issuer.

Some issuers go further and print the record itself. Infosys Springboard's code
holds a signed credential as a small ZIP file rather than an address, which is
why a phone scanner shows nothing readable. Those raw bytes are read too, and go
to exactly one place: the signature check in ``src/verification/signed_qr.py``.

Two properties make this safe to act on.

**The domain is checked, never assumed.** A decoded URL is a string a document
supplied, which makes it exactly the string an attacker would most want to
control. It is run through the same registered-domain allowlist as a printed link
before anything opens or fetches it, and a code pointing somewhere the issuer does
not own is reported as a mismatch for a person to look at - a comparison of two
strings, not a claim about anybody (design rules §2, rules 2 and 8).

**Nothing is executed.** A QR can encode anything: a payload, a deep link, a
command. Only ``http`` and ``https`` are kept as addresses; raw payloads are only
ever parsed as a signed record and checked, never opened or run; and neither
value enters the extraction schema - that schema is closed as an injection
defence and widening it to carry a document-supplied value would hand a document
a field it could aim (§5).

Addresses are decoded by OpenCV, which arrives with rapidocr and needs no system
library. Raw bytes are decoded by zxing-cpp, because OpenCV hands a binary payload
back as text and a ZIP file does not survive that.

**Barcodes too, as text to compare and nothing more.** An admit card or an
application form often prints a barcode - GATE's is a Code 39 of the enrollment ID -
that no issuer lets anyone look up. Its text is read by the same zxing-cpp pass and
handed to ``src/verification/barcodes.py``, which only compares it with what the page
prints beside it. It is never opened, fetched or put in the extraction schema.
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass
from typing import NamedTuple

from src.extraction.pdfium_guard import PDFIUM

logger = logging.getLogger(__name__)

# Pages to look at. A certificate's code is on the page carrying the credential,
# and scanning a long merged PDF for codes is work with a falling return.
MAX_PAGES = 3

# Rendered large enough that a small printed code survives rasterising. A QR
# printed at 2 cm on A4 is roughly 90 px at scale 2 and near the decoder's floor.
RENDER_SCALE = 3.0

# Only addresses. A QR carrying anything else - a payload, a deep link, a wifi
# join string - is dropped rather than reported, because none of it is a
# verification address and all of it is document-supplied.
URL_SCHEME = re.compile(r"^https?://", re.IGNORECASE)

# The most a QR code can hold is 2,953 bytes. Anything claiming more did not come
# from one.
MAX_PAYLOAD_BYTES = 3_000


def available() -> bool:
    """Whether an address decoder is present. Absence is a quieter answer, never an error."""
    try:
        import cv2  # noqa: F401
    except ImportError:
        return False
    return True


def payload_decoder_available() -> bool:
    """Whether a decoder that returns raw bytes is present."""
    try:
        import zxingcpp  # noqa: F401
    except ImportError:
        return False
    return True


def _decode(frame) -> list[str]:
    """Every QR payload in one rendered page, in no guaranteed order."""
    import cv2

    try:
        ok, decoded, _points, _straight = cv2.QRCodeDetector().detectAndDecodeMulti(frame)
    except Exception as error:  # noqa: BLE001 - a decoder failure is not a finding
        logger.info("QR decoding failed on a page: %s", type(error).__name__)
        return []
    if not ok:
        return []
    return [value.strip() for value in decoded if value and value.strip()]


def _render(data: bytes, kind: str) -> list:
    """The pages worth scanning, as RGB images; empty when nothing renders."""
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - a declared dependency
        return []

    images = []
    try:
        if kind == "pdf":
            import pypdfium2

            # One thread inside PDFium at a time; the pictures are copies, so the
            # decoding below runs outside it (src/extraction/pdfium_guard.py).
            with PDFIUM:
                document = pypdfium2.PdfDocument(data)
                try:
                    for index in range(min(len(document), MAX_PAGES)):
                        bitmap = document[index].render(scale=RENDER_SCALE)
                        images.append(bitmap.to_pil().convert("RGB"))
                finally:
                    document.close()
        else:
            images.append(Image.open(io.BytesIO(data)).convert("RGB"))
    except Exception as error:  # noqa: BLE001 - an unreadable page yields no codes
        logger.info("Could not render for QR reading: %s", type(error).__name__)
        return []
    return images


def _urls_on(images: list) -> tuple[str, ...]:
    """Every http(s) address in the QR codes on these rendered pages."""
    if not available() or not images:
        return ()
    import numpy

    found: list[str] = []
    for image in images:
        for value in _decode(numpy.array(image)):
            if URL_SCHEME.match(value) and value not in found:
                found.append(value)
    if found:
        logger.info("Read %d verification address(es) from a QR code.", len(found))
    return tuple(found)


def _payloads_on(images: list) -> tuple[bytes, ...]:
    """The raw bytes of every QR code on these rendered pages."""
    if not payload_decoder_available() or not images:
        return ()
    import numpy
    import zxingcpp

    found: list[bytes] = []
    for image in images:
        try:
            results = zxingcpp.read_barcodes(
                numpy.array(image.convert("L")), formats=zxingcpp.BarcodeFormat.QRCode
            )
        except Exception as error:  # noqa: BLE001 - a decoder failure is not a finding
            logger.info("QR byte decoding failed on a page: %s", type(error).__name__)
            continue
        for result in results:
            raw = bytes(result.bytes)
            if raw and len(raw) <= MAX_PAYLOAD_BYTES and raw not in found:
                found.append(raw)
    return tuple(found)


@dataclass(frozen=True)
class PrintedCode:
    """One barcode printed on the document: its symbology and the text it encodes."""

    symbology: str  # as zxing-cpp names it, e.g. "Code 39"
    text: str


# Codes that are QR in all but name are already read above, as addresses and payloads.
QR_SYMBOLOGIES = frozenset({"QR Code", "Micro QR Code", "rMQR Code"})
# Longer than any identifier a certificate prints. A barcode carrying more is
# something else, and is not reported.
MAX_BARCODE_TEXT = 120


def _barcodes_on(images: list) -> tuple[PrintedCode, ...]:
    """Every barcode that is not a QR code on these rendered pages, as text."""
    if not payload_decoder_available() or not images:
        return ()
    import numpy
    import zxingcpp

    found: list[PrintedCode] = []
    for image in images:
        try:
            results = zxingcpp.read_barcodes(numpy.array(image.convert("L")))
        except Exception as error:  # noqa: BLE001 - a decoder failure is not a finding
            logger.info("Barcode decoding failed on a page: %s", type(error).__name__)
            continue
        for result in results:
            symbology = str(result.format)
            value = (result.text or "").strip()
            if symbology in QR_SYMBOLOGIES or not value or len(value) > MAX_BARCODE_TEXT:
                continue
            code = PrintedCode(symbology, value)
            if code not in found:
                found.append(code)
    return tuple(found)


class Codes(NamedTuple):
    """Everything machine-readable on one document, from a single rendering."""

    urls: tuple[str, ...]
    payloads: tuple[bytes, ...]
    barcodes: tuple[PrintedCode, ...]


def read_urls(data: bytes, kind: str) -> tuple[str, ...]:
    """Every http(s) address encoded in a QR code on this document.

    Returns an empty tuple for everything that is not a readable address: no
    decoder installed, a document with no code, a code carrying something that is
    not a URL. None of those is an error and none is reported to a reviewer as a
    finding - a certificate without a QR code is the ordinary case.
    """
    if not available():
        return ()
    return _urls_on(_render(data, kind))


def read_payloads(data: bytes, kind: str) -> tuple[bytes, ...]:
    """The raw bytes of every QR code on this document, for records that are not text."""
    if not payload_decoder_available():
        return ()
    return _payloads_on(_render(data, kind))


def _urls_in_payloads(payloads: tuple[bytes, ...]) -> tuple[str, ...]:
    """The payloads that are plain http(s) addresses, as text.

    OpenCV and zxing-cpp do not find the same codes. A small code on a busy
    background - LPU's CodeXtreme certificate, printed through Examly - is read by
    zxing-cpp and missed by OpenCV entirely, so an address that only zxing-cpp
    found would otherwise never become a link. The same filter applies as to any
    decoded address: text, a web scheme, and nothing else.
    """
    found: list[str] = []
    for raw in payloads:
        try:
            value = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            continue  # a binary record, such as Springboard's signed ZIP
        if URL_SCHEME.match(value) and not any(char.isspace() for char in value):
            found.append(value)
    return tuple(found)


def read_codes(data: bytes, kind: str) -> Codes:
    """Addresses, raw payloads and printed barcodes, from one rendering of the document."""
    if not (available() or payload_decoder_available()):
        return Codes((), (), ())
    images = _render(data, kind)
    payloads = _payloads_on(images)
    urls = list(_urls_on(images))
    urls.extend(url for url in _urls_in_payloads(payloads) if url not in urls)
    return Codes(tuple(urls), payloads, _barcodes_on(images))
