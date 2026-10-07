"""The two published benefit tables, transcribed cell by cell.

``criteria.md`` §6 and §8 hold matrices that no threshold can summarise. An
internship benefit is a function of three inputs at once - stipend band, duration
band and the kind of organisation - and the published table is not monotonic in
any of them: a five-month internship at a local startup earns one grade up on a
3-credit course, while the same five months at a premier institute earns one on a
6-credit course, and the row above it inverts which column wins. There is no
formula. There is a table, and the honest encoding of a table is a table.

So these are transcriptions, not models. Each row reads in the same order as the
page it came from, so a reviewer can hold the manual beside the file and check it
line by line. That is the point: a benefit a student is told about has to be
traceable to a printed row, not to something this code inferred.

Three rules hold throughout, and each of them is a test:

* **Nothing outside the table is invented.** A stipend above the top band, a
  duration beyond six months, an organisation kind the manual does not list - all
  return the nearest published row *and* a flag naming the gap. They never
  silently extend the table (design rules §13).
* **A contradiction is data, not a decision.** ``criteria.md`` §12 lists seven
  places where the published documents disagree with themselves. Where a lookup
  touches one, the flag travels with the answer.
* **A benefit is a recommendation to a committee, never a grant.** Nothing here
  awards anything (design rules §2, rule 1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Final

from src.schemas import Flag, FlagKind

CRITERIA: Final[str] = "criteria.md"
MANUAL: Final[str] = "EDU Revolution Manual, p.15-18"


# --------------------------------------------------------------------------
# Shared vocabulary
# --------------------------------------------------------------------------


class BenefitKind(str, Enum):
    """What kind of academic benefit a table cell awards.

    Parsed from the printed wording rather than replacing it. Every row keeps its
    text verbatim in ``description``; this enum exists so the interface can group
    and sort, not so the wording can be dropped.
    """

    CA_MARKS = "ca_marks"  # full marks in one or more Continuous Assessments
    CA_AND_MTE = "ca_and_mte"  # the above, plus the Mid-Term Examination
    GRADE_UPGRADATION = "grade_upgradation"
    COURSE_EQUIVALENCE = "course_equivalence"
    ATTENDANCE_RELAXATION = "attendance_relaxation"
    DUTY_LEAVE = "duty_leave"
    SCHOOL_DISCRETION = "school_discretion"  # "as recommended by the school"
    PLACEMENT_SERVICES_ROUTE = "placement_services_route"  # handled outside EDU Revolution


# --------------------------------------------------------------------------
# Internship Beyond Curriculum - criteria.md §6
# --------------------------------------------------------------------------


class StipendBand(str, Enum):
    """The stipend rows of the internship matrix, in published order."""

    NONE = "none"
    UPTO_5000 = "upto_5000"
    FROM_5001_TO_10000 = "5001_to_10000"
    FROM_10001_TO_24999 = "10001_to_24999"
    FROM_25000_TO_49999 = "25000_to_49999"
    FROM_50000_TO_100000 = "50000_to_100000"

    @property
    def label(self) -> str:
        """The band as the manual prints it."""
        return {
            StipendBand.NONE: "No stipend",
            StipendBand.UPTO_5000: "Up to Rs 5,000",
            StipendBand.FROM_5001_TO_10000: "Rs 5,001 - 10,000",
            StipendBand.FROM_10001_TO_24999: "Rs 10,001 - 24,999",
            StipendBand.FROM_25000_TO_49999: "Rs 25,000 - 49,999",
            StipendBand.FROM_50000_TO_100000: "Rs 50,000 - 1,00,000",
        }[self]


class DurationBand(str, Enum):
    """The duration columns of the internship matrix, in published order."""

    MONTHS_1_TO_2 = "1_to_2"
    MONTHS_3 = "3"
    MONTHS_4 = "4"
    MONTHS_5_TO_6 = "5_to_6"

    @property
    def label(self) -> str:
        """The band as the manual prints it."""
        return {
            DurationBand.MONTHS_1_TO_2: "1-2 months",
            DurationBand.MONTHS_3: "3 months",
            DurationBand.MONTHS_4: "4 months",
            DurationBand.MONTHS_5_TO_6: "5-6 months",
        }[self]


class OrganisationKind(str, Enum):
    """The three benefit columns of the internship matrix.

    Distinct from the turnover classification in ORGANISATION_TIERS below. The
    manual publishes both: turnover decides whether an unpaid internship earns
    anything at all, and this decides which column of the benefit table applies.
    """

    LOCAL_STARTUP_NGO = "local_startup_ngo"
    STATE_NATIONAL_AGENCY = "state_national_agency"
    PREMIER_INSTITUTE = "premier_institute"

    @property
    def label(self) -> str:
        """The column heading as the manual prints it."""
        return {
            OrganisationKind.LOCAL_STARTUP_NGO: "Local / Startup / NGO",
            OrganisationKind.STATE_NATIONAL_AGENCY: "State / National Agency",
            OrganisationKind.PREMIER_INSTITUTE: "Premier Institute",
        }[self]


@dataclass(frozen=True)
class InternshipRow:
    """One printed row of the internship benefit matrix, all three columns."""

    stipend: StipendBand
    duration: DurationBand
    local_startup_ngo: str
    state_national_agency: str
    premier_institute: str

    def column(self, kind: OrganisationKind) -> str:
        """The cell for one kind of organisation."""
        return {
            OrganisationKind.LOCAL_STARTUP_NGO: self.local_startup_ngo,
            OrganisationKind.STATE_NATIONAL_AGENCY: self.state_national_agency,
            OrganisationKind.PREMIER_INSTITUTE: self.premier_institute,
        }[kind]


# criteria.md §6, transcribed from the manual p.15-18. Row order is the manual's
# own. Wording is the manual's own, expanded only where the printed cell
# abbreviates ("Full marks in all CAs" -> "Full marks in all CA").
INTERNSHIP_MATRIX: Final[tuple[InternshipRow, ...]] = (
    InternshipRow(
        StipendBand.NONE, DurationBand.MONTHS_1_TO_2,
        "Full marks in 1 CA", "Full marks in 1 CA", "Full marks in 1 CA",
    ),
    InternshipRow(
        StipendBand.NONE, DurationBand.MONTHS_3,
        "Full marks in 1 CA", "Full marks in 1 CA", "Full marks in 1 CA",
    ),
    InternshipRow(
        StipendBand.NONE, DurationBand.MONTHS_4,
        "Full marks in 1 CA", "Full marks in 1 CA", "Full marks in 1 CA",
    ),
    InternshipRow(
        StipendBand.NONE, DurationBand.MONTHS_5_TO_6,
        "Full marks in all CA", "Full marks in all CA",
        "Full marks in two CA in 2 mapped courses",
    ),
    InternshipRow(
        StipendBand.UPTO_5000, DurationBand.MONTHS_1_TO_2,
        "Full marks in 2 CA in 1 course", "Full marks in 2 CA", "Full marks in all CA",
    ),
    InternshipRow(
        StipendBand.UPTO_5000, DurationBand.MONTHS_3,
        "Full marks in 2 CA", "Full marks in 2 CA and MTE", "Full marks in 2 CA and MTE",
    ),
    InternshipRow(
        StipendBand.UPTO_5000, DurationBand.MONTHS_4,
        "Full marks in all CA", "Full marks in all CA", "Full marks in CA and MTE",
    ),
    InternshipRow(
        StipendBand.UPTO_5000, DurationBand.MONTHS_5_TO_6,
        "Full marks in all CA and MTE",
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 3-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_5001_TO_10000, DurationBand.MONTHS_1_TO_2,
        "Full marks in two CA", "Full marks in two CA", "Full marks in all CA",
    ),
    InternshipRow(
        StipendBand.FROM_5001_TO_10000, DurationBand.MONTHS_3,
        "Full marks in all CA",
        "1 grade upgradation in a 2-credit course",
        "2 grades upgradation in a 2-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_5001_TO_10000, DurationBand.MONTHS_4,
        "Full marks in all CA",
        "2 grades upgradation in a 2-credit course",
        "1 grade upgradation in a 3-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_5001_TO_10000, DurationBand.MONTHS_5_TO_6,
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 4-credit course",
        "1 grade upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_10001_TO_24999, DurationBand.MONTHS_1_TO_2,
        "Full marks in all CA in 2 courses",
        "Full marks in all CA in 2 courses",
        "Full marks in all CA and MTE",
    ),
    InternshipRow(
        StipendBand.FROM_10001_TO_24999, DurationBand.MONTHS_3,
        "Full marks in all CA and MTE",
        "2 grades upgradation in a 2-credit course",
        "2 grades upgradation in a 3-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_10001_TO_24999, DurationBand.MONTHS_4,
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 4-credit course",
        "1 grade upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_10001_TO_24999, DurationBand.MONTHS_5_TO_6,
        "2 grades upgradation in a 3-credit course",
        "1 grade upgradation in a 6-credit course",
        "2 grades upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_25000_TO_49999, DurationBand.MONTHS_1_TO_2,
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 3-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_25000_TO_49999, DurationBand.MONTHS_3,
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 4-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_25000_TO_49999, DurationBand.MONTHS_4,
        "1 grade upgradation in a 3-credit course",
        "2 grades upgradation in a 4-credit course",
        "1 grade upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_25000_TO_49999, DurationBand.MONTHS_5_TO_6,
        "2 grades upgradation in a 4-credit course",
        "1 grade upgradation in a 6-credit course",
        "2 grades upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_50000_TO_100000, DurationBand.MONTHS_1_TO_2,
        "1 grade upgradation in a 3-credit course",
        "1 grade upgradation in a 4-credit course",
        "1 grade upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_50000_TO_100000, DurationBand.MONTHS_3,
        "1 grade upgradation in a 4-credit course",
        "1 grade upgradation in a 6-credit course",
        "1 grade upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_50000_TO_100000, DurationBand.MONTHS_4,
        "1 grade upgradation in a 4-credit course",
        "2 grades upgradation in a 4-credit course",
        "2 grades upgradation in a 6-credit course",
    ),
    InternshipRow(
        StipendBand.FROM_50000_TO_100000, DurationBand.MONTHS_5_TO_6,
        "2 grades upgradation in a 4-credit course",
        "1 grade upgradation in a 6-credit course",
        "1 grade upgradation in an 8-credit course",
    ),
)

# Where each stipend band starts and stops, in rupees. The upper bound is
# inclusive. The manual's own bands leave no gap between 5,000 and 5,001, so the
# only ambiguous value is the boundary itself - see criteria.md §12.
STIPEND_BAND_BOUNDS: Final[dict[StipendBand, tuple[int, int]]] = {
    StipendBand.NONE: (0, 0),
    StipendBand.UPTO_5000: (1, 5_000),
    StipendBand.FROM_5001_TO_10000: (5_001, 10_000),
    StipendBand.FROM_10001_TO_24999: (10_001, 24_999),
    StipendBand.FROM_25000_TO_49999: (25_000, 49_999),
    StipendBand.FROM_50000_TO_100000: (50_000, 100_000),
}

# Bands share their edges, and the earlier band wins there because the lookup
# walks this mapping in order. That matches the manual, whose "1-2 m" row covers
# exactly two months. Sharing rather than nudging the lower bound to 2.01 also
# leaves no gap: an internship of 61 days is 2.005 months, and a gap there would
# silently return no benefit at all.
DURATION_BAND_BOUNDS: Final[dict[DurationBand, tuple[float, float]]] = {
    DurationBand.MONTHS_1_TO_2: (1.0, 2.0),
    DurationBand.MONTHS_3: (2.0, 3.0),
    DurationBand.MONTHS_4: (3.0, 4.0),
    DurationBand.MONTHS_5_TO_6: (4.0, 6.0),
}

# criteria.md §6, organisation classification. Turnover decides whether an
# unpaid internship carries any benefit at all; it does not pick a column.
ORGANISATION_TIERS: Final[tuple[tuple[str, str, str], ...]] = (
    ("Micro / Startup", "turnover below Rs 5 Cr", "Benefit per table only if a stipend was paid"),
    ("Small", "turnover Rs 5-50 Cr", "Benefit per table only if a stipend was paid"),
    ("Medium", "turnover Rs 50-250 Cr", "Benefit per table"),
    ("Large", "turnover above Rs 250 Cr", "Benefit per table"),
    ("National corporate / listed", "", "Benefit per table"),
    ("MNC / global", "", "Benefit per table"),
    ("Government - regional or district", "", "Benefit per table"),
    ("Government - state department", "", "Benefit per table"),
    ("Government - central department", "", "Benefit per table"),
    ("National Apex Body", "ICAR, CSIR, DRDO, ICMR", "Benefit per table"),
)

# criteria.md §6, representative list. Membership is the committee's call; this
# is what the manual names, and it is offered as a prompt rather than a test.
PREMIER_INSTITUTES: Final[tuple[str, ...]] = (
    "IIT", "IISER", "IISc", "NIT", "DRDO", "CSIR", "ICAR", "ICMR", "AIIMS", "PGI",
    "DAE", "BARC", "DBT",
)

INTERNSHIP_STIPEND_BASIS_CONFLICT: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="INTERNSHIP_STIPEND_BASIS_CONFLICT",
    message=(
        "The benefit table heads its stipend column 'per month'; the note above it "
        "reads 'total internship stipend exceeds Rs 1,00,000'; the cheat sheet reads "
        "'more than Rs 1,00,000 per month'. A 5-month internship at Rs 25,000 a month "
        "is Rs 1.25 lakh in total but Rs 25,000 monthly, and the two readings land in "
        "different rows. The monthly reading is used here because it is the column "
        "heading on the table being read. Confirm the intended basis with the "
        "Standing Committee before relying on the result."
    ),
    source=f"{CRITERIA} 12.1; {MANUAL}",
)

INTERNSHIP_ABOVE_TABLE: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="INTERNSHIP_STIPEND_ABOVE_TABLE",
    message=(
        "The published matrix stops at Rs 1,00,000. The manual adds that a total "
        "stipend above Rs 1,00,000 'may be considered for a complete course waiver', "
        "which is a discretion rather than a row. The top published row is shown; the "
        "waiver is the committee's to consider."
    ),
    source=f"{CRITERIA} 6; {MANUAL}",
)

INTERNSHIP_DURATION_OUTSIDE_TABLE: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="INTERNSHIP_DURATION_OUTSIDE_TABLE",
    message=(
        "The published matrix covers 1 to 6 months. This duration falls outside it, "
        "so the nearest published row is shown and the difference is left to the "
        "committee. No row is extrapolated."
    ),
    source=f"{CRITERIA} 6",
)

UNPAID_AT_SMALL_ORGANISATION: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="UNPAID_INTERNSHIP_SMALL_ORGANISATION",
    message=(
        "For a Micro, Startup or Small organisation the manual grants the tabled "
        "benefit 'only if stipend'. With no stipend recorded, whether any benefit "
        "follows is the committee's to decide."
    ),
    source=f"{CRITERIA} 6, organisation classification",
)


@dataclass(frozen=True)
class InternshipBenefit:
    """One lookup into the internship matrix, with everything it rests on."""

    description: str
    stipend_band: StipendBand
    duration_band: DurationBand
    organisation: OrganisationKind
    flags: tuple[Flag, ...] = ()

    @property
    def cited_row(self) -> str:
        """The printed row this came from, so a reviewer can find it on the page."""
        return (
            f"{self.stipend_band.label}, {self.duration_band.label}, "
            f"{self.organisation.label}"
        )


def stipend_band_for(monthly_stipend_inr: float) -> tuple[StipendBand, tuple[Flag, ...]]:
    """The published stipend row for a monthly figure, and anything it raises."""
    if monthly_stipend_inr <= 0:
        return StipendBand.NONE, ()
    for band, (low, high) in STIPEND_BAND_BOUNDS.items():
        if low <= monthly_stipend_inr <= high:
            return band, (INTERNSHIP_STIPEND_BASIS_CONFLICT,)
    # Above the table. The top row is returned so a student still sees something
    # concrete, and the flag says plainly that the row is not the whole answer.
    return StipendBand.FROM_50000_TO_100000, (
        INTERNSHIP_STIPEND_BASIS_CONFLICT,
        INTERNSHIP_ABOVE_TABLE,
    )


def duration_band_for(duration_months: float) -> tuple[DurationBand, tuple[Flag, ...]]:
    """The published duration column for a length in months."""
    for band, (low, high) in DURATION_BAND_BOUNDS.items():
        if low <= duration_months <= high:
            return band, ()
    if duration_months < 1.0:
        return DurationBand.MONTHS_1_TO_2, (INTERNSHIP_DURATION_OUTSIDE_TABLE,)
    return DurationBand.MONTHS_5_TO_6, (INTERNSHIP_DURATION_OUTSIDE_TABLE,)


def internship_row(stipend: StipendBand, duration: DurationBand) -> InternshipRow:
    """The one printed row for a stipend band and duration band."""
    for row in INTERNSHIP_MATRIX:
        if row.stipend is stipend and row.duration is duration:
            return row
    raise KeyError(f"No published row for {stipend} at {duration}")  # pragma: no cover


def internship_benefit(
    monthly_stipend_inr: float | None,
    duration_months: float | None,
    organisation: OrganisationKind,
    organisation_requires_stipend: bool = False,
) -> InternshipBenefit | None:
    """What the published matrix says, for inputs that are all present.

    Returns None when either input is missing. A missing input is not a failed
    criterion and must not become one - the caller reports it as unknown, the same
    treatment ``docs/data_gaps.md`` §5 records for every other absent value.
    """
    if monthly_stipend_inr is None or duration_months is None:
        return None

    stipend, stipend_flags = stipend_band_for(monthly_stipend_inr)
    duration, duration_flags = duration_band_for(duration_months)
    flags = list(stipend_flags) + list(duration_flags)

    if stipend is StipendBand.NONE and organisation_requires_stipend:
        flags.append(UNPAID_AT_SMALL_ORGANISATION)

    row = internship_row(stipend, duration)
    return InternshipBenefit(
        description=row.column(organisation),
        stipend_band=stipend,
        duration_band=duration,
        organisation=organisation,
        flags=tuple(flags),
    )


# --------------------------------------------------------------------------
# Grade Upgradation - criteria.md §8
# --------------------------------------------------------------------------


class GradeUpCategory(str, Enum):
    """The achievement categories the Grade Upgradation matrix recognises.

    The values match the achievement types the nomination portal itself offers,
    so a student picking "Patent Filed" on the portal and a student answering this
    system are answering the same question.
    """

    PATENT = "patent"
    RESEARCH_PUBLICATION = "research_publication"
    COPYRIGHT_DESIGN = "copyright_design"
    HACKATHON = "hackathon"
    CERTIFICATION = "certification"
    PROCTORED_CERTIFICATION = "proctored_certification"
    RECRUITMENT_EXAM = "recruitment_exam"
    FULL_TERM_INTERNSHIP = "full_term_internship"
    INDUSTRY_ASSESSMENT = "industry_assessment"

    @property
    def label(self) -> str:
        """The category as the manual prints it."""
        return {
            GradeUpCategory.PATENT: "Patent",
            GradeUpCategory.RESEARCH_PUBLICATION: "Research publication (Scopus)",
            GradeUpCategory.COPYRIGHT_DESIGN: "Copyright / Design",
            GradeUpCategory.HACKATHON: "Technical competition / Hackathon",
            GradeUpCategory.CERTIFICATION: "Certification",
            GradeUpCategory.PROCTORED_CERTIFICATION: "Proctored certification",
            GradeUpCategory.RECRUITMENT_EXAM: "Recruitment examination",
            GradeUpCategory.FULL_TERM_INTERNSHIP: "Full-term paid internship or placement",
            GradeUpCategory.INDUSTRY_ASSESSMENT: "Industry grade assessment",
        }[self]


@dataclass(frozen=True)
class GradeUpRow:
    """One printed row of the Grade Upgradation matrix."""

    category: GradeUpCategory
    level: str
    benefit: str
    kind: BenefitKind = BenefitKind.GRADE_UPGRADATION
    grades_up: int = 0  # 0 where the row awards an absolute grade or no grade
    awards_o_grade: bool = False
    max_grade: str = ""
    max_credits: int | None = None
    course_note: str = ""


# criteria.md §8, transcribed. "O grade" is an absolute award rather than a
# number of steps, so grades_up stays 0 and awards_o_grade carries it.
GRADE_UPGRADATION_MATRIX: Final[tuple[GradeUpRow, ...]] = (
    GradeUpRow(
        GradeUpCategory.PATENT, "Granted", "O grade in a course of up to 4 credits",
        awards_o_grade=True, max_grade="O", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.PATENT, "Published",
        "2 grades upgradation, up to A+, in a course of up to 4 credits",
        grades_up=2, max_grade="A+", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.PATENT, "Filed",
        "1 grade upgradation, up to A, in a course of up to 4 credits",
        grades_up=1, max_grade="A", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.RESEARCH_PUBLICATION, "Q1", "O grade in a course of up to 4 credits",
        awards_o_grade=True, max_grade="O", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.RESEARCH_PUBLICATION, "Q2",
        "2 grades upgradation, up to A+, in a course of up to 4 credits",
        grades_up=2, max_grade="A+", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.RESEARCH_PUBLICATION, "Q3 / Q4 / book chapter / conference",
        "1 grade upgradation, up to A, in a course of up to 4 credits",
        grades_up=1, max_grade="A", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.COPYRIGHT_DESIGN, "Published",
        "1 grade upgradation, up to A, in a 2-credit course",
        grades_up=1, max_grade="A", max_credits=2,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-I, 1st position",
        "O grade in a course of up to 4 credits",
        awards_o_grade=True, max_grade="O", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-I, 2nd position",
        "2 grades upgradation, up to A+, in a course of up to 4 credits",
        grades_up=2, max_grade="A+", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-I, 3rd position",
        "1 grade upgradation, up to A, in a course of up to 4 credits",
        grades_up=1, max_grade="A", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-II, 1st position",
        "2 grades upgradation, up to A+, in a course of up to 4 credits",
        grades_up=2, max_grade="A+", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-II, 2nd position",
        "1 grade upgradation, up to A, in a course of up to 4 credits",
        grades_up=1, max_grade="A", max_credits=4,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-II, 3rd position",
        "1 grade upgradation, up to A, in a 2-credit course",
        grades_up=1, max_grade="A", max_credits=2,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-III, 1st position",
        "1 grade upgradation, up to A, in a course of up to 3 credits",
        grades_up=1, max_grade="A", max_credits=3,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-III, 2nd position",
        "1 grade upgradation, up to A, in a 2-credit course",
        grades_up=1, max_grade="A", max_credits=2,
    ),
    GradeUpRow(
        GradeUpCategory.HACKATHON, "Tier-III, 3rd position",
        "1 grade upgradation, up to A, in a 2-credit non-core course",
        grades_up=1, max_grade="A", max_credits=2, course_note="non-core course only",
    ),
    GradeUpRow(
        GradeUpCategory.CERTIFICATION, "International, completed",
        "As recommended by the school", kind=BenefitKind.SCHOOL_DISCRETION,
    ),
    GradeUpRow(
        GradeUpCategory.CERTIFICATION, "National, completed",
        "As recommended by the school", kind=BenefitKind.SCHOOL_DISCRETION,
    ),
    GradeUpRow(
        GradeUpCategory.PROCTORED_CERTIFICATION, "B+ or above in the mapped course",
        "1 grade upgradation in one course of up to 4 credits",
        grades_up=1, max_credits=4, course_note="one course only",
    ),
    GradeUpRow(
        GradeUpCategory.RECRUITMENT_EXAM, "Qualified a national examination",
        "Via UMS, Placement Services, Special Academic Benefit",
        kind=BenefitKind.PLACEMENT_SERVICES_ROUTE,
    ),
    GradeUpRow(
        GradeUpCategory.FULL_TERM_INTERNSHIP, "Completed",
        "Via UMS, Placement Services, Special Academic Benefit",
        kind=BenefitKind.PLACEMENT_SERVICES_ROUTE,
    ),
    GradeUpRow(
        GradeUpCategory.INDUSTRY_ASSESSMENT, "AMCAT, COCUBE or MERCER METTL",
        "Via UMS, Placement Services, Special Academic Benefit",
        kind=BenefitKind.PLACEMENT_SERVICES_ROUTE,
    ),
)

# criteria.md §8. Membership is the committee's call; these are the manual's own
# examples, held so the interface can show a student what the tier means.
HACKATHON_TIERS: Final[dict[str, str]] = {
    "Tier-I": "IITs, IISc, AIIMS, IISERs, DRDO, CSIR, DBT, ISRO and similar",
    "Tier-II": (
        "Central and State universities, NITs, and top private universities by "
        "NIRF ranking and NAAC accreditation"
    ),
    "Tier-III": "Recognised colleges other than Tier-I and Tier-II",
}

PARTICIPATION_EARNS_NOTHING: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="COMPETITION_PARTICIPATION_ONLY",
    message=(
        "The manual grants no upgradation for participation alone. Only a 1st, 2nd "
        "or 3rd position in a competition or hackathon appears in the table."
    ),
    source=f"{CRITERIA} 8",
)

# A level the student typed because the table prints none that fits - a "Best
# Pipeline Award", a placing the table grades in other words (asked for on 7 October
# 2026). Not participation and not a refusal: nothing in the table says what it
# earns, so the Committee decides.
LEVEL_NOT_IN_TABLE: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="GRADE_UP_LEVEL_NOT_IN_TABLE",
    message=(
        "The level was typed in by the student and is not one the published table "
        "prints. The table neither promises nor refuses anything for it: the "
        "Committee decides what it earns."
    ),
    source=f"{CRITERIA} 8",
)

# The same, one step earlier: the achievement is none of the nine the table grades.
ACHIEVEMENT_NOT_IN_TABLE: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="GRADE_UP_ACHIEVEMENT_NOT_IN_TABLE",
    message=(
        "The achievement was described by the student and is none of the nine the "
        "published table grades. The Committee decides what it earns."
    ),
    source=f"{CRITERIA} 8",
)

# The route a student names when the achievement is none of the nine. Deliberately
# not a GradeUpCategory: iterating the enum must still give the nine published
# routes and nothing else.
OTHER_ROUTE: Final[str] = "other"

# The longest level or description kept from what a student types. The longest
# level the Manual prints runs to about forty characters; twice that holds "Best
# Pipeline Award, AgentIQ Datathon" and leaves no room for a paragraph.
MAX_TYPED_CHARS: Final[int] = 80

# Part of a printed level finds its row only when it is at least this long and
# lies in one row alone: "tier-i, 1st" is one row, "i" is in nine of them. Before
# levels could be typed only the portal's own list reached this lookup, so the
# loose match was never tested against a stray letter.
MIN_PARTIAL_CHARS: Final[int] = 6

# A typed level that records taking part rather than a placing.
TAKING_PART = re.compile(r"particip|took part|taking part|attended")


def fold_level(text: str) -> str:
    """A level as compared: lower case, one space between words, nothing at the ends."""
    return " ".join(text.casefold().split())


def clean_typed(text: str) -> str:
    """What a student typed, as it is kept: printable, single-spaced and capped."""
    # A tab or a line break separates words; anything else unprintable is dropped.
    printable = "".join(
        " " if character.isspace() else character
        for character in text
        if character.isspace() or character.isprintable()
    )
    return " ".join(printable.split())[:MAX_TYPED_CHARS].strip()


PLACEMENT_SERVICES_ROUTE_FLAG: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="HANDLED_BY_PLACEMENT_SERVICES",
    message=(
        "The manual routes this through UMS, Placement Services, Special Academic "
        "Benefit rather than through an EDU Revolution nomination. Preparing it here "
        "does not put it in the right queue."
    ),
    source=f"{CRITERIA} 8, rows 7 to 9",
)


def grade_up_rows(category: GradeUpCategory) -> tuple[GradeUpRow, ...]:
    """Every published row for one achievement category."""
    return tuple(row for row in GRADE_UPGRADATION_MATRIX if row.category is category)


def grade_up_benefit(
    category: GradeUpCategory, level: str
) -> tuple[GradeUpRow | None, tuple[Flag, ...]]:
    """The published row for one achievement, matched on the level as printed.

    Returns ``(None, flags)`` when nothing in the table covers the level, which is
    the honest answer for a participation certificate: the table has no row for it,
    and inventing one would be inventing a benefit. A level the student typed that
    is not participation says so instead - the Committee's call, not "nothing".
    """
    rows = grade_up_rows(category)
    needle = fold_level(level)
    for row in rows:
        if fold_level(row.level) == needle:
            return row, _row_flags(row)
    if len(needle) >= MIN_PARTIAL_CHARS:
        holding = [row for row in rows if needle in fold_level(row.level)]
        if len(holding) == 1:
            return holding[0], _row_flags(holding[0])
    if rows and all(row.kind is BenefitKind.PLACEMENT_SERVICES_ROUTE for row in rows):
        # Every row of this route goes through Placement Services, so where it is
        # applied for does not wait on the level being named.
        return None, (PLACEMENT_SERVICES_ROUTE_FLAG,)
    if needle and not TAKING_PART.search(needle):
        return None, (LEVEL_NOT_IN_TABLE,)
    if category is GradeUpCategory.HACKATHON:
        return None, (PARTICIPATION_EARNS_NOTHING,)
    return None, ()


def typed_grade_up(route: str, level: str) -> dict[str, object] | None:
    """The part of a Grade Upgradation claim the student typed, or None if none was.

    Kept with the prepared draft so that, when the nomination is decided, the words
    and the decision can be learned together (src/learning/typed_levels.py).
    """
    stated = route.strip().lower()
    words = clean_typed(level)
    if not words:
        return None
    if stated == OTHER_ROUTE:
        return {"route": OTHER_ROUTE, "level": words}
    try:
        category = GradeUpCategory(stated)
    except ValueError:
        return None
    row, flags = grade_up_benefit(category, words)
    if row is not None or LEVEL_NOT_IN_TABLE not in flags:
        return None
    return {"route": category.value, "level": words}


def _row_flags(row: GradeUpRow) -> tuple[Flag, ...]:
    """Anything a matched row itself raises."""
    if row.kind is BenefitKind.PLACEMENT_SERVICES_ROUTE:
        return (PLACEMENT_SERVICES_ROUTE_FLAG,)
    return ()
