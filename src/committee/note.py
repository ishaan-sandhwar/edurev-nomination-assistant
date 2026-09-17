"""The student's own note to the committee, laid out so it reads in seconds.

Some claims cannot be evidenced by a document alone. A student who ran an event
knows where it happened and when; a student whose work is a video knows the
minute the relevant part starts; a student paid through a platform knows which
client the credit belongs to. None of that is printed on a certificate, and today
it either goes unsaid or arrives as a paragraph a reviewer has to mine.

So the student writes it once, and this module lays it out. Two rules govern
what "lays it out" is allowed to mean.

**The student's words are never rewritten.** ``NoteReading.text`` is the note
exactly as typed. Nothing here paraphrases, condenses or improves it. A summary
that drifted would put words in a student's mouth in front of the people deciding
their nomination, and the student would never see the version that was read.

**Nothing here judges the note.** It finds the addresses and the times and
lifts them to the top, because those are what a reviewer would otherwise scroll
to find. It does not say whether a note is convincing, complete or true
(design rules §2, rules 1 and 2).

The link host is shown beside every link on purpose. A reviewer should see where
an address goes before they click it, and this system never fetches one on their
behalf - a link in a note is a student's claim about where something lives, not a
thing the system has checked (see ``src/verification`` for the same argument
about issuer pages).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

# Bare URLs, as people paste them. Trailing punctuation is stripped afterwards
# rather than excluded here, because a sentence ending in a link is normal and a
# pattern that tries to handle it inline stops matching legitimate paths.
_URL = re.compile(r"\bhttps?://[^\s<>\"']+", re.IGNORECASE)

# Trailing characters that belong to the sentence, not the address.
_TRAILING = ".,;:!?)]}'\""

# mm:ss or h:mm:ss - a moment in a recording, or a time of day. The two cannot be
# told apart from the text: "starts at 9:00" is an offset into a video and "ran
# 9:00 to 11:30" is a clock time, and both are worth lifting out, because both are
# a student pointing at a specific moment. So the field is `times` and the panel
# says "times mentioned" rather than claiming to know which kind it found.
# Bounded on both sides so that a score like 3:1 does not match.
_TIME = re.compile(r"(?<![\d:])(?:\d{1,2}:)?[0-5]?\d:[0-5]\d(?![\d:])")

# Long enough for context, short enough that the panel stays scannable.
MAX_NOTE_CHARS = 2000

# How much of the run-up to a link to keep as its label. Short on purpose: a
# label is the phrase that introduced the address, not the paragraph around it.
_LABEL_CHARS = 48


@dataclass(frozen=True)
class NoteLink:
    """One address the student included, with where it points."""

    url: str
    host: str
    label: str = ""  # the phrase that introduced it. Context, not a description.


@dataclass(frozen=True)
class NoteReading:
    """A student's note, with the parts a reviewer would hunt for lifted out."""

    text: str  # exactly as the student typed it
    links: tuple[NoteLink, ...] = ()
    times: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        """True when there is no note at all, so no panel is drawn."""
        return not self.text.strip()

    @property
    def has_pointers(self) -> bool:
        """True when something was worth lifting out of the prose."""
        return bool(self.links or self.times)


def _tidy(url: str) -> str:
    """Drop sentence punctuation that a paste left clinging to the address."""
    trimmed = url
    while trimmed and trimmed[-1] in _TRAILING:
        # A closing bracket belongs to the address when the address opened one
        # itself, the way a Wikipedia path does.
        if trimmed[-1] == ")" and trimmed.count("(") > trimmed.count(")") - 1:
            break
        trimmed = trimmed[:-1]
    return trimmed


def _label_for(text: str, start: int) -> str:
    """The words immediately before the link - whatever introduced it.

    The whole line is the wrong window. A student who writes one flowing paragraph
    with two links in it gets that paragraph as the label on both, cut mid-word,
    each carrying the other's address - which is noise where a label was meant to
    be. What actually names a link is the phrase just before it: "Recording:",
    "Invoices in". So the window is short, starts after the nearest sentence end,
    and any address inside it belongs to some other link and is dropped.
    """
    line_start = text.rfind("\n", 0, start) + 1
    window = text[max(line_start, start - _LABEL_CHARS) : start]
    for sentence_end in (". ", "! ", "? "):
        cut = window.rfind(sentence_end)
        if cut != -1:
            window = window[cut + len(sentence_end) :]
    window = _URL.sub("", window)
    return re.sub(r"\s+", " ", window).strip(" -–—:,\t")


def read_note(note: str) -> NoteReading:
    """Lay out one student note. The text is returned unchanged.

    Duplicate addresses are reported once - a student who pastes the same link
    under three headings has given the reviewer one place to look, not three.
    """
    text = (note or "").strip()
    if not text:
        return NoteReading(text="")

    links: list[NoteLink] = []
    seen: set[str] = set()
    for match in _URL.finditer(text):
        url = _tidy(match.group(0))
        if not url or url in seen:
            continue
        seen.add(url)
        host = urlsplit(url).netloc.lower()
        links.append(NoteLink(url=url, host=host, label=_label_for(text, match.start())))

    times = tuple(dict.fromkeys(match.group(0) for match in _TIME.finditer(text)))

    return NoteReading(text=text, links=tuple(links), times=times)


def note_to_json(reading: NoteReading) -> dict[str, object]:
    """The reading, ready for the interface."""
    return {
        "text": reading.text,
        "links": [
            {"url": link.url, "host": link.host, "label": link.label} for link in reading.links
        ],
        "times": list(reading.times),
        "has_pointers": reading.has_pointers,
    }


__all__ = ["MAX_NOTE_CHARS", "NoteLink", "NoteReading", "note_to_json", "read_note"]
