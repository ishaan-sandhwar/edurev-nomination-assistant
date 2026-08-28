"""Reading scanned documents locally, without a model and without a network.

A scan is the one thing the free routes could not read: no text layer, so nothing
for a pattern to match. The obvious answer was a vision model, which costs money
per document and sends the page to a third party.

OCR removes that necessity for the common case. A photographed NPTEL certificate
becomes text on this machine, and once it is text the existing registry and
generic patterns read it exactly as they read a digital PDF - for nothing. The
vision model stays in the cascade for what OCR genuinely cannot handle: a bad
photograph, an unusual layout, handwriting.

This changes the cost argument in design rules §6 in the project's favour.
The claim was "most documents never reach a model". With OCR in front of it, the
model becomes the exception rather than the fallback, and every document read this
way stays on the machine it was uploaded to - which is a privacy property as much
as a cost one.

The trade is accuracy: OCR misreads characters that a text layer never gets wrong.
So values read this way carry the OCR engine's own confidence, scaled onto the
field, and a poor scan therefore surfaces for confirmation rather than being
trusted.
"""

from __future__ import annotations

import io
import logging
import re

logger = logging.getLogger(__name__)

# Below this mean confidence the OCR read is treated as having failed, and the
# document falls through to the vision model rather than producing bad values.
MIN_MEAN_CONFIDENCE = 0.55

# Below this many characters there is nothing worth passing to the patterns.
MIN_OCR_CHARS = 60

# Rendering resolution. 200 dpi is enough for printed certificates and keeps a
# multi-page scan from becoming slow.
RENDER_SCALE = 200 / 72

# A scanned packet can be long; reading every page of a bank statement to find a
# stipend is not worth the seconds. The fields Stage A wants are near the front.
MAX_PAGES = 6

_engine = None


def available() -> bool:
    """True when the OCR dependencies are installed."""
    try:
        import numpy  # noqa: F401
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def _get_engine():
    """Load the OCR engine once. It costs about a second the first time."""
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR

        _engine = RapidOCR()
    return _engine


def read_image(data: bytes) -> tuple[str, float]:
    """OCR one image. Returns the text and the mean confidence over its lines."""
    if not available():
        return "", 0.0

    import numpy
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            frame = numpy.array(image.convert("RGB"))
    except Exception as error:
        logger.warning("Could not open the image for OCR: %s", error)
        return "", 0.0

    return _run(frame)


def read_scanned_pdf(data: bytes) -> tuple[str, float, int]:
    """Rasterise a PDF with no text layer and OCR its pages.

    Returns the text, the mean confidence, and how many pages were read.
    """
    if not available():
        return "", 0.0, 0

    try:
        import numpy
        import pypdfium2
    except ImportError:
        logger.warning("pypdfium2 is not installed; a scanned PDF cannot be rendered.")
        return "", 0.0, 0

    try:
        document = pypdfium2.PdfDocument(data)
    except Exception as error:
        logger.warning("Could not render the PDF for OCR: %s", error)
        return "", 0.0, 0

    texts: list[str] = []
    confidences: list[float] = []
    pages_read = 0

    try:
        for index in range(min(len(document), MAX_PAGES)):
            page = document[index]
            bitmap = page.render(scale=RENDER_SCALE)
            frame = numpy.array(bitmap.to_pil().convert("RGB"))
            text, confidence = _run(frame)
            pages_read += 1
            if text:
                texts.append(text)
                confidences.append(confidence)
    finally:
        document.close()

    if not texts:
        return "", 0.0, pages_read

    mean = sum(confidences) / len(confidences)
    return "\n".join(texts), mean, pages_read


def _run(frame) -> tuple[str, float]:
    """Run the engine over one rendered page."""
    try:
        result, _ = _get_engine()(frame)
    except Exception as error:
        logger.warning("OCR failed on a page: %s", error)
        return "", 0.0

    if not result:
        return "", 0.0

    lines: list[str] = []
    confidences: list[float] = []
    for row in result:
        # RapidOCR returns (box, text, confidence) with confidence as a string.
        if len(row) < 3:
            continue
        text = str(row[1]).strip()
        if not text:
            continue
        lines.append(text)
        try:
            confidences.append(float(row[2]))
        except (TypeError, ValueError):
            confidences.append(0.5)

    if not lines:
        return "", 0.0

    return "\n".join(lines), sum(confidences) / len(confidences)


# OCR splits long alphanumeric identifiers across a space it invented: an NPTEL
# roll number comes back as "NPTEL26C S41S334900123". The characters are right;
# only the spacing is wrong, and a pattern expecting a contiguous token misses it.
# This is the most common OCR failure on certificates, because a verification ID
# is exactly the kind of run with no linguistic context to anchor it.
# Spaces and tabs only, never a newline: a run that crossed a line break would
# swallow the first token of the next line into the identifier.
_ID_RUN = re.compile(r"\b[A-Z0-9]{2,}(?:[ \t][A-Z0-9]{1,})+\b")

# A joined run has to look like an identifier before it is worth adding: mixed
# letters and digits, and long enough that "12 A" does not qualify.
MIN_IDENTIFIER_LENGTH = 8


def normalise(text: str) -> str:
    """Append de-spaced forms of identifier-shaped runs to OCR text.

    The original text is left untouched and the repaired form is appended, so a
    pattern can match either. Rewriting in place would risk turning legitimate
    prose - "12 week course" - into nonsense to fix an identifier.
    """
    repairs: list[str] = []
    for match in _ID_RUN.finditer(text):
        joined = re.sub(r"\s+", "", match.group(0))
        if len(joined) < MIN_IDENTIFIER_LENGTH:
            continue
        if not (any(c.isdigit() for c in joined) and any(c.isalpha() for c in joined)):
            continue
        if joined not in text:
            repairs.append(joined)

    if not repairs:
        return text
    return text + "\n" + "\n".join(dict.fromkeys(repairs))


def is_usable(text: str, confidence: float) -> bool:
    """Whether an OCR read is good enough to hand to the patterns.

    A poor read is worse than no read: it produces values that look extracted but
    are wrong. Below either bar the document falls through to the vision model.
    """
    return len(text) >= MIN_OCR_CHARS and confidence >= MIN_MEAN_CONFIDENCE


def engine_note() -> str:
    """What the OCR route is, for the console and the report."""
    if not available():
        return (
            "OCR is not installed, so scans fall straight through to the vision model. "
            "Install rapidocr-onnxruntime and pypdfium2 to read them locally instead."
        )
    return (
        "Scans are read locally with RapidOCR (ONNX, CPU) and never leave this machine. "
        "Values read this way carry the OCR engine's own confidence, so a poor scan "
        "surfaces for confirmation rather than being trusted."
    )
