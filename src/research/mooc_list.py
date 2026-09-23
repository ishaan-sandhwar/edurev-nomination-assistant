"""The University's MOOC list: which MOOC the school has mapped to which course.

UMS -> MOOC/Certifications -> Registration shows, per course, the MOOCs the school
selected because their syllabus matches the course (docs/img/7.png), and the form
behind each one records the percentage of the syllabus that maps (docs/img/8.png:
75). A certificate for a MOOC on that list is the case the NPTEL/MOOC category is
written for: the completed MOOC stands in for the course, in full or for its
continuous assessment (criteria.md §4).

This system never logs into UMS (design rules §2, rule 4), so the list is a file:
``data/processed/mooc_list.json``, gitignored like the course list because it is
the University's data. Rebuild it from docs/img/7.png and docs/img/9.png. The
author's account shows about twenty mapped pairs across eight terms; the file
holds the four visible in those screenshots, and says so, so "not found on the
list" is never read as "not on the University's list".

Two ways a certificate is recognised, strongest first:

1. **The NPTEL course code in the roll number.** An NPTEL certificate prints a
   roll number like NPTEL25CS91S..., and "25", "CS" and "91" are the run and the
   course: the same course the list links as ``noc25_cs91``. An identifier match,
   not a resemblance.
2. **The MOOC's title printed on the certificate**, compared as whole words after
   normalising case and punctuation. The list links NPTEL's permanent course pages
   (nptel.ac.in/courses/106106139), which no certificate prints, so for those the
   title is the only handle there is.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.research.schema import MoocListing, MoocMatch

MOOC_LIST_PATH = Path(__file__).resolve().parents[2] / "data" / "processed" / "mooc_list.json"

# NPTEL + two-digit run + two-letter discipline + course number + S. The registry's
# own pattern allows two digits for the course; courses run past 99 (noc24_cs101),
# so this one allows three.
NPTEL_ROLL = re.compile(r"NPTEL(\d{2})([A-Z]{2})(\d{2,3})S", re.IGNORECASE)
NOC_CODE = re.compile(r"noc(\d{2})[_-]([a-z]{2})(\d{2,3})", re.IGNORECASE)

# A title shorter than this is too generic to match on its own - "Machine
# Learning" would claim half the certificates anyone uploads.
MIN_TITLE_CHARS = 12

_NOT_WORD = re.compile(r"[^a-z0-9]+")


def title_key(text: str) -> str:
    """Lower case, words only, single spaces, padded so matches fall on word edges."""
    return f" {_NOT_WORD.sub(' ', (text or '').lower()).strip()} "


def noc_code_in(text: str) -> str:
    """The noc code a roll number stands for - "noc25_cs91" - or empty."""
    found = NPTEL_ROLL.search(text or "")
    if found is None:
        return ""
    run, discipline, course = found.groups()
    return f"noc{run}_{discipline.lower()}{course}"


@dataclass(frozen=True)
class MoocList:
    """The list as this system holds it, and how much of the real list that is."""

    listings: tuple[MoocListing, ...] = ()
    source: str = ""
    captured_on: str = ""
    coverage: str = ""  # what share of the University's list this is, in words

    @property
    def is_available(self) -> bool:
        """True when at least one pair is held."""
        return bool(self.listings)

    def match(self, text: str) -> MoocMatch | None:
        """The listing a certificate's text names, or None."""
        if not self.listings or not (text or "").strip():
            return None

        code = noc_code_in(text)
        if code:
            for listing in self.listings:
                linked = NOC_CODE.search(listing.url or "")
                if (
                    linked
                    and f"noc{linked.group(1)}_{linked.group(2).lower()}{linked.group(3)}" == code
                ):
                    return MoocMatch(
                        listing=listing,
                        matched_on=f"the NPTEL course code in the roll number ({code})",
                    )

        printed = title_key(text)
        for listing in self.listings:
            wanted = title_key(listing.mooc_title)
            if len(wanted.strip()) >= MIN_TITLE_CHARS and wanted in printed:
                return MoocMatch(listing=listing, matched_on="the MOOC's title on the certificate")
        return None

    def courses_for(self, match: MoocMatch) -> tuple[MoocListing, ...]:
        """Every listing for the same MOOC title - one MOOC can be mapped to two courses."""
        wanted = title_key(match.listing.mooc_title)
        return tuple(
            listing for listing in self.listings if title_key(listing.mooc_title) == wanted
        )


def parse_mooc_list(raw: dict) -> MoocList:
    """Build the list from its JSON. Rows missing a course code or a title are skipped."""
    listings = []
    for row in raw.get("listings") or []:
        code = str(row.get("course_code") or "").strip().upper()
        title = str(row.get("mooc_title") or "").strip()
        if not code or not title:
            continue
        percent = row.get("syllabus_mapping_percent")
        listings.append(
            MoocListing(
                course_code=code,
                course_title=str(row.get("course_title") or "").strip(),
                mooc_title=title,
                provider=str(row.get("provider") or "").strip(),
                url=str(row.get("url") or "").strip(),
                syllabus_mapping_percent=float(percent)
                if isinstance(percent, int | float)
                else None,
            )
        )
    return MoocList(
        listings=tuple(listings),
        source=str(raw.get("source") or ""),
        captured_on=str(raw.get("captured_on") or ""),
        coverage=str(raw.get("coverage") or ""),
    )


@lru_cache(maxsize=4)
def load_mooc_list(path: Path = MOOC_LIST_PATH) -> MoocList:
    """The list on disk, or an empty one when the file has not been built."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return MoocList()
    return parse_mooc_list(raw)


__all__ = [
    "MOOC_LIST_PATH",
    "MoocList",
    "load_mooc_list",
    "noc_code_in",
    "parse_mooc_list",
    "title_key",
]
