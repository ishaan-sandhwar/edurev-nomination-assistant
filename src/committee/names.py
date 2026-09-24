"""Compare the holder's name across the documents in one packet.

The Standing Committee already does this by hand: the transcript is put on the
table and the name on it is matched against the name on every certificate. This
module does the same comparison and hands the reviewer the result. It is the
fourth item on the build queue and it exists because of a measured gap - two
fixtures in which one document names a different person read at 0.97 confidence
and raised no flag of any kind, for the plain reason that **the name was never
lifted off either page**. ``holder_name`` in ``SCHEMA_FIELDS`` is the other half
of the fix; this is what makes it mean something.

Three rules shape everything below.

**It never concludes anything** (design rules §2, rule 2). Two documents printing
different names is a fact about two documents. It is not evidence of forgery,
and the words this module produces never suggest it is. Most disagreements have
an ordinary cause and the report says so beside the finding.

**Difference is not disagreement.** A packet where one issuer prints
``ISHAAN SANDHWAR``, another ``Ishaan Sandhwar`` and a third ``I. Sandhwar``
contains one name written three ways, and reporting that as a discrepancy would
train a reviewer to ignore this panel by the second nomination. Case, spacing,
punctuation, honorifics, name order and initials are all normalised or
recognised, and only what survives all of that is reported.

**A warning carries no person's name** (design rules §2, rule 8). The flag names
the documents and says they disagree. The names themselves travel as structured
data on the finding, rendered beside the readings they came from - a value on a
document, which is what they are, rather than an allegation about a person.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum

from src.extraction.schema import document_label
from src.schemas import Flag, FlagKind

# Titles and suffixes that are not part of a name. Matched as whole tokens after
# punctuation is stripped, so "Dr" catches "Dr." and "DR" alike.
HONORIFICS: frozenset[str] = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "miss",
        "mx",
        "dr",
        "prof",
        "professor",
        "shri",
        "sri",
        "smt",
        "kum",
        "sh",
        "er",
        "capt",
        "maj",
        "col",
        "rev",
        "jr",
        "sr",
        "phd",
    }
)

# Below this, a read is too uncertain to compare. A name the extractor was unsure
# of, matched against a name it was sure of, produces a disagreement that says
# more about the scan than about the packet.
COMPARE_CONFIDENCE_FLOOR = 0.60


class Agreement(str, Enum):
    """How two names relate once both have been normalised."""

    SAME = "same"
    # Same tokens, different order. "Sandhwar Ishaan" against "Ishaan Sandhwar" -
    # extremely common where one issuer prints surname first.
    ORDER_DIFFERS = "order_differs"
    # One side abbreviates what the other spells out: "I. Sandhwar", "Ishaan S".
    INITIALS_MATCH = "initials_match"
    # One name's tokens are a subset of the other's. A middle name one issuer
    # records and another does not is the usual cause.
    PARTIAL = "partial"
    DIFFERENT = "different"

    @property
    def is_consistent(self) -> bool:
        """True for everything except an outright difference."""
        return self is not Agreement.DIFFERENT


# Why two names that are not identical usually differ. Shown with the finding so
# a reviewer reads it as something to check rather than something to act on.
ORDINARY_REASONS: dict[Agreement, str] = {
    Agreement.ORDER_DIFFERS: "One issuer prints the surname first.",
    Agreement.INITIALS_MATCH: "One issuer abbreviates a name the other spells out.",
    Agreement.PARTIAL: "One issuer records a middle name the other does not.",
    # Worded to hold whether the two sides are two documents or a document and
    # what the student typed - both comparisons run, and a reason that only fits
    # one of them reads as though the system had not looked properly.
    Agreement.DIFFERENT: (
        "Names are often written differently on different records - a "
        "transliteration, a changed name, or a middle name recorded as a "
        "surname. This is a comparison, not a finding about the documents."
    ),
}


@dataclass(frozen=True)
class NameReading:
    """One holder name, as printed on one document."""

    source_label: str
    printed: str
    normalised: str
    confidence: float

    @property
    def is_comparable(self) -> bool:
        """False when the read was too uncertain, or nothing survived normalising."""
        return bool(self.normalised) and self.confidence >= COMPARE_CONFIDENCE_FLOOR


@dataclass(frozen=True)
class NamePair:
    """Two readings and how they relate. Never a judgement about either."""

    left: NameReading
    right: NameReading
    agreement: Agreement

    @property
    def note(self) -> str:
        """The ordinary reason for this kind of difference, or empty when identical."""
        return ORDINARY_REASONS.get(self.agreement, "")


@dataclass(frozen=True)
class NameCrossMatch:
    """Every holder name in one packet, and where they do not line up."""

    readings: tuple[NameReading, ...] = ()
    pairs: tuple[NamePair, ...] = ()
    # The name the student stated about themselves, normalised. Empty when they
    # stated none; this system never reads it out of UMS.
    stated: str = ""
    stated_printed: str = ""
    flags: tuple[Flag, ...] = ()

    @property
    def comparable(self) -> tuple[NameReading, ...]:
        """The readings clear enough to compare."""
        return tuple(item for item in self.readings if item.is_comparable)

    @property
    def disagreements(self) -> tuple[NamePair, ...]:
        """Pairs that differ after every ordinary variation is allowed for."""
        return tuple(pair for pair in self.pairs if pair.agreement is Agreement.DIFFERENT)

    @property
    def is_consistent(self) -> bool:
        """True when nothing in the packet disagrees. True of an empty packet."""
        return not self.disagreements

    @property
    def has_anything_to_show(self) -> bool:
        """False when no document carried a name, so the panel stays off the screen."""
        return bool(self.comparable)


def normalise(raw: str) -> str:
    """Reduce a printed name to what two spellings of it have in common.

    Accents folded, case dropped, honorifics removed, punctuation turned into
    spaces. What comes back is for comparison only and is never shown to anyone:
    the printed form is what a reviewer reads.
    """
    if not raw:
        return ""
    # NFKD splits an accented character into its base plus the accent, and the
    # accents are then dropped - so "José" and "Jose" compare equal rather than
    # being reported as two people.
    folded = unicodedata.normalize("NFKD", raw)
    stripped = "".join(char for char in folded if not unicodedata.combining(char))
    lowered = re.sub(r"[^a-z\s]+", " ", stripped.casefold())
    tokens = [token for token in lowered.split() if token and token not in HONORIFICS]
    return " ".join(tokens)


def _tokens(normalised: str) -> tuple[str, ...]:
    """The comparable parts of a normalised name."""
    return tuple(part for part in normalised.split() if part)


def _initials_compatible(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    """True when one side abbreviates the other, token for token.

    Both sides must have the same number of tokens in the same order, and each
    pair must either be equal or be a single letter that opens the other. So
    "i sandhwar" matches "ishaan sandhwar", and "i s" matches it too, while
    "i kumar" does not.
    """
    if len(left) != len(right):
        return False
    matched_an_initial = False
    for one, other in zip(left, right, strict=True):
        if one == other:
            continue
        short, long = (one, other) if len(one) < len(other) else (other, one)
        if len(short) == 1 and long.startswith(short):
            matched_an_initial = True
            continue
        return False
    return matched_an_initial


def compare(left: str, right: str) -> Agreement:
    """How two normalised names relate. Order of arguments does not matter."""
    left_tokens, right_tokens = _tokens(left), _tokens(right)
    if not left_tokens or not right_tokens:
        return Agreement.DIFFERENT
    if left_tokens == right_tokens:
        return Agreement.SAME
    if sorted(left_tokens) == sorted(right_tokens):
        return Agreement.ORDER_DIFFERS
    if _initials_compatible(left_tokens, right_tokens):
        return Agreement.INITIALS_MATCH
    # One name's tokens wholly contained in the other's. Two tokens in common is
    # a given name and a surname, which is the same person written at two
    # lengths. One token in common is only a shared surname - and two people can
    # share one - so that stays a difference unless the shorter name is a single
    # token, where a certificate printing one name is ordinary rather than
    # contradictory.
    left_set, right_set = set(left_tokens), set(right_tokens)
    contained = left_set <= right_set or right_set <= left_set
    enough = len(left_set & right_set) >= 2 or min(len(left_set), len(right_set)) == 1
    if contained and enough:
        return Agreement.PARTIAL
    return Agreement.DIFFERENT


def read_names(documents: list[dict]) -> list[NameReading]:
    """Lift the holder name off each stored reading in a packet.

    ``documents`` are the extraction results as they were stored with the
    nomination, so this works on a packet saved weeks ago rather than only on one
    being prepared now. A document carrying no name is skipped rather than
    reported as a gap: most pages do not print one, and demanding it would invent
    a requirement the University never published.
    """
    readings: list[NameReading] = []
    for document in documents:
        if not isinstance(document, dict):
            continue
        printed, confidence = _named_field(document)
        if not printed:
            continue
        readings.append(
            NameReading(
                # What kind of document it is, not the content hash it is filed
                # under: the reviewer reads this beside the name.
                source_label=document_label(document.get("document_type")),
                printed=printed,
                normalised=normalise(printed),
                confidence=confidence,
            )
        )
    return readings


def _named_field(document: dict) -> tuple[str, float]:
    """The holder name and its confidence out of one stored reading."""
    rows = document.get("fields")
    if not isinstance(rows, list):
        return "", 0.0
    for row in rows:
        if not isinstance(row, dict) or row.get("name") != "holder_name":
            continue
        value = row.get("value")
        if not isinstance(value, str) or not value.strip():
            return "", 0.0
        raw_confidence = row.get("confidence")
        confidence = float(raw_confidence) if isinstance(raw_confidence, int | float) else 0.0
        return value.strip(), confidence
    return "", 0.0


def cross_match(documents: list[dict], stated_name: str = "") -> NameCrossMatch:
    """Compare every holder name in a packet, and the student's own stated name.

    The student's name is included as another reading rather than as an
    authority: they typed it themselves and nothing here has checked it against
    UMS, which this system never reads (design rules §2, rule 4). A packet whose
    documents agree with each other and not with what the student typed is
    exactly as worth a reviewer's eye as the other way round.
    """
    readings = read_names(documents)
    stated = normalise(stated_name)
    if stated:
        readings.append(
            NameReading(
                source_label="what the student stated",
                printed=stated_name.strip(),
                normalised=stated,
                confidence=1.0,
            )
        )

    comparable = [item for item in readings if item.is_comparable]
    pairs: list[NamePair] = []
    for index, left in enumerate(comparable):
        for right in comparable[index + 1 :]:
            agreement = compare(left.normalised, right.normalised)
            if agreement is Agreement.SAME:
                continue
            pairs.append(NamePair(left=left, right=right, agreement=agreement))

    return NameCrossMatch(
        readings=tuple(readings),
        pairs=tuple(pairs),
        stated=stated,
        stated_printed=stated_name.strip(),
        flags=tuple(_flags(pairs)),
    )


def _flags(pairs: list[NamePair]) -> list[Flag]:
    """One flag per outright difference, naming the documents and not the people.

    Only ``DIFFERENT`` raises one. An order swap or an initial is a spelling
    difference, reported on the panel and never as a flag - a reviewer who is
    warned about "Sandhwar Ishaan" against "Ishaan Sandhwar" learns to skip the
    warnings, and then misses the one that mattered.
    """
    flags: list[Flag] = []
    for pair in pairs:
        if pair.agreement is not Agreement.DIFFERENT:
            continue
        flags.append(
            Flag(
                kind=FlagKind.DOCUMENT_INTEGRITY,
                code="NAME_DISAGREEMENT",
                message=(
                    f"The holder name on {_the(pair.left.source_label)} does not "
                    f"match the one on {_the(pair.right.source_label)}. Both names are "
                    f"shown with the readings they came from. "
                    f"{ORDINARY_REASONS[Agreement.DIFFERENT]}"
                ),
                source=f"{pair.left.source_label}; {pair.right.source_label}",
            )
        )
    return flags


def _the(label: str) -> str:
    """A document's name inside a sentence: "the certificate", "what the student stated"."""
    if label.startswith("what "):
        return label
    # "NGO certificate" keeps its capitals; "Certificate" becomes "certificate".
    first = label[:1].lower() if label[1:2].islower() else label[:1]
    return f"the {first}{label[1:]}"


def to_json(result: NameCrossMatch) -> dict:
    """The packet's name comparison, flattened for the reviewer's panel."""
    return {
        "readings": [
            {
                "source_label": item.source_label,
                "printed": item.printed,
                "confidence": item.confidence,
                "is_comparable": item.is_comparable,
            }
            for item in result.readings
        ],
        "pairs": [
            {
                "left": pair.left.source_label,
                "left_printed": pair.left.printed,
                "right": pair.right.source_label,
                "right_printed": pair.right.printed,
                "agreement": pair.agreement.value,
                "is_consistent": pair.agreement.is_consistent,
                "note": pair.note,
            }
            for pair in result.pairs
        ],
        "is_consistent": result.is_consistent,
        "has_anything_to_show": result.has_anything_to_show,
        "compared": len(result.comparable),
        "note": (
            "Names read off the documents and compared with each other. A "
            "difference is something to confirm, never a finding about a "
            "document or the person named on it."
        ),
    }
