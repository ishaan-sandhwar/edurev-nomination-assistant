"""Command-line demonstration of Stage B against three worked profiles.

Run with:  python demo_eligibility.py

Nothing here talks to an institutional system, and no profile is a real student.
"""

from __future__ import annotations

from datetime import date

from src.documents.checklist import missing_documents
from src.documents.report import render_checklist
from src.eligibility.engine import evaluate_all
from src.eligibility.report import render_summary
from src.env import load as load_env
from src.schemas import Achievement, Category, StudentProfile

# Three cases chosen to exercise different parts of the rule set: a clean pass, a
# profile with real gaps, and one that trips the guide's own contradictions.
SCENARIOS: list[tuple[str, StudentProfile, Achievement, set[str]]] = [
    (
        "NPTEL certificate, strong profile",
        StudentProfile(
            student_id="anon-0001",
            cgpa=8.42,
            attendance_excluding_bonus=88.0,
            attendance_excluding_bonus_and_duty_leave=84.0,
            year_of_study=3,
            current_term_number=5,
            active_backlogs=0,
            has_indiscipline_record=False,
            passport_valid_months_beyond_stay=14,
        ),
        Achievement(
            category=Category.NPTEL_MOOC,
            title="NPTEL: Deep Learning (12 weeks)",
            seeks_full_course_equivalence=True,
        ),
        {"ACHIEVEMENT_CERTIFICATE", "COURSE_SYLLABUS"},
    ),
    (
        "Internship, CGPA below the published floor",
        StudentProfile(
            student_id="anon-0002",
            cgpa=5.60,
            attendance_excluding_bonus=72.0,
            attendance_excluding_bonus_and_duty_leave=68.0,
            year_of_study=2,
            current_term_number=4,
            active_backlogs=1,
            has_indiscipline_record=False,
        ),
        Achievement(
            category=Category.INTERNSHIP_BEYOND_CURRICULUM,
            title="Backend engineering internship",
            stipend_amount_inr=125_000,
            duration_months=6,
            seeks_duty_leave=True,
        ),
        {"OFFER_LETTER", "ACHIEVEMENT_CERTIFICATE", "STIPEND_PROOF"},
    ),
    (
        "Revenue generation in the overlapping slab band",
        StudentProfile(
            student_id="anon-0003",
            cgpa=6.80,
            attendance_excluding_bonus=64.0,
            attendance_excluding_bonus_and_duty_leave=61.0,
            year_of_study=4,
            current_term_number=7,
            active_backlogs=0,
            has_indiscipline_record=False,
        ),
        Achievement(
            category=Category.REVENUE_GENERATION,
            title="Freelance web development revenue",
            revenue_amount_inr=60_000,
            is_family_business_income=False,
            end_term_exam_appeared=True,
            last_teaching_day=date(2026, 11, 30),
            claim_date=date(2026, 8, 24),
        ),
        {"BANK_STATEMENT"},
    ),
]


def main() -> None:
    """Print a Stage B evaluation for each demonstration scenario."""
    load_env()
    for name, profile, achievement, supplied_codes in SCENARIOS:
        print("\n" + "#" * 72)
        print(f"# SCENARIO: {name}")
        print(f"# Achievement: {achievement.title}")
        print("#" * 72 + "\n")
        print(render_summary(evaluate_all(profile, achievement)))
        print()
        packet = missing_documents(achievement.category, achievement, supplied_codes)
        print(render_checklist(packet))


if __name__ == "__main__":
    main()
