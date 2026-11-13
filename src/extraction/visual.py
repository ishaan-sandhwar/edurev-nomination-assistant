"""Extraction of embedded visual assets (photographs, signatures) from document PDFs.

Extracts candidate photo and handwritten signature directly from the PDF stream
using pdfplumber and Pillow without external CLI or heavy dependencies.

Shape alone is not enough to call an image a face. A QR code is square and large,
exactly the shape of a passport photo, and an Infosys Springboard certificate's only
embedded image is its QR code - which is how that code came to be shown to the
Committee as the "candidate photo". So an image that decodes as a QR code or barcode
is skipped for both roles, and an image that is almost entirely black and white is
never taken for a photograph (a signature, which is black ink on white, still can be).
"""

from __future__ import annotations

import base64
import io
import logging

import numpy
from PIL import Image

from src.extraction.security import PDF_IMAGE_FORMATS, open_image
from src.extraction.unpacking import one_document, picture_bytes

logger = logging.getLogger(__name__)

# A pixel this close to black or white counts as ink or paper, not a tone.
TWO_TONE_MARGIN = 60
# A photograph has mid-tones - skin, hair, background. An image with this share of
# its pixels at the two extremes is a code, a logo or line art.
TWO_TONE_SHARE = 0.9


def is_machine_code(image: Image.Image) -> bool:
    """True when the image decodes as a QR code or a barcode."""
    try:
        import zxingcpp
    except ImportError:
        return False
    try:
        return bool(zxingcpp.read_barcodes(numpy.array(image.convert("L"))))
    except Exception:  # noqa: BLE001 - an image the decoder cannot read is not a code
        return False


def is_two_tone(image: Image.Image) -> bool:
    """True when almost every pixel is near black or near white, as no photograph is."""
    gray = numpy.asarray(image.convert("L"), dtype=numpy.uint8)
    if gray.size == 0:
        return False
    extreme = (gray <= TWO_TONE_MARGIN) | (gray >= 255 - TWO_TONE_MARGIN)
    return float(extreme.mean()) >= TWO_TONE_SHARE


# A picture is looked at this small: text strokes survive it, and a 12-megapixel
# phone photo is decoded in a few milliseconds instead of a second.
BLANK_CHECK_SIZE = 512
# A step between neighbouring pixels this large is an edge - a letter's stroke, a
# border, a logo. Paper grain and sensor noise stay well below it.
EDGE_STEP = 24
# Share of neighbouring-pixel steps that are edges, below which nothing is written
# on the picture. Measured on 5 October 2026: a phone photo of a dark table read
# 0.0000, four real certificates 0.071 to 0.095.
BLANK_EDGE_SHARE = 0.002


def looks_blank(data: bytes) -> bool:
    """True when an uploaded picture shows nothing written: a dark, empty or plain frame.

    A measurement of the picture, not of the student: it says the camera caught no
    page, which is the one thing a person reading it would say too.
    """
    try:
        image = open_image(data)
        image.draft("L", (BLANK_CHECK_SIZE, BLANK_CHECK_SIZE))
        gray = image.convert("L")
        gray.thumbnail((BLANK_CHECK_SIZE, BLANK_CHECK_SIZE))
    except Exception:  # noqa: BLE001 - a picture that will not open is reported elsewhere
        return False
    pixels = numpy.asarray(gray, dtype=numpy.int16)
    if pixels.shape[0] < 2 or pixels.shape[1] < 2:
        return False
    across = numpy.abs(numpy.diff(pixels, axis=1)) > EDGE_STEP
    down = numpy.abs(numpy.diff(pixels, axis=0)) > EDGE_STEP
    return float(across.mean() + down.mean()) / 2 < BLANK_EDGE_SHARE


def extract_visual_assets(pdf_bytes: bytes) -> dict[str, str]:
    """Extract candidate photo and signature as base64 data URIs from a PDF.

    Returns a dict mapping asset names to base64 data URI strings:
      - 'candidate_photo': 'data:image/png;base64,...'
      - 'candidate_signature': 'data:image/png;base64,...'
    """
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        return {}

    try:
        import pdfplumber
    except ImportError:
        logger.warning("pdfplumber not available for visual asset extraction.")
        return {}

    assets: dict[str, str] = {}
    try:
        with one_document(pdf_bytes), pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            if not pdf.pages:
                return {}
            page = pdf.pages[0]

            for img_info in page.images:
                stream = img_info.get("stream")
                if stream is None:
                    continue

                attrs = getattr(stream, "attrs", {})
                width = attrs.get("Width", 0)
                height = attrs.get("Height", 0)
                if width <= 10 or height <= 10:
                    continue

                # One picture at a time, under the picture ceiling, and not kept
                # on the stream once it has been looked at (unpacking.picture_bytes).
                try:
                    data = picture_bytes(stream)
                except Exception:
                    continue

                pil_image: Image.Image | None = None
                # Try reconstructing image based on byte length
                if width * height * 3 == len(data):
                    pil_image = Image.frombytes("RGB", (width, height), data)
                elif width * height == len(data):
                    pil_image = Image.frombytes("L", (width, height), data)
                else:
                    # A JPEG stream only: a picture in any other encoding is skipped
                    # rather than handed to one more decoder (security.PDF_IMAGE_FORMATS).
                    try:
                        pil_image = open_image(data, PDF_IMAGE_FORMATS)
                    except Exception:
                        continue

                if pil_image is None:
                    continue
                # A QR code or barcode is neither a face nor a signature, whatever
                # its shape.
                if is_machine_code(pil_image):
                    continue

                # Classify based on aspect ratio and geometry
                aspect_ratio = width / max(height, 1)

                # Signature: typically wide landscape
                if (
                    2.0 <= aspect_ratio <= 5.5
                    and 150 <= width <= 600
                    and 30 <= height <= 200
                    and "candidate_signature" not in assets
                ):
                    buffer = io.BytesIO()
                    pil_image.save(buffer, format="PNG", optimize=True)
                    b64 = base64.b64encode(buffer.getvalue()).decode("ascii")
                    assets["candidate_signature"] = f"data:image/png;base64,{b64}"

                # Photograph: portrait aspect ratio
                elif (
                    0.60 <= aspect_ratio <= 1.05
                    and width >= 150
                    and height >= 180
                    and "candidate_photo" not in assets
                    and not is_two_tone(pil_image)
                ):
                    buffer = io.BytesIO()
                    pil_image.save(buffer, format="JPEG", quality=90, optimize=True)
                    b64 = base64.b64encode(buffer.getvalue()).decode("ascii")
                    assets["candidate_photo"] = f"data:image/jpeg;base64,{b64}"

    except Exception as error:
        logger.warning("Visual asset extraction failed: %s", error)

    return assets
