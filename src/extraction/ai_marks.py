"""The label an AI image tool writes into the files it makes.

Image tools from OpenAI, Google, Adobe and Microsoft write a record into every
picture they produce: C2PA Content Credentials, a block of data inside the file
that names the tool and, through the IPTC "digital source type", says how the
picture came to be - ``trainedAlgorithmicMedia`` is the term for "made by a trained
AI model". Stable Diffusion front ends write their settings into a PNG text chunk
instead. This module reads those records and nothing else.

Found on 5 October 2026: a classmate's test upload, a Saylor Academy certificate
made with ChatGPT four minutes before it was sent, carried exactly this label -
``OpenAI Media Service API``, ``trainedAlgorithmicMedia`` - and reached two Heads
of Department with nothing said about it, because nothing read it.

What it is careful about (design rules §2, rule 2):

* **It reports what the file says about itself, never a verdict.** The label is a
  fact a reviewer can check in a minute with any Content Credentials viewer. "This
  certificate is false" is a conclusion only the issuer can reach, and a real
  certificate passed through an AI tool to sharpen or enlarge it carries the same
  label - which is why the flag names that innocent reading too.
* **A missing label means nothing.** A screenshot, a re-save or a print to PDF
  removes it, so the absence of a label is never reported, never counted and never
  shown as "no AI found".
* **The signature is not checked.** The record is read, not validated against a
  trust list, so a flag says the file *carries a label naming* a tool - never that
  the tool signed it. Nobody gains by planting such a label on their own document.
* **Google's SynthID is not read.** Its image detector is not open (see
  docs/design-rules.md §8); the visible label Google adds alongside it is.

Read from the raw bytes, with no new dependency: PNG keeps the record in a
``caBX`` chunk, JPEG in APP11 segments, WebP in a ``C2PA`` chunk, and a PDF that
embeds such a picture without re-encoding keeps it inside the image's stream. All
of them hold the same JUMBF boxes with a CBOR body, and the few CBOR text strings
read here have a fixed shape.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from src.schemas import Flag, FlagKind

# How a picture came to be, in the IPTC digital source type vocabulary, and how
# much of it a tool made. Only the terms that involve generation are listed; a
# camera capture or a screenshot carries no finding.
#   https://cv.iptc.org/newscodes/digitalsourcetype/
SOURCE_TYPES: dict[str, str] = {
    "trainedalgorithmicmedia": "made by an AI image tool",
    "compositewithtrainedalgorithmicmedia": "partly made with an AI image tool",
    "algorithmicmedia": "drawn by a computer program rather than photographed or scanned",
    "compositesynthetic": "put together from several pictures, some of them computer-made",
}

# Names a tool writes as the maker, folded to lower case, and how a reviewer knows
# that tool. Matched as substrings of the name the file gives.
KNOWN_TOOLS: tuple[tuple[str, str], ...] = (
    ("openai", "OpenAI's image tool (ChatGPT, DALL-E)"),
    ("chatgpt", "OpenAI's image tool (ChatGPT, DALL-E)"),
    ("dall", "OpenAI's image tool (ChatGPT, DALL-E)"),
    ("gemini", "Google's AI image tool (Gemini)"),
    ("imagen", "Google's AI image tool (Gemini)"),
    ("google ai", "Google's AI image tool (Gemini)"),
    ("firefly", "Adobe Firefly"),
    ("bing", "Microsoft's AI image tool (Bing, Designer)"),
    ("microsoft designer", "Microsoft's AI image tool (Bing, Designer)"),
    ("azure openai", "Microsoft's AI image tool (Bing, Designer)"),
    ("midjourney", "Midjourney"),
    ("stable diffusion", "Stable Diffusion"),
    ("comfyui", "Stable Diffusion (ComfyUI)"),
    ("leonardo", "Leonardo AI"),
    ("ideogram", "Ideogram"),
    ("meta ai", "Meta AI"),
    ("grok", "Grok"),
    ("flux", "FLUX"),
)

# Keys inside a C2PA manifest, as CBOR text strings: one length byte (0x60 + n)
# followed by the key. The value that follows is read by ``_cbor_text``.
_CLAIM_GENERATOR = b"\x6fclaim_generator"  # C2PA 1.x: the maker, as one string
_GENERATOR_INFO = b"\x74claim_generator_info"  # C2PA 2.x: a map with "name"
_SOFTWARE_AGENT = b"\x6dsoftwareAgent"  # an action's tool, a string or a map
_NAME = b"\x64name"
_WHEN = b"\x64when"
# The title of the thing the record was made for - "image.png" when ChatGPT made a
# picture. A PDF that carries such a record was built around that picture.
_TITLE = b"\x68dc:title"
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".avif", ".tif", ".tiff")
# A CBOR tag 0 (date-time string) before the value of "when".
_DATE_TAG = 0xC0

# A manifest is a few tens of kilobytes; the keys sit near the start of each box.
_LOOKAHEAD = 160
# More than this many characters is not a tool name.
_MAX_NAME = 80

# The IPTC term, wherever it is written: in the manifest's actions or in XMP. The
# terms are named rather than matched as "any letters": in CBOR the byte after a
# string is the next string's length, and 0x61-0x77 are the letters a to w - a
# test manifest read "trainedAlgorithmicMedia" followed by "when" as one word.
_SOURCE_TYPE = re.compile(
    rb"digitalsourcetype/(compositeWithTrainedAlgorithmicMedia|trainedAlgorithmicMedia"
    rb"|compositeSynthetic|algorithmicMedia)",
    re.IGNORECASE,
)
# Stable Diffusion web front ends write the generation settings into a PNG text
# chunk called "parameters"; ComfyUI writes its graph as "prompt" and "workflow".
_SD_SETTINGS = re.compile(rb"(?s)tEXtparameters\x00.{0,4000}?Steps: \d+.{0,200}?Sampler: ")
_COMFY_GRAPH = re.compile(rb'tEXt(?:prompt|workflow)\x00\{"')

# A printed date this long before the file was made is said out loud: a
# certificate issued years ago is not usually drawn this week.
_DATE_GAP_DAYS = 30

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}


@dataclass(frozen=True)
class AiMark:
    """What a file says about the tool that made it.

    ``made_by`` is the tool as the file names it, word for word; ``how`` is the
    plain reading of the digital source type ("made by an AI image tool"), empty
    when the file names a tool without saying what it did. ``made_at`` is the
    earliest moment the record gives, UTC, or None.
    """

    made_by: str
    how: str
    made_at: datetime | None
    record: str  # "Content Credentials", "IPTC label" or "generation settings"
    # What the record names as the thing it was made for ("image.png"), or "".
    asset: str = ""

    @property
    def is_picture(self) -> bool:
        """Whether the record says it was made for a picture rather than the whole file."""
        return self.asset.lower().endswith(PICTURE_SUFFIXES)

    @property
    def tool(self) -> str:
        """The tool as a reviewer knows it, or the file's own words for one we do not."""
        folded = self.made_by.lower()
        for needle, known in KNOWN_TOOLS:
            if needle in folded:
                return known
        return self.made_by


def _cbor_text(data: bytes, at: int) -> tuple[str, int] | None:
    """The CBOR text string starting at ``at``, and the position after it."""
    if at >= len(data):
        return None
    head = data[at]
    if 0x60 <= head <= 0x77:
        length, start = head - 0x60, at + 1
    elif head == 0x78 and at + 1 < len(data):
        length, start = data[at + 1], at + 2
    elif head == 0x79 and at + 2 < len(data):
        length, start = int.from_bytes(data[at + 1 : at + 3], "big"), at + 3
    else:
        return None
    if length > 4096 or start + length > len(data):
        return None
    return data[start : start + length].decode("utf-8", errors="replace"), start + length


def _name_after(data: bytes, key: bytes) -> list[str]:
    """Every tool name given as the value of ``key``, directly or in a map's "name"."""
    names: list[str] = []
    for found in re.finditer(re.escape(key), data):
        after = found.end()
        direct = _cbor_text(data, after)
        if direct is not None:
            names.append(direct[0])
            continue
        window = data[after : after + _LOOKAHEAD]
        inner = window.find(_NAME)
        if inner >= 0:
            value = _cbor_text(data, after + inner + len(_NAME))
            if value is not None:
                names.append(value[0])
    return [" ".join(name.split())[:_MAX_NAME] for name in names if name.strip()]


def _moments(data: bytes) -> list[datetime]:
    """The dates the manifest's actions were recorded at."""
    moments: list[datetime] = []
    for found in re.finditer(re.escape(_WHEN), data):
        at = found.end()
        if at < len(data) and data[at] == _DATE_TAG:
            at += 1
        value = _cbor_text(data, at)
        if value is None:
            continue
        moment = _parse_instant(value[0])
        if moment is not None:
            moments.append(moment)
    return moments


def _parse_instant(raw: str) -> datetime | None:
    """An RFC 3339 instant, nanoseconds and all, as an aware UTC datetime."""
    match = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:\d{2})?", raw)
    if match is None:
        return None
    zone = match.group(3) or "Z"
    text = f"{match.group(1)}T{match.group(2)}{'+00:00' if zone == 'Z' else zone}"
    try:
        return datetime.fromisoformat(text).astimezone(UTC)
    except ValueError:
        return None


def read_ai_marks(data: bytes) -> list[AiMark]:
    """The AI-tool labels a file carries, or an empty list.

    An empty list is not a finding of any kind: most files that were never near an
    AI tool carry no label, and so do most files that were, once re-saved.
    """
    if not data:
        return []
    marks: list[AiMark] = []

    types = [match.group(1).decode("ascii").lower() for match in _SOURCE_TYPE.finditer(data)]
    how = next((SOURCE_TYPES[name] for name in types if name in SOURCE_TYPES), "")

    has_manifest = b"jumb" in data and b"c2pa" in data
    if has_manifest:
        makers = [
            *_name_after(data, _GENERATOR_INFO),
            *_name_after(data, _CLAIM_GENERATOR),
            *_name_after(data, _SOFTWARE_AGENT),
        ]
        known = [
            name for name in makers if any(needle in name.lower() for needle, _ in KNOWN_TOOLS)
        ]
        moments = _moments(data)
        made_at = min(moments) if moments else None
        # A manifest is only a finding when it says generation happened, or names
        # a generator. Cameras and photo editors write Content Credentials too.
        if how or known:
            maker = (known or makers or ["an unnamed tool"])[0]
            titles = _name_after(data, _TITLE)
            marks.append(
                AiMark(
                    made_by=maker,
                    how=how,
                    made_at=made_at,
                    record="Content Credentials",
                    asset=titles[0] if titles else "",
                )
            )
    elif how:
        # The IPTC term on its own, in XMP: Google writes it on every Gemini image.
        marks.append(AiMark(made_by="an AI image tool", how=how, made_at=None, record="IPTC label"))

    if _SD_SETTINGS.search(data):
        marks.append(
            AiMark(
                made_by="Stable Diffusion",
                how=SOURCE_TYPES["trainedalgorithmicmedia"],
                made_at=None,
                record="generation settings",
            )
        )
    elif _COMFY_GRAPH.search(data):
        marks.append(
            AiMark(
                made_by="ComfyUI",
                how=SOURCE_TYPES["trainedalgorithmicmedia"],
                made_at=None,
                record="generation settings",
            )
        )
    return marks


def printed_date(value: str | None) -> datetime | None:
    """A date as a certificate prints it ("September 10, 2023", "10 Sep 2023", "2023-09-10")."""
    if not value:
        return None
    text = value.strip().lower().replace(",", " ")
    iso = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if iso:
        year, month, day = (int(part) for part in iso.groups())
    else:
        words = text.split()
        month = next(
            (_MONTHS[word.rstrip(".")] for word in words if word.rstrip(".") in _MONTHS), 0
        )
        # "10th" is 10: an ordinal's letters come off, a word that is not a number
        # stays a word.
        numbers = [
            int(digits)
            for word in words
            if (digits := re.sub(r"(?:st|nd|rd|th)$", "", word)).isdigit()
        ]
        years = [number for number in numbers if number > 1900]
        days = [number for number in numbers if 1 <= number <= 31]
        if not (month and years and days):
            return None
        year, day = years[0], days[0]
    try:
        return datetime(year, month, day, tzinfo=UTC)
    except ValueError:
        return None


def _on(moment: datetime) -> str:
    """A day as a person writes it: "5 October 2026"."""
    return f"{moment.day} {moment.strftime('%B %Y')}"


def ai_mark_flags(
    marks: list[AiMark],
    *,
    printed: str | None = None,
    where: str = "",
    inside_pdf: bool = False,
    pdf_made_with: str = "",
    text_layer: bool = False,
) -> list[Flag]:
    """One flag for the labels a file carries, worded for the student and the reviewer.

    Three parts, in the order a reviewer needs them (design rules §2, rule 2): what
    the file says, the ordinary reason a real certificate might say it too, and
    what settles it. The date the certificate prints is set beside the date the
    file was made when they are far apart - a comparison of two dates, not a
    conclusion.

    A PDF carrying a record made for a picture was built around that picture -
    on 7 October 2026 a datathon certificate made in Adobe Illustrator on a
    background ChatGPT drew. "The file says it was made by an AI image tool" was
    more than the file said, so such a PDF is described as what it is: a picture
    inside it carries the label, the PDF names the program that made it, and its
    words are the PDF's own text where they were read from its text layer.
    """
    if not marks:
        return []
    mark = marks[0]
    how = mark.how or "made or changed with an AI image tool"
    picture_in_pdf = inside_pdf and mark.is_picture
    made = "the picture" if picture_in_pdf else "the file"
    if picture_in_pdf:
        parts = [f"A picture inside this PDF carries a label saying it was {how}."]
    else:
        parts = [f"The file says it was {how}."]
    if mark.made_by != "an AI image tool":
        named = f"It carries a label naming {mark.tool} as its maker"
        if mark.made_at is not None:
            named += f", dated {_on(mark.made_at)}"
        parts.append(f"{named}.")
    elif mark.made_at is not None:
        parts.append(f"The label is dated {_on(mark.made_at)}.")

    issued = printed_date(printed)
    if (
        issued is not None
        and mark.made_at is not None
        and (mark.made_at - issued).days > _DATE_GAP_DAYS
    ):
        parts.append(
            f"The certificate prints {_on(issued)}, but {made} was made on {_on(mark.made_at)}."
        )
    if picture_in_pdf:
        if pdf_made_with:
            parts.append(f"The PDF names {pdf_made_with} as the program that made it.")
        if text_layer:
            parts.append(
                "The words on the certificate are the PDF's own text, not part of that picture."
            )
        parts.append(
            "Certificates are often designed on a background an AI tool drew, so the label "
            "alone settles nothing: look the certificate up on the issuer's website."
        )
    else:
        parts.append(
            "A real certificate run through an AI tool to sharpen or enlarge it carries "
            "the same label, so check before relying on it: ask for the file the issuer "
            "sent, or look the certificate up on the issuer's website."
        )

    return [
        Flag(
            kind=FlagKind.DOCUMENT_INTEGRITY,
            code="AI_TOOL_MARK",
            message=" ".join(parts),
            source=where,
        )
    ]
