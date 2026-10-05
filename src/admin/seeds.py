"""What the catalogue holds before anybody edits it.

The panel should open with the scheme already in it. A blank admin screen makes
the internal team retype what the Manual already says, and retyping is where
transcription errors come from.

Two rules govern everything in this file.

**Nothing is invented.** Every entry is a transcription from `docs/criteria.md`
and names its section in `source_reference`, so a row on screen can be checked
against the page it came from. Where the project already encodes a table -
the revenue slabs, the community-service split, the seven academic benefits -
the seed is *derived from those constants* rather than retyped, so the catalogue
and the rule engine cannot drift apart. Editing `constants.py` changes what a
fresh database seeds with; editing a seeded row afterwards is the team's decision
and is audited.

**The three undocumented categories seed nothing.** Social Media Presence,
Co-curricular / Extra-curricular and Earn Extra Credits appear on the portal with
no published criteria (docs/data_gaps.md §2). Inventing a placeholder benefit for
them would be exactly the invention design rules §13 forbids, and it would hide the
gap this project exists to surface. They come up empty, and the panel says why.
"""

from __future__ import annotations

from typing import Any

from src.eligibility import constants, matrices
from src.schemas import Category


def _revenue_entries() -> list[dict[str, Any]]:
    """One benefit per published revenue slab, read from the encoded table.

    Derived rather than retyped: `REVENUE_SLABS` is the transcription the rule
    engine actually uses, so a catalogue built from it cannot describe a slab the
    engine does not apply.
    """
    entries: list[dict[str, Any]] = []
    for lower, upper, benefit in constants.REVENUE_SLABS:
        band = (
            f"Rs {lower:,} and above" if upper is None else f"Rs {lower:,} to Rs {upper:,}"
        )
        entries.append(
            {
                "title": benefit,
                "description": f"Revenue generated: {band}.",
                "criteria_summary": (
                    f"{band}. Proof of revenue must reach the committee at least "
                    f"{constants.REVENUE_PROOF_DAYS_BEFORE_LAST_TEACHING_DAY} days before "
                    f"the last teaching day."
                ),
                "source_reference": "criteria.md §3 (Manual p.7-8, revenue slab table)",
            }
        )
    return entries


_GRADE_UP_GROUP_TITLES: dict[str, str] = {
    "patent": "Patent",
    "research_publication": "Research publication (Scopus-indexed)",
    "copyright_design": "Copyright or design registration",
    "hackathon": "Hackathon placing",
    "certification": "Certification, completed",
    "proctored_certification": "Proctored certification",
    "recruitment_exam": "Qualified national recruitment exam",
    "full_term_internship": "Full-term paid internship or placement",
    "industry_assessment": "Industry grade assessment",
}


def _grade_upgradation_entries() -> list[dict[str, Any]]:
    """One catalogue entry per achievement route in the published matrix.

    Derived from ``GRADE_UPGRADATION_MATRIX`` for the same reason
    ``_revenue_entries`` is derived from ``REVENUE_SLABS``: that tuple is the
    transcription the rule engine applies, so a catalogue built from it cannot
    offer a route the engine does not honour, and cannot fall out of date behind
    it either.

    Grouped by route rather than emitted per row. The matrix has 22 rows and nine
    routes; 22 catalogue cards would list "1 grade upgradation, up to A" seven
    times over and bury the distinction that matters, which is *what you did*.
    The levels within a route stay visible in ``description``, one line each.

    This replaces a single hand-written entry that squashed all 22 rows into one
    card reading "a 22-row matrix over patents, publications ...". That card was
    accurate and told a student nothing they could act on.
    """
    grouped: dict[str, list[Any]] = {}
    for row in matrices.GRADE_UPGRADATION_MATRIX:
        grouped.setdefault(row.category.value, []).append(row)

    entries: list[dict[str, Any]] = []
    for route, rows in grouped.items():
        levels = "; ".join(f"{row.level} - {row.benefit}" for row in rows)
        entries.append(
            {
                "title": _GRADE_UP_GROUP_TITLES.get(route, route.replace("_", " ").title()),
                "description": levels,
                "criteria_summary": (
                    f"CGPA {constants.MIN_CGPA[Category.GRADE_UPGRADATION]} or above. Claimed "
                    "before programme completion and before the final mark sheet is "
                    "issued; grades are updated at end of semester only. "
                    + (
                        "Only 1st, 2nd or 3rd position qualifies - participation alone "
                        "earns no benefit. Tier-I: IITs, IISc, AIIMS, IISERs, DRDO, "
                        "CSIR, DBT, ISRO and similar. Tier-II: central and state "
                        "universities, NITs, top private universities by NIRF and NAAC. "
                        "Tier-III: recognised colleges outside Tier I and II."
                        if route == "hackathon"
                        else ""
                    )
                ).strip(),
                "source_reference": "criteria.md §8 (Manual grade upgradation matrix)",
            }
        )
    return entries


PUBLISHED_SEEDS: dict[Category, list[dict[str, Any]]] = {
    Category.REVENUE_GENERATION: _revenue_entries(),
    Category.NPTEL_MOOC: [
        {
            "title": "Complete course equivalence",
            "description": "One core or non-core course, exempted in full.",
            "criteria_summary": (
                "CGPA 7.0 or above at the time of application. University-recognised "
                "platform. Undertaking form and examination registration proof. Course "
                "content and learning outcomes must be relevant to the mapped course."
            ),
            "source_reference": "criteria.md §4",
        },
        {
            "title": "Partial equivalence (CA / MTE / ETE / ETP)",
            "description": "Up to 40% of course courses, per UGC.",
            "criteria_summary": (
                "No CGPA requirement. University-recognised platform, proof of "
                "registration and completion. Benefit granted only after verification."
            ),
            "source_reference": "criteria.md §4",
        },
    ],
    Category.PROJECTS: [
        {
            "title": "Course equivalence",
            "description": "Maximum 2 courses. Evaluated by an ETP neutral panel.",
            "criteria_summary": (
                f"CGPA {constants.MIN_CGPA[Category.PROJECTS]} or above. "
                f"Benefits granted only in the mapped course."
            ),
            "source_reference": "criteria.md §5",
        },
        {
            "title": "1 or 2 CA equivalence",
            "description": "Maximum 3 courses. Evaluated by viva voce with course faculty.",
            "criteria_summary": "CGPA 6.0 or above. Benefits granted only in the mapped course.",
            "source_reference": "criteria.md §5",
        },
        {
            "title": "10% attendance relaxation or 30 hours Duty Leave",
            "description": "One or the other, not both.",
            "criteria_summary": (
                "Duty Leave requires at least 65% attendance excluding bonus attendance "
                "and Duty Leave. A project running during scheduled class hours needs "
                "prior Standing Committee approval to attract Duty Leave."
            ),
            "source_reference": "criteria.md §5",
        },
    ],
    Category.INTERNSHIP_BEYOND_CURRICULUM: [
        {
            "title": "Course equivalence and grade upgradation, by stipend and duration",
            # The 24-row table itself is src/eligibility/matrices.py, which cites the
            # row it read; the words below are what students and staff see.
            "description": (
                "A table of stipend, internship length and kind of organisation decides "
                "the benefit. The exact row is shown with each claim."
            ),
            "criteria_summary": (
                "The benefit depends on the stipend, how long the internship ran and "
                "the kind of organisation. A bigger stipend does not always mean more - "
                "a State agency can give more grades on fewer credits than a Premier "
                "institute - so each case is read straight from the table."
            ),
            "source_reference": "criteria.md §6 (Manual internship benefit matrix)",
        },
    ],
    Category.RECOGNITION_OF_PRIOR_LEARNING: [
        {
            "title": "Course exemption through recognition of prior learning",
            "description": "Exemption in one course per term.",
            "criteria_summary": (
                "Active student, CGPA 5.0 or above. Relevant verifiable evidence; where "
                "applicable the certificate must show at least 12 hours of learning. "
                "Applied before the term begins or within two weeks of the start of "
                "classes. Maximum two applications per term, exemption in one course only."
            ),
            "source_reference": "criteria.md §7",
        },
        {
            "title": "CPE course exemption (PES, PEL, PEV, PEA)",
            "description": "The additional path for CPE courses.",
            "criteria_summary": (
                "Either a first-year student with 80% or above in a relevant subject at "
                "Class 10, Class 12 or Graduation; or CGPA 6.5 or above with an average "
                "grade of B+ or above in the courses mapped to the applied CPE course."
            ),
            "source_reference": "criteria.md §7",
        },
    ],
    Category.GRADE_UPGRADATION: _grade_upgradation_entries(),
    Category.COMMUNITY_SERVICE: [
        {
            "title": constants.COMMUNITY_SERVICE_FIRST_YEAR_BENEFIT,
            "description": "First-year undergraduate students. Maximum 1 course.",
            "criteria_summary": (
                f"At least {constants.COMMUNITY_SERVICE_MIN_HOURS:g} hours within the "
                f"term, with an organisation registered under section 80G of the Income "
                f"Tax Act or otherwise university-approved. The service must be distinct "
                f"from any credited CDP course work. Evaluation for course equivalence "
                f"is by ETP viva as recommended by the Committee."
            ),
            "source_reference": "criteria.md §9",
        },
        {
            "title": constants.COMMUNITY_SERVICE_OTHER_YEARS_BENEFIT,
            "description": "All years other than first-year UG. Maximum 1 course.",
            "criteria_summary": (
                f"At least {constants.COMMUNITY_SERVICE_MIN_HOURS:g} hours within the "
                f"term, with an 80G-registered or university-approved organisation, "
                f"distinct from credited CDP work."
            ),
            "source_reference": "criteria.md §9",
        },
    ],
    Category.ATTENDANCE_BENEFIT_10_PERCENT: [
        {
            "title": "Up to 10% attendance relaxation",
            "description": (
                "'Up to' 10%, not automatically 10%. The percentage granted is the "
                "committee's to decide."
            ),
            "criteria_summary": (
                f"CGPA {constants.MIN_CGPA[Category.ATTENDANCE_BENEFIT_10_PERCENT]} or "
                f"above by the end of the term. Pre-final or final year of a programme of "
                f"at least "
                f"{constants.ATTENDANCE_BENEFIT_PRE_FINAL_MIN_PROGRAMME_YEARS} years. "
                f"Attendance floor of "
                f"{constants.ATTENDANCE_FLOOR_ATTENDANCE_BENEFIT:g}% excluding bonus "
                f"attendance. Does not apply to "
                f"{constants.ATTENDANCE_BENEFIT_EXCLUDED_CLASSES}."
            ),
            "source_reference": "criteria.md §10",
        },
    ],
    Category.DUTY_LEAVE: [
        {
            "title": "Duty Leave for recruitment or competitive examinations",
            "description": "Exam days plus travel days, with valid travel proof. Maximum 3 days.",
            "criteria_summary": (
                "Not available to first-year students. The examination must be relevant "
                "to the programme. At least 60% attendance excluding bonus attendance and "
                "Duty Leave, and no record of indiscipline. Granted only on Standing "
                "Committee approval - applying does not guarantee it."
            ),
            "source_reference": "criteria.md §11",
        },
        {
            "title": "Duty Leave for national or international events",
            "description": "Granted per approval; no fixed day count is published.",
            "criteria_summary": (
                "The host must be NIRF-ranked or a Prime Enterprise / leading corporate. "
                "The student must attend in formal attire with a University ID card. At "
                "least 60% attendance excluding bonus attendance and Duty Leave."
            ),
            "source_reference": "criteria.md §11",
        },
        {
            "title": "Duty Leave for LPU NEST recruitment",
            "description": "Examination day and interview day.",
            "criteria_summary": (
                "At least 60% attendance excluding bonus attendance and Duty Leave, and "
                "no record of indiscipline."
            ),
            "source_reference": "criteria.md §11",
        },
    ],
}

# Categories that seed nothing, and the reason shown in their place. Kept here
# rather than in the frontend so the API and the screen give the same answer, and
# so adding a criteria sheet later is one edit.
UNSEEDED_REASONS: dict[Category, str] = {
    Category.PENDING_SOCIAL_MEDIA_PRESENCE: (
        "No criteria published. This category appears on the nomination portal, but "
        "neither the Manual nor the Criteria Cheat Sheet states what qualifies "
        "(docs/data_gaps.md §2). Nothing is seeded rather than guessed."
    ),
    Category.PENDING_CO_CURRICULAR: (
        "No criteria published. Appears on the portal with no criteria sheet supplied "
        "(docs/data_gaps.md §2)."
    ),
    Category.PENDING_EARN_EXTRA_CREDITS: (
        "No criteria published. Appears on the portal with no criteria sheet supplied "
        "(docs/data_gaps.md §2)."
    ),
    Category.SEMESTER_ABROAD: (
        "Withdrawn from the rule engine on 26 August 2026. Semester Abroad appears on "
        "the portal but in neither supplied document, and whether it belongs to EDU "
        "Revolution at all is an open question (docs/data_gaps.md). Nothing is seeded "
        "until that is settled."
    ),
}


__all__ = ["PUBLISHED_SEEDS", "UNSEEDED_REASONS"]
