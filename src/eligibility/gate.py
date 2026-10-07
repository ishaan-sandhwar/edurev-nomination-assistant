"""Whether a nomination may go to a reviewer at all, and if not, why - in plain words.

Added 26 September 2026 at the supervising faculty's request. Heads of Department
were receiving nominations from students who miss a published bar - a CGPA of 3.5
on a category that needs 5.0 - because nothing stopped them being sent. Now a
nomination that misses a published eligibility bar cannot be saved or submitted,
and the student is told which bar it is, what their own figure is, and what the bar
needs (design rules §2, rule 7, as changed that day).

Two lists come out, and the difference between them is the design:

* **Reasons** stop the nomination. They cover only what the Manual publishes as a
  condition of applying, and only where it leaves no discretion: a CGPA floor, an
  attendance floor, the year of study, an indiscipline record, the RPL limits, the
  Grade Upgradation mark-sheet rule, family business revenue, the Community Service
  hours.
* **Cautions** are shown and stop nothing, because the Manual itself leaves room.
  The committee may accept an internship below 6.0 of outstanding quality.
  Attendance for the 10% benefit is measured at the end of the term and can still
  rise. Attendance below 60% removes Revenue's attendance relaxations, not its other
  benefits. An organisation without 80G may be approved by the University instead.
  Three days is a cap on what is granted, not a bar to asking. Revenue's slabs are
  read on verified revenue, proven later (the Manual registers an ongoing venture
  first), and its end-term exam is an obligation after registering, not a condition
  of it. A first-year student has a CGPA-free route to an RPL CPE course.

Checked against the Manual page by page on 26 September 2026, after the first cut
had stopped revenue under Rs 5,000 and "not sitting the end-term exam" - neither is
in the Manual's eligibility for Revenue Generation.

A blank figure stops the nomination only when the student holds it - their CGPA,
attendance, year and indiscipline record, all in their profile - because leaving
it blank would otherwise walk straight past the bar. A claim figure the documents
did not give (a revenue amount, hours of service) stays "more information needed"
for the reviewer, as before: a page nobody could read is no reason to stop a student.

Nothing here approves or rejects anything (rule 1). A nomination that clears every
bar still goes to a person, and one that is stopped was never in anyone's queue.
The student's own standing is what the bars are read against, and until the
University's record is read instead, that standing is what the student typed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import date
from typing import Any, Final

from src.eligibility.constants import (
    ATTENDANCE_FLOOR_ATTENDANCE_BENEFIT,
    ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT,
    ATTENDANCE_FLOOR_DUTY_LEAVE_CATEGORY,
    ATTENDANCE_FLOOR_REVENUE_BENEFIT,
    CATEGORY_LABELS,
    COMMUNITY_SERVICE_MIN_HOURS,
    DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM,
    MIN_CGPA,
    RPL_APPLICATION_WINDOW_WEEKS,
    RPL_CPE_MIN_PRIOR_PERCENTAGE,
    RPL_MAX_APPLICATIONS_PER_TERM,
)
from src.eligibility.engine import evaluate_category
from src.eligibility.rules import attendance_benefit_opens_at_year, lowest_revenue_slab
from src.schemas import Achievement, Category, Requirement, RequirementStatus, StudentProfile

# Which unmet criteria stop a nomination, category by category. A code absent from
# its category's set never stops anything, whatever its status.
BARS: Final[dict[Category, frozenset[str]]] = {
    Category.GRADE_UPGRADATION: frozenset({"CGPA_MIN", "CLAIM_BEFORE_MARKSHEET"}),
    Category.RECOGNITION_OF_PRIOR_LEARNING: frozenset(
        {"CGPA_MIN", "RPL_APPLICATION_CAP", "RPL_APPLICATION_WINDOW"}
    ),
    Category.PROJECTS: frozenset({"CGPA_MIN", "ATTENDANCE_FLOOR_DUTY_LEAVE"}),
    # CGPA is not a bar here: the Manual admits an internship below 6.0 "in exceptional
    # cases of outstanding quality", which is the committee's call, not this module's.
    Category.INTERNSHIP_BEYOND_CURRICULUM: frozenset({"ATTENDANCE_FLOOR_DUTY_LEAVE"}),
    # Marked not applicable by the rule unless complete equivalence is sought.
    Category.NPTEL_MOOC: frozenset({"CGPA_MIN"}),
    # Attendance is not a bar here: it is measured by the end of the term and can
    # still rise. CGPA is, because a CGPA does not move until the term's results.
    Category.ATTENDANCE_BENEFIT_10_PERCENT: frozenset(
        {"CGPA_MIN", "SENIOR_YEAR_ONLY", "NO_INDISCIPLINE"}
    ),
    Category.DUTY_LEAVE: frozenset({"ATTENDANCE_FLOOR", "NOT_FIRST_YEAR", "NO_INDISCIPLINE"}),
    # The Manual's eligibility for Revenue Generation (p.5) names five things, and of
    # those only family business income can be read here. Attendance below 60% removes
    # the attendance relaxations, not the category. The slabs are read on verified
    # revenue, proven 15 days before the last teaching day, after an ongoing venture
    # has registered (Figure 3). The end-term exam is an obligation "irrespective of
    # the benefit claimed" - an important note, not an eligibility condition.
    Category.REVENUE_GENERATION: frozenset({"INCOME_NOT_FAMILY_BUSINESS"}),
    Category.COMMUNITY_SERVICE: frozenset({"MIN_SERVICE_HOURS"}),
}

# Bars read off the student's own standing. A blank one of these stops the
# nomination as well, and the student is sent to their profile to fill it in.
FROM_STANDING: Final[frozenset[str]] = frozenset(
    {
        "CGPA_MIN",
        "ATTENDANCE_FLOOR",
        "ATTENDANCE_FLOOR_DUTY_LEAVE",
        "SENIOR_YEAR_ONLY",
        "NOT_FIRST_YEAR",
        "NO_INDISCIPLINE",
    }
)

# Flags the engine raises that the student should read as a caution, or as a stop.
PARTICIPATION_ONLY: Final[str] = "COMPETITION_PARTICIPATION_ONLY"
TYPED_LEVEL: Final[str] = "GRADE_UP_LEVEL_NOT_IN_TABLE"
DESCRIBED_ACHIEVEMENT: Final[str] = "GRADE_UP_ACHIEVEMENT_NOT_IN_TABLE"
PLACEMENT_SERVICES: Final[str] = "HANDLED_BY_PLACEMENT_SERVICES"

# Advisory criteria whose note the student should read beside the Save button.
ADVISORY_CAUTIONS: Final[frozenset[str]] = frozenset({"ORG_80G_REGISTERED"})
REVENUE_GRADE_UP_CGPA: Final[str] = "REVENUE_GRADE_UP_CGPA_UNSTATED"

# The advisory the RPL rule adds when a first-year student claims a CPE course: the
# Manual's second route, which it states without a CGPA, so the CGPA does not stop it.
CPE_FIRST_YEAR_ROUTE: Final[str] = "RPL_CPE_FIRST_YEAR_PATH"

# Where a reason is put right: the student's profile, or the claim on the page.
PROFILE: Final[str] = "profile"
CLAIM: Final[str] = "claim"

CANNOT_SUBMIT: Final[str] = (
    "This nomination does not meet the published criteria for its category, so it "
    "cannot be sent to a reviewer."
)


@dataclass(frozen=True)
class Reason:
    """One thing standing between a nomination and a reviewer, said to the student.

    ``text`` is the full sentence for the claim form; ``short`` fits on a category
    tile. ``missing`` separates a figure the profile does not hold yet from a figure
    that misses the bar: only the second closes a category before anything is
    uploaded, since the first may well clear it once it is filled in.
    """

    code: str
    text: str
    short: str
    where: str = CLAIM
    missing: bool = False

    def to_json(self) -> dict[str, Any]:
        """The reason as the browser reads it."""
        return {
            "code": self.code,
            "text": self.text,
            "short": self.short,
            "where": self.where,
            "missing": self.missing,
        }


@dataclass(frozen=True)
class Gate:
    """Whether a nomination may be saved and sent, and what stands in the way."""

    category: str
    reasons: tuple[Reason, ...] = ()
    cautions: tuple[Reason, ...] = ()

    @property
    def can_apply(self) -> bool:
        """True when nothing published stands between this nomination and a reviewer."""
        return not self.reasons

    @property
    def is_closed(self) -> bool:
        """True when a figure already given misses a bar - not merely one left blank."""
        return any(not reason.missing for reason in self.reasons)

    def to_json(self) -> dict[str, Any]:
        """The gate as the browser reads it."""
        return {
            "category": self.category,
            "can_apply": self.can_apply,
            "is_closed": self.is_closed,
            "reasons": [reason.to_json() for reason in self.reasons],
            "cautions": [reason.to_json() for reason in self.cautions],
        }


def check(
    category: Category,
    requirements: Iterable[Requirement],
    standing: StudentProfile,
    flags: Iterable[str] = (),
) -> Gate:
    """Read one category's evaluated criteria and say whether the nomination may go.

    ``requirements`` is what the rule engine returned for ``category`` and ``flags``
    the codes of the flags it raised; ``standing`` is the profile they were evaluated
    against, used only to word the reasons.
    """
    requirements = list(requirements)
    bars = BARS.get(category, frozenset()) - _waived(category, requirements)
    reasons: list[Reason] = []
    cautions: list[Reason] = []
    for requirement in requirements:
        code = requirement.code
        is_bar = code in bars
        where = PROFILE if code in FROM_STANDING else CLAIM
        if category is Category.NPTEL_MOOC and requirement.status is RequirementStatus.UNMET:
            # The way on is the claim's own choice - partial equivalence - not the profile.
            where = CLAIM
        if requirement.status is RequirementStatus.UNMET:
            if is_bar:
                text, short = _unmet(category, requirement, standing)
                reasons.append(Reason(code, text, short, where))
            else:
                text = _caution(category, requirement, standing)
                cautions.append(Reason(code, text, text, where))
        elif requirement.status is RequirementStatus.UNKNOWN and is_bar and where == PROFILE:
            text, short = _blank(category, code)
            reasons.append(Reason(code, text, short, PROFILE, missing=True))
        elif requirement.status is RequirementStatus.ADVISORY and code in ADVISORY_CAUTIONS:
            text = _caution(category, requirement, standing)
            cautions.append(Reason(code, text, text, where))
    flagged = set(flags)
    reasons.extend(_flag_reasons(category, flagged))
    cautions.extend(_flag_cautions(category, flagged))
    return Gate(category.value, tuple(reasons), tuple(cautions))


def _flag_reasons(category: Category, flags: set[str]) -> list[Reason]:
    """Stops carried by the engine's flags rather than by a criterion."""
    if category is Category.GRADE_UPGRADATION and PLACEMENT_SERVICES in flags:
        # Manual p.25, rows 7-9, as the author decided on 26 September 2026: a form
        # the Committee cannot act on through EDU Revolution is not sent to it.
        return [
            Reason(
                PLACEMENT_SERVICES,
                "Grade Upgradation for a qualified recruitment exam, a full-term paid "
                "internship or an industry grade assessment is applied for in UMS, under "
                "Placement Services, Special Academic Benefit - not here.",
                "Apply in UMS: Placement Services, Special Academic Benefit.",
            )
        ]
    return []


def _waived(category: Category, requirements: list[Requirement]) -> frozenset[str]:
    """Bars the Manual gives another route around, for this claim."""
    codes = {requirement.code for requirement in requirements}
    if category is Category.RECOGNITION_OF_PRIOR_LEARNING and CPE_FIRST_YEAR_ROUTE in codes:
        return frozenset({"CGPA_MIN"})
    return frozenset()


def _flag_cautions(category: Category, flags: set[str]) -> list[Reason]:
    """Cautions carried by the engine's flags rather than by a criterion."""
    cautions: list[Reason] = []
    if category is Category.GRADE_UPGRADATION and PARTICIPATION_ONLY in flags:
        text = (
            "Grade Upgradation is given for a first, second or third position in a "
            "competition or hackathon, not for taking part."
        )
        cautions.append(Reason(PARTICIPATION_ONLY, text, text))
    # Typed because the University's table has nothing that fits. A caution, never
    # a stop: the Committee has the discretion the table does not.
    if category is Category.GRADE_UPGRADATION and TYPED_LEVEL in flags:
        text = (
            "Your level is not one the University's table lists. You can still send "
            "it: the Committee decides what it earns."
        )
        cautions.append(Reason(TYPED_LEVEL, text, text))
    if category is Category.GRADE_UPGRADATION and DESCRIBED_ACHIEVEMENT in flags:
        text = (
            "Your achievement is not one of the nine the University's table lists. "
            "You can still send it: the Committee decides what it earns."
        )
        cautions.append(Reason(DESCRIBED_ACHIEVEMENT, text, text))
    if category is Category.REVENUE_GENERATION and REVENUE_GRADE_UP_CGPA in flags:
        text = (
            "Revenue Generation sets no CGPA, but its Grade Upgradation is given as per "
            "the Grade Upgradation criteria, which ask for a CGPA of 5.0. The Manual does "
            "not say which applies below 5.0, so the committee will decide."
        )
        cautions.append(Reason(REVENUE_GRADE_UP_CGPA, text, text, PROFILE))
    return cautions


def check_standing(category: Category, standing: StudentProfile) -> Gate:
    """The gate for a category before anything is claimed: the standing's bars alone.

    What the home page and the list of categories show. With no claim yet, every
    claim figure is blank and a blank claim figure stops nothing, so what can close
    a category here is the student's own standing - which is the point of asking
    before a single page is uploaded.
    """
    result = evaluate_category(standing, Achievement(category=category), category)
    gate = check(category, result.requirements, standing, [flag.code for flag in result.flags])
    if category is Category.RECOGNITION_OF_PRIOR_LEARNING and standing.year_of_study == 1:
        # No course is chosen yet, and a first-year student may still claim a CPE course
        # on the Manual's route that asks no CGPA. The tile stays open; the claim form
        # checks again once the course is known.
        note = (
            f"A first-year student can claim a CPE course (PES, PEL, PEV, PEA) with "
            f"{RPL_CPE_MIN_PRIOR_PERCENTAGE:.0f}% or more in a relevant subject in Class 10, "
            f"Class 12 or graduation. Other courses need a CGPA of "
            f"{MIN_CGPA[category]:.1f}."
        )
        gate = Gate(
            gate.category,
            tuple(reason for reason in gate.reasons if reason.code != "CGPA_MIN"),
            gate.cautions + (Reason("CGPA_MIN", note, note, PROFILE),),
        )
    return gate


def check_stored(category_value: str, payload: Mapping[str, Any]) -> Gate:
    """The gate for a saved draft, read from the evaluation stored with it.

    The draft carries the eligibility this server computed and sealed when it was
    prepared, and the standing it was computed from. A draft with no evaluation for
    its category - one saved with an empty payload - is judged on the standing it
    carries, which may be none at all: an empty payload is not a way past a bar.
    """
    try:
        category = Category(category_value)
    except ValueError:
        return Gate(category_value)
    if category not in BARS:
        # No published criteria for this category, so nothing to hold it to.
        return Gate(category.value)

    standing = _standing_from(payload.get("standing"))
    row = _row_for(category, payload.get("eligibility"))
    if row is None:
        return check_standing(category, standing)
    return check(category, _requirements_from(row), standing, _flag_codes(row))


# --- wording ---------------------------------------------------------------
#
# Plain words, the student's own figure beside the bar, and the way on where there
# is one. Never a word about the student as a person: the bar is what is missed.


def _cgpa(standing: StudentProfile, requirement: Requirement) -> str:
    return f"{standing.cgpa:.2f}" if standing.cgpa is not None else requirement.observed


def _percent(value: float | None) -> str:
    return f"{value:.1f}%" if value is not None else "not given"


def _unmet(
    category: Category, requirement: Requirement, standing: StudentProfile
) -> tuple[str, str]:
    """The sentence, and the tile's line, for one bar the nomination misses."""
    code = requirement.code
    label = CATEGORY_LABELS[category]
    if code == "CGPA_MIN":
        floor = MIN_CGPA[category]
        yours = _cgpa(standing, requirement)
        short = f"Needs a CGPA of {floor:.1f}. Yours is {yours}."
        if category is Category.NPTEL_MOOC:
            return (
                f"Complete course equivalence needs a CGPA of {floor:.1f} or more. Yours is "
                f"{yours}. Partial equivalence has no CGPA bar: choose it to apply.",
                short,
            )
        return f"For {label} you need a CGPA of {floor:.1f} or more. Yours is {yours}.", short
    if code == "ATTENDANCE_FLOOR":
        floor = ATTENDANCE_FLOOR_DUTY_LEAVE_CATEGORY
        yours = _percent(standing.attendance_excluding_bonus_and_duty_leave)
        return (
            f"For {label} you need attendance of {floor:.0f}% or more, not counting bonus or "
            f"duty leave. Yours is {yours}.",
            f"Needs {floor:.0f}% attendance. Yours is {yours}.",
        )
    if code == "ATTENDANCE_FLOOR_DUTY_LEAVE":
        floor = ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT
        yours = _percent(standing.attendance_excluding_bonus_and_duty_leave)
        return (
            f"Duty leave with this claim needs attendance of {floor:.0f}% or more, not "
            f"counting bonus or duty leave. Yours is {yours}. Answer No to duty leave to "
            "apply without it.",
            f"Duty leave needs {floor:.0f}% attendance. Yours is {yours}.",
        )
    if code == "SENIOR_YEAR_ONLY":
        opens = attendance_benefit_opens_at_year(standing.programme_duration_years)
        return (
            f"The {label} opens in year {opens} of a {standing.programme_duration_years}-year "
            f"programme. You are in year {standing.year_of_study}.",
            f"Opens in year {opens}. You are in year {standing.year_of_study}.",
        )
    if code == "NOT_FIRST_YEAR":
        return (
            "Duty leave for a competitive exam opens from the second year of study.",
            "Opens from the second year for a competitive exam.",
        )
    if code == "NO_INDISCIPLINE":
        return (
            f"{label} is not open with an indiscipline record this session. Your profile says "
            "there is one.",
            "Not open with an indiscipline record.",
        )
    if code == "RPL_APPLICATION_CAP":
        return (
            f"This term's {RPL_MAX_APPLICATIONS_PER_TERM} RPL applications are used. The next "
            "term opens new ones.",
            "This term's RPL applications are used.",
        )
    if code == "RPL_APPLICATION_WINDOW":
        closed = _day(requirement.threshold)
        return (
            f"RPL applications close {RPL_APPLICATION_WINDOW_WEEKS} weeks after classes start. "
            f"This term's closed on {closed}.",
            f"Closed on {closed} for this term.",
        )
    if code == "CLAIM_BEFORE_MARKSHEET":
        return (
            "Grade Upgradation has to be claimed before the final mark sheet is issued, and "
            "yours has been issued.",
            "Closed once the final mark sheet is issued.",
        )
    if code == "INCOME_NOT_FAMILY_BUSINESS":
        return (
            "Revenue from a family business does not count for Revenue Generation.",
            "Family business revenue does not count.",
        )
    if code == "MIN_SERVICE_HOURS":
        hours = requirement.observed.replace(" h", " hours")
        return (
            f"Community Service needs {COMMUNITY_SERVICE_MIN_HOURS:.0f} hours of service in a "
            f"term. Your claim shows {hours}.",
            f"Needs {COMMUNITY_SERVICE_MIN_HOURS:.0f} hours of service.",
        )
    return f"{requirement.description}: {requirement.detail}", requirement.description


def _blank(category: Category, code: str) -> tuple[str, str]:
    """The sentence, and the tile's line, for a bar the profile cannot answer yet."""
    label = CATEGORY_LABELS[category]
    if code == "CGPA_MIN":
        floor = MIN_CGPA[category]
        if category is Category.NPTEL_MOOC:
            return (
                "Add your CGPA to your profile. Complete course equivalence needs "
                f"{floor:.1f} or more.",
                "Add your CGPA first.",
            )
        return (
            f"Add your CGPA to your profile. For {label} you need {floor:.1f} or more.",
            "Add your CGPA first.",
        )
    if code == "ATTENDANCE_FLOOR":
        return (
            "Add your attendance, not counting bonus or duty leave, to your profile. For "
            f"{label} you need {ATTENDANCE_FLOOR_DUTY_LEAVE_CATEGORY:.0f}% or more.",
            "Add your attendance first.",
        )
    if code == "ATTENDANCE_FLOOR_DUTY_LEAVE":
        return (
            "Add your attendance, not counting bonus or duty leave, to your profile. Duty "
            f"leave with this claim needs {ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT:.0f}% or more.",
            "Add your attendance first.",
        )
    if code in ("SENIOR_YEAR_ONLY", "NOT_FIRST_YEAR"):
        return (
            "Add your year of study to your profile, so the year this needs can be checked.",
            "Add your year of study first.",
        )
    if code == "NO_INDISCIPLINE":
        return (
            "Say in your profile whether you have an indiscipline record this session. "
            f"{label} needs none.",
            "Answer the indiscipline question in your profile first.",
        )
    return "Complete your profile so this can be checked.", "Complete your profile first."


def _caution(category: Category, requirement: Requirement, standing: StudentProfile) -> str:
    """The sentence for a criterion that is not met but, by the Manual, stops nothing."""
    code = requirement.code
    if category is Category.INTERNSHIP_BEYOND_CURRICULUM and code == "CGPA_MIN":
        floor = MIN_CGPA[category]
        return (
            f"Internships need a CGPA of {floor:.1f} or more, and yours is "
            f"{_cgpa(standing, requirement)}. The committee can accept a lower CGPA only for "
            "an internship of outstanding quality."
        )
    if category is Category.ATTENDANCE_BENEFIT_10_PERCENT and code == "ATTENDANCE_FLOOR":
        return (
            f"Your attendance has to reach {ATTENDANCE_FLOOR_ATTENDANCE_BENEFIT:.0f}%, not "
            "counting bonus, by the end of the term. It is "
            f"{_percent(standing.attendance_excluding_bonus)} now."
        )
    if category is Category.REVENUE_GENERATION and code == "ATTENDANCE_FLOOR":
        return (
            "The attendance relaxations need attendance of "
            f"{ATTENDANCE_FLOOR_REVENUE_BENEFIT:.0f}% or more, not counting bonus or duty "
            f"leave, and yours is {_percent(standing.attendance_excluding_bonus_and_duty_leave)}. "
            "The other Revenue Generation benefits are still open."
        )
    if category is Category.RECOGNITION_OF_PRIOR_LEARNING and code == "CGPA_MIN":
        floor = MIN_CGPA[category]
        return (
            f"RPL needs a CGPA of {floor:.1f} or more, and yours is "
            f"{_cgpa(standing, requirement)}. For a CPE course, a first-year student with "
            f"{RPL_CPE_MIN_PRIOR_PERCENTAGE:.0f}% or more in a relevant subject in Class 10, "
            "Class 12 or graduation may be considered instead. Add that mark sheet."
        )
    if code == "REVENUE_SLAB":
        floor, _, _ = lowest_revenue_slab()
        return (
            f"Revenue Generation benefits start at Rs {floor:,} of verified revenue, and "
            f"your claim shows {requirement.observed} so far. The proof is due 15 days "
            "before the last teaching day."
        )
    if code == "END_TERM_EXAM_APPEARED":
        return "Revenue Generation needs you to sit the end-term exam, whatever benefit you claim."
    if code == "ORG_80G_REGISTERED":
        return (
            "An organisation without 80G registration counts only if the University has "
            "recognised it."
        )
    if code == "GEOTAGGED_EVIDENCE":
        return "The committee asks for geo-tagged photographs of the service. Add them."
    if code == "COMPETITIVE_EXAM_DAY_CAP":
        return (
            f"At most {DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM:.0f} days of duty leave are granted "
            "for a competitive exam, travel days included."
        )
    return requirement.detail or requirement.description


def _day(iso: str) -> str:
    """An ISO date as a person writes it, or the text unchanged if it is not one."""
    try:
        return date.fromisoformat(iso).strftime("%d %B %Y").lstrip("0")
    except ValueError:
        return iso


# --- reading a stored draft ------------------------------------------------

_WHOLE_NUMBERS: Final[frozenset[str]] = frozenset(
    {
        "year_of_study",
        "programme_duration_years",
        "current_term_number",
        "active_backlogs",
        "rpl_applications_this_term",
        "passport_valid_months_beyond_stay",
    }
)


def _standing_from(raw: object) -> StudentProfile:
    """The standing a draft was prepared with, or an empty one if it holds none.

    A draft's standing is this server's own sealed output, so all this has to do is
    keep each value's type. A value of the wrong type is left blank, not guessed at,
    and a blank figure behind a bar stops the nomination like any other.
    """
    values: dict[str, Any] = {}
    if isinstance(raw, Mapping):
        for item in fields(StudentProfile):
            value = raw.get(item.name)
            if item.name == "student_id" or value is None:
                continue
            if item.name == "has_indiscipline_record":
                if isinstance(value, bool):
                    values[item.name] = value
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                values[item.name] = int(value) if item.name in _WHOLE_NUMBERS else float(value)
    return StudentProfile(student_id="draft", **values)


def _row_for(category: Category, rows: object) -> Mapping[str, Any] | None:
    """The stored evaluation for one category, if the draft holds one."""
    if not isinstance(rows, list):
        return None
    for row in rows:
        if isinstance(row, Mapping) and row.get("category") == category.value:
            return row
    return None


def _flag_codes(row: Mapping[str, Any]) -> list[str]:
    """The codes of the flags a stored evaluation carries."""
    return [
        str(item.get("code", "")) for item in row.get("flags") or [] if isinstance(item, Mapping)
    ]


def _requirements_from(row: Mapping[str, Any]) -> list[Requirement]:
    """A stored evaluation's criteria back as the engine's own objects."""
    requirements: list[Requirement] = []
    for raw in row.get("requirements") or []:
        if not isinstance(raw, Mapping):
            continue
        try:
            status = RequirementStatus(raw.get("status"))
        except ValueError:
            continue
        requirements.append(
            Requirement(
                code=str(raw.get("code", "")),
                description=str(raw.get("description", "")),
                status=status,
                detail=str(raw.get("detail", "")),
                applies_when=str(raw.get("applies_when", "")),
                threshold=str(raw.get("threshold", "")),
                observed=str(raw.get("observed", "")),
                gap=str(raw.get("gap", "")),
            )
        )
    return requirements


__all__ = [
    "BARS",
    "CANNOT_SUBMIT",
    "FROM_STANDING",
    "Gate",
    "Reason",
    "check",
    "check_standing",
    "check_stored",
]
