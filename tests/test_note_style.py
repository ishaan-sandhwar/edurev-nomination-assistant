"""Each reviewer's way of writing, learned from the messages they confirm.

Asked for on 26 September 2026: as the note writer comes to understand how a teacher
writes, it should write that way. The same words bring back what a reviewer sent
last time; the same kind of note about something else comes out in their shape;
anything else goes to the model with their own messages as examples. Nothing that
could say who a student is gets kept, and a reviewer sees and forgets only their
own lines.
"""

from __future__ import annotations

import itertools
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.committee import note_style
from src.committee.decision_note import OPENING, THEIR_WAY, standard_message, write_note
from src.extraction.providers import ProviderReply
from src.workflow.models import Action
from src.workflow.store import get_store
from tests.ready import ready_to_send
from tests.sealing import sealed_body

_handles = itertools.count()


def _reviewer() -> str:
    """A reviewer no other test has written as: the store lasts the whole session."""
    return f"hod-style-{next(_handles)}"


class _Model:
    def __init__(self, message: object) -> None:
        self.message = message
        self.systems: list[str] = []

    def fast_model(self) -> str:
        return "stand-in"

    def respond(self, system, prompt, schema, model, instruction=None) -> ProviderReply:
        self.systems.append(system)
        return ProviderReply(payload={"message": self.message})


class _NoModel:
    """A model that must not be asked."""

    def fast_model(self) -> str:
        return "stand-in"

    def respond(self, *args, **kwargs) -> ProviderReply:
        raise AssertionError("the model was asked for a standard phrase")


class TestStandardPhrases:
    @pytest.mark.parametrize(
        ("typed", "action", "message"),
        [
            (
                "no marks sheet",
                Action.HOLD,
                "On hold: Please add your marks sheet before the deadline; it was not included "
                "with your nomination.",
            ),
            (
                "marks sheet nahi hai",
                Action.HOLD,
                "On hold: Please add your marks sheet before the deadline; it was not included "
                "with your nomination.",
            ),
            (
                "ok all certs good",
                Action.APPROVE,
                "Approved: All your certificates were checked and are in order.",
            ),
            (
                "sab sahi hai",
                Action.APPROVE,
                "Approved: All your certificates and documents were checked and are in order.",
            ),
            (
                "criteria met",
                Action.APPROVE,
                "Approved: Your nomination meets the criteria for this benefit.",
            ),
            (
                "no marks sheet no photo",
                Action.HOLD,
                "On hold: Please add your marks sheet and photo before the deadline; they were not "
                "included with your nomination.",
            ),
            (
                "offer letter and stipend proof missing",
                Action.RETURN,
                "Returned for changes: Please add your offer letter and stipend proof and send the "
                "nomination again; they were not included.",
            ),
            (
                "no proof",
                Action.REJECT,
                "Not accepted: The nomination did not include proof of the achievement.",
            ),
            (
                "photo not clear",
                Action.RETURN,
                "Returned for changes: Please upload a clearer copy of your photo; the one "
                "attached cannot be read.",
            ),
            (
                "photos blur",
                Action.HOLD,
                "On hold: Please upload clearer copies of your photos; the ones attached cannot be "
                "read.",
            ),
            (
                "wrong category",
                Action.RETURN,
                "Returned for changes: Please choose the category this achievement belongs to and "
                "send the nomination again.",
            ),
            (
                "Undertaking form, fee receipt",
                Action.HOLD,
                "On hold: Please add your undertaking form and fee receipt before the deadline.",
            ),
        ],
    )
    def test_what_desks_type_most_is_written_out(self, typed, action, message) -> None:
        assert standard_message(typed, action) == message

    def test_capitals_are_how_a_student_reads_them(self) -> None:
        assert "your NPTEL certificate" in standard_message("no nptel certificate", Action.HOLD)
        assert "your marks sheet" in standard_message("NO MARKS SHEET", Action.HOLD)
        assert "your Coursera certificate" in standard_message(
            "Coursera certificate missing", Action.RETURN
        )

    @pytest.mark.parametrize(
        ("typed", "action"),
        [
            # A condition, a place or a time is more than a standard sentence holds.
            ("internship not in 6th sem", Action.REJECT),
            ("no marks sheet by friday", Action.HOLD),
            ("wrong category try rpl", Action.RETURN),
            # A bare list means "add these" only under a hold, and only of documents.
            ("cgpa low", Action.HOLD),
            ("Fee receipt", Action.RETURN),
            # A verdict on a document is never put into a sentence for the student.
            ("no fake certificate", Action.REJECT),
        ],
    )
    def test_anything_more_goes_to_the_model(self, typed, action) -> None:
        assert standard_message(typed, action) is None

    def test_a_standard_phrase_does_not_wait_for_the_model(self) -> None:
        written = write_note("no marks sheet", Action.HOLD, model=_NoModel())
        assert written.method == "assistant" and written.source == "standard"


class TestLearning:
    def test_the_same_words_bring_back_what_they_sent(self) -> None:
        reviewer = _reviewer()
        theirs = "Hold - marks sheet not attached. Upload it before the deadline."
        assert note_style.remember(reviewer, Action.HOLD, "no marks sheet", theirs)
        again = write_note("no marks sheet", Action.HOLD, model=_NoModel(), reviewer=reviewer)
        assert again.message == theirs and again.source == "remembered"
        # Words that read the same are the same note.
        hinglish = write_note("marks sheet nahi hai", Action.HOLD, reviewer=reviewer)
        assert hinglish.message == theirs

    def test_the_same_kind_of_note_comes_out_in_their_shape(self) -> None:
        reviewer = _reviewer()
        note_style.remember(
            reviewer,
            Action.HOLD,
            "no marks sheet",
            "Hold - marks sheet not attached. Upload it before the deadline.",
        )
        written = write_note("no admit card", Action.HOLD, reviewer=reviewer)
        assert written.message == "Hold - admit card not attached. Upload it before the deadline."
        assert written.source == "your_shape"

    def test_a_thing_that_opened_their_sentence_opens_it_again(self) -> None:
        reviewer = _reviewer()
        note_style.remember(
            reviewer,
            Action.RETURN,
            "undertaking form missing",
            "Undertaking form is missing. Please attach it and send again.",
        )
        written = write_note("fee receipt missing", Action.RETURN, reviewer=reviewer)
        assert written.message == "Fee receipt is missing. Please attach it and send again."

    def test_the_teachers_own_approval_is_theirs_again(self) -> None:
        reviewer = _reviewer()
        theirs = "Approved: All Certifications are valid and confirmed."
        assert note_style.remember(reviewer, Action.APPROVE, "ok all certs good", theirs)
        assert write_note("sab certs sahi hai", Action.APPROVE, reviewer=reviewer).message == theirs
        # About documents rather than certificates, it is not put in their mouth.
        documents = write_note("docs ok", Action.APPROVE, reviewer=reviewer)
        assert documents.source == "standard" and "documents" in documents.message

    def test_an_approval_that_names_nothing_serves_any_approval(self) -> None:
        reviewer = _reviewer()
        note_style.remember(reviewer, Action.APPROVE, "ok all certs good", "Approved. Well done.")
        assert (
            write_note("docs ok", Action.APPROVE, reviewer=reviewer).message
            == "Approved. Well done."
        )

    def test_one_reviewer_and_one_decision_at_a_time(self) -> None:
        reviewer = _reviewer()
        note_style.remember(
            reviewer,
            Action.HOLD,
            "no marks sheet",
            "Hold - marks sheet not attached. Upload it before the deadline.",
        )
        someone_else = write_note("no marks sheet", Action.HOLD, reviewer=_reviewer())
        assert someone_else.source == "standard"
        a_return = write_note("no marks sheet", Action.RETURN, reviewer=reviewer)
        assert a_return.source == "standard" and a_return.message.startswith("Returned")

    def test_taking_the_standard_sentence_forgets_their_earlier_way(self) -> None:
        reviewer = _reviewer()
        note_style.remember(
            reviewer, Action.HOLD, "no marks sheet", "Marks sheet missing, add it now."
        )
        standard = standard_message("no marks sheet", Action.HOLD)
        assert not note_style.remember(reviewer, Action.HOLD, "no marks sheet", standard)
        assert note_style.recall(reviewer, Action.HOLD, "no marks sheet") is None

    def test_the_model_is_shown_how_they_write(self) -> None:
        reviewer = _reviewer()
        theirs = "Not accepted - the internship dates do not match the offer letter."
        note_style.remember(reviewer, Action.REJECT, "dates dont match offer", theirs)
        model = _Model("Not accepted - the internship was not in the sixth semester, as needed.")
        write_note("internship not in 6th sem", Action.REJECT, model=model, reviewer=reviewer)
        assert THEIR_WAY.strip() in model.systems[0] and theirs in model.systems[0]
        assert OPENING.strip() not in model.systems[0]

    def test_without_their_messages_the_standard_opening_is_asked_for(self) -> None:
        model = _Model("Not accepted: The internship was not in the sixth semester.")
        write_note("internship not in 6th sem", Action.REJECT, model=model, reviewer=_reviewer())
        assert OPENING.strip() in model.systems[0]

    def test_a_message_they_wrote_themselves_is_an_example_not_a_reply(self) -> None:
        reviewer = _reviewer()
        own = "Dear student, the stipend proof is needed before this can move."
        assert note_style.remember(reviewer, Action.HOLD, "", own)
        assert note_style.recall(reviewer, Action.HOLD, "stipend proof") is None
        assert [example.message for example in note_style.examples(reviewer, Action.HOLD)] == [own]
        # Shorthand confirmed as typed is not a message to learn from.
        assert not note_style.remember(reviewer, Action.HOLD, "", "no marks sheet")


class TestNothingAboutAStudentIsKept:
    @pytest.mark.parametrize(
        "message",
        [
            "Asha, please add your marks sheet before the deadline.",
            "Please add the marks sheet for 12400001 before the deadline.",
            "Please mail asha.v@example.com the marks sheet.",
            "Please upload it at https://example.org/upload before the deadline.",
            "Please add your marks sheet by 2 October.",
            "Please add your marks sheet by Friday.",
            "The certificate is fake; please add your marks sheet.",
        ],
    )
    def test_a_line_that_could_say_who_it_was_or_would_be_stale_is_not_kept(self, message) -> None:
        reviewer = _reviewer()
        kept = note_style.remember(
            reviewer,
            Action.HOLD,
            "no marks sheet",
            message,
            avoid=["Asha Verma", "12400001", "asha.v@example.com", "9876543210"],
        )
        assert not kept and note_style.lines(reviewer) == []

    def test_a_number_the_reviewer_typed_may_stay(self) -> None:
        reviewer = _reviewer()
        assert note_style.remember(
            reviewer,
            Action.REJECT,
            "cgpa 7.2 below 7.5",
            "Not accepted: a CGPA of 7.2 is below the 7.5 this benefit needs.",
        )

    def test_at_most_so_many_lines_are_kept_and_the_oldest_go(self, monkeypatch) -> None:
        monkeypatch.setattr(note_style, "KEEP_PER_REVIEWER", 3)
        reviewer = _reviewer()
        for thing in ("admit card", "fee receipt", "photo", "undertaking form"):
            note_style.remember(
                reviewer, Action.HOLD, f"no {thing}", f"Hold - {thing} not attached, add it."
            )
        kept = [line["typed"] for line in note_style.lines(reviewer)]
        assert kept == ["no undertaking form", "no photo", "no fee receipt"]


class TestForgetting:
    def test_a_reviewer_forgets_their_own_lines_only(self) -> None:
        reviewer, other = _reviewer(), _reviewer()
        note_style.remember(
            reviewer, Action.HOLD, "no admit card", "Hold - admit card not attached, add it."
        )
        note_style.remember(reviewer, Action.HOLD, "no photo", "Hold - photo not attached, add it.")
        line = note_style.lines(reviewer)[0]["id"]
        assert not note_style.forget(other, line)
        assert note_style.forget(reviewer, line)
        assert len(note_style.lines(reviewer)) == 1
        assert note_style.forget_all(reviewer) == 1 and note_style.lines(reviewer) == []


class TestTheRoutes:
    @pytest.fixture(autouse=True)
    def no_local_model(self, monkeypatch) -> None:
        monkeypatch.setenv("POLISH_LOCAL", "0")

    def _submitted(self, client: TestClient) -> str:
        student = client.post(
            "/api/session", json={"role": "student", "subject_id": "anon-style"}
        ).json()
        headers = {"X-Session-Token": student["token"]}
        note = "I finished the course in January 2026 and scored 78 percent."
        body = sealed_body(
            client,
            headers,
            {
                "category": "nptel_mooc",
                "title": "ML",
                "payload": {"eligibility": [], "packet": {}},
                "identity": {"full_name": "Asha Verma", "registration_number": "12400001"},
                "student_note": note,
                "student_note_english": note,
                "note_confirmed": True,
            },
        )
        nomination = client.post("/api/nominations", json=body, headers=headers).json()["id"]
        ready_to_send(client, headers, nomination)
        client.post(
            f"/api/nominations/{nomination}/actions",
            json={"action": "submit", "confirm": True},
            headers=headers,
        )
        get_store().set_route(nomination, "pool", "", {})
        return nomination

    def _hold(self, client: TestClient, token: str, nomination: str, reason: str) -> int:
        until = (date.today() + timedelta(days=7)).isoformat()
        return client.post(
            f"/api/nominations/{nomination}/actions",
            json={
                "action": "hold",
                "reason": reason,
                "confirm": True,
                "hold_until": until,
                "note_from": "no marks sheet",
            },
            headers={"X-Session-Token": token},
        ).status_code

    def test_a_confirmed_message_is_learned_and_offered_next_time(self) -> None:
        client = TestClient(app)
        committee = client.post(
            "/api/session", json={"role": "committee", "subject_id": "sc-style-learns"}
        ).json()
        token = committee["token"]
        theirs = "Hold - marks sheet not attached. Upload it before the deadline."
        assert self._hold(client, token, self._submitted(client), theirs) == 200

        kept = client.get("/api/review/note-style", headers={"X-Session-Token": token}).json()
        assert [line["message"] for line in kept["lines"]] == [theirs]
        assert kept["lines"][0]["typed"] == "no marks sheet"

        written = client.post(
            "/api/review/note",
            json={
                "nomination_id": self._submitted(client),
                "action": "hold",
                "text": "no marks sheet",
            },
            headers={"X-Session-Token": token},
        ).json()
        assert written["message"] == theirs and written["source"] == "remembered"

    def test_a_message_naming_the_student_is_not_kept(self) -> None:
        client = TestClient(app)
        committee = client.post(
            "/api/session", json={"role": "committee", "subject_id": "sc-style-names"}
        ).json()
        token = committee["token"]
        named = "Asha, the marks sheet is not attached. Upload it before the deadline."
        assert self._hold(client, token, self._submitted(client), named) == 200
        kept = client.get("/api/review/note-style", headers={"X-Session-Token": token}).json()
        assert kept["lines"] == []

    def test_lines_are_forgotten_and_nobody_else_reaches_them(self) -> None:
        client = TestClient(app)
        mine = client.post(
            "/api/session", json={"role": "committee", "subject_id": "sc-style-mine"}
        ).json()["token"]
        theirs = client.post(
            "/api/session", json={"role": "committee", "subject_id": "sc-style-theirs"}
        ).json()["token"]
        assert (
            self._hold(
                client, mine, self._submitted(client), "Marks sheet not attached, add it now."
            )
            == 200
        )
        line = client.get("/api/review/note-style", headers={"X-Session-Token": mine}).json()[
            "lines"
        ][0]

        refused = client.delete(
            f"/api/review/note-style/{line['id']}", headers={"X-Session-Token": theirs}
        )
        assert refused.status_code == 404
        gone = client.delete(
            f"/api/review/note-style/{line['id']}", headers={"X-Session-Token": mine}
        )
        assert gone.status_code == 200
        assert client.delete(
            "/api/review/note-style", headers={"X-Session-Token": mine}
        ).json() == {"forgotten": 0}

    def test_a_student_cannot_open_a_phrasebook(self) -> None:
        client = TestClient(app)
        student = client.post(
            "/api/session", json={"role": "student", "subject_id": "anon-style-peek"}
        ).json()["token"]
        assert (
            client.get("/api/review/note-style", headers={"X-Session-Token": student}).status_code
            == 403
        )
