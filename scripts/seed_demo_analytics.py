"""Write a term's worth of fictional nominations, so the analytics have something to show.

An analytics page over an empty database is a page of zeros, and over a handful of
test runs it is a page of noise. This writes a believable five months across four
departments and every documented category - accepted, rejected at either desk,
returned and resubmitted, put on hold and sent back, still waiting - so the Heads'
pages, the reports and the assistant can be demonstrated on something shaped like
the real thing.

It is demonstration data and says so everywhere it can:

* every student is fictional, and every registration number starts 999, outside
  the range the University issues;
* every nomination carries ``demo_seed: "analytics"`` in its payload, which the
  analytics count and the reports mark as sample data;
* the two extra Heads of Department it adds have login IDs starting ``sample.``
  and "(sample)" in their names;
* no page is attached as evidence - a settled nomination's pages are purged at the
  decision anyway (design rules §5).

Every move goes through ``Store.apply``, the path a person drives, so the history,
the claim ledger and the Heads' queues are written by the real code. Only the
times are moved afterwards, into the past, so the timeline has a shape.

    python scripts/seed_demo_analytics.py                 # into the portal's database
    python scripts/seed_demo_analytics.py --db some.sqlite
    python scripts/seed_demo_analytics.py --clear         # remove it all, write nothing

Run it on a copy first if the database holds anything you care about: ``--clear``
removes exactly what this script wrote and nothing else.
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.schemas import Category  # noqa: E402
from src.workflow.identity import StudentIdentity  # noqa: E402
from src.workflow.models import Action, Role, Stage  # noqa: E402
from src.workflow.store import Nomination, Store, set_store  # noqa: E402

MARKER = "demo_seed"
MARK = "analytics"
SEED = 42
DAYS_BACK = 150
STUDENTS_PER_DEPARTMENT = 16
REGISTRATION_PREFIX = "999"
SAMPLE_LOGIN_PREFIX = "sample."

# The two demo Heads of Department already in the accounts (src/workflow/accounts.py),
# and two sample ones this script adds, so there are four departments to compare.
DEPARTMENTS: tuple[dict[str, object], ...] = (
    {
        "hod_login": "hod.cse",
        "programmes": ("B.Tech Computer Science and Engineering", "B.Tech CSE (AI & ML)"),
        "weight": 1.5,
    },
    {
        "hod_login": "hod.eee",
        "programmes": (
            "B.Tech Electronics and Communication Engineering",
            "B.Tech Electrical Engineering",
        ),
        "weight": 1.0,
    },
    {
        "hod_login": "sample.hod.me",
        "new": ("Dr. Harpreet Kaur (sample)", "School of Mechanical Engineering"),
        "programmes": ("B.Tech Mechanical Engineering",),
        "weight": 0.7,
    },
    {
        "hod_login": "sample.hod.bba",
        "new": ("Dr. Rohan Verma (sample)", "Mittal School of Business"),
        "programmes": ("BBA", "MBA"),
        "weight": 0.8,
    },
)

FIRST_NAMES = (
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan", "Krishna",
    "Ishaan", "Shaurya", "Atharv", "Kabir", "Rudra", "Dhruv", "Aanya", "Diya", "Saanvi",
    "Ananya", "Pari", "Myra", "Aadhya", "Kiara", "Navya", "Riya", "Sara", "Ira", "Meher",
    "Tanvi", "Nisha", "Gurleen", "Harsimran", "Jasleen", "Manpreet", "Simran", "Karan",
    "Rohit", "Varun", "Nikhil", "Pooja", "Sneha", "Kavya", "Arnav", "Yash", "Lakshay",
)
LAST_NAMES = (
    "Sharma", "Verma", "Gupta", "Singh", "Kaur", "Mehta", "Patel", "Reddy", "Nair", "Iyer",
    "Das", "Bose", "Khanna", "Malhotra", "Chopra", "Sethi", "Bhatia", "Gill", "Sandhu",
    "Dhillon", "Joshi", "Kulkarni", "Rao", "Menon", "Pillai", "Saxena", "Tiwari", "Mishra",
)

# What a claim in each category looks like: titles, the document it rests on, and
# the issuers printed on such documents - every category, not only certificates.
CLAIMS: dict[Category, dict[str, object]] = {
    Category.NPTEL_MOOC: {
        "weight": 3.0,
        "titles": ("NPTEL {course} - Elite certificate", "NPTEL {course} with proctored exam"),
        "courses": ("Data Structures and Algorithms", "Deep Learning", "Cloud Computing",
                    "Operating Systems", "Internet of Things", "Principles of Management"),
        "document": "mooc_certificate",
        "issuers": (("NPTEL (IIT Madras)", 5), ("NPTEL (IIT Kharagpur)", 4),
                    ("NPTEL (IIT Bombay)", 2), ("SWAYAM", 1)),
        "accept": 0.72,
    },
    Category.RECOGNITION_OF_PRIOR_LEARNING: {
        "weight": 2.5,
        "titles": ("{issuer} certification - {course}", "{course} certificate from {issuer}"),
        "courses": ("Machine Learning", "Cloud Practitioner", "Python for Data Science",
                    "Networking Essentials", "Database Foundations", "Java Programming"),
        "document": "mooc_certificate",
        "issuers": (("Coursera", 5), ("Amazon Web Services", 3), ("Infosys Springboard", 4),
                    ("Microsoft", 2), ("Udemy", 3), ("Oracle", 1), ("Cisco Networking Academy", 2)),
        "accept": 0.55,
    },
    Category.GRADE_UPGRADATION: {
        "weight": 1.6,
        "titles": ("Granted patent - {course}", "Scopus paper - {course}",
                   "Hackathon 2nd position - {course}"),
        "courses": ("smart irrigation controller", "federated learning on edge devices",
                    "low-cost air quality sensor", "vision-based crop disease detection"),
        "document": "patent",
        "issuers": (("Indian Patent Office", 3), ("Springer", 2), ("IEEE", 2),
                    ("Smart India Hackathon", 3), ("Elsevier", 1)),
        "accept": 0.6,
    },
    Category.INTERNSHIP_BEYOND_CURRICULUM: {
        "weight": 2.2,
        "titles": ("{issuer} internship - {course}", "Summer internship at {issuer}"),
        "courses": ("software engineering", "data analytics", "embedded systems", "marketing",
                    "cloud operations"),
        "document": "internship_completion",
        "issuers": (("Infosys", 4), ("Tata Consultancy Services", 3), ("Wipro", 2),
                    ("Tech Mahindra", 2), ("Zomato", 1), ("Bosch", 2), ("HCLTech", 2)),
        "accept": 0.64,
    },
    Category.REVENUE_GENERATION: {
        "weight": 0.9,
        "titles": ("Freelance {course} income", "Startup revenue - {course}"),
        "courses": ("web development", "app development", "graphic design", "tutoring platform"),
        "document": "bank_statement",
        "issuers": (("HDFC Bank", 3), ("State Bank of India", 3), ("ICICI Bank", 2),
                    ("Income Tax Department", 2)),
        "accept": 0.5,
    },
    Category.COMMUNITY_SERVICE: {
        "weight": 1.2,
        "titles": ("{issuer} volunteering - {course}", "Community service with {issuer}"),
        "courses": ("rural literacy drive", "blood donation camp", "tree plantation",
                    "flood relief"),
        "document": "ngo_certificate",
        "issuers": (("National Service Scheme", 4), ("Goonj", 2), ("Teach For India", 1),
                    ("Red Cross Society", 2)),
        "accept": 0.68,
    },
    Category.DUTY_LEAVE: {
        "weight": 1.0,
        "titles": ("Duty leave for {course}", "{course} - duty leave"),
        "courses": ("GATE 2027", "national sports meet", "inter-university fest", "CAT 2026"),
        "document": "admit_card",
        "issuers": (("IIT Roorkee (GATE)", 3), ("Association of Indian Universities", 2),
                    ("IIM (CAT)", 1)),
        "accept": 0.75,
    },
    Category.PROJECTS: {
        "weight": 0.8,
        "titles": ("Industry project - {course}", "Funded project - {course}"),
        "courses": ("smart attendance system", "campus energy dashboard", "drone mapping"),
        "document": "unrecognised",
        "issuers": (("DRDO", 1), ("Punjab State Council for Science and Technology", 1),
                    ("Lovely Professional University", 2)),
        "accept": 0.58,
    },
    Category.SEMESTER_ABROAD: {
        "weight": 0.3,
        "titles": ("Semester abroad at {issuer}",),
        "courses": ("exchange programme",),
        "document": "unrecognised",
        "issuers": (("Deakin University", 1), ("University of Toronto", 1)),
        "accept": 0.7,
    },
    Category.ATTENDANCE_BENEFIT_10_PERCENT: {
        "weight": 0.6,
        "titles": ("Attendance benefit - {course}",),
        "courses": ("NCC camp", "state-level sports", "university band"),
        "document": "unrecognised",
        "issuers": (("National Cadet Corps", 2), ("Punjab Sports Department", 1)),
        "accept": 0.62,
    },
}

REJECT_REASONS = (
    "Participation certificate only - no position, "
    "which the criteria do not count for this benefit.",
    "CGPA is below the minimum the criteria ask for.",
    "The certificate ID shows no record on the issuer's page, "
    "and the student could not give another link.",
    "Already used for a benefit last term (already one time used).",
    "Claimed after the final mark sheet was issued for this term.",
    "Family business revenue is excluded by the criteria.",
    "The course cannot be mapped: it is a core course with third-party evaluation.",
    "The stipend amount is below the minimum for this benefit.",
    "Not eligible: attendance below 60 percent excluding bonus and duty leave.",
)
RETURN_REASONS = (
    "The undertaking form is missing - attach it and resubmit.",
    "Offer letter attached, but the completion certificate is missing.",
    "Bank statement pages are blurred; upload a clear copy.",
    "The name on the certificate is different from the registration record - "
    "add a note explaining it.",
    "Wrong category: this belongs under Recognition of Prior Learning, not NPTEL.",
    "Geo-tagged photographs of the activity are not attached.",
)
HOLD_REASONS = (
    "Add the undertaking form and the exam fee receipt.",
    "Add the completion certificate from the company, not only the offer letter.",
    "Add geo-tagged photographs of the activity.",
    "Add the result page that shows the position, not only the participation certificate.",
)

# How nominations travel, with how often each path is taken.
PATHS: tuple[tuple[str, float], ...] = (
    ("accept", 42),
    ("reject_committee", 5),
    ("reject_incharge", 4),
    ("returned", 6),
    ("return_then_accept", 6),
    ("hold_then_accept", 6),
    ("on_hold", 4),
    ("hold_expired", 2),
    ("with_committee", 9),
    ("with_incharge", 6),
    ("draft", 5),
)


@dataclass
class Student:
    """One fictional student."""

    handle: str
    login: str
    name: str
    programme: str
    school: str
    hod_handle: str


def _pick(rng: random.Random, weighted: tuple[tuple[str, float], ...]) -> str:
    """One item from a weighted list."""
    names = [name for name, _ in weighted]
    weights = [weight for _, weight in weighted]
    return rng.choices(names, weights=weights, k=1)[0]


def _incharge_handle(category: Category) -> str:
    """The demo Category Incharge's handle for a category (src/workflow/accounts.py)."""
    if category is Category.GRADE_UPGRADATION:
        return "incharge-01"
    return f"incharge-{category.value.replace('_', '-')}"


def _accounts_and_hods(store: Store):
    """The account and routing directories, bound to this store."""
    from src.routing.profiles import get_hods
    from src.workflow.accounts import get_accounts

    return get_accounts(), get_hods()


def clear(store: Store) -> tuple[int, int]:
    """Remove every nomination, student and sample Head this script wrote."""
    _accounts_and_hods(store)  # a fresh database gets its account tables here
    connection = store.connection()
    ids = [
        row[0]
        for row in connection.execute(
            "SELECT id FROM nominations WHERE payload LIKE ?", (f'%"{MARKER}": "{MARK}"%',)
        ).fetchall()
    ]
    for nomination_id in ids:
        for table in ("events", "evidence", "checks", "claim_ledger", "issuer_captures"):
            connection.execute(f"DELETE FROM {table} WHERE nomination_id = ?", (nomination_id,))  # noqa: S608
        connection.execute("DELETE FROM nominations WHERE id = ?", (nomination_id,))
    students = connection.execute(
        "SELECT login_id, subject_id FROM accounts WHERE role = 'student' AND login_id LIKE ?",
        (f"{REGISTRATION_PREFIX}%",),
    ).fetchall()
    heads = connection.execute(
        "SELECT login_id, subject_id FROM accounts WHERE login_id LIKE ?",
        (f"{SAMPLE_LOGIN_PREFIX}%",),
    ).fetchall()
    for login, handle in [*students, *heads]:
        connection.execute(
            "DELETE FROM student_allocations WHERE student_id = ? OR hod_id = ?", (handle, handle)
        )
        connection.execute("DELETE FROM hod_profiles WHERE subject_id = ?", (handle,))
        connection.execute("DELETE FROM sessions WHERE subject_id = ?", (handle,))
        connection.execute("DELETE FROM account_audit WHERE login_id = ?", (login,))
        connection.execute("DELETE FROM accounts WHERE login_id = ?", (login,))
    connection.commit()
    return len(ids), len(students) + len(heads)


def _students(store: Store, rng: random.Random) -> list[Student]:
    """Create the sample Heads if missing, then the students, allocated to them."""
    from src.workflow.accounts import get_accounts

    directory, hods = _accounts_and_hods(store)
    students: list[Student] = []
    used: set[str] = set()
    number = 12001
    for department in DEPARTMENTS:
        login = str(department["hod_login"])
        head = directory.get(login)
        if head is None and "new" in department:
            name, school = department["new"]  # type: ignore[misc]
            head, _ = directory.create(
                role=Role.COMMITTEE, login_id=login, display_name=name,
                designation="Head of Department", department=school, actor_id="seed-script",
            )
        if head is None:
            print(f"  {login} is not an account here; its department is skipped.")
            continue
        count = round(STUDENTS_PER_DEPARTMENT * float(department["weight"]))  # type: ignore[arg-type]
        for _ in range(count):
            while True:
                name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
                if name not in used:
                    used.add(name)
                    break
            registration = f"{REGISTRATION_PREFIX}{number:05d}"
            number += 1
            account = get_accounts().get(registration)
            if account is None:
                account, _ = directory.create(
                    role=Role.STUDENT, login_id=registration, display_name=name,
                    actor_id="seed-script",
                )
            hods.allocate(registration, login, actor_id="seed-script")
            students.append(
                Student(
                    handle=account.subject_id,
                    login=registration,
                    name=name,
                    programme=rng.choice(department["programmes"]),  # type: ignore[arg-type]
                    school=head.department,
                    hod_handle=head.subject_id,
                )
            )
    return students


def _payload(category: Category, spec: dict[str, object], issuer: str, rng: random.Random) -> dict:
    """What a prepared nomination's payload holds, as far as the analytics read it."""
    course_based = category in (Category.NPTEL_MOOC, Category.RECOGNITION_OF_PRIOR_LEARNING)
    confirmed = rng.random() < (0.55 if course_based else 0.2)
    reading = {
        "document_id": f"sample{rng.getrandbits(40):010x}",
        "source_label": "sample.pdf",
        "route": "text_layer",
        "document_type": spec["document"],
        "fields": [
            {"name": "organization", "value": issuer, "confidence": 0.9},
            {"name": "role", "value": rng.choice(spec["courses"]), "confidence": 0.8},  # type: ignore[arg-type]
        ],
        "flags": [],
        "tokens_used": 0,
        "usable": True,
        "verification": {
            "issuer": issuer,
            "outcome": "confirmed" if confirmed else "not_attempted",
        },
        "note": "Sample data written for demonstrations.",
    }
    payload: dict[str, object] = {MARKER: MARK, "evidence": [reading]}
    if course_based and rng.random() < 0.7:
        code = rng.choice(("INT395", "CSE326", "INT254", "CSE408", "INT301"))
        titles = {
            "INT395": "Machine Learning",
            "CSE326": "Internet Programming Laboratory",
            "INT254": "Fundamentals of Machine Learning",
            "CSE408": "Design and Analysis of Algorithms",
            "INT301": "Open Source Technologies",
        }
        payload["mapping"] = {
            "matches": [{"course_code": code, "title": titles[code], "score": 0.7, "rank": 1}],
            "reportable": True,
            "blocking_reasons": [],
        }
    return payload


def _title(spec: dict[str, object], issuer: str, rng: random.Random) -> str:
    """A claim's title, the way students write them."""
    template = rng.choice(spec["titles"])  # type: ignore[arg-type]
    return template.format(course=rng.choice(spec["courses"]), issuer=issuer)  # type: ignore[arg-type]


def seed(store: Store) -> dict[str, int]:
    """Write the students and their nominations. Returns counts by path."""
    rng = random.Random(SEED)
    students = _students(store, rng)
    now = datetime.now(UTC)
    categories = tuple(CLAIMS)
    weights = [float(CLAIMS[category]["weight"]) for category in categories]  # type: ignore[arg-type]
    written: dict[str, int] = {}
    connection = store.connection()

    for student in students:
        for _ in range(rng.choice((0, 1, 1, 2, 2, 2, 3, 3, 4, 5))):
            category = rng.choices(categories, weights=weights, k=1)[0]
            spec = CLAIMS[category]
            issuers = spec["issuers"]  # type: ignore[assignment]
            issuer = rng.choices(
                [name for name, _ in issuers], weights=[w for _, w in issuers], k=1
            )[0]
            path = _pick(rng, PATHS)
            # Most paths settle, and a settled path should not have been decided
            # before an item waiting right now was submitted.
            if path in ("with_committee", "with_incharge", "on_hold", "draft"):
                start = now - timedelta(days=rng.uniform(1, 18))
            else:
                start = now - timedelta(days=rng.uniform(12, DAYS_BACK))
            if path == "accept" and rng.random() > 0.5 + float(spec["accept"]) / 2:  # type: ignore[arg-type]
                path = rng.choice(("reject_committee", "reject_incharge"))

            record = store.create(
                student_id=student.handle,
                category=category.value,
                title=_title(spec, issuer, rng),
                payload=_payload(category, spec, issuer, rng),
                identity=StudentIdentity(
                    full_name=student.name,
                    registration_number=student.login,
                    programme=student.programme,
                    school=student.school,
                ),
            )
            _walk(store, connection, record, student, category, path, start, now, rng)
            written[path] = written.get(path, 0) + 1
    return written


def _walk(
    store: Store,
    connection: sqlite3.Connection,
    record: Nomination,
    student: Student,
    category: Category,
    path: str,
    start: datetime,
    now: datetime,
    rng: random.Random,
) -> None:
    """Take one nomination down its path through the desks, then date its history."""
    times = [start]

    def later(low: float, high: float) -> None:
        times.append(times[-1] + timedelta(days=rng.uniform(low, high)))

    committee = student.hod_handle
    incharge = _incharge_handle(category)
    soon = now + timedelta(days=5)

    def move(
        role: Role, actor: str, action: Action, reason: str = "", hold: datetime | None = None
    ) -> None:
        before = store.get(record.id)
        store.apply(record.id, role, actor, action, reason=reason, hold_until=hold)
        # What routing would have done: a fresh submission lands with the
        # student's own Head of Department. A held one sent back is already there.
        if action is Action.SUBMIT and before is not None and before.stage is Stage.DRAFT:
            connection.execute(
                "UPDATE nominations SET route_state = 'assigned', assigned_to = ? WHERE id = ?",
                (committee, record.id),
            )
            connection.commit()

    if path != "draft":
        move(Role.STUDENT, student.handle, Action.SUBMIT)
    if path in (
        "accept", "reject_incharge", "with_incharge", "return_then_accept", "hold_then_accept"
    ):
        if path == "return_then_accept":
            later(1, 6)
            move(Role.COMMITTEE, committee, Action.RETURN, rng.choice(RETURN_REASONS))
            later(1, 5)
            move(Role.STUDENT, student.handle, Action.REOPEN)
            later(0.2, 3)
            move(Role.STUDENT, student.handle, Action.SUBMIT)
        if path == "hold_then_accept":
            later(1, 5)
            move(Role.COMMITTEE, committee, Action.HOLD, rng.choice(HOLD_REASONS), soon)
            later(0.5, 4)
            move(Role.STUDENT, student.handle, Action.SUBMIT)
        later(0.5, 9)
        move(Role.COMMITTEE, committee, Action.APPROVE)
        if path != "with_incharge":
            later(0.5, 10)
            if path == "reject_incharge":
                move(Role.INCHARGE, incharge, Action.REJECT, rng.choice(REJECT_REASONS))
            else:
                move(Role.INCHARGE, incharge, Action.APPROVE)
    elif path == "reject_committee":
        later(0.5, 9)
        move(Role.COMMITTEE, committee, Action.REJECT, rng.choice(REJECT_REASONS))
    elif path == "returned":
        later(0.5, 9)
        move(Role.COMMITTEE, committee, Action.RETURN, rng.choice(RETURN_REASONS))
    elif path in ("on_hold", "hold_expired"):
        later(0.5, 4)
        move(Role.COMMITTEE, committee, Action.HOLD, rng.choice(HOLD_REASONS), soon)

    # Move every recorded time into the past, in order, ending at least an
    # hour before now however many steps the path took.
    events = connection.execute(
        "SELECT id FROM events WHERE nomination_id = ? ORDER BY id", (record.id,)
    ).fetchall()
    while len(times) < len(events):
        later(0.3, 2)
    overflow = times[-1] - (now - timedelta(hours=1))
    if overflow > timedelta(0):
        times = [moment - overflow for moment in times]
    stamps = [moment.isoformat(timespec="seconds") for moment in times]
    for event, stamp in zip(events, stamps, strict=False):
        connection.execute("UPDATE events SET at = ? WHERE id = ?", (stamp, event[0]))
    if events:
        last = stamps[len(events) - 1]
        connection.execute(
            "UPDATE claim_ledger SET recorded_at = ? WHERE nomination_id = ?",
            (stamps[0], record.id),
        )
    else:
        last = stamps[0]
    created = times[0] - timedelta(hours=rng.uniform(1, 30))
    connection.execute(
        "UPDATE nominations SET created_at = ?, updated_at = ? WHERE id = ?",
        (created.isoformat(timespec="seconds"), last, record.id),
    )
    if path == "on_hold":
        deadline = now + timedelta(days=rng.uniform(1, 6))
        connection.execute(
            "UPDATE nominations SET hold_until = ? WHERE id = ?",
            (deadline.isoformat(timespec="seconds"), record.id),
        )
    if path == "hold_expired":
        connection.execute(
            "UPDATE nominations SET hold_until = ? WHERE id = ?",
            ((now - timedelta(days=rng.uniform(0.5, 3))).isoformat(timespec="seconds"), record.id),
        )
    connection.commit()


def main() -> None:
    """Clear any previous run, then write a fresh one unless --clear was passed."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", help="the database to write into (default: the portal's)")
    parser.add_argument("--clear", action="store_true", help="remove what this script wrote")
    arguments = parser.parse_args()

    store = Store(arguments.db) if arguments.db else Store()
    set_store(store)
    print(f"Database: {store.path}")
    removed, people = clear(store)
    if removed or people:
        print(
            f"Removed {removed} sample nominations and {people} sample accounts "
            "from a previous run."
        )
    if arguments.clear:
        return
    written = seed(store)
    total = sum(written.values())
    counts = ", ".join(f"{path} {count}" for path, count in sorted(written.items()))
    print(f"Wrote {total} sample nominations: {counts}")
    print("Sign in as a Head of Department, the Head of School or the Coordinator of School.")
    print(json.dumps({"marker": {MARKER: MARK}}))


if __name__ == "__main__":
    main()
