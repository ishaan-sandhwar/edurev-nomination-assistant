"""What the Standing Committee grants when it passes a nomination on.

His word, 6 October 2026: the Committee decides which course a benefit lands on and
how much of it - the whole course, every CA, or only some of the CAs. The portal
records what the member picked and says it in one line for the Incharge and the
decision sheet; it suggests nothing and grants nothing itself.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.schemas import Category
from src.workflow import grant as grant_rules
from src.workflow.export import decision_rows
from src.workflow.store import get_store
from tests.ready import ready_to_send
from tests.test_portal import create, sign_in


def move(client: TestClient, headers: dict[str, str], nomination: str, action: str, **extra):
    """One confirmed move, with whatever else the request carries."""
    if action == "submit":
        ready_to_send(client, headers, nomination)
    return client.post(
        f"/api/nominations/{nomination}/actions",
        json={"action": action, "confirm": True, **extra},
        headers=headers,
    )


class TestWhatAGrantMayBe:
    def test_the_whole_course_needs_the_course(self) -> None:
        with pytest.raises(ValueError, match="which course"):
            grant_rules.checked("course", "  ", [])
        assert grant_rules.checked("course", "CSE326", []).describe() == (
            "The whole course exempted: CSE326"
        )

    def test_some_cas_need_the_cas(self) -> None:
        with pytest.raises(ValueError, match="which CAs"):
            grant_rules.checked("some_ca", "CSE326", [])
        picked = grant_rules.checked("some_ca", "CSE326", [3, 1, 1])
        assert picked.cas == (1, 3)
        assert picked.describe() == "CA 1 and CA 3 of CSE326 exempted"
        assert picked.how_much() == "CA 1 and CA 3"

    def test_every_ca_picked_one_by_one_is_every_ca(self) -> None:
        assert grant_rules.checked("some_ca", "CSE326", [1, 2, 3]).exemption == "all_ca"

    def test_a_ca_outside_one_to_three_is_refused(self) -> None:
        with pytest.raises(ValueError, match="1 to 3"):
            grant_rules.checked("some_ca", "CSE326", [4])

    def test_cas_belong_only_to_some_cas(self) -> None:
        with pytest.raises(ValueError, match="only when some"):
            grant_rules.checked("all_ca", "CSE326", [1])

    def test_a_benefit_that_is_not_a_course_needs_no_course(self) -> None:
        assert grant_rules.checked("none", "", []).describe() == "Not a course or CA benefit"


class TestTheNoteSaysWhatIsGranted:
    """The note writer reads the grant: the one being picked, or the one already made."""

    def submitted(self, client: TestClient, student_handle: str) -> str:
        student = sign_in(client, "student", student_handle)
        nomination = create(client, student)
        assert move(client, student, nomination, "submit").status_code == 200
        return nomination

    def note(self, client, headers, nomination, text, grant=None) -> dict:
        response = client.post(
            "/api/review/note",
            json={
                "nomination_id": nomination,
                "action": "approve",
                "text": text,
                **({"grant": grant} if grant else {}),
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    def test_the_committee_member_gets_the_grant_they_are_picking(self) -> None:
        client = TestClient(app)
        nomination = self.submitted(client, "anon-grant-note-1")
        committee = sign_in(client, "committee", "sc-grant-note-1")

        written = self.note(
            client, committee, nomination, "aceepted for ca full",
            grant={"exemption": "all_ca", "course": "CSE326"},
        )

        assert written["source"] == "grant"
        assert written["message"].startswith("Passed to the Category Incharge:")
        assert "every CA (Continuous Assessment) of CSE326" in written["message"]

    def test_a_grant_half_picked_is_no_grant_yet(self) -> None:
        client = TestClient(app)
        nomination = self.submitted(client, "anon-grant-note-2")
        committee = sign_in(client, "committee", "sc-grant-note-2")

        written = self.note(
            client, committee, nomination, "accepted ca only",
            grant={"exemption": "some_ca", "course": "CSE326"},
        )

        assert written["source"] != "grant"

    def test_the_incharge_gets_the_grant_the_committee_made(self) -> None:
        client = TestClient(app)
        nomination = self.submitted(client, "anon-grant-note-3")
        committee = sign_in(client, "committee", "sc-grant-note-3")
        passed = move(
            client, committee, nomination, "approve",
            grant={"exemption": "some_ca", "course": "MTH302", "cas": [1, 2]},
        )
        assert passed.status_code == 200, passed.text
        incharge = sign_in(client, "incharge", "inc-grant-note-3")

        written = self.note(client, incharge, nomination, "accepted for ca")

        assert written["message"] == (
            "Approved: Exemption from CA 1 and CA 2 (Continuous Assessments) of MTH302."
        )

    def test_a_message_written_from_the_grant_is_not_kept_as_the_reviewers_own(self) -> None:
        """It names this nomination's course; for the same words it would come back on
        a nomination with another grant."""
        from src.committee import note_style

        client = TestClient(app)
        nomination = self.submitted(client, "anon-grant-note-4")
        committee = sign_in(client, "committee", "sc-grant-note-4")
        grant = {"exemption": "all_ca", "course": "CSE326"}
        written = self.note(client, committee, nomination, "accepted ca full", grant=grant)

        passed = move(
            client, committee, nomination, "approve", grant=grant,
            reason=written["message"], note_from="accepted ca full",
        )

        assert passed.status_code == 200, passed.text
        assert note_style.lines("sc-grant-note-4") == []


class TestTheCommitteesPass:
    def submitted(self, client: TestClient, student_handle: str) -> tuple[str, dict[str, str]]:
        student = sign_in(client, "student", student_handle)
        nomination = create(client, student)
        assert move(client, student, nomination, "submit").status_code == 200
        return nomination, student

    def test_the_grant_is_kept_said_in_the_history_and_shown_to_the_incharge(self) -> None:
        client = TestClient(app)
        nomination, _ = self.submitted(client, "anon-grant-1")
        committee = sign_in(client, "committee", "sc-grant-1")

        passed = move(
            client,
            committee,
            nomination,
            "approve",
            grant={"exemption": "some_ca", "course": "CSE326", "cas": [2]},
        )

        assert passed.status_code == 200, passed.text
        assert passed.json()["granted"]["text"] == "CA 2 of CSE326 exempted"
        incharge = sign_in(client, "incharge", "inc-grant-1")
        seen = client.get(f"/api/nominations/{nomination}", headers=incharge).json()
        assert seen["granted"]["course"] == "CSE326"
        assert "Granted: CA 2 of CSE326 exempted." in seen["history"][-1]["reason"]

    def test_the_sheet_carries_the_course_and_how_much_once_accepted(self) -> None:
        client = TestClient(app)
        nomination, _ = self.submitted(client, "anon-grant-2")
        committee = sign_in(client, "committee", "sc-grant-2")
        move(
            client,
            committee,
            nomination,
            "approve",
            grant={"exemption": "all_ca", "course": "Internet Programming"},
        )
        incharge = sign_in(client, "incharge", "inc-grant-2")
        assert move(client, incharge, nomination, "approve").status_code == 200

        rows = [
            row
            for row in decision_rows(get_store(), Category.NPTEL_MOOC)
            if row.nomination_id == nomination
        ]
        assert rows[0].course == "Internet Programming"
        assert rows[0].exempted == "Every CA"

    def test_an_incomplete_grant_is_refused_in_words(self) -> None:
        client = TestClient(app)
        nomination, _ = self.submitted(client, "anon-grant-3")
        committee = sign_in(client, "committee", "sc-grant-3")

        refused = move(
            client,
            committee,
            nomination,
            "approve",
            grant={"exemption": "some_ca", "course": "CSE326"},
        )

        assert refused.status_code == 422
        assert "which CAs" in refused.json()["detail"]

    def test_no_other_move_carries_a_grant(self) -> None:
        client = TestClient(app)
        nomination, _ = self.submitted(client, "anon-grant-4")
        committee = sign_in(client, "committee", "sc-grant-4")

        refused = move(
            client,
            committee,
            nomination,
            "reject",
            reason="No valid proof submitted",
            grant={"exemption": "course", "course": "CSE326"},
        )

        assert refused.status_code == 422
        assert "Only the Committee's pass" in refused.json()["detail"]

    def test_the_incharge_does_not_grant(self) -> None:
        client = TestClient(app)
        nomination, _ = self.submitted(client, "anon-grant-5")
        committee = sign_in(client, "committee", "sc-grant-5")
        move(client, committee, nomination, "approve", grant={"exemption": "none"})
        incharge = sign_in(client, "incharge", "inc-grant-5")

        refused = move(
            client, incharge, nomination, "approve", grant={"exemption": "course", "course": "X"}
        )

        assert refused.status_code == 422

    def test_a_new_round_starts_without_the_old_grant(self) -> None:
        client = TestClient(app)
        nomination, student = self.submitted(client, "anon-grant-6")
        committee = sign_in(client, "committee", "sc-grant-6")
        whole = {"exemption": "course", "course": "CSE326"}
        move(client, committee, nomination, "approve", grant=whole)
        incharge = sign_in(client, "incharge", "inc-grant-6")
        assert (
            move(client, incharge, nomination, "return", reason="Add the syllabus").status_code
            == 200
        )

        assert move(client, student, nomination, "reopen").status_code == 200
        assert move(client, student, nomination, "submit").status_code == 200

        again = client.get(f"/api/nominations/{nomination}", headers=committee).json()
        assert again["granted"] is None
