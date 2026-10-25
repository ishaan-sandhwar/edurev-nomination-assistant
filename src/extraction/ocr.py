"""Reading scanned documents locally, without a model and without a network.

A scan is the one thing the text routes cannot read: no text layer, so nothing
for a pattern to match. OCR turns it into text on this machine - a photographed
NPTEL certificate becomes text, and once it is text the existing registry and
generic patterns read it exactly as they read a digital PDF, for nothing. What
OCR genuinely cannot handle - a bad photograph, an unusual layout, handwriting -
is left for a person to read. No page is sent anywhere.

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

from src.extraction.pdfium_guard import PDFIUM

logger = logging.getLogger(__name__)

# Below this mean confidence the OCR read is treated as having failed, and the
# document is left for a person to read rather than producing bad values.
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


def upright(image):
    """The picture the way a person sees it, turned by its EXIF orientation.

    A phone stores a portrait photo's pixels on their side and writes into the file
    which way to turn them. Read as stored, a certificate photographed upright
    reaches OCR sideways: on 7 October 2026 a coding competition's certificate read
    that way gave 108 characters instead of 262 and was typed as an NGO certificate.
    A tag that cannot be applied leaves the picture as it is rather than losing it.
    """
    from PIL import ImageOps

    try:
        return ImageOps.exif_transpose(image)
    except Exception as error:  # noqa: BLE001 - a broken tag is no reason to lose the page
        logger.info("Could not apply the photo's orientation: %s", error)
        return image


def read_image(data: bytes) -> tuple[str, float]:
    """OCR one image. Returns the text and the mean confidence over its lines."""
    if not available():
        return "", 0.0

    import numpy
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            frame = numpy.array(upright(image).convert("RGB"))
    except Exception as error:
        logger.warning("Could not open the image for OCR: %s", error)
        return "", 0.0

    return _read_page(frame)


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

    # Every page is drawn first, inside PDFium's one-at-a-time lock, as a copy; the
    # OCR - seconds a page - then runs outside it (src/extraction/pdfium_guard.py).
    frames = []
    with PDFIUM:
        try:
            document = pypdfium2.PdfDocument(data)
        except Exception as error:
            logger.warning("Could not render the PDF for OCR: %s", error)
            return "", 0.0, 0
        try:
            for index in range(min(len(document), MAX_PAGES)):
                bitmap = document[index].render(scale=RENDER_SCALE)
                frames.append(numpy.array(bitmap.to_pil().convert("RGB")))
        finally:
            document.close()

    texts: list[str] = []
    confidences: list[float] = []
    pages_read = 0

    for frame in frames:
        text, confidence = _read_page(frame)
        pages_read += 1
        if text:
            texts.append(text)
            confidences.append(confidence)

    if not texts:
        return "", 0.0, pages_read

    mean = sum(confidences) / len(confidences)
    return "\n".join(texts), mean, pages_read


# The second, enlarged pass. Run only when the first pass read a certificate-like
# page but found no holder's name - never for every scan, because it costs another
# full OCR run (2-12 s on this laptop's CPU). Measured on 2026-09-22 against the
# CodeXtreme and Oracle certificates shrunk to 25-100% and blurred: of the six
# copies where the ordinary pass found no name, the enlarged pass found it in two
# (both at 35% with blur) and in none at 25%. It never replaces a name the first
# pass found, so it cannot make a reading worse.
ENLARGE_FACTOR = 2.0
MAX_ENLARGED_SIDE = 4000


def _enlarged(image):
    """The page at up to twice its size, in grey with its contrast stretched."""
    from PIL import Image, ImageOps

    width, height = image.size
    scale = min(ENLARGE_FACTOR, MAX_ENLARGED_SIDE / max(width, height, 1))
    if scale <= 1.05:
        return None
    bigger = image.resize((int(width * scale), int(height * scale)), Image.LANCZOS)
    return ImageOps.autocontrast(bigger.convert("L")).convert("RGB")


def read_enlarged(data: bytes, kind: str) -> tuple[str, float] | None:
    """OCR the first page again, enlarged and contrast-stretched. None if pointless.

    Still local and still free: the same engine on a bigger picture of the page.
    A page already too large to enlarge returns None rather than the same read.
    """
    if not available():
        return None

    import numpy
    from PIL import Image

    try:
        if kind == "pdf":
            import pypdfium2

            with PDFIUM:
                document = pypdfium2.PdfDocument(data)
                try:
                    if len(document) == 0:
                        return None
                    page_image = document[0].render(scale=RENDER_SCALE).to_pil().convert("RGB")
                finally:
                    document.close()
        else:
            with Image.open(io.BytesIO(data)) as image:
                page_image = upright(image).convert("RGB")
    except Exception as error:  # a file the first pass could read should not fail here
        logger.warning("Could not prepare the page for an enlarged OCR pass: %s", error)
        return None

    enlarged = _enlarged(page_image)
    if enlarged is None:
        return None
    text, confidence = _run(numpy.array(enlarged))
    if not text:
        return None
    return normalise(text), confidence


# A watermark - the issuer's name printed faintly across the whole sheet - is read
# by OCR as text, and where it runs behind a printed line the engine reads the
# watermark and loses the line. LPU's Certificate of Merit came back as 111 lines,
# most of them "LOVELYPROFESSIONALUNIVERSITY" and its fragments, and without the
# course it was awarded for, its organiser or "skill development course named"
# (8 October 2026). With every pixel lighter than LIGHT_INK lifted to white first,
# the same page read as 41 clean lines carrying all three, in 3.5 s rather than
# 8.7 s; the result was the same at 160, 180 and 200.
#
# Only a page that reads like a watermark gets the second pass: one where lines
# printed WATERMARK_REPEATS times or more make up WATERMARK_SHARE of what was read.
# Lifting light ink everywhere would also lift light text a page means - yellow on
# white sits at about 226 - so a page without the signature is read as it was.
LIGHT_INK = 200
WATERMARK_REPEATS = 3
WATERMARK_SHARE = 0.25


def looks_watermarked(text: str) -> bool:
    """True when much of a page's OCR text is the same few lines printed over and over."""
    lines = [re.sub(r"[^a-z0-9]+", "", line.lower()) for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return False
    counts: dict[str, int] = {}
    for line in lines:
        counts[line] = counts.get(line, 0) + 1
    repeated = sum(count for count in counts.values() if count >= WATERMARK_REPEATS)
    return repeated / len(lines) >= WATERMARK_SHARE


def _lifted(frame):
    """The page in grey with every pixel lighter than LIGHT_INK turned white."""
    import numpy

    grey = numpy.asarray(frame, dtype=numpy.float32) @ numpy.array([0.299, 0.587, 0.114])
    kept = numpy.where(grey > LIGHT_INK, 255, grey).astype(numpy.uint8)
    return numpy.stack([kept] * 3, axis=-1)


def _read_page(frame) -> tuple[str, float]:
    """OCR one page, and read it again with the watermark lifted when it carries one.

    The lifted read replaces the first only when it reads at all; a page whose
    lifted read comes back empty or unsure keeps what the first pass found.
    """
    text, confidence = _run(frame)
    if not text or not looks_watermarked(text):
        return text, confidence
    lifted_text, lifted_confidence = _run(_lifted(frame))
    if len(lifted_text) < MIN_OCR_CHARS or lifted_confidence < MIN_MEAN_CONFIDENCE:
        return text, confidence
    logger.info("A watermarked page was read again with its light ink lifted.")
    return lifted_text, lifted_confidence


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


# The opposite failure, and the one that hid a name the engine had read correctly.
# A certificate set in wide-tracked capitals comes back with its spaces dropped:
# "Thiscertificateispresentedto" over "IshaanSandhwar" (the CodeXtreme certificate,
# 2026-09-22). Every character is right, but "presented to" no longer matches and
# "IshaanSandhwar" is one token, so the holder's name was reported missing. These
# are the phrases a holder's
# name hangs off; each is found with or without its spaces and written back with
# them.
_SPACED_PHRASES: tuple[str, ...] = (
    "this certificate is presented to",
    "this is to certify that",
    "is hereby awarded to",
    "is presented to",
    "presented to",
    "awarded to",
    "issued to",
    "certify that",
    "certifies that",
    "the above named",
    "in recognition of",
    "certificate of recognition",
    "certificate of appreciation",
    "certificate of completion",
    "certificate of achievement",
    "certificate of participation",
    "certificate of merit",
    "certificate of excellence",
)
_SPACED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (
        re.compile(
            r"[ \t]?".join(re.escape(char) for char in phrase.replace(" ", "")),
            re.IGNORECASE,
        ),
        phrase,
    )
    for phrase in _SPACED_PHRASES
)

# A capital straight after a small letter inside one token - "IshaanSandhwar",
# "SenthilKumar". Split there. "Mc"/"Mac" are left alone, so "McDonald" stays whole.
_CAMEL_JOIN = re.compile(r"(?<!\bMc)(?<!\bMac)(?<=[a-z])(?=[A-Z])")


def respace(text: str) -> str:
    """The same text with dropped spaces put back, line by line and in order.

    Only two repairs, both about spacing: the known phrases above, and a split
    where a capital follows a small letter inside a word. No character is changed
    and no line is moved, so a name still sits under the phrase that introduces it.
    """
    lines: list[str] = []
    for line in text.splitlines():
        repaired = line
        for pattern, phrase in _SPACED_PATTERNS:
            repaired = pattern.sub(f" {phrase} ", repaired)
        repaired = _CAMEL_JOIN.sub(" ", repaired)
        lines.append(re.sub(r"[ \t]{2,}", " ", repaired).strip())
    return "\n".join(lines)


def normalise(text: str) -> str:
    """Append repaired forms of OCR text: identifiers de-spaced, dropped spaces restored.

    The original text is left untouched and the repaired forms are appended, so a
    pattern can match either, and the original wins wherever it already matched.
    Rewriting in place would risk turning legitimate prose - "12 week course" -
    into nonsense to fix an identifier.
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

    respaced = respace(text)
    parts = [text]
    if respaced != text:
        parts.append(respaced)
    if repairs:
        parts.append("\n".join(dict.fromkeys(repairs)))
    return "\n".join(parts)


def is_usable(text: str, confidence: float) -> bool:
    """Whether an OCR read is good enough to hand to the patterns.

    A poor read is worse than no read: it produces values that look extracted but
    are wrong. Below either bar the document is left for a person to read.
    """
    return len(text) >= MIN_OCR_CHARS and confidence >= MIN_MEAN_CONFIDENCE


def engine_note() -> str:
    """What the OCR route is, for the console and the report."""
    if not available():
        return (
            "OCR is not installed, so scans cannot be read here and go to a person. "
            "Install rapidocr-onnxruntime and pypdfium2 to read them on this machine."
        )
    return (
        "Scans are read locally with RapidOCR (ONNX, CPU) and never leave this machine. "
        "Values read this way carry the OCR engine's own confidence, so a poor scan "
        "surfaces for confirmation rather than being trusted."
    )
