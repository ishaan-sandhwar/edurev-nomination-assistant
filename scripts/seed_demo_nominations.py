"""Put worked examples into the demo database, so no screen opens empty.

A fresh database is correct and unhelpful at the same time. The runbook's script
has the presenter build one nomination live, which is the right way to show Stages
A to C - but it leaves every reviewer screen holding exactly that one nomination,
and the Category Incharge's decision sheet holding nothing at all, because that
workbook only lists nominations that have already been *settled*. A download that
opens to a header row and no body is a worse answer than not opening it.

This writes a small, settled history into one category so the Incharge queue and
the workbook both have something real to show. It is demonstration data and says so:
every student here is fictional, the registration numbers are outside the real
range, and nothing is attached as evidence.

**Grade Upgradation, deliberately.** It is the category whose decisions are the
easiest to read out loud - a granted patent, a Q1 paper, a hackathon placing - and
it is the one where the published rules produce a *legible refusal*: participation
in a hackathon earns nothing, and the criteria say so in as many words. A queue
holding only acceptances demonstrates half a system.

**No evidence is attached, on purpose.** Two reasons, and the second is the real
one. A settled nomination has its evidence purged the moment it settles (design
rules §5, enforced in ``Store.apply``), so anything attached here would be deleted
on the way to ACCEPTED and the script would be pretending. And the demonstration
that evidence reading works belongs to the live upload in the runbook script, not
to fixtures.

Idempotent by marker: every nomination written here carries ``demo_seed`` in its
payload, and a second run removes the previous set before writing a new one, so
running it twice does not leave ten.

    python scripts/seed_demo_nominations.py
    python scripts/seed_demo_nominations.py --clear     # remove them, write none
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.committee.note import note_to_json, read_note
from src.schemas import Category
from src.workflow.identity import StudentIdentity
from src.workflow.models import Action, Role, Stage
from src.workflow.store import Store

# Written into every seeded payload so a later run can find and remove them
# without touching anything a person prepared by hand.
MARKER = "demo_seed"

COMMITTEE_ID = "sc-01"
INCHARGE_ID = "incharge-01"

# Fictional. Registration numbers use a 999 prefix, which is outside the range the
# University issues, so one of these can never collide with a real record.
EXAMPLES: tuple[dict[str, object], ...] = (
    {
        "student_id": "anon-9001",
        "name": "Aarav Menon",
        "registration": "99900141",
        "programme": "B.Tech Computer Science and Engineering",
        "school": "School of Computer Science and Engineering",
        "title": "Granted patent - modular irrigation controller",
        "note": (
            "Mera patent grant ho gaya hai, patent office se certificate mila hai "
            "January 2026 me. Application number 202611004417 hai. Ye ek irrigation "
            "controller hai jo soil moisture sensor se pump control karta hai. Main "
            "sole inventor hoon aur university ko assignee rakha hai."
        ),
        "decision": Action.APPROVE,
        "reason": "",
    },
    {
        "student_id": "anon-9002",
        "name": "Ishita Bansal",
        "registration": "99900208",
        "programme": "B.Tech Computer Science and Engineering",
        "school": "School of Computer Science and Engineering",
        "title": "Q1 Scopus publication - federated learning on edge devices",
        "note": (
            "Mera paper Q1 Scopus journal me publish hua hai, December 2025 me. "
            "Journal ka name Future Generation Computer Systems hai aur main first "
            "author hoon. DOI 10.1016/j.future.2025.11.014 hai."
        ),
        "decision": Action.APPROVE,
        "reason": "",
    },
    {
        "student_id": "anon-9003",
        "name": "Rehan Qureshi",
        "registration": "99900377",
        "programme": "B.Tech Computer Science and Engineering",
        "school": "School of Computer Science and Engineering",
        "title": "Hackathon Tier-II, 2nd position - Smart India Hackathon regional",
        "note": (
            "Humari team ne regional round me second position li thi, March 2026 me. "
            "Host NIT Jalandhar tha. Team me 6 log the aur main team lead tha. "
            "Certificate aur result page dono hai."
        ),
        "decision": Action.APPROVE,
        "reason": "",
    },
    {
        "student_id": "anon-9004",
        "name": "Naina Kulkarni",
        "registration": "99900452",
        "programme": "B.Tech Computer Science and Engineering",
        "school": "School of Computer Science and Engineering",
        "title": "Hackathon participation - 36-hour national hackathon",
        "note": (
            "Maine ek 36 hour national level hackathon me participate kiya tha "
            "February 2026 me, aur poore 36 ghante kaam kiya. Position nahi aayi "
            "lekin participation certificate mila hai."
        ),
        "decision": Action.REJECT,
        # Quoted from the published rule rather than paraphrased, because this is
        # the reason the student reads and the sheet carries verbatim.
        "reason": (
            "criteria.md §8: no grade-up benefit for mere participation in a "
            "competition or hackathon. Only 1st, 2nd or 3rd position qualifies. "
            "Nothing else in this claim is in question."
        ),
    },
    {
        "student_id": "anon-9005",
        "name": "Devansh Rao",
        "registration": "99900519",
        "programme": "B.Tech Computer Science and Engineering",
        "school": "School of Computer Science and Engineering",
        "title": "Filed patent - claimed after final mark sheet issued",
        "note": (
            "Maine patent file kiya tha November 2025 me, application number "
            "202611009823. Ye claim maine ab daala hai kyunki mujhe pata nahi tha "
            "ki last date kya hai."
        ),
        "decision": Action.REJECT,
        "reason": (
            "criteria.md §8: the claim must be made before programme completion and "
            "before the final mark sheet is issued. The mark sheet for this term was "
            "issued before this nomination was submitted, so the route is closed for "
            "this course. A fresh claim in a later term is not barred by this."
        ),
    },
)


def clear(store: Store) -> int:
    """Remove every nomination a previous run of this script wrote. Returns how many."""
    connection = store.connection()
    rows = connection.execute(
        "SELECT id FROM nominations WHERE payload LIKE ?", (f'%"{MARKER}"%',)
    ).fetchall()
    ids = [row[0] for row in rows]
    for nomination_id in ids:
        # Events and evidence hang off the nomination, so they go with it. Evidence
        # will already be gone for anything settled; the delete is harmless there.
        connection.execute("DELETE FROM events WHERE nomination_id = ?", (nomination_id,))
        connection.execute("DELETE FROM evidence WHERE nomination_id = ?", (nomination_id,))
        connection.execute("DELETE FROM checks WHERE nomination_id = ?", (nomination_id,))
        connection.execute("DELETE FROM nominations WHERE id = ?", (nomination_id,))
    connection.commit()
    return len(ids)


def _payload(note_text: str) -> dict[str, object]:
    """A payload shaped the way the create route shapes one, plus the marker.

    The note goes through the same ``read_note`` the API uses so the reviewer's
    panel finds the fields it expects. ``was_rewritten`` is False and ``original``
    equals the English: these examples are written in English already, and
    claiming a rewrite that never happened would put a lie in the audit trail.
    """
    reading = note_to_json(read_note(note_text))
    reading["original"] = note_text
    reading["was_rewritten"] = False
    reading["claims"] = []
    return {
        MARKER: True,
        "cgpa": 7.4,
        "attendance_percent": 78,
        "term": "Term 8",
        "note": reading,
    }


def seed(store: Store) -> list[str]:
    """Write the examples and carry each one to its decision. Returns their ids."""
    written: list[str] = []

    for example in EXAMPLES:
        note_text = str(example["note"])
        record = store.create(
            student_id=str(example["student_id"]),
            category=Category.GRADE_UPGRADATION.value,
            title=str(example["title"]),
            payload=_payload(note_text),
            identity=StudentIdentity(
                full_name=str(example["name"]),
                registration_number=str(example["registration"]),
                programme=str(example["programme"]),
                school=str(example["school"]),
            ),
        )

        # The real route, one desk at a time. Going through ``apply`` rather than
        # writing the stage directly is the point: every move is checked by
        # ``next_stage`` and recorded as an event, so the history panel and the
        # workbook's "decided by" and "reached incharge on" columns are populated
        # by the same code path a person would have driven.
        store.apply(record.id, Role.STUDENT, str(example["student_id"]), Action.SUBMIT)
        store.apply(record.id, Role.COMMITTEE, COMMITTEE_ID, Action.APPROVE)
        store.apply(
            record.id,
            Role.INCHARGE,
            INCHARGE_ID,
            example["decision"],  # type: ignore[arg-type]
            reason=str(example["reason"]),
        )
        written.append(record.id)

    return written


def main() -> None:
    """Clear any previous seed, then write this one unless --clear was passed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--clear",
        action="store_true",
        help="remove previously seeded examples and write nothing",
    )
    arguments = parser.parse_args()

    store = Store()
    print(f"Database: {store.path}")

    removed = clear(store)
    if removed:
        print(f"Removed {removed} example(s) from a previous run.")
    if arguments.clear:
        return

    written = seed(store)

    settled = {Stage.ACCEPTED: 0, Stage.REJECTED: 0}
    for nomination_id in written:
        record = store.get(nomination_id)
        if record is not None:
            settled[record.stage] = settled.get(record.stage, 0) + 1

    print(
        f"Wrote {len(written)} settled Grade Upgradation nominations: "
        f"{settled[Stage.ACCEPTED]} accepted, {settled[Stage.REJECTED]} rejected."
    )
    print("Sign in as incharge-01 holding Grade Upgradation, then Download decisions.")


if __name__ == "__main__":
    main()
