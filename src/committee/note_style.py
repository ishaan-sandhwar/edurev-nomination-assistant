"""How each reviewer writes, learned from the messages they confirm.

Asked for on 26 September 2026: the note writer should learn each teacher's way
of writing, and once it has understood it, write that way. A desk working through
a hundred forms writes the same few things a hundred times, and each person has
their own way of saying them. A reviewer who changes "On hold: Please add your
marks sheet before the deadline; it was not included with your nomination." into
"Hold - marks sheet not attached. Upload it before the deadline." should not have
to change it again next time.

What is kept, and when. A reviewer confirms a decision; the portal then has the
few words they typed before pressing "Write it properly" and the message they
confirmed - the written version as it stood, or their own edit of it. That pair is
kept for that reviewer and that decision. A message they wrote in full without the
assistant is kept too, as an example of how they write.

How it is used, in order (``decision_note.write_note``):

1. **The same words again** ("no marks sheet"), or words that read the same
   ("marks sheet nahi hai"), bring back the message they confirmed last time.
2. **The same kind of note about something else** ("no admit card", after "no
   marks sheet") is written in the shape they used: their sentence, with the new
   thing in place of the old.
3. **Anything else** goes to the local model with their last few messages as
   examples of how they write, beside the standard examples.

Every suggestion is still only a suggestion in the reviewer's box, and nothing
moves until they confirm (design rules §2, rule 6).

Nothing about a student is kept. A line is not kept when it carries any part of the
name, registration number, email or phone of the student whose nomination it was;
a number of five digits or more; an email or web address; a date, a number or a
month the reviewer did not type (it would be wrong for the next student); or a word
rule 2 forbids about a document. Lines are kept per reviewer and read only by that
reviewer, who can see every line and forget any of them or all of them. At most
``KEEP_PER_REVIEWER`` lines are kept for anyone, the oldest going first.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.committee.decision_note import (
    MAX_MESSAGE,
    MAX_NOTE,
    PREFIX,
    PROOF_WORDS,
    Shorthand,
    _plain_words,
    _says_a_verdict,
    read_shorthand,
    standard_message,
    tidy,
)
from src.workflow.models import Action, Role

TABLE = """
CREATE TABLE IF NOT EXISTS note_style (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    reviewer  TEXT NOT NULL,
    action    TEXT NOT NULL,
    typed     TEXT NOT NULL DEFAULT '',
    words     TEXT NOT NULL DEFAULT '',
    kind      TEXT NOT NULL DEFAULT '',
    item      TEXT NOT NULL DEFAULT '',
    template  TEXT NOT NULL DEFAULT '',
    message   TEXT NOT NULL,
    kept_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS note_style_by_reviewer ON note_style (reviewer, action, id);
"""

KEEP_PER_REVIEWER = 60
EXAMPLES_IN_PROMPT = 4
# A message a reviewer wrote without the assistant is an example of how they write
# only when it is a message; "no marks sheet" confirmed as it was is shorthand.
MIN_OWN_MESSAGE_WORDS = 4
MAX_REVIEWER = 120
MIN_NAME_PART = 3

SAME_WORDS = (
    "Written the way you wrote it last time for the same words. Check it fits this student."
)
SAME_NOTE = "Written the way you wrote this note before. Check it fits this student."
YOUR_SHAPE = "Written in the shape of your earlier message, with this item in it."

# Held back from the phrasebook: whatever could say who a student is, or would be
# wrong for the next one.
_DIGIT_GAPS = re.compile(r"(?<=\d)[\s./-]+(?=\d)")
_LONG_NUMBER = re.compile(r"\d{5,}")
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+")
_ADDRESS = re.compile(
    r"https?://|www\.|\b[a-z0-9-]+\.(?:com|in|org|net|edu|io|co|ac|gov)\b", re.IGNORECASE
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_WHEN_WORDS = frozenset({
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug",
    "sep", "sept", "oct", "nov", "dec", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "today", "tomorrow", "yesterday", "tonight",
})
# A message naming a kind of document, which an approval about another kind should
# not reuse.
_NAMES_A_DOCUMENT = re.compile(r"certif|document|paper|proof|receipt|letter|sheet", re.IGNORECASE)
_SLOT = re.compile(r"\{(?:item|Item)\}")


@dataclass(frozen=True)
class Recalled:
    """A message from this reviewer's own phrasebook, and how it was found."""

    message: str
    note: str
    # "remembered": what they sent before; "your_shape": their sentence, new item.
    source: str


@dataclass(frozen=True)
class Example:
    """One confirmed message, shown to the model as how this reviewer writes."""

    action: Action
    typed: str
    message: str


def _now() -> str:
    """Now, in UTC, to the second."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _connection():
    """The shared workflow connection, with this table in place."""
    from src.workflow.store import get_store

    connection = get_store().connection()
    connection.executescript(TABLE)
    return connection


def _words_of(text: str) -> set[str]:
    """Lower-case words and numbers."""
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def name_parts(values: Iterable[str]) -> frozenset[str]:
    """The words of a student's name, registration number, email and phone that a
    line may not carry. Parts shorter than three letters are too common to hold."""
    parts: set[str] = set()
    for value in values:
        parts |= {word for word in _words_of(value) if len(word) >= MIN_NAME_PART}
    return frozenset(parts)


def fit_to_keep(text: str, avoid: frozenset[str] = frozenset()) -> bool:
    """Whether a line may go in the phrasebook: nothing in it could say who a student is."""
    if _LONG_NUMBER.search(_DIGIT_GAPS.sub("", text)):
        return False
    if _EMAIL.search(text) or _ADDRESS.search(text):
        return False
    if _says_a_verdict(text):
        return False
    return not (_words_of(text) & avoid)


def _nothing_stale(typed: str, message: str) -> bool:
    """Whether every number, month and day in the message came from the words typed.

    A deadline or an amount the reviewer added while editing belongs to that
    student; offered again for the next one it would be wrong.
    """
    said = _words_of(typed)
    numbers = set(_NUMBER.findall(message)) - set(_NUMBER.findall(typed))
    if numbers:
        return False
    return (_words_of(message) & _WHEN_WORDS) <= said


def _slot(message: str, read: Shorthand) -> str:
    """The message with the thing it was about as a slot, or "" when it does not read so.

    "Hold - marks sheet not attached." about "marks sheet" becomes "Hold - {item} not
    attached." A slot that opens a sentence is written {Item}, to be capitalised.
    """
    if read.kind not in {"missing", "add", "unclear"} or len(read.parts) != 1:
        return ""
    item = read.parts[0]
    if item.lower() in PROOF_WORDS or re.search(r"\d", message) or "{" in message or "}" in message:
        return ""
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(item)}(?![A-Za-z0-9])", re.IGNORECASE)
    if not pattern.search(message):
        return ""

    def slot(match: re.Match[str]) -> str:
        before = message[: match.start()].rstrip()
        opens = not before or before[-1] in ".:!?-"
        return "{Item}" if opens and match.group(0)[:1].isupper() else "{item}"

    return pattern.sub(slot, message)


def _fill(template: str, item: str) -> str:
    """A learned sentence with a new thing in its slot."""
    capital = item[:1].upper() + item[1:]
    return _SLOT.sub(lambda match: capital if match.group(0) == "{Item}" else item, template)


def _clean_reviewer(reviewer: str) -> str:
    """The reviewer's handle, trimmed; empty when there is none."""
    return (reviewer or "").strip()[:MAX_REVIEWER]


def remember(
    reviewer: str, action: Action, typed: str, message: str, *, avoid: Iterable[str] = ()
) -> bool:
    """Keep what a reviewer confirmed, for next time. True when it was kept.

    ``typed`` is what they wrote before asking for it to be written out; empty when
    they wrote the message themselves. ``avoid`` holds the student's name,
    registration number and contact details, none of which may be kept.
    """
    reviewer = _clean_reviewer(reviewer)
    if not reviewer or action not in PREFIX:
        return False
    typed = " ".join((typed or "").split())[:MAX_NOTE]
    message = " ".join((message or "").split())
    if not message or len(message) > MAX_MESSAGE:
        return False
    blocked = name_parts(avoid)
    if not fit_to_keep(message, blocked) or (typed and not fit_to_keep(typed, blocked)):
        return False

    words = " ".join(_plain_words(typed)) if typed else ""
    if typed and (message == tidy(typed) or not words):
        # Their own words, confirmed as they typed them: not a pair to learn from.
        typed, words = "", ""
    if not _nothing_stale(typed, message):
        return False

    connection = _connection()
    if not typed:
        if len(message.split()) < MIN_OWN_MESSAGE_WORDS:
            return False
        kind = item = template = ""
    else:
        if message in {
            standard_message(typed, action),
            standard_message(typed, action, Role.COMMITTEE),
        }:
            # The standard sentence, taken as it stood - the Committee's opens on being
            # passed on rather than approved. Nothing of theirs to learn, and an earlier
            # way of saying the same words is no longer theirs.
            with connection:
                connection.execute(
                    "DELETE FROM note_style WHERE reviewer = ? AND action = ? AND words = ?",
                    (reviewer, action.value, words),
                )
            return False
        read = read_shorthand(typed, action)
        kind = read.kind if read else ""
        item = read.item if read else ""
        template = _slot(message, read) if read else ""

    with connection:
        if words:
            connection.execute(
                "DELETE FROM note_style WHERE reviewer = ? AND action = ? AND words = ?",
                (reviewer, action.value, words),
            )
        else:
            connection.execute(
                "DELETE FROM note_style WHERE reviewer = ? AND action = ? AND words = '' "
                "AND message = ?",
                (reviewer, action.value, message),
            )
        connection.execute(
            "INSERT INTO note_style (reviewer, action, typed, words, kind, item, template,"
            " message, kept_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (reviewer, action.value, typed, words, kind, item, template, message, _now()),
        )
        connection.execute(
            "DELETE FROM note_style WHERE reviewer = ? AND id NOT IN ("
            " SELECT id FROM note_style WHERE reviewer = ? ORDER BY id DESC LIMIT ?)",
            (reviewer, reviewer, KEEP_PER_REVIEWER),
        )
    return True


def _rows(reviewer: str, action: Action | None = None) -> list[Any]:
    """This reviewer's lines, newest first; for one decision when it is given."""
    connection = _connection()
    if action is None:
        return connection.execute(
            "SELECT * FROM note_style WHERE reviewer = ? ORDER BY id DESC", (reviewer,)
        ).fetchall()
    return connection.execute(
        "SELECT * FROM note_style WHERE reviewer = ? AND action = ? ORDER BY id DESC",
        (reviewer, action.value),
    ).fetchall()


def recall(reviewer: str, action: Action, typed: str) -> Recalled | None:
    """The message this reviewer would send for these words, from what they sent before."""
    reviewer = _clean_reviewer(reviewer)
    words = " ".join(_plain_words(typed))
    if not reviewer or not words:
        return None
    rows = [row for row in _rows(reviewer, action) if row["words"]]
    if not rows:
        return None
    for row in rows:
        if row["words"] == words:
            return Recalled(row["message"], SAME_WORDS, "remembered")

    read = read_shorthand(typed, action)
    if read is None:
        return None
    for row in rows:
        if row["kind"] == read.kind and row["item"].lower() == read.item.lower():
            return Recalled(row["message"], SAME_NOTE, "remembered")
    if len(read.parts) == 1:
        for row in rows:
            if row["kind"] == read.kind and row["template"]:
                return Recalled(_fill(row["template"], read.parts[0]), YOUR_SHAPE, "your_shape")
    if read.kind in {"approve", "approve_criteria"}:
        # "Approved. Well done." serves any approval; "All certificates checked"
        # does not serve one about an offer letter.
        for row in rows:
            if row["kind"] == read.kind and not _NAMES_A_DOCUMENT.search(row["message"]):
                return Recalled(row["message"], SAME_NOTE, "remembered")
    return None


def examples(reviewer: str, action: Action, limit: int = EXAMPLES_IN_PROMPT) -> list[Example]:
    """This reviewer's latest confirmed messages: for this decision first, then others."""
    reviewer = _clean_reviewer(reviewer)
    if not reviewer or limit <= 0:
        return []
    rows = _rows(reviewer)
    ordered = [row for row in rows if row["action"] == action.value] + [
        row for row in rows if row["action"] != action.value
    ]
    chosen: list[Example] = []
    for row in ordered[:limit]:
        try:
            chosen.append(Example(Action(row["action"]), row["typed"], row["message"]))
        except ValueError:  # a decision this version no longer has
            continue
    return chosen


def lines(reviewer: str) -> list[dict[str, Any]]:
    """Every line kept for this reviewer, newest first, for their own screen."""
    reviewer = _clean_reviewer(reviewer)
    if not reviewer:
        return []
    shown: list[dict[str, Any]] = []
    for row in _rows(reviewer):
        try:
            decision = PREFIX[Action(row["action"])]
        except (ValueError, KeyError):
            continue
        shown.append(
            {
                "id": row["id"],
                "decision": decision,
                "typed": row["typed"],
                "message": row["message"],
                "kept_at": row["kept_at"],
                "reused_for_similar": bool(row["template"]),
            }
        )
    return shown


def forget(reviewer: str, line_id: int) -> bool:
    """Drop one of this reviewer's lines. False when they have no such line."""
    reviewer = _clean_reviewer(reviewer)
    if not reviewer:
        return False
    connection = _connection()
    with connection:
        removed = connection.execute(
            "DELETE FROM note_style WHERE reviewer = ? AND id = ?", (reviewer, line_id)
        ).rowcount
    return removed > 0


def forget_all(reviewer: str) -> int:
    """Drop every line kept for this reviewer; how many there were."""
    reviewer = _clean_reviewer(reviewer)
    if not reviewer:
        return 0
    connection = _connection()
    with connection:
        return connection.execute(
            "DELETE FROM note_style WHERE reviewer = ?", (reviewer,)
        ).rowcount


__all__ = [
    "KEEP_PER_REVIEWER",
    "Example",
    "Recalled",
    "examples",
    "fit_to_keep",
    "forget",
    "forget_all",
    "lines",
    "name_parts",
    "recall",
    "remember",
]
