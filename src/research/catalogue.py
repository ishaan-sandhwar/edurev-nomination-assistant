"""The certifications this system already knows, and how to recognise one on a page.

``data/reference/credentials.json`` holds what was researched on 23 September
2026: for each certification family, what kind of credential it is, whether its
exam is proctored, and what the exam costs - with the page the price came from and
the date it was read. It is public information about credentials, never about a
student, so unlike the course list it is committed.

**Industry certifications are matched first, and only by their own wording.**
"AWS Certified Solutions Architect - Associate" names the credential; "Amazon Web
Services" alone does not, because a Coursera course AWS authored prints the same
name. A page carrying a course platform's name, or exam-prep wording, never
matches an industry certification at all: a Coursera course called "Exam Prep: AWS
Certified Cloud Practitioner" is a course about the exam, not the exam.

A certification the catalogue does not know is not a failure. It is researched on
this laptop when it first arrives (``lookup.py``), and what is learned is kept.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.research.schema import CredentialKind, CredentialProfile, FactSource, Fee

CATALOGUE_PATH = Path(__file__).resolve().parents[2] / "data" / "reference" / "credentials.json"

# Kinds a catalogue row may carry. LISTED_MOOC comes from the University's list,
# never from the catalogue, and UNKNOWN is what no row says.
CATALOGUE_KINDS = frozenset(
    {
        CredentialKind.INDUSTRY_CERTIFICATION,
        CredentialKind.UNIVERSITY_MOOC,
        CredentialKind.PLATFORM_COURSE,
    }
)
CURRENCIES = frozenset({"INR", "USD"})

# Hyphen, non-breaking hyphen, figure dash, en dash, em dash, horizontal bar,
# minus sign: every dash a certificate title is typeset with, read as "-".
_DASHES = re.compile("[" + chr(0x2010) + "-" + chr(0x2015) + chr(0x2212) + "]")
_SPACE = re.compile(r"\s+")


class CatalogueError(ValueError):
    """Raised once, listing every problem in the catalogue file."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__(f"{len(problems)} problem(s) in the catalogue: " + "; ".join(problems))


def normalise(text: str) -> str:
    """Lower case, one kind of dash, single spaces - the form every pattern is written for."""
    return tidy(text).lower()


def tidy(text: str) -> str:
    """One kind of dash and single spaces, with the page's own capitals kept."""
    return _SPACE.sub(" ", _DASHES.sub("-", text or "")).strip()


@dataclass(frozen=True)
class CatalogueEntry:
    """One certification family, as researched."""

    id: str
    issuer: str
    family: str
    kind: CredentialKind
    origin: str
    proctored: bool | None
    patterns: tuple[re.Pattern[str], ...]
    exclude: tuple[re.Pattern[str], ...]
    fee: Fee | None
    source: str
    source_kind: str
    checked_on: str
    research_urls: tuple[str, ...]

    def matches(self, text: str) -> bool:
        """True when normalised text names this family and nothing excludes it."""
        if any(pattern.search(text) for pattern in self.exclude):
            return False
        return any(pattern.search(text) for pattern in self.patterns)

    def named_in(self, text: str) -> str:
        """The words on the page that named this family - "CompTIA Security+" - as printed.

        This, not a field the layout pattern read, is what a lookup searches for: a
        field can run past the credential into the next line, which on a CompTIA
        certificate is the holder's name.
        """
        printed = tidy(text)
        for pattern in self.patterns:
            found = re.search(pattern.pattern, printed, flags=re.IGNORECASE)
            if found is not None:
                return found.group(0).strip(" -:")
        return ""

    def profile(self, credential: str = "") -> CredentialProfile:
        """This family as a profile, named by what the document printed when it printed one."""
        return CredentialProfile(
            issuer=self.issuer,
            credential=credential or self.family,
            kind=self.kind,
            origin=self.origin,
            proctored=self.proctored,
            fee=self.fee,
            source=FactSource.CATALOGUE,
            source_url=self.source,
            source_kind=self.source_kind,
            checked_on=self.checked_on,
            catalogue_id=self.id,
        )


@dataclass(frozen=True)
class Catalogue:
    """Every known family, in match order, and the rupee rate fees convert at."""

    version: str
    entries: tuple[CatalogueEntry, ...]
    usd_to_inr: float
    rate_basis: str
    rate_source: str
    platform_markers: tuple[re.Pattern[str], ...]
    prep_markers: tuple[re.Pattern[str], ...]

    def on_a_course_platform(self, normalised_text: str) -> bool:
        """True when the page is a course about something rather than the credential itself."""
        return any(marker.search(normalised_text) for marker in self.platform_markers) or any(
            marker.search(normalised_text) for marker in self.prep_markers
        )

    def match(self, text: str) -> CatalogueEntry | None:
        """The family this text names, most specific first, or None."""
        normalised = normalise(text)
        if not normalised:
            return None
        course = self.on_a_course_platform(normalised)
        for entry in self.entries:
            if course and entry.kind is CredentialKind.INDUSTRY_CERTIFICATION:
                continue
            if entry.matches(normalised):
                return entry
        return None

    def get(self, entry_id: str) -> CatalogueEntry | None:
        """One family by its id."""
        return next((entry for entry in self.entries if entry.id == entry_id), None)

    def fee(self, amount: float, currency: str, note: str = "") -> Fee:
        """A fee with its rupee value, converted at the catalogue's rate."""
        return Fee(
            amount=amount,
            currency=currency,
            inr=to_inr(amount, currency, self.usd_to_inr),
            note=note,
        )


def to_inr(amount: float, currency: str, usd_to_inr: float) -> int | None:
    """Rupees for an amount, or None for a currency this system does not convert."""
    if currency == "INR":
        return round(amount)
    if currency == "USD":
        return round(amount * usd_to_inr)
    return None


def _compile(patterns: object, where: str, problems: list[str]) -> tuple[re.Pattern[str], ...]:
    """Compile a list of patterns, recording rather than raising on a bad one."""
    if not isinstance(patterns, list):
        problems.append(f"{where}: expected a list of patterns")
        return ()
    compiled = []
    for pattern in patterns:
        try:
            compiled.append(re.compile(str(pattern)))
        except re.error as error:
            problems.append(f"{where}: pattern {pattern!r} does not compile ({error})")
    return tuple(compiled)


def parse_catalogue(raw: dict) -> Catalogue:
    """Build a catalogue from its JSON, checking every row.

    A price with no source is the one mistake this file must not hold: it would be
    shown to a student as researched when nobody read it anywhere.
    """
    problems: list[str] = []
    rate = raw.get("usd_to_inr") or {}
    usd_to_inr = float(rate.get("rate") or 0)
    if usd_to_inr <= 0:
        problems.append("usd_to_inr.rate must be a positive number")

    entries: list[CatalogueEntry] = []
    seen: set[str] = set()
    for index, row in enumerate(raw.get("entries") or []):
        where = f"entries[{index}] ({row.get('id', '?')})"
        entry_id = str(row.get("id") or "").strip()
        if not entry_id:
            problems.append(f"{where}: no id")
        elif entry_id in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(entry_id)

        try:
            kind = CredentialKind(row.get("kind"))
        except ValueError:
            problems.append(f"{where}: unknown kind {row.get('kind')!r}")
            continue
        if kind not in CATALOGUE_KINDS:
            problems.append(f"{where}: kind {kind.value} cannot come from the catalogue")

        patterns = _compile(row.get("patterns"), where, problems)
        if not patterns:
            problems.append(f"{where}: no patterns, so nothing can ever match it")

        fee = None
        raw_fee = row.get("fee")
        if raw_fee is not None:
            currency = str(raw_fee.get("currency") or "")
            if currency not in CURRENCIES:
                problems.append(
                    f"{where}: currency {currency!r} is not one of {sorted(CURRENCIES)}"
                )
            amount = float(raw_fee.get("amount", -1))
            if amount < 0:
                problems.append(f"{where}: a fee cannot be negative")
            if not str(row.get("source") or "").startswith("https://"):
                problems.append(f"{where}: a fee needs the https page it was read from")
            if not row.get("checked_on"):
                problems.append(f"{where}: a fee needs the date it was checked")
            fee = Fee(
                amount=amount,
                currency=currency,
                inr=to_inr(amount, currency, usd_to_inr),
                note=str(raw_fee.get("note") or ""),
                source=FactSource.CATALOGUE,
                url=str(row.get("source") or ""),
                source_kind=str(row.get("source_kind") or ""),
                checked_on=str(row.get("checked_on") or ""),
            )

        proctored = row.get("proctored")
        entries.append(
            CatalogueEntry(
                id=entry_id,
                issuer=str(row.get("issuer") or ""),
                family=str(row.get("family") or ""),
                kind=kind,
                origin=str(row.get("origin") or ""),
                proctored=proctored if isinstance(proctored, bool) else None,
                patterns=patterns,
                exclude=_compile(row.get("exclude") or [], where, problems),
                fee=fee,
                source=str(row.get("source") or ""),
                source_kind=str(row.get("source_kind") or ""),
                checked_on=str(row.get("checked_on") or ""),
                research_urls=tuple(str(url) for url in row.get("research_urls") or ()),
            )
        )

    platform = _compile(
        raw.get("course_platform_markers") or [], "course_platform_markers", problems
    )
    prep = _compile(raw.get("prep_markers") or [], "prep_markers", problems)
    if problems:
        raise CatalogueError(problems)

    # Industry certifications first, because they are matched on their own wording
    # and a platform row would otherwise claim an AWS certificate that mentions a
    # platform. Within a kind the file's order holds: specific before general.
    order = {
        CredentialKind.INDUSTRY_CERTIFICATION: 0,
        CredentialKind.UNIVERSITY_MOOC: 1,
        CredentialKind.PLATFORM_COURSE: 2,
    }
    ordered = sorted(enumerate(entries), key=lambda pair: (order.get(pair[1].kind, 3), pair[0]))
    return Catalogue(
        version=str(raw.get("version") or ""),
        entries=tuple(entry for _, entry in ordered),
        usd_to_inr=usd_to_inr,
        rate_basis=str(rate.get("basis") or ""),
        rate_source=str(rate.get("source") or ""),
        platform_markers=platform,
        prep_markers=prep,
    )


@lru_cache(maxsize=4)
def load_catalogue(path: Path = CATALOGUE_PATH) -> Catalogue:
    """The catalogue on disk, parsed and checked once per process."""
    return parse_catalogue(json.loads(Path(path).read_text(encoding="utf-8")))


__all__ = [
    "CATALOGUE_PATH",
    "Catalogue",
    "CatalogueEntry",
    "CatalogueError",
    "load_catalogue",
    "normalise",
    "parse_catalogue",
    "to_inr",
]
