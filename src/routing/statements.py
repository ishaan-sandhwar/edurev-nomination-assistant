"""A Head of Department's benefit sentence, read into something routing can use.

A Head of Department writes, in their own words and often in Hinglish, what an
achievement is worth in a course they teach:

    "INT395 me agar student AWS ML certification ya ML ka patent laata hai to grade
    upgradation de sakte hai"

and the system keeps two things from it. The English, rewritten by the same note
rewriter students use (``src/committee/polish.py``), so the next reader of it does
not have to translate. And a reading: the course codes it names, the kinds of
achievement (certification, patent, project...), named credentials or issuers, the
benefit it points at, the domains it belongs to, and the words that identify it.
The reading is made by rule from the text, not by the model, so it is the same
every time and says exactly what it found.

What a sentence is, and is not: the Head of Department's own statement of how they
would look at such a claim. It helps route a matching nomination to them and is
shown to them beside it. It is not a published criterion, it grants nothing and it
decides nothing (design rules §2, rule 1; the project notes §4 - the Guide stays the
source of truth for rules).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass

from src.eligibility.constants import CATEGORY_LABELS
from src.routing.classify import classify, confident
from src.schemas import Category

logger = logging.getLogger(__name__)

MAX_STATEMENT_CHARS = 1000

# LPU course codes: INT395, CSE326, PEA305, CAP 447, MEC-101.
COURSE_CODE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,5})[\s-]?(\d{3,4}[A-Za-z]?)(?![A-Za-z0-9])")

ACHIEVEMENT_KINDS: dict[str, tuple[str, ...]] = {
    "certification": ("certificate", "certification", "certified", "cert", "certs", "badge"),
    "patent": ("patent", "patents", "patented"),
    "project": ("project", "projects", "prototype"),
    "publication": (
        "paper",
        "research paper",
        "publication",
        "published",
        "journal",
        "conference",
        "scopus",
        "ieee",
    ),
    "hackathon": ("hackathon", "hackathons", "competition", "contest", "coding challenge"),
    "internship": ("internship", "intern", "industrial training"),
    "mooc": ("mooc", "nptel", "swayam", "coursera", "udemy", "edx", "online course"),
}

BENEFITS: dict[str, tuple[str, ...]] = {
    Category.GRADE_UPGRADATION.value: (
        "grade upgradation",
        "grade upgrade",
        "upgrade the grade",
        "upgrade grade",
        "grade improvement",
        "improve the grade",
        "grade badh",
        "better grade",
        "higher grade",
    ),
    Category.RECOGNITION_OF_PRIOR_LEARNING.value: (
        "rpl",
        "prior learning",
        "exemption",
        "exempt",
        "exempted",
        "course waiver",
    ),
    Category.NPTEL_MOOC.value: (
        "course equivalence",
        "equivalence",
        "credit transfer",
        "in place of the course",
        "instead of the course",
        "replace the course",
    ),
    Category.ATTENDANCE_BENEFIT_10_PERCENT.value: ("attendance",),
    Category.DUTY_LEAVE.value: ("duty leave",),
}

# Issuers and credentials a sentence may name. Matched as whole words.
CREDENTIALS: tuple[str, ...] = (
    "aws",
    "amazon",
    "azure",
    "microsoft",
    "google",
    "google cloud",
    "oracle",
    "ibm",
    "cisco",
    "comptia",
    "red hat",
    "salesforce",
    "meta",
    "nvidia",
    "coursera",
    "udemy",
    "nptel",
    "infosys",
    "tcs",
    "hackerrank",
    "kaggle",
    "tensorflow",
    "databricks",
    "snowflake",
)


def _words(options: tuple[str, ...]) -> re.Pattern[str]:
    """A whole-word pattern for a set of phrases."""
    alternatives = sorted((re.escape(word) for word in options), key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(alternatives) + r")(?![a-z0-9])", re.I)


_KIND_PATTERNS = {kind: _words(words) for kind, words in ACHIEVEMENT_KINDS.items()}
_BENEFIT_PATTERNS = {benefit: _words(words) for benefit, words in BENEFITS.items()}
_CREDENTIAL_PATTERN = _words(CREDENTIALS)
# Two-to-five letters then digits is also how ordinary things are written - "Rs 5000",
# "ISO 9001". Only prefixes a course code can plausibly have are kept.
NOT_COURSE_PREFIXES = frozenset({"rs", "inr", "usd", "iso", "no", "id", "ph", "q"})


@dataclass(frozen=True)
class StatementReading:
    """What the system took from one sentence."""

    english: str
    courses: tuple[str, ...]
    achievements: tuple[str, ...]
    credentials: tuple[str, ...]
    benefit: str
    benefit_label: str
    domains: tuple[str, ...]
    keywords: tuple[str, ...]
    summary: str

    def to_json(self) -> dict[str, object]:
        """As stored and as the profile screen shows it."""
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> StatementReading:
        """Back from storage; a field missing from an older row reads as empty."""

        def items(name: str) -> tuple[str, ...]:
            value = data.get(name) or ()
            return tuple(str(item) for item in value) if isinstance(value, (list, tuple)) else ()

        return cls(
            english=str(data.get("english") or ""),
            courses=items("courses"),
            achievements=items("achievements"),
            credentials=items("credentials"),
            benefit=str(data.get("benefit") or ""),
            benefit_label=str(data.get("benefit_label") or ""),
            domains=items("domains"),
            keywords=items("keywords"),
            summary=str(data.get("summary") or ""),
        )


def course_codes(text: str) -> tuple[str, ...]:
    """Course codes named in a text, as the University writes them: INT395."""
    found = []
    for prefix, number in COURSE_CODE.findall(text or ""):
        if prefix.lower() in NOT_COURSE_PREFIXES:
            continue
        code = f"{prefix.upper()}{number.upper()}"
        if code not in found:
            found.append(code)
    return tuple(found)


def _default_rewrite(text: str) -> str:
    """English through the note rewriter; the text as written if that cannot run."""
    try:
        from src.committee.polish import polish_note

        polished = polish_note(text)
        english = (polished.english or "").strip()
        return english or text
    except Exception as error:  # noqa: BLE001 - the reading does not depend on it
        logger.info("A benefit sentence was kept as written: %s", type(error).__name__)
        return text


# Replaced in the test suite, which must not load a model or reach a provider.
rewrite: Callable[[str], str] = _default_rewrite


def read_statement(text: str, own_courses: tuple[tuple[str, str], ...] = ()) -> StatementReading:
    """Read one benefit sentence. ``own_courses`` are the writer's (code, name) pairs.

    A course the sentence names by title rather than code - "the machine learning
    course" - is matched against the writer's own list, which is where that title
    means something.
    """
    original = " ".join((text or "").split())[:MAX_STATEMENT_CHARS]
    english = " ".join(rewrite(original).split())[:MAX_STATEMENT_CHARS] if original else ""
    both = f"{original}\n{english}"

    courses = list(course_codes(both))
    lowered = both.lower()
    for code, name in own_courses:
        if code not in courses and name and name.lower() in lowered:
            courses.append(code)

    achievements = tuple(kind for kind, pattern in _KIND_PATTERNS.items() if pattern.search(both))
    credentials = tuple(
        sorted({match.group(0).lower() for match in _CREDENTIAL_PATTERN.finditer(both)})
    )
    benefit = next(
        (value for value, pattern in _BENEFIT_PATTERNS.items() if pattern.search(both)), ""
    )
    scores = confident(classify(both))
    domains = tuple(item.key for item in scores[:3])
    keywords = tuple(
        sorted({word for item in scores[:3] for word in item.matched} | set(credentials))
    )

    benefit_label = CATEGORY_LABELS[Category(benefit)] if benefit else ""
    parts = []
    if courses:
        parts.append(", ".join(courses))
    if achievements:
        what = ", ".join(achievements)
        parts.append(f"{what} ({', '.join(credentials)})" if credentials else what)
    summary = " · ".join(parts)
    if benefit_label:
        summary = f"{summary} -> {benefit_label}" if summary else benefit_label
    if scores:
        summary = f"{summary} · {', '.join(item.label for item in scores[:3])}".lstrip(" ·")

    return StatementReading(
        english=english,
        courses=tuple(courses),
        achievements=achievements,
        credentials=credentials,
        benefit=benefit,
        benefit_label=benefit_label,
        domains=domains,
        keywords=keywords,
        summary=summary or "Nothing specific was recognised; it is kept as written.",
    )


def match_strength(
    reading: StatementReading, text: str, codes: tuple[str, ...], kinds: tuple[str, ...]
) -> float:
    """How well a claim fits one sentence: shared courses, credentials, kinds and words."""
    lowered = (text or "").lower()
    strength = 2.0 * len(set(reading.courses) & set(codes))
    strength += sum(
        1.0
        for name in reading.credentials
        if re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", lowered)
    )
    strength += 0.5 * sum(
        1
        for word in reading.keywords
        if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", lowered)
    )
    strength += 1.0 * len(set(reading.achievements) & set(kinds))
    return strength


__all__ = [
    "MAX_STATEMENT_CHARS",
    "StatementReading",
    "course_codes",
    "match_strength",
    "read_statement",
]
