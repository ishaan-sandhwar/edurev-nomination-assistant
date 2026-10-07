"""Per-category criterion checks for Stage B.

Each rule function takes a profile and an achievement and returns the criteria
that the guide publishes for that category, each marked MET, UNMET, UNKNOWN,
NOT_APPLICABLE or ADVISORY.

Two phrasing rules are enforced throughout and are not stylistic:

* A missing input yields UNKNOWN, never UNMET. Absent evidence is not a failed
  criterion (design rules §2, rule 7).
* An unmet criterion is described as a gap with the value that would close it.
  No text in this module tells a student not to apply.
"""

from __future__ import annotations

from datetime import date, timedelta

from src.eligibility.constants import (
    ATTENDANCE_BENEFIT_MAX_PERCENT,
    ATTENDANCE_BENEFIT_PRE_FINAL_MIN_PROGRAMME_YEARS,
    ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT,
    ATTENDANCE_FLOOR_EXCL_BONUS,
    ATTENDANCE_FLOOR_EXCL_BONUS_AND_DL,
    COMMUNITY_SERVICE_MIN_HOURS,
    DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM,
    DUTY_LEAVE_MIN_YEAR_OF_STUDY,
    GUIDE,
    INTERNSHIP_COMPLETE_WAIVER_STIPEND_INR,
    MIN_CGPA,
    PROJECTS_MAX_CA_EQUIVALENCE,
    PROJECTS_MAX_COURSE_EQUIVALENCE,
    REVENUE_BENEFITS_MAY_NOT_STACK,
    REVENUE_GRADE_UP_CGPA_UNSTATED,
    REVENUE_GRADE_UPGRADATION_MIN_INR,
    REVENUE_PROOF_DAYS_BEFORE_LAST_TEACHING_DAY,
    REVENUE_SLAB_OVERLAP,
    REVENUE_SLABS,
    RPL_APPLICATION_WINDOW_WEEKS,
    RPL_CPE_COURSE_PREFIXES,
    RPL_CPE_MIN_PRIOR_PERCENTAGE,
    RPL_MAX_APPLICATIONS_PER_TERM,
    RPL_MAX_EXEMPTED_COURSES,
    RPL_REQUIRED_EXAM_GRADE,
)
from src.eligibility.matrices import (
    ACHIEVEMENT_NOT_IN_TABLE,
    LEVEL_NOT_IN_TABLE,
    OTHER_ROUTE,
    GradeUpCategory,
    clean_typed,
    grade_up_benefit,
    grade_up_rows,
)
from src.schemas import (
    Achievement,
    Category,
    Flag,
    FlagKind,
    Requirement,
    RequirementStatus,
    StudentProfile,
)

# What one rule function hands back to the engine.
RuleOutput = tuple[list[Requirement], list[str], list[str], list[Flag]]

_NOT_SUPPLIED = "Provide this value to complete the check."

# Vocabulary for the gap column. Every phrase names a distance or a state; none
# names a refusal. "0.60 short" is a target; "fails" is a verdict, and this module
# does not issue verdicts (design rules §2, rule 7). The wording lives here so
# a caller cannot get the tone wrong on its own, and so the hard-rule tests reach it.
COLUMN_ABSENT = "—"  # em dash: this column has nothing to show
GAP_ENTER_TO_CHECK = "enter to check"
GAP_NOT_APPLICABLE = "not applicable"
GAP_SATISFIED = "satisfied"
GAP_NOT_YET = "not yet"
GAP_NOTE = "note"


def clear_by(surplus: float, number_format: str = "{:.2f}") -> str:
    """Phrase a satisfied criterion as the margin above the bar."""
    return f"+{number_format.format(abs(surplus))} clear"


def short_by(shortfall: float, number_format: str = "{:.2f}") -> str:
    """Phrase an unmet criterion as the distance still to close."""
    return f"{number_format.format(abs(shortfall))} short"


# --------------------------------------------------------------------------
# Shared criterion builders
# --------------------------------------------------------------------------


def _unknown(
    code: str,
    description: str,
    field_label: str,
    applies_when: str = "",
    threshold: str = "",
) -> Requirement:
    """Build an UNKNOWN requirement naming the input that would resolve it."""
    return Requirement(
        code=code,
        description=description,
        status=RequirementStatus.UNKNOWN,
        detail=f"{field_label} not supplied. {_NOT_SUPPLIED}",
        applies_when=applies_when,
        threshold=threshold,
        observed=COLUMN_ABSENT,
        gap=GAP_ENTER_TO_CHECK,
    )


def cgpa_requirement(
    profile: StudentProfile, category: Category, applies_when: str = ""
) -> Requirement:
    """Check the published CGPA floor for a category, if it publishes one."""
    threshold = MIN_CGPA.get(category)
    description = (
        f"CGPA of at least {threshold:.1f}" if threshold is not None else "No CGPA requirement"
    )

    if threshold is None:
        return Requirement(
            code="CGPA_MIN",
            description=description,
            status=RequirementStatus.NOT_APPLICABLE,
            detail="This category publishes no minimum CGPA.",
            applies_when=applies_when,
            threshold=COLUMN_ABSENT,
            observed=f"{profile.cgpa:.2f}" if profile.cgpa is not None else COLUMN_ABSENT,
            gap=GAP_NOT_APPLICABLE,
        )
    if profile.cgpa is None:
        return _unknown(
            "CGPA_MIN", description, "CGPA", applies_when, threshold=f"{threshold:.2f}"
        )

    if profile.cgpa >= threshold:
        return Requirement(
            code="CGPA_MIN",
            description=description,
            status=RequirementStatus.MET,
            detail=f"CGPA {profile.cgpa:.2f} meets the {threshold:.1f} requirement.",
            applies_when=applies_when,
            threshold=f"{threshold:.2f}",
            observed=f"{profile.cgpa:.2f}",
            gap=clear_by(profile.cgpa - threshold, "{:.2f}"),
        )
    shortfall = threshold - profile.cgpa
    return Requirement(
        code="CGPA_MIN",
        description=description,
        status=RequirementStatus.UNMET,
        detail=(
            f"CGPA {profile.cgpa:.2f} is {shortfall:.2f} below the {threshold:.1f} required. "
            f"Reaching {threshold:.1f} satisfies this criterion."
        ),
        applies_when=applies_when,
        threshold=f"{threshold:.2f}",
        observed=f"{profile.cgpa:.2f}",
        gap=short_by(shortfall, "{:.2f}"),
    )


def attendance_requirement(
    value: float | None,
    floor: float,
    basis: str,
    code: str = "ATTENDANCE_FLOOR",
    applies_when: str = "",
) -> Requirement:
    """Check an attendance floor against the stated exclusion basis."""
    description = f"Attendance of at least {floor:.0f}% ({basis})"
    if value is None:
        return _unknown(
            code, description, f"Attendance ({basis})", applies_when, threshold=f"{floor:.1f}%"
        )

    if value >= floor:
        return Requirement(
            code=code,
            description=description,
            status=RequirementStatus.MET,
            detail=f"Attendance {value:.1f}% meets the {floor:.0f}% floor.",
            applies_when=applies_when,
            threshold=f"{floor:.1f}%",
            observed=f"{value:.1f}%",
            gap=clear_by(value - floor, "{:.1f}"),
        )
    shortfall = floor - value
    return Requirement(
        code=code,
        description=description,
        status=RequirementStatus.UNMET,
        detail=(
            f"Attendance {value:.1f}% is {shortfall:.1f} percentage points below the "
            f"{floor:.0f}% floor. Reaching {floor:.0f}% satisfies this criterion."
        ),
        applies_when=applies_when,
        threshold=f"{floor:.1f}%",
        observed=f"{value:.1f}%",
        gap=short_by(shortfall, "{:.1f}"),
    )


def flag_requirement(
    code: str,
    description: str,
    value: bool | None,
    *,
    met_when: bool,
    met_detail: str,
    unmet_detail: str,
    field_label: str,
    applies_when: str = "",
) -> Requirement:
    """Check a yes/no criterion, treating an absent answer as UNKNOWN."""
    if value is None:
        return _unknown(
            code, description, field_label, applies_when,
            threshold="yes" if met_when else "none",
        )
    satisfied = value is met_when
    return Requirement(
        code=code,
        description=description,
        status=RequirementStatus.MET if satisfied else RequirementStatus.UNMET,
        detail=met_detail if satisfied else unmet_detail,
        applies_when=applies_when,
        threshold="yes" if met_when else "none",
        observed=("yes" if value else "none"),
        gap=GAP_SATISFIED if satisfied else GAP_NOT_YET,
    )


def advisory(code: str, description: str, detail: str) -> Requirement:
    """Build an informational note that does not gate eligibility."""
    return Requirement(
        code=code,
        description=description,
        status=RequirementStatus.ADVISORY,
        detail=detail,
        threshold=COLUMN_ABSENT,
        observed=COLUMN_ABSENT,
        gap=GAP_NOTE,
    )


def _duty_leave_attendance_requirement(
    profile: StudentProfile, achievement: Achievement
) -> Requirement:
    """Attendance floor that applies to Projects and Internship only when duty leave is sought."""
    condition = "duty leave is sought alongside this nomination"
    if achievement.seeks_duty_leave:
        return attendance_requirement(
            profile.attendance_excluding_bonus_and_duty_leave,
            ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT,
            "excluding bonus and duty leave",
            code="ATTENDANCE_FLOOR_DUTY_LEAVE",
            applies_when=condition,
        )
    return Requirement(
        code="ATTENDANCE_FLOOR_DUTY_LEAVE",
        description=(
            f"Attendance of at least {ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT:.0f}% "
            "(excluding bonus and duty leave)"
        ),
        status=RequirementStatus.NOT_APPLICABLE,
        detail=f"Applies only if {condition}.",
        applies_when=condition,
        threshold=f"{ATTENDANCE_FLOOR_DUTY_LEAVE_BENEFIT:.1f}%",
        observed=COLUMN_ABSENT,
        gap=GAP_NOT_APPLICABLE,
    )


def attendance_benefit_opens_at_year(programme_duration_years: int) -> int:
    """The first year of study the 10% Attendance Benefit is open in.

    Pre-final or final year for a programme longer than three years, otherwise the
    final year only (criteria.md §10). The constant was transcribed on 26 August and
    never read, so a three-year programme's second year was reported as eligible.
    """
    if programme_duration_years > ATTENDANCE_BENEFIT_PRE_FINAL_MIN_PROGRAMME_YEARS:
        return programme_duration_years - 1
    return programme_duration_years


def _is_pre_final_or_final_year(profile: StudentProfile) -> bool | None:
    """True when the student is in a year the 10% Attendance Benefit is open in."""
    if profile.year_of_study is None:
        return None
    return profile.year_of_study >= attendance_benefit_opens_at_year(
        profile.programme_duration_years
    )


# --------------------------------------------------------------------------
# Revenue Generation
# --------------------------------------------------------------------------


def revenue_slabs_for(amount: float) -> list[tuple[int, int | None, str]]:
    """Return every published slab whose range contains the amount.

    More than one can match: the guide's own slab boundaries overlap at
    Rs 10,000 and again from Rs 50,000 upward. All matches are returned so the
    engine can flag the overlap instead of silently choosing one.
    """
    return [
        (lower, upper, benefit)
        for lower, upper, benefit in REVENUE_SLABS
        if amount >= lower and (upper is None or amount <= upper)
    ]


def lowest_revenue_slab() -> tuple[int, int | None, str]:
    """The published slab with the smallest floor: where Revenue Generation starts."""
    return min(REVENUE_SLABS, key=lambda slab: slab[0])


def _revenue_deadline_flag(achievement: Achievement) -> Flag:
    """Build the 15-day proof deadline note from the last teaching day."""
    assert achievement.last_teaching_day is not None
    deadline = achievement.last_teaching_day - timedelta(
        days=REVENUE_PROOF_DAYS_BEFORE_LAST_TEACHING_DAY
    )
    reference = achievement.claim_date or date.today()
    days_left = (deadline - reference).days
    if days_left >= 0:
        message = (
            f"Proof of revenue is due by {deadline.isoformat()} "
            f"({REVENUE_PROOF_DAYS_BEFORE_LAST_TEACHING_DAY} days before the last teaching "
            f"day). {days_left} day(s) remain as of {reference.isoformat()}."
        )
    else:
        message = (
            f"The proof deadline of {deadline.isoformat()} has passed as of "
            f"{reference.isoformat()}. Confirm the position with the committee."
        )
    return Flag(
        kind=FlagKind.DEADLINE,
        code="REVENUE_PROOF_DEADLINE",
        message=message,
        source=f"{GUIDE}, Revenue Generation",
    )


def rule_revenue_generation(profile: StudentProfile, achievement: Achievement) -> RuleOutput:
    """Revenue Generation: attendance floor, non-family income, ETE, slab benefits."""
    requirements = [
        cgpa_requirement(profile, Category.REVENUE_GENERATION),
        attendance_requirement(
            profile.attendance_excluding_bonus_and_duty_leave,
            ATTENDANCE_FLOOR_EXCL_BONUS_AND_DL,
            "excluding bonus and duty leave",
        ),
        flag_requirement(
            "INCOME_NOT_FAMILY_BUSINESS",
            "Revenue is not income from a family business",
            achievement.is_family_business_income,
            met_when=False,
            met_detail="Declared as revenue generated outside a family business.",
            unmet_detail=(
                "Family business income is excluded from this category. Revenue earned "
                "independently of a family business is countable."
            ),
            field_label="Family business declaration",
        ),
        flag_requirement(
            "END_TERM_EXAM_APPEARED",
            "End-term examination appeared for",
            achievement.end_term_exam_appeared,
            met_when=True,
            met_detail="End-term examination recorded as appeared for.",
            unmet_detail=(
                "The end-term examination is mandatory for this category. Appearing for it "
                "satisfies this criterion."
            ),
            field_label="End-term examination status",
        ),
    ]

    benefits: list[str] = []
    advisories: list[str] = []
    flags: list[Flag] = []

    amount = achievement.revenue_amount_inr
    # REVENUE_SLABS is printed largest first, so the lowest slab is the one with the
    # smallest floor, not the first row - reading row 0 quoted Rs 1,25,001 as the
    # point where Revenue Generation starts.
    lowest_slab_floor, _, lowest_slab_benefit = lowest_revenue_slab()

    if amount is None:
        requirements.append(
            _unknown(
                "REVENUE_SLAB",
                "Revenue amount determines the benefit slab",
                "Revenue amount",
                threshold=f"Rs {lowest_slab_floor:,}",
            )
        )
    else:
        matches = revenue_slabs_for(amount)
        if not matches:
            requirements.append(
                Requirement(
                    code="REVENUE_SLAB",
                    description="Revenue reaches the lowest published slab",
                    status=RequirementStatus.UNMET,
                    detail=(
                        f"Rs {amount:,.0f} is below the lowest published slab, which starts at "
                        f"Rs {lowest_slab_floor:,}. Reaching Rs {lowest_slab_floor:,} qualifies "
                        f"for {lowest_slab_benefit}."
                    ),
                    threshold=f"Rs {lowest_slab_floor:,}",
                    observed=f"Rs {amount:,.0f}",
                    gap=short_by(lowest_slab_floor - amount, "Rs {:,.0f}"),
                )
            )
        else:
            requirements.append(
                Requirement(
                    code="REVENUE_SLAB",
                    description="Revenue reaches a published slab",
                    status=RequirementStatus.MET,
                    detail=f"Rs {amount:,.0f} falls in {len(matches)} published slab(s).",
                    threshold=f"Rs {lowest_slab_floor:,}",
                    observed=f"Rs {amount:,.0f}",
                    gap=f"{len(matches)} slab(s)",
                )
            )
            benefits.extend(benefit for _, _, benefit in matches)
            # The attendance-relaxation conflict that used to fire on every revenue
            # evaluation is resolved: the manual and the cheat sheet agree on the
            # 10 / 15 / 20% ladder. What remains open is which slab governs when
            # several match, and whether the benefits stack at all - so those two
            # flags fire only when more than one slab actually matched, rather than
            # on every amount (criteria.md §12, items 2 to 4).
            if len(matches) > 1:
                flags.append(REVENUE_SLAB_OVERLAP)
                flags.append(REVENUE_BENEFITS_MAY_NOT_STACK)
            # The Grade Upgradation slab defers to the Grade Upgradation sheet, whose
            # CGPA floor the revenue rules say does not apply (criteria.md §12 item 9).
            grade_up_floor = MIN_CGPA[Category.GRADE_UPGRADATION]
            if (
                any(lower == REVENUE_GRADE_UPGRADATION_MIN_INR for lower, _, _ in matches)
                and profile.cgpa is not None
                and profile.cgpa < grade_up_floor
            ):
                flags.append(REVENUE_GRADE_UP_CGPA_UNSTATED)

    if achievement.last_teaching_day is not None:
        flags.append(_revenue_deadline_flag(achievement))
    else:
        advisories.append(
            f"Proof of revenue is due {REVENUE_PROOF_DAYS_BEFORE_LAST_TEACHING_DAY} days before "
            "the last teaching day. Supply the last teaching day to have the exact date tracked."
        )

    return requirements, benefits, advisories, flags


# --------------------------------------------------------------------------
# Recognition of Prior Learning
# --------------------------------------------------------------------------


def _is_cpe_course(course_code: str) -> bool:
    """True for a CPE course (PES, PEL, PEV, PEA), the ones with a route of their own."""
    return course_code.strip().upper().startswith(RPL_CPE_COURSE_PREFIXES)


def rule_recognition_of_prior_learning(
    profile: StudentProfile, achievement: Achievement
) -> RuleOutput:
    """RPL: CGPA floor, per-term application cap, application window."""
    used = profile.rpl_applications_this_term
    within_cap = used < RPL_MAX_APPLICATIONS_PER_TERM

    requirements = [
        cgpa_requirement(profile, Category.RECOGNITION_OF_PRIOR_LEARNING),
        Requirement(
            code="RPL_APPLICATION_CAP",
            description=f"At most {RPL_MAX_APPLICATIONS_PER_TERM} RPL applications this term",
            status=RequirementStatus.MET if within_cap else RequirementStatus.UNMET,
            detail=(
                f"{used} of {RPL_MAX_APPLICATIONS_PER_TERM} applications used this term."
                if within_cap
                else (
                    f"The cap of {RPL_MAX_APPLICATIONS_PER_TERM} applications for this term is "
                    "already used. The next term opens a fresh allowance."
                )
            ),
            threshold=str(RPL_MAX_APPLICATIONS_PER_TERM),
            observed=str(used),
            gap=f"{RPL_MAX_APPLICATIONS_PER_TERM - used} left" if within_cap else "none left",
        ),
    ]

    flags: list[Flag] = []
    window_description = (
        f"Applied before term start or within {RPL_APPLICATION_WINDOW_WEEKS} weeks of it"
    )
    if achievement.term_start_date is None:
        requirements.append(
            _unknown(
                "RPL_APPLICATION_WINDOW",
                window_description,
                "Term start date",
                threshold=f"{RPL_APPLICATION_WINDOW_WEEKS} weeks",
            )
        )
    else:
        window_close = achievement.term_start_date + timedelta(weeks=RPL_APPLICATION_WINDOW_WEEKS)
        reference = achievement.claim_date or date.today()
        within_window = reference <= window_close
        requirements.append(
            Requirement(
                code="RPL_APPLICATION_WINDOW",
                description=window_description,
                status=RequirementStatus.MET if within_window else RequirementStatus.UNMET,
                detail=(
                    f"The window closes {window_close.isoformat()}; the reference date is "
                    f"{reference.isoformat()}."
                    if within_window
                    else (
                        f"The window closed {window_close.isoformat()} and the reference date "
                        f"is {reference.isoformat()}. The next term reopens it."
                    )
                ),
                threshold=window_close.isoformat(),
                observed=reference.isoformat(),
                gap=(
                    f"{(window_close - reference).days} d left"
                    if within_window
                    else f"{(reference - window_close).days} d past"
                ),
            )
        )
        if within_window:
            flags.append(
                Flag(
                    kind=FlagKind.DEADLINE,
                    code="RPL_WINDOW_CLOSES",
                    message=f"The RPL application window closes on {window_close.isoformat()}.",
                    source=f"{GUIDE}, Recognition of Prior Learning",
                )
            )

    # criteria.md §7, "Additional eligibility for CPE courses": a first-year student
    # with 80% in a relevant subject in Class 10, Class 12 or graduation "may also be
    # considered eligible" for a CPE course - a route the Manual states without a
    # CGPA, which a first-term student does not yet have. The CGPA check above still
    # reports what it found; this says the other route exists, and the eligibility
    # check (gate.py) does not stop the nomination on the CGPA while it does.
    if _is_cpe_course(achievement.claimed_course_code) and profile.year_of_study == 1:
        requirements.append(
            advisory(
                "RPL_CPE_FIRST_YEAR_PATH",
                "First-year route for a CPE course",
                f"A first-year student with {RPL_CPE_MIN_PRIOR_PERCENTAGE:.0f}% or more in a "
                "relevant subject in Class 10, Class 12 or graduation may also be "
                "considered for a CPE course; the Manual states that route without a CGPA.",
            )
        )

    requirements.append(
        advisory(
            "RPL_EXAM_GRADE",
            f"Grade {RPL_REQUIRED_EXAM_GRADE} in the RPL examination",
            (
                "Eligibility to apply is separate from the outcome: the exemption is granted "
                f"only on scoring {RPL_REQUIRED_EXAM_GRADE} in the RPL examination, which is "
                "taken after approval."
            ),
        )
    )

    advisories = [
        f"An exemption is granted in {RPL_MAX_EXEMPTED_COURSES} course only, per application.",
        (
            f"Grade {RPL_REQUIRED_EXAM_GRADE} in the RPL examination is required for the "
            "exemption to take effect."
        ),
    ]
    benefits = ["Exemption in 1 course, subject to the RPL examination"]
    return requirements, benefits, advisories, flags


# --------------------------------------------------------------------------
# Grade Upgradation
# --------------------------------------------------------------------------


def _stated_grade_up_route(achievement: Achievement) -> tuple[GradeUpCategory | None, list[Flag]]:
    """The route the student named, or None with a flag if it is not one we know."""
    stated = achievement.grade_up_route.strip().lower()
    if not stated:
        return None, []
    try:
        return GradeUpCategory(stated), []
    except ValueError:
        return None, [
            Flag(
                code="GRADE_UP_ROUTE_UNRECOGNISED",
                kind=FlagKind.MISSING_INPUT,
                message=(
                    f"{stated!r} is not one of the achievement types the published table "
                    f"grades. The nine it does grade are: "
                    f"{', '.join(item.label for item in GradeUpCategory)}."
                ),
                source=f"{GUIDE} section 8",
            )
        ]


def _described_achievement(
    requirements: list[Requirement], achievement: Achievement
) -> RuleOutput:
    """Grade Upgradation for an achievement the student described in their own words.

    None of the nine routes fits it, so no row of the table says what it earns. That
    is reported as the Committee's decision, never as a refusal (design rules §2,
    rule 7): the table is silent, not negative.
    """
    described = clean_typed(achievement.grade_up_level)
    return (
        requirements,
        ["Grade upgradation in a mapped course"],
        [
            f'Described by the student: "{described}".'
            if described
            else "The achievement has not been described yet.",
            "It is none of the nine achievements the published table grades, so no "
            "row says what it earns. The Committee decides.",
        ],
        [ACHIEVEMENT_NOT_IN_TABLE],
    )


def rule_grade_upgradation(profile: StudentProfile, achievement: Achievement) -> RuleOutput:
    """Grade Upgradation: CGPA floor, mark-sheet timing, and the published benefit cell.

    The category is nine different schemes sharing one name. Which one applies, and
    the level within it, decide the whole benefit - so where the student names the
    route this returns the printed row rather than a generic sentence. The matrix
    that does the lookup was transcribed and tested long before anything called it.
    """
    requirements = [
        cgpa_requirement(profile, Category.GRADE_UPGRADATION),
        flag_requirement(
            "CLAIM_BEFORE_MARKSHEET",
            "Claim raised before the final mark sheet is issued",
            achievement.final_marksheet_issued,
            met_when=False,
            met_detail="The final mark sheet has not been issued, so the claim window is open.",
            unmet_detail=(
                "The claim must be raised before the final mark sheet is issued. For a term "
                "whose mark sheet has issued the window has closed; a current-term claim "
                "remains available."
            ),
            field_label="Final mark sheet status",
        ),
    ]

    if achievement.grade_up_route.strip().lower() == OTHER_ROUTE:
        return _described_achievement(requirements, achievement)

    route, flags = _stated_grade_up_route(achievement)

    if route is None:
        # The advisory used to name publications and patents only, which read as
        # though those were the routes. They are two of nine, and not the common
        # two: an industry certification carrying an examination, revenue already
        # earned, and a top-three finish in a technical competition all reach the
        # same benefit.
        return (
            requirements,
            ["Grade upgradation in a mapped course"],
            [
                "The published table grades nine different achievements, each on its own "
                "scale: " + ", ".join(item.label for item in GradeUpCategory) + ".",
                "Naming which one this is, and its level, returns the exact benefit the "
                "table prints instead of this general answer.",
            ],
            flags,
        )

    row, row_flags = grade_up_benefit(route, achievement.grade_up_level)
    flags.extend(row_flags)

    if row is None:
        levels = ", ".join(item.level for item in grade_up_rows(route))
        if LEVEL_NOT_IN_TABLE in row_flags:
            advisory = (
                f'Level typed in by the student: "{clean_typed(achievement.grade_up_level)}". '
                f"The published table has no row for {route.label} at that level, so "
                f"the Committee decides what it earns. The levels it prints are: {levels}."
            )
        else:
            advisory = (
                f"No row of the published table covers {route.label} at "
                f"{achievement.grade_up_level.strip() or 'an unstated level'}. "
                f"The levels it grades are: {levels or 'none - this route is not tabled'}."
            )
        return requirements, ["Grade upgradation in a mapped course"], [advisory], flags

    advisories = [f"Published row: {route.label} - {row.level}."]
    if row.course_note:
        advisories.append(row.course_note)
    return requirements, [row.benefit], advisories, flags


# --------------------------------------------------------------------------
# Projects
# --------------------------------------------------------------------------


def rule_projects(profile: StudentProfile, achievement: Achievement) -> RuleOutput:
    """Projects: CGPA floor, plus an attendance floor only when duty leave is sought."""
    requirements = [
        cgpa_requirement(profile, Category.PROJECTS),
        _duty_leave_attendance_requirement(profile, achievement),
    ]
    benefits = [
        f"Course equivalence in up to {PROJECTS_MAX_COURSE_EQUIVALENCE} courses",
        f"CA equivalence in up to {PROJECTS_MAX_CA_EQUIVALENCE} courses",
        "10% attendance relaxation or 30 hours of Duty Leave",
    ]
    # Until 26 September 2026 these said a position and a host tier (I / II / III)
    # decide the benefit. Both came from the Grade Upgradation hackathon table; the
    # Manual's Projects section has neither (docs/criteria.md §5).
    advisories = [
        "The Standing Committee may recommend one or more benefits, based on the "
        "nature, scope, outcomes and impact of the project.",
        "A project that takes class hours needs the Standing Committee's permission "
        "beforehand for Duty Leave.",
    ]
    return requirements, benefits, advisories, []


# --------------------------------------------------------------------------
# Internship Beyond Curriculum
# --------------------------------------------------------------------------


def rule_internship_beyond_curriculum(
    profile: StudentProfile, achievement: Achievement
) -> RuleOutput:
    """Internship: CGPA floor with a discretionary exception, stipend-linked benefits."""
    cgpa_check = cgpa_requirement(profile, Category.INTERNSHIP_BEYOND_CURRICULUM)
    requirements = [cgpa_check, _duty_leave_attendance_requirement(profile, achievement)]

    benefits = ["Course or CA equivalence in a mapped course"]
    advisories = ["The benefit depends on stipend, duration and organisation tier together."]
    flags: list[Flag] = []

    if cgpa_check.status is RequirementStatus.UNMET:
        advisories.append(
            "The guide allows an exception to the CGPA requirement for an internship of "
            "outstanding quality. That decision rests with the committee, so the nomination "
            "remains worth preparing with the strongest evidence available."
        )
        flags.append(
            Flag(
                kind=FlagKind.POLICY_CAVEAT,
                code="INTERNSHIP_CGPA_EXCEPTION",
                message=(
                    "CGPA is below the published floor, but the guide provides for a "
                    "discretionary exception where internship quality is outstanding. Route to "
                    "the committee rather than closing the case."
                ),
                source=f"{GUIDE}, Internship Beyond Curriculum",
            )
        )

    stipend = achievement.stipend_amount_inr
    if stipend is None:
        advisories.append(
            "Supply the stipend amount to determine whether a full course waiver is in scope."
        )
    elif stipend > INTERNSHIP_COMPLETE_WAIVER_STIPEND_INR:
        waiver_floor = f"Rs {INTERNSHIP_COMPLETE_WAIVER_STIPEND_INR:,}"
        benefits.append(f"Possible full course waiver (stipend above {waiver_floor})")
    else:
        advisories.append(
            f"A stipend above Rs {INTERNSHIP_COMPLETE_WAIVER_STIPEND_INR:,} may support a "
            f"full course waiver; the recorded stipend is Rs {stipend:,.0f}."
        )

    return requirements, benefits, advisories, flags


# --------------------------------------------------------------------------
# NPTEL / Proctored MOOC
# --------------------------------------------------------------------------


def rule_nptel_mooc(profile: StudentProfile, achievement: Achievement) -> RuleOutput:
    """NPTEL/MOOC: the CGPA floor applies to full equivalence only."""
    threshold = MIN_CGPA[Category.NPTEL_MOOC]
    condition = "full course equivalence is sought"
    advisories: list[str] = []

    if achievement.seeks_full_course_equivalence:
        cgpa_check = cgpa_requirement(profile, Category.NPTEL_MOOC, applies_when=condition)
        benefits = ["Full course equivalence in a mapped course"]
        if cgpa_check.status is RequirementStatus.UNMET:
            advisories.append(
                "Partial equivalence carries no CGPA requirement and remains available on the "
                "same certificate."
            )
    else:
        cgpa_check = Requirement(
            code="CGPA_MIN",
            description=f"CGPA of at least {threshold:.1f}",
            status=RequirementStatus.NOT_APPLICABLE,
            detail=(
                f"The {threshold:.1f} CGPA floor applies to full course equivalence only. "
                "Partial equivalence has no CGPA bar."
            ),
            applies_when=condition,
            threshold=f"{threshold:.2f}",
            observed=f"{profile.cgpa:.2f}" if profile.cgpa is not None else COLUMN_ABSENT,
            gap=GAP_NOT_APPLICABLE,
        )
        benefits = ["Partial (CA) equivalence in a mapped course"]
        advisories.append(f"Full course equivalence additionally requires CGPA {threshold:.1f}.")

    requirements = [
        cgpa_check,
        advisory(
            "MOOC_VERIFICATION",
            "Certificate carries a verifiable identifier",
            "NPTEL and proctored MOOC certificates carry a verification ID that can be checked "
            "against the issuing platform.",
        ),
    ]
    return requirements, benefits, advisories, []


# --------------------------------------------------------------------------
# Semester Abroad
# --------------------------------------------------------------------------
# Semester Abroad - removed on 26 August 2026
#
# This module previously encoded CGPA, backlog and passport-validity criteria for
# Semester Abroad. Neither the EDU Revolution Manual nor the Criteria Cheat Sheet
# mentions the category at all, so those rules had no published source - they came
# from the older placeholder set. Asserting them would be inventing a rule, which
# design rules §13 forbids in as many words.
#
# The category is still on the nomination portal, so it is not dropped: the engine
# reports that no criteria exist for it and names what has been requested. If a
# Semester Abroad policy is supplied, the rule comes back here.
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------


def rule_attendance_benefit(profile: StudentProfile, achievement: Achievement) -> RuleOutput:
    """10% Attendance Benefit: CGPA, attendance floor, senior-year and conduct bars."""
    requirements = [
        cgpa_requirement(profile, Category.ATTENDANCE_BENEFIT_10_PERCENT),
        attendance_requirement(
            profile.attendance_excluding_bonus,
            ATTENDANCE_FLOOR_EXCL_BONUS,
            "excluding bonus",
        ),
    ]

    senior = _is_pre_final_or_final_year(profile)
    opens_at_year = attendance_benefit_opens_at_year(profile.programme_duration_years)
    if senior is None:
        requirements.append(
            _unknown(
                "SENIOR_YEAR_ONLY",
                "Pre-final or final year of study",
                "Year of study",
                threshold=f"yr {opens_at_year}+",
            )
        )
    else:
        requirements.append(
            Requirement(
                code="SENIOR_YEAR_ONLY",
                description="Pre-final or final year of study",
                status=RequirementStatus.MET if senior else RequirementStatus.UNMET,
                detail=(
                    f"Year {profile.year_of_study} of {profile.programme_duration_years}."
                    if senior
                    else (
                        f"Year {profile.year_of_study} of {profile.programme_duration_years}. "
                        f"This benefit opens from year {opens_at_year}."
                    )
                ),
                threshold=f"yr {opens_at_year}+",
                observed=f"yr {profile.year_of_study}",
                gap=(
                    GAP_SATISFIED
                    if senior
                    else short_by(opens_at_year - profile.year_of_study, "{:.0f} yr")
                ),
            )
        )

    requirements.append(
        flag_requirement(
            "NO_INDISCIPLINE",
            "No indiscipline record",
            profile.has_indiscipline_record,
            met_when=False,
            met_detail="No indiscipline record on file.",
            unmet_detail=(
                "An indiscipline record on file bars this benefit. Other categories are "
                "unaffected by it."
            ),
            field_label="Indiscipline record",
        )
    )

    advisories = [
        f"The relaxation is 'up to' {ATTENDANCE_BENEFIT_MAX_PERCENT:.0f}%. It is not automatic "
        "and the granted figure is decided by the committee.",
        "The course in which the relaxation is applied is decided by the institution, not "
        "chosen by the student.",
    ]
    benefits = [f"Attendance relaxation of up to {ATTENDANCE_BENEFIT_MAX_PERCENT:.0f}%"]
    return requirements, benefits, advisories, []


# --------------------------------------------------------------------------
# Duty Leave
# --------------------------------------------------------------------------


def rule_duty_leave(profile: StudentProfile, achievement: Achievement) -> RuleOutput:
    """Duty Leave: attendance floor, conduct bar, first-year bar and day cap for exams."""
    condition = "the duty leave is for a competitive examination"
    requirements = [
        cgpa_requirement(profile, Category.DUTY_LEAVE),
        attendance_requirement(
            profile.attendance_excluding_bonus_and_duty_leave,
            ATTENDANCE_FLOOR_EXCL_BONUS_AND_DL,
            "excluding bonus and duty leave",
        ),
        # criteria.md §11, eligibility item 2. Missing until 26 September 2026, when
        # the eligibility check began stopping nominations and every published bar
        # had to be one it reads.
        flag_requirement(
            "NO_INDISCIPLINE",
            "No indiscipline record",
            profile.has_indiscipline_record,
            met_when=False,
            met_detail="No indiscipline record on file.",
            unmet_detail=(
                "An indiscipline record on file bars Duty Leave. Other categories are "
                "unaffected by it."
            ),
            field_label="Indiscipline record",
        ),
    ]

    # The Manual's table puts "not for first-year students" on the competitive-exam
    # row alone. National and international events and LPU NEST recruitment carry no
    # such condition, so a first-year student attending one is not barred by it.
    first_year_description = "Not a first-year student"
    first_year_threshold = f"yr {DUTY_LEAVE_MIN_YEAR_OF_STUDY}+"
    if not achievement.is_competitive_exam:
        requirements.append(
            Requirement(
                code="NOT_FIRST_YEAR",
                description=first_year_description,
                status=RequirementStatus.NOT_APPLICABLE,
                detail=f"Applies only when {condition}.",
                applies_when=condition,
                threshold=first_year_threshold,
                observed=(
                    f"yr {profile.year_of_study}"
                    if profile.year_of_study is not None
                    else COLUMN_ABSENT
                ),
                gap=GAP_NOT_APPLICABLE,
            )
        )
    elif profile.year_of_study is None:
        requirements.append(
            _unknown(
                "NOT_FIRST_YEAR",
                first_year_description,
                "Year of study",
                applies_when=condition,
                threshold=first_year_threshold,
            )
        )
    else:
        satisfied = profile.year_of_study >= DUTY_LEAVE_MIN_YEAR_OF_STUDY
        requirements.append(
            Requirement(
                code="NOT_FIRST_YEAR",
                description=first_year_description,
                status=RequirementStatus.MET if satisfied else RequirementStatus.UNMET,
                detail=(
                    f"Year {profile.year_of_study}."
                    if satisfied
                    else (
                        "Duty leave for a competitive examination opens from the second "
                        "year of study. It becomes available next academic year."
                    )
                ),
                applies_when=condition,
                threshold=first_year_threshold,
                observed=f"yr {profile.year_of_study}",
                gap=(
                    GAP_SATISFIED
                    if satisfied
                    else short_by(
                        DUTY_LEAVE_MIN_YEAR_OF_STUDY - profile.year_of_study, "{:.0f} yr"
                    )
                ),
            )
        )

    cap_description = (
        f"At most {DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM:.0f} days for a competitive examination"
    )
    advisories: list[str] = []
    days = achievement.duty_leave_days_requested

    if not achievement.is_competitive_exam:
        requirements.append(
            Requirement(
                code="COMPETITIVE_EXAM_DAY_CAP",
                description=cap_description,
                status=RequirementStatus.NOT_APPLICABLE,
                detail=f"Applies only when {condition}.",
                applies_when=condition,
                threshold=f"{DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM:.0f} d",
                observed=COLUMN_ABSENT,
                gap=GAP_NOT_APPLICABLE,
            )
        )
    elif days is None:
        requirements.append(
            _unknown(
                "COMPETITIVE_EXAM_DAY_CAP",
                cap_description,
                "Days of duty leave requested",
                applies_when=condition,
            )
        )
    else:
        satisfied = days <= DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM
        requirements.append(
            Requirement(
                code="COMPETITIVE_EXAM_DAY_CAP",
                description=cap_description,
                status=RequirementStatus.MET if satisfied else RequirementStatus.UNMET,
                detail=(
                    f"{days:.0f} day(s) requested."
                    if satisfied
                    else (
                        f"{days:.0f} days requested against a cap of "
                        f"{DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM:.0f} for competitive "
                        f"examinations. A request of "
                        f"{DUTY_LEAVE_MAX_DAYS_COMPETITIVE_EXAM:.0f} days or fewer is within "
                        "the cap."
                    )
                ),
                applies_when=condition,
            )
        )

    advisories.append(
        "Duty leave carries the longest document checklist of any category: admit card, travel "
        "proof, parent consent, undertaking, geo-tagged photographs and ID card."
    )
    return requirements, ["Duty leave for the recorded dates"], advisories, []


# --------------------------------------------------------------------------
# Community Service
# --------------------------------------------------------------------------


def _organisation_requirement(achievement: Achievement) -> Requirement:
    """The organisation must be 80G-eligible or approved by the University (§9, item 1).

    A "no" to 80G is not a gap: the Manual accepts "other organizations approved by
    the University", which only the committee can confirm. Until 26 September 2026
    a "no" was reported as unmet with the words "must be 80G-registered".
    """
    # "Recognised" rather than the Manual's "approved": no text this engine emits
    # uses an approval word (design rules §2, rule 1; TestHardRules).
    description = "Organisation is 80G-registered or recognised by the University"
    registered = achievement.organization_has_80g_registration
    if registered is None:
        return _unknown(
            "ORG_80G_REGISTERED", description, "80G registration status", threshold="yes"
        )
    if registered:
        return Requirement(
            code="ORG_80G_REGISTERED",
            description=description,
            status=RequirementStatus.MET,
            detail="80G registration recorded for the organisation.",
            threshold="yes",
            observed="80G",
            gap=GAP_SATISFIED,
        )
    return Requirement(
        code="ORG_80G_REGISTERED",
        description=description,
        status=RequirementStatus.ADVISORY,
        detail=(
            "Not 80G-registered. The organisation counts if the University recognises "
            "it, which the committee confirms."
        ),
        threshold="yes",
        observed="not 80G",
        gap=GAP_NOTE,
    )


def rule_community_service(profile: StudentProfile, achievement: Achievement) -> RuleOutput:
    """Community Service: hours threshold, 80G registration, geo-tagged evidence."""
    requirements = [cgpa_requirement(profile, Category.COMMUNITY_SERVICE)]

    hours_description = f"At least {COMMUNITY_SERVICE_MIN_HOURS:.0f} hours of service"
    hours = achievement.community_service_hours
    if hours is None:
        requirements.append(_unknown(
                "MIN_SERVICE_HOURS",
                hours_description,
                "Service hours",
                threshold=f"{COMMUNITY_SERVICE_MIN_HOURS:.0f} h",
            ))
    else:
        satisfied = hours >= COMMUNITY_SERVICE_MIN_HOURS
        requirements.append(
            Requirement(
                code="MIN_SERVICE_HOURS",
                description=hours_description,
                status=RequirementStatus.MET if satisfied else RequirementStatus.UNMET,
                detail=(
                    f"{hours:.0f} hours recorded."
                    if satisfied
                    else (
                        f"{hours:.0f} hours recorded; {COMMUNITY_SERVICE_MIN_HOURS:.0f} are "
                        f"required. A further {COMMUNITY_SERVICE_MIN_HOURS - hours:.0f} hours "
                        "satisfies this criterion."
                    )
                ),
                threshold=f"{COMMUNITY_SERVICE_MIN_HOURS:.0f} h",
                observed=f"{hours:.0f} h",
                gap=(
                    clear_by(hours - COMMUNITY_SERVICE_MIN_HOURS, "{:.0f} h")
                    if satisfied
                    else short_by(COMMUNITY_SERVICE_MIN_HOURS - hours, "{:.0f} h")
                ),
            )
        )

    requirements.append(_organisation_requirement(achievement))
    requirements.append(
        flag_requirement(
            "GEOTAGGED_EVIDENCE",
            "Geo-tagged photographic evidence supplied",
            achievement.has_geotagged_evidence,
            met_when=True,
            met_detail="Geo-tagged evidence recorded.",
            unmet_detail=(
                "Geo-tagged photographs of the service activity are required. Photographs taken "
                "with location services enabled satisfy this."
            ),
            field_label="Geo-tagged evidence",
        )
    )

    advisories = ["Community service maps to the Community Development Project course."]
    benefits = ["Credit towards the Community Development Project course"]
    return requirements, benefits, advisories, []


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

RULES = {
    Category.REVENUE_GENERATION: rule_revenue_generation,
    Category.RECOGNITION_OF_PRIOR_LEARNING: rule_recognition_of_prior_learning,
    Category.GRADE_UPGRADATION: rule_grade_upgradation,
    Category.PROJECTS: rule_projects,
    Category.INTERNSHIP_BEYOND_CURRICULUM: rule_internship_beyond_curriculum,
    Category.NPTEL_MOOC: rule_nptel_mooc,
    Category.ATTENDANCE_BENEFIT_10_PERCENT: rule_attendance_benefit,
    Category.DUTY_LEAVE: rule_duty_leave,
    Category.COMMUNITY_SERVICE: rule_community_service,
}
