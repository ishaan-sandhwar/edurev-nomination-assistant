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

Two properties make this safe to act on.

**The domain is checked, never assumed.** A decoded URL is a string a document
supplied, which makes it exactly the string an attacker would most want to
control. It is run through the same registered-domain allowlist as a printed link
before anything opens or fetches it, and a code pointing somewhere the issuer does
not own is reported as a mismatch for a person to look at - a comparison of two
strings, not a claim about anybody (design rules §2, rules 2 and 8).

**Nothing is executed.** A QR can encode anything: a payload, a deep link, a
command. Only ``http`` and ``https`` are kept, everything else is discarded
without being reported as content, and the value never enters the extraction
schema - that schema is closed as an injection defence and widening it to carry a
document-supplied URL would hand a document a field it could aim (§5).

The decoder is OpenCV's, which arrives with rapidocr and needs no system library.
"""

from __future__ import annotations

import logging
import re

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


def available() -> bool:
    """Whether a decoder is present. Absence is a quieter answer, never an error."""
    try:
        import cv2  # noqa: F401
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


def read_urls(data: bytes, kind: str) -> tuple[str, ...]:
    """Every http(s) address encoded in a QR code on this document.

    Returns an empty tuple for everything that is not a readable address: no
    decoder installed, a document with no code, a code carrying something that is
    not a URL. None of those is an error and none is reported to a reviewer as a
    finding - a certificate without a QR code is the ordinary case.
    """
    if not available():
        return ()

    try:
        import numpy
        from PIL import Image
    except ImportError:  # pragma: no cover - both are declared dependencies
        return ()

    frames = []
    try:
        if kind == "pdf":
            import io

            import pypdfium2

            document = pypdfium2.PdfDocument(data)
            try:
                for index in range(min(len(document), MAX_PAGES)):
                    bitmap = document[index].render(scale=RENDER_SCALE)
                    frames.append(numpy.array(bitmap.to_pil().convert("RGB")))
            finally:
                document.close()
        else:
            import io

            frames.append(numpy.array(Image.open(io.BytesIO(data)).convert("RGB")))
    except Exception as error:  # noqa: BLE001 - an unreadable page yields no codes
        logger.info("Could not render for QR reading: %s", type(error).__name__)
        return ()

    found: list[str] = []
    for frame in frames:
        for value in _decode(frame):
            if URL_SCHEME.match(value) and value not in found:
                found.append(value)
    if found:
        logger.info("Read %d verification address(es) from a QR code.", len(found))
    return tuple(found)
