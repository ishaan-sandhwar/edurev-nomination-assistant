"""What a document looks like, as numbers that carry no words.

The measurements here describe a page's *geometry and texture*: where the ink is,
how much of it there is, how sharp the edges are, what shape the page is. They do
not describe what it says. That is a hard constraint rather than a simplification -
this vector is stored after the page itself is deleted (design rules §5), so
anything it carried would be retained content, and a name or a course title in a
feature store is retained personal data by another name.

So the rule for adding a feature here is: **could a person read anything off it?**
Ink density in the top-left twelfth of a page, no. A font name, yes - dropped.
A producer string, yes - hashed to a bucket, never stored raw.

What this is for. A certificate from one issuer is a template: the seal sits in the
same place, the logo is the same size, the rules are the same weight, the text
block starts at the same margin. Twenty accepted Oracle certificates describe that
template, and a twenty-first that differs from all of them differs in a way that
can be named - "the seal sits lower", "the page is a photograph of a page rather
than a render". That is the whole idea, and it is one-class by necessity: nobody
hands this system a confirmed forgery to learn from.

What it is emphatically not. A distance from the accepted shape is not a finding
about the document, and nothing built on this vector may say it is
(design rules §2, rule 2). Issuers reissue templates, students photograph pages
instead of downloading them, and a scan is not a render. The honest output is a
named difference and a count of what it was compared against.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field

from src.extraction.pdfium_guard import PDFIUM

logger = logging.getLogger(__name__)

# The page is divided into this many cells each way and the ink in each is
# measured. Twelve is chosen so a cell is about the size of a seal or a logo on an
# A4 page: coarse enough that a millimetre of scan skew does not move the mass
# between cells, fine enough that a seal moving to the other side of a signature
# line lands in a different one.
INK_GRID = 12

# Longest edge the page is rendered at before measuring. Everything downstream is
# a ratio, so the absolute size only has to be consistent - and small keeps a
# background pass over a term's nominations cheap.
RENDER_EDGE = 900

# Buckets a producer or creator string is hashed into. The string itself is not
# stored: "Microsoft Word for Ishaan Sandhwar" is a producer string, and it is a
# name. What survives is which bucket it fell in, which is enough to notice that
# a document was produced by different software from every other one like it.
PRODUCER_BUCKETS = 256

FEATURE_VERSION = 1


@dataclass(frozen=True)
class DocumentProfile:
    """One document as measurements, with nothing readable in it.

    ``vector`` is the ordered numbers a model consumes; ``names`` labels them so a
    difference can be reported in words rather than as an index. They are built
    together and are always the same length.
    """

    document_id: str
    feature_version: int = FEATURE_VERSION
    names: tuple[str, ...] = ()
    vector: tuple[float, ...] = ()
    # Why the profile is thin or absent, when it is. Never an error: a page that
    # cannot be rendered is a page this layer says nothing about.
    note: str = ""

    @property
    def is_usable(self) -> bool:
        """True when there is something to compare."""
        return len(self.vector) > 0

    def as_dict(self) -> dict[str, float]:
        """Named measurements, for a report that has to say which one differed."""
        return dict(zip(self.names, self.vector, strict=True))


def _render(data: bytes, kind: str):
    """The first page as a greyscale array, or None if it cannot be rendered."""
    try:
        import numpy
    except ImportError:  # pragma: no cover - numpy is a hard dependency elsewhere
        return None

    if kind in {"png", "jpg"}:
        try:
            from io import BytesIO

            from PIL import Image

            image = Image.open(BytesIO(data))
            image.draft("L", (RENDER_EDGE, RENDER_EDGE))  # cheap JPEG downscale
            image = image.convert("L")
            image.thumbnail((RENDER_EDGE, RENDER_EDGE))
            return numpy.asarray(image, dtype=numpy.float32) / 255.0
        except Exception as error:  # noqa: BLE001 - any decoder failure means no profile
            logger.info("No profile for an image: %s", type(error).__name__)
            return None

    if kind != "pdf":
        return None

    try:
        import pypdfium2

        # One thread inside PDFium at a time (src/extraction/pdfium_guard.py); astype
        # copies the pixels out before the document closes.
        with PDFIUM:
            document = pypdfium2.PdfDocument(data)
            try:
                if len(document) == 0:
                    return None
                page = document[0]
                scale = RENDER_EDGE / max(page.get_width(), page.get_height(), 1)
                bitmap = page.render(scale=scale, grayscale=True)
                return bitmap.to_numpy().astype("float32").squeeze() / 255.0
            finally:
                document.close()
    except Exception as error:  # noqa: BLE001 - a parser failure means no profile
        logger.info("No profile for a PDF: %s", type(error).__name__)
        return None


def _ink_grid(page) -> list[float]:
    """Mean darkness of each cell, row by row.

    This is the feature that carries position and size at once. A logo is a dark
    patch; moving it moves mass from one cell to another, and enlarging it raises
    its cell and lowers its neighbours. Twelve by twelve is 144 numbers and none of
    them is legible.
    """
    import numpy

    height, width = page.shape[:2]
    rows = numpy.array_split(numpy.arange(height), INK_GRID)
    columns = numpy.array_split(numpy.arange(width), INK_GRID)
    darkness = 1.0 - page  # ink is dark; measuring ink reads better than measuring paper
    return [
        float(darkness[numpy.ix_(row, column)].mean())
        for row in rows
        for column in columns
    ]


def _texture(page) -> tuple[list[str], list[float]]:
    """How sharp the page is, and how much of it is edge.

    A rendered PDF has hard edges everywhere; a photograph of the same page has
    soft ones, and a page rescanned through a phone has soft ones plus noise. This
    is what separates "the same certificate, downloaded" from "the same
    certificate, photographed off a screen" - which is a real difference and a
    reportable one, and still not a verdict about either.
    """
    import numpy

    names: list[str] = []
    values: list[float] = []

    try:
        import cv2

        as_bytes = (page * 255).astype("uint8")
        edges = cv2.Canny(as_bytes, 60, 180)
        names.append("edge_share")
        values.append(float((edges > 0).mean()))

        # Variance of the Laplacian: the standard sharpness measure. Low means the
        # page is soft - a photograph, a rescan, a heavy JPEG.
        laplacian = cv2.Laplacian(as_bytes, cv2.CV_64F)
        names.append("sharpness")
        values.append(float(laplacian.var()) / 10_000.0)
    except Exception as error:  # noqa: BLE001 - OpenCV is optional at runtime
        logger.info("No texture features: %s", type(error).__name__)

    gradient_y, gradient_x = numpy.gradient(page)
    names.append("gradient_mean")
    values.append(float(numpy.hypot(gradient_x, gradient_y).mean()))
    return names, values


def _layout(page) -> tuple[list[str], list[float]]:
    """Where the ink sits on the page, and how much of the page it covers."""
    import numpy

    height, width = page.shape[:2]
    darkness = 1.0 - page
    # Otsu-free: anything meaningfully darker than the page's own paper tone.
    paper = float(numpy.percentile(page, 90))
    inked = page < (paper - 0.15)

    names = ["aspect", "ink_share", "paper_tone", "ink_contrast"]
    values = [
        float(width / height) if height else 0.0,
        float(inked.mean()),
        paper,
        float(darkness.max() - darkness.min()),
    ]

    rows = numpy.where(inked.any(axis=1))[0]
    columns = numpy.where(inked.any(axis=0))[0]
    if rows.size and columns.size:
        names += ["margin_top", "margin_bottom", "margin_left", "margin_right"]
        values += [
            float(rows[0] / height),
            float((height - rows[-1]) / height),
            float(columns[0] / width),
            float((width - columns[-1]) / width),
        ]
        # Centre of mass of the ink. A seal added to a corner drags it.
        total = darkness.sum()
        if total > 0:
            names += ["centroid_y", "centroid_x"]
            values += [
                float((darkness.sum(axis=1) @ numpy.arange(height)) / total / height),
                float((darkness.sum(axis=0) @ numpy.arange(width)) / total / width),
            ]
    return names, values


PRODUCER_PATTERN = re.compile(rb"/(?:Producer|Creator)\s*\(([^)]{0,200})\)")


def _producer_bucket(data: bytes, kind: str) -> tuple[list[str], list[float]]:
    """Which software wrote the file, as a bucket rather than a string.

    The string itself is not kept and never reaches the store. It routinely carries
    an account name, so keeping it would put a person's name in a table that
    outlives the document (design rules §2, rule 8). The bucket says only "produced
    by something different from the others", which is the whole of what a reviewer
    could act on anyway.
    """
    if kind != "pdf":
        return ["producer_bucket"], [0.0]
    match = PRODUCER_PATTERN.search(data)
    if not match:
        return ["producer_bucket"], [0.0]
    digest = hashlib.sha256(match.group(1).strip().lower()).digest()
    bucket = int.from_bytes(digest[:2], "big") % PRODUCER_BUCKETS
    # Normalised so every feature sits on a comparable scale, and offset by one so
    # "no producer" and "bucket zero" are different numbers.
    return ["producer_bucket"], [(bucket + 1) / PRODUCER_BUCKETS]


@dataclass(frozen=True)
class ProfileInputs:
    """Everything ``profile_document`` needs that is not the bytes."""

    document_id: str
    kind: str = "pdf"
    extras: dict[str, float] = field(default_factory=dict)


def profile_document(data: bytes, document_id: str, kind: str = "pdf") -> DocumentProfile:
    """Measure one document. Returns an unusable profile rather than raising.

    Nothing in this system may fail an upload because a background measurement
    could not be taken. A page that will not render is a page this layer has
    nothing to say about, and that is a normal outcome.
    """
    page = _render(data, kind)
    if page is None or page.size == 0:
        return DocumentProfile(
            document_id=document_id,
            note="This page could not be rendered, so no measurements were taken.",
        )

    names: list[str] = []
    values: list[float] = []

    grid = _ink_grid(page)
    names += [f"ink_{index // INK_GRID}_{index % INK_GRID}" for index in range(len(grid))]
    values += grid

    for part in (_layout(page), _texture(page), _producer_bucket(data, kind)):
        part_names, part_values = part
        names += part_names
        values += part_values

    return DocumentProfile(
        document_id=document_id,
        names=tuple(names),
        vector=tuple(values),
    )
