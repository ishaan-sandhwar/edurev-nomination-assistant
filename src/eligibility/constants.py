"""Published EDU Revolution thresholds, transcribed from ``docs/criteria.md``.

Every value here comes from the EDU Revolution Manual or the Criteria Cheat Sheet,
both supplied on 26 August 2026 and transcribed in ``docs/criteria.md``. That file
is the source of truth; this one is the encoding, and each constant cites the
section it came from so the two can be checked against each other line by line.

Nothing here is inferred. Where the published documents contradict themselves the
conflict is encoded as data - a ``Flag`` the engine raises - rather than resolved
by picking a side (design rules §13). ``criteria.md`` §12 lists seven such places.

**What changed on 26 August.** These constants previously encoded a placeholder
set written before the manual existed. The attendance-relaxation conflict that
used to be flagged on every revenue evaluation is **resolved**: both documents
agree on a 10 / 15 / 20% ladder, so the flag is retired rather than left firing.
Semester Abroad moved the other way - it appears on the nomination portal but in
neither supplied document, so the criteria this file used to assert for it are
gone and the engine reports the absence instead.
"""

from __future__ import annotations

from typing import Final

from src.schemas import Category, Flag, FlagKind

CRITERIA: Final[str] = "docs/criteria.md"
MANUAL: Final[str] = "EDU Revolution Manual (37 pp), 5 August 2026"
CHEAT_SHEET: Final[str] = "EDU Revolution Criteria Cheat Sheet"

# The name the rule and checklist modules cite in their ``source`` strings. It
# used to read "EDU Revolution Guide", which was the older document; those
# citations are unchanged in wording and now point at what actually governs.
GUIDE: Final[str] = MANUAL

# --- CGPA floors -----------------------------------------------------------
# Categories absent from this map publish no CGPA bar. Revenue Generation is
# absent deliberately: criteria.md §3 states "No minimum CGPA" in as many words.
MIN_CGPA: Final[dict[Category, float]] = {
    Category.RECOGNITION_OF_PRIOR_LEARNING: 5.0,  # criteria.md §7
    Category.GRADE_UPGRADATION: 5.0,  # criteria.md §8
    Category.PROJECTS: 6.0,  # criteria.md §5
    Category.INTERNSHIP_BEYOND_CURRICULUM: 6.0,  # criteria.md §6
    Category.NPTEL_MOOC: 7.0,  # criteria.md §4 - complete equivalence only
    Category.ATTENDANCE_BENEFIT_10_PERCENT: 7.5,  # criteria.md §10, by end of term
}

# criteria.md §6: "below 6 possible in exceptional cases of outstanding quality".
# A discretion, not a second threshold, so it is a flag rather than a number.
INTERNSHIP_CGPA_DISCRETION: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="INTERNSHIP_CGPA_EXCEPTIONAL_CASE",
    message=(
        "The manual admits a CGPA below 6.0 'in exceptional cases of outstanding "
        "quality'. That is the committee's discretion to exercise, not a second "
        "threshold, so this criterion is reported as unmet with the discretion named."
    ),
    source=f"{CRITERIA} §6",
)

# --- Attendance floors -----------------------------------------------------
# Three different bars, on two different bases. Kept apart because conflating
# them is the easiest wrong answer to give: the Duty Leave category needs 60%,
# while the Duty Leave *benefit* inside Projects and Internship needs 65%.
ATTENDANCE_FLOOR_REVENUE_BENEFIT: Final[float] = 60.0  # §3, excl bonus and duty leave
ATTENDANCE_FLOOR_DUTY_LEAVE_CATEGORY: Final[float] = 60.0  # §11, excl bonus and duty leave
ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT: Final[float] = 65.0  # §5 and §6, excl bonus and duty leave
ATTENDANCE_FLOOR_ATTENDANCE_BENEFIT: Final[float] = 65.0  # §10, excl bonus, by end of term

# Retained under their old names because the rule modules read them by basis
# rather than by category.
ATTENDANCE_FLOOR_EXCL_BONUS_AND_DL: Final[float] = 60.0
ATTENDANCE_FLOOR_EXCL_BONUS: Final[float] = 65.0

# --- Recognition of Prior Learning - criteria.md §7 ------------------------
RPL_MAX_APPLICATIONS_PER_TERM: Final[int] = 2  # core, non-core and CPE combined
RPL_MAX_EXEMPTED_COURSES: Final[int] = 1  # per term
RPL_REQUIRED_EXAM_GRADE: Final[str] = "B+"
RPL_APPLICATION_WINDOW_WEEKS: Final[int] = 2
RPL_MIN_LEARNING_HOURS: Final[float] = 12.0  # where the certificate states a duration
RPL_BEST_OF_EVALUATIONS: Final[int] = 3  # cheat sheet §7: final grade is best of 3

# The "no document" path for CPE courses (PES, PEL, PEV, PEA). Both conditions
# are read off the academic record; neither needs an upload.
RPL_CPE_MIN_PRIOR_PERCENTAGE: Final[float] = 80.0  # first-year, Class 10/12/Graduation
RPL_CPE_MIN_CGPA: Final[float] = 6.5
RPL_CPE_MIN_AVERAGE_GRADE: Final[str] = "B+"
RPL_CPE_COURSE_PREFIXES: Final[tuple[str, ...]] = ("PES", "PEL", "PEV", "PEA")

# --- Projects - criteria.md §5 --------------------------------------------
PROJECTS_MAX_COURSE_EQUIVALENCE: Final[int] = 2  # evaluated by ETP neutral panel
PROJECTS_MAX_CA_EQUIVALENCE: Final[int] = 3  # viva voce by course faculty
PROJECTS_ATTENDANCE_RELAXATION_PERCENT: Final[float] = 10.0
PROJECTS_DUTY_LEAVE_HOURS: Final[float] = 30.0

# --- Internship Beyond Curriculum - criteria.md §6 ------------------------
# The benefit matrix itself lives in matrices.py. These are the surrounding rules.
INTERNSHIP_IN_CLASS_HOURS_RELAXATION_PERCENT: Final[tuple[float, float]] = (10.0, 15.0)
INTERNSHIP_COMPLETE_WAIVER_STIPEND_INR: Final[int] = 100_000

# --- NPTEL / Proctored MOOCs - criteria.md §4 -----------------------------
NPTEL_PARTIAL_EQUIVALENCE_MAX_SHARE: Final[float] = 0.40  # "40% of course courses, per UGC"

NPTEL_POLICY_NOT_SUPPLIED: Final[Flag] = Flag(
    kind=FlagKind.MISSING_INPUT,
    code="NPTEL_POLICY_NOT_SUPPLIED",
    message=(
        "The manual states that benefits here are governed by the applicable "
        "NPTEL/Proctored MOOCs Policy. That policy is named but not supplied, so "
        "any rule it carries beyond the manual is not encoded here."
    ),
    source=f"{CRITERIA} §14, item 3",
)

NPTEL_FORTY_PERCENT_DENOMINATOR: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="NPTEL_FORTY_PERCENT_DENOMINATOR",
    message=(
        "Partial equivalence is capped at '40% of the course courses as per UGC'. "
        "The denominator is not stated - total programme courses, courses in a "
        "term, or credits are all readings the wording allows, and they give "
        "different caps. Confirm before relying on the limit."
    ),
    source=f"{CRITERIA} §12, item 5",
)

# --- Community Service - criteria.md §9 -----------------------------------
COMMUNITY_SERVICE_MIN_HOURS: Final[float] = 80.0  # within a semester or term
COMMUNITY_SERVICE_MAX_COURSES: Final[int] = 1
COMMUNITY_SERVICE_MAPPED_COURSE: Final[str] = "Community Development Project (CDP)"

# The benefit differs by year of study, which the previous encoding missed.
COMMUNITY_SERVICE_FIRST_YEAR_BENEFIT: Final[str] = "Course Equivalence / Exemption in CDP"
COMMUNITY_SERVICE_OTHER_YEARS_BENEFIT: Final[str] = "One Grade Upgradation in CDP"

COMMUNITY_SERVICE_PERIOD_AMBIGUOUS: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="COMMUNITY_SERVICE_PERIOD_AMBIGUOUS",
    message=(
        "The 80-hour requirement is stated 'within a semester/term'. Whether hours "
        "accumulated across more than one term may be combined is not stated."
    ),
    source=f"{CRITERIA} §12, item 6",
)

# --- 10% Attendance Benefit - criteria.md §10 -----------------------------
ATTENDANCE_BENEFIT_MAX_PERCENT: Final[float] = 10.0
# "Pre-final or final year for programmes longer than three years; otherwise
# final year only." The previous encoding applied the pre-final rule to every
# programme, which over-reported eligibility for three-year degrees.
ATTENDANCE_BENEFIT_PRE_FINAL_MIN_PROGRAMME_YEARS: Final[int] = 3
ATTENDANCE_BENEFIT_EXCLUDED_CLASSES: Final[str] = "PEP classes"

ATTENDANCE_BENEFIT_IS_A_CEILING: Final[Flag] = Flag(
    kind=FlagKind.POLICY_CAVEAT,
    code="ATTENDANCE_BENEFIT_IS_UP_TO",
    message=(
        "The benefit is 'up to' 10%, not automatically 10%. The percentage granted "
        "depends on the date, duration, nature and relevance of the activity, is "
        "credited only at the end of term after verification, and the student does "
        "not choose which course receives it."
    ),
    source=f"{CRITERIA} §10",
)

# --- Duty Leave - criteria.md §11 -----------------------------------------
DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM: Final[float] = 3.0  # exam days plus travel days
DUTY_LEAVE_MIN_YEAR_OF_STUDY: Final[int] = 2  # first-year students excluded
DUTY_LEAVE_HOURS_RANGE: Final[tuple[float, float]] = (30.0, 150.0)  # framework-wide, §2

# --- Revenue Generation - criteria.md §3 ----------------------------------
REVENUE_PROOF_DAYS_BEFORE_LAST_TEACHING_DAY: Final[int] = 15

# (lower_inclusive, upper_inclusive_or_None, benefit as printed)
RevenueSlab = tuple[int, int | None, str]

# Manual p.7-8, identical in the cheat sheet. Ordered as the table prints them,
# largest first, because that is the order a student reads for their own figure.
REVENUE_SLABS: Final[tuple[RevenueSlab, ...]] = (
    (125_001, None, "Complete course equivalence in 1 non-core course"),
    (500_001, None, "20% overall attendance relaxation"),
    (100_000, 500_000, "15% overall attendance relaxation"),
    (50_000, 100_000, "10% overall attendance relaxation"),
    # Printed as "> Rs 25,000". Encoded inclusive of 25,000 because a strict
    # reading leaves exactly Rs 25,000 in no slab at all - the band below ends at
    # 24,999 - and criteria.md §12 item 2 states that Rs 25,000 "sits on two
    # boundaries", which only holds if the band includes it. A student on that
    # figure getting nothing would be an artefact of transcription, not a rule.
    (25_000, None, "Grade Upgradation, per the Grade Upgradation criteria"),
    (10_000, 24_999, "1 CA equivalence in 2 courses, core and non-core"),
    (5_000, 10_000, "1 CA equivalence in 1 course"),
)

REVENUE_COURSE_EQUIVALENCE_MIN_INR: Final[int] = 125_001
REVENUE_GRADE_UPGRADATION_MIN_INR: Final[int] = 25_000

# Courses the Head of School cannot map a revenue benefit onto.
REVENUE_UNMAPPABLE_COURSE_KINDS: Final[tuple[str, ...]] = (
    "courses involving third-party evaluation",
    "dissertations",
    "internships",
    "projects",
)

REVENUE_SLAB_OVERLAP: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="REVENUE_SLAB_OVERLAP",
    message=(
        "The published slabs overlap at their own boundaries and leave gaps between "
        "them. Rs 1,00,000 sits in both the 10% and the 15% attendance band; "
        "Rs 25,000-50,000 earns Grade Upgradation but no attendance band; "
        "Rs 1,00,000-1,25,000 earns 15% attendance but not the course equivalence "
        "that begins at Rs 1,25,000. Every matching slab is shown because the "
        "documents do not say which one governs."
    ),
    source=f"{CRITERIA} §12, items 2 and 3",
)

REVENUE_BENEFITS_MAY_NOT_STACK: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="REVENUE_BENEFITS_STACKING_UNSTATED",
    message=(
        "Revenue above Rs 1,25,000 satisfies the course-equivalence, grade-upgradation "
        "and 20% attendance conditions at once. Nothing published says whether a "
        "student receives all of them or chooses one."
    ),
    source=f"{CRITERIA} §12, item 4",
)

REVENUE_GRADE_UP_CGPA_UNSTATED: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="REVENUE_GRADE_UP_CGPA_UNSTATED",
    message=(
        "Revenue Generation sets no minimum CGPA, but its Grade Upgradation benefit is "
        "granted 'as per Grade Upgradation Criteria Sheet', and that sheet asks for a CGPA "
        "of 5.0. Whether a student below 5.0 can take Grade Upgradation through revenue "
        "is not stated."
    ),
    source=f"{CRITERIA} §12, item 9",
)

ATTENDANCE_CAP_CONFLICT: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="ATTENDANCE_CAP_CONFLICT",
    message=(
        "Revenue Generation offers up to 20% attendance relaxation while the "
        "Attendance Benefit category caps relaxation at 10%. Whether the revenue "
        "ladder is an exception to that cap or subject to it is not stated."
    ),
    source=f"{CRITERIA} §12, item 7",
)

# --- Categories with no published criteria --------------------------------
CRITERIA_PENDING_CATEGORIES: Final[frozenset[Category]] = frozenset(
    {
        Category.PENDING_SOCIAL_MEDIA_PRESENCE,
        Category.PENDING_CO_CURRICULAR,
        Category.PENDING_EARN_EXTRA_CREDITS,
    }
)

# Semester Abroad is a fourth case and a different one. The other three are on
# the portal with no criteria sheet; this one carried criteria in the previous
# encoding that neither supplied document contains. Asserting them would be
# inventing a rule, so the engine reports the absence instead (design rules §13).
CRITERIA_NOT_IN_SOURCE_CATEGORIES: Final[frozenset[Category]] = frozenset(
    {Category.SEMESTER_ABROAD}
)

SEMESTER_ABROAD_NOT_IN_SOURCE: Final[Flag] = Flag(
    kind=FlagKind.MISSING_INPUT,
    code="SEMESTER_ABROAD_NOT_IN_SOURCE",
    message=(
        "Semester Abroad appears on the nomination portal, but neither the EDU "
        "Revolution Manual nor the Criteria Cheat Sheet mentions it. Either it sits "
        "outside EDU Revolution or its policy is a separate document. No criteria "
        "are asserted for it here until one is supplied."
    ),
    source=f"{CRITERIA} §14, item 6",
)

UNDOCUMENTED_CATEGORIES: Final[frozenset[Category]] = (
    CRITERIA_PENDING_CATEGORIES | CRITERIA_NOT_IN_SOURCE_CATEGORIES
)

DOCUMENTED_CATEGORIES: Final[tuple[Category, ...]] = tuple(
    category for category in Category if category not in UNDOCUMENTED_CATEGORIES
)

# --- Category count --------------------------------------------------------
# The manual details nine categories. The portal shows thirteen. The previous
# encoding recorded "guide says 11, details 10", which came from the older guide.
PORTAL_CATEGORY_COUNT: Final[int] = 13
MANUAL_DETAILED_CATEGORY_COUNT: Final[int] = 9

CATEGORY_COUNT_CONFLICT: Final[Flag] = Flag(
    kind=FlagKind.GUIDE_DISCREPANCY,
    code="CATEGORY_COUNT_CONFLICT",
    message=(
        "The nomination portal lists 13 categories; the manual details 9. Criteria "
        "for the difference are not published, so none are assumed here."
    ),
    source=f"{CRITERIA} §15",
)

# --- The seven academic benefits - criteria.md §2 -------------------------
ACADEMIC_BENEFITS: Final[tuple[tuple[str, str], ...]] = (
    ("Course Equivalence", "Exemption from classes and evaluation"),
    ("Grade Upgradation", "Improves a previously earned grade"),
    ("10% Attendance Benefit", "Attendance relaxation, pre-final or final year, CGPA 7.5+"),
    ("Duty Leave", "30 to 150 hours for approved activities"),
    ("Recognition of Prior Learning", "Recognition of prior knowledge or skills"),
    ("Evaluation Benefit (CA/MTT)", "Relaxation in Continuous Assessment or Mid-Term"),
    ("Value Addition in Transcript", "Recognition in the academic transcript"),
)

# --- Sanity bounds ---------------------------------------------------------
# Used to flag implausible inputs for human review, never to reject them.
CGPA_MIN_POSSIBLE: Final[float] = 0.0
CGPA_MAX_POSSIBLE: Final[float] = 10.0
ATTENDANCE_MIN_POSSIBLE: Final[float] = 0.0
ATTENDANCE_MAX_POSSIBLE: Final[float] = 100.0
MAX_PLAUSIBLE_STIPEND_INR: Final[int] = 1_000_000
MAX_PLAUSIBLE_REVENUE_INR: Final[int] = 10_000_000
MAX_PLAUSIBLE_COMMUNITY_SERVICE_HOURS: Final[float] = 2_000.0
MAX_PLAUSIBLE_DURATION_MONTHS: Final[float] = 24.0

# --- Human-readable labels -------------------------------------------------
CATEGORY_LABELS: Final[dict[Category, str]] = {
    Category.REVENUE_GENERATION: "Revenue Generation",
    Category.RECOGNITION_OF_PRIOR_LEARNING: "Recognition of Prior Learning",
    Category.GRADE_UPGRADATION: "Grade Upgradation",
    Category.PROJECTS: "Projects",
    Category.INTERNSHIP_BEYOND_CURRICULUM: "Internship Beyond Curriculum",
    Category.NPTEL_MOOC: "NPTEL / Proctored MOOC",
    Category.SEMESTER_ABROAD: "Semester Abroad",
    Category.ATTENDANCE_BENEFIT_10_PERCENT: "10% Attendance Benefit",
    Category.DUTY_LEAVE: "Duty Leave",
    Category.COMMUNITY_SERVICE: "Community Service",
    Category.PENDING_SOCIAL_MEDIA_PRESENCE: "Social Media Presence",
    Category.PENDING_CO_CURRICULAR: "Co-curricular / Extra-curricular",
    Category.PENDING_EARN_EXTRA_CREDITS: "Earn Extra Credits",
}
