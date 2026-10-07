"""What the Standing Committee grants when it passes a nomination to the Category Incharge.

His word, 6 October 2026: the Committee decides which course a benefit lands on and
how much of it - the whole course, every CA, or only some of the CAs (one or two of
three). The ranked course suggestions this portal used to show the reviewers were
dropped the same day: the people deciding know the courses, and a list of guesses
beside their decision was of no use to them.

So nothing here suggests anything. The Committee member types the course and picks
how much; this module only checks that what they picked is complete, says it in one
plain line, and the Incharge and the decision sheet read that line. Recording a
human's grant is not the system granting anything (design rules §2, rule 1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# How much of the course is exempted, as the Committee picks it.
EXEMPTIONS: dict[str, str] = {
    "course": "The whole course",
    "all_ca": "Every CA",
    "some_ca": "Some of the CAs",
    "none": "Not a course or CA benefit",
}
SOME_CA = "some_ca"
NONE = "none"
# A course's continuous assessments, as he described them: "there are 3 CA".
CA_COUNT = 3
MAX_COURSE_CHARS = 120

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


@dataclass(frozen=True)
class Grant:
    """One Committee member's grant, checked."""

    exemption: str
    course: str = ""
    cas: tuple[int, ...] = ()

    def how_much(self) -> str:
        """How much of the course, without the course: the sheet's own column."""
        if self.exemption == SOME_CA:
            return " and ".join(f"CA {number}" for number in self.cas)
        return EXEMPTIONS[self.exemption]

    def describe(self) -> str:
        """The grant in one plain line, as the Incharge and the sheet read it."""
        if self.exemption == NONE:
            return EXEMPTIONS[NONE]
        if self.exemption == "course":
            return f"The whole course exempted: {self.course}"
        if self.exemption == "all_ca":
            return f"Every CA of {self.course} exempted"
        listed = " and ".join(f"CA {number}" for number in self.cas)
        return f"{listed} of {self.course} exempted"

    def to_json(self) -> dict[str, Any]:
        """The grant as the portal and the payload carry it."""
        return {
            "exemption": self.exemption,
            "course": self.course,
            "cas": list(self.cas),
            "text": self.describe(),
        }


def checked(exemption: str, course: str, cas: list[int]) -> Grant:
    """A complete grant from what the Committee member picked, or ValueError saying what is missing.

    Picking every CA one by one is the same grant as "Every CA", and is kept as that.
    """
    if exemption not in EXEMPTIONS:
        raise ValueError("Pick how much of the course is exempted.")
    if exemption == NONE:
        return Grant(exemption=NONE)
    named = " ".join(_CONTROL.sub(" ", course).split())[:MAX_COURSE_CHARS]
    if not named:
        raise ValueError("Say which course the benefit is in - its code or its name.")
    if exemption != SOME_CA:
        if cas:
            raise ValueError("Pick CAs only when some of the CAs are exempted.")
        return Grant(exemption=exemption, course=named)
    chosen = tuple(sorted(set(cas)))
    if not chosen:
        raise ValueError("Pick which CAs are exempted.")
    if any(number < 1 or number > CA_COUNT for number in chosen):
        raise ValueError(f"A CA is numbered 1 to {CA_COUNT}.")
    if len(chosen) == CA_COUNT:
        return Grant(exemption="all_ca", course=named)
    return Grant(exemption=SOME_CA, course=named, cas=chosen)


def from_json(value: Any) -> Grant | None:
    """A stored grant, or None for a nomination the Committee has not passed on."""
    if not isinstance(value, dict) or value.get("exemption") not in EXEMPTIONS:
        return None
    cas = value.get("cas")
    return Grant(
        exemption=str(value["exemption"]),
        course=str(value.get("course") or ""),
        cas=tuple(int(number) for number in cas) if isinstance(cas, list) else (),
    )


__all__ = [
    "CA_COUNT",
    "EXEMPTIONS",
    "MAX_COURSE_CHARS",
    "NONE",
    "SOME_CA",
    "Grant",
    "checked",
    "from_json",
]
