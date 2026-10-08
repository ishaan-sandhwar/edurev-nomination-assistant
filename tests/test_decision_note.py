"""A reviewer's few words written out for the student, and everything that may not happen to them.

The writing assistant saves a desk working through a hundred forms from typing each
message out. What it may never do is add a fact, judge a document, or send anything:
the reviewer's own words come back whenever the written version fails a check, and
the decision is still confirmed through the action route (design rules §2, rules 2
and 6).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.hardening import bucket_for
from src.api.main import app
from src.committee.decision_note import standard_message, tidy, write_note
from src.extraction.providers import ProviderReply
from src.workflow.grant import Grant
from src.workflow.models import Action, Role
from src.workflow.store import get_store
from tests.ready import READY_IDENTITY, ready_to_send
from tests.sealing import sealed_body


class _Model:
    def __init__(self, message: object) -> None:
        self.message = message
        self.prompts: list[str] = []

    def fast_model(self) -> str:
        return "stand-in"

    def respond(self, system, prompt, schema, model, instruction=None) -> ProviderReply:
        self.prompts.append(prompt)
        if self.message is None:
            return ProviderReply(error="no reply")
        return ProviderReply(payload={"message": self.message})


class _Recording(_Model):
    """The stand-in model, keeping the system prompt it was given as well."""

    def __init__(self, message: object) -> None:
        super().__init__(message)
        self.systems: list[str] = []

    def respond(self, system, prompt, schema, model, instruction=None) -> ProviderReply:
        self.systems.append(system)
        return super().respond(system, prompt, schema, model, instruction)


class TestTheCommitteePassesItOn:
    """The Standing Committee's approval passes a nomination on; the Incharge decides.

    "accepted ca only", typed by a Head of Department passing a Grade Upgradation
    claim with an exemption from the CAs only, reached the student as below
    (8 October 2026): approved, a CA "certificate", and the "only" gone.
    """

    THE_REPLY = (
        "Your application for Grade Upgradation has been approved. Your CA certificate has "
        "been accepted, and you will now be passed on to the next desk for further processing."
    )

    def test_that_reply_is_not_offered(self) -> None:
        written = write_note(
            "accepted ca only", Action.APPROVE, "Grade Upgradation",
            model=_Model(self.THE_REPLY), desk=Role.COMMITTEE,
        )
        assert written.method == "kept"
        assert "Category Incharge decides" in written.note

    def test_a_dropped_only_sends_the_words_back(self) -> None:
        written = write_note(
            "accepted ca only", Action.APPROVE,
            model=_Model("Accepted for the Continuous Assessments."), desk=Role.COMMITTEE,
        )
        assert written.method == "kept" and '"only"' in written.note

    def test_a_document_the_reviewer_never_named_sends_the_words_back(self) -> None:
        written = write_note(
            "accepted ca only", Action.APPROVE,
            model=_Model("Approved: Your CA certificate was accepted only."), desk=Role.INCHARGE,
        )
        assert written.method == "kept" and "certificate" in written.note

    def test_a_faithful_message_opens_on_being_passed_on(self) -> None:
        model = _Recording("Accepted for the Continuous Assessments (CAs) only.")
        written = write_note(
            "accepted ca only", Action.APPROVE, "Grade Upgradation",
            model=model, desk=Role.COMMITTEE,
        )
        assert written.method == "assistant"
        assert written.message == (
            "Passed to the Category Incharge: Accepted for the Continuous Assessments (CAs) only."
        )
        assert "passed by the Standing Committee to the Category Incharge" in model.prompts[0]
        assert '"message": "Approved:' not in model.systems[0]
        assert "CA: a Continuous Assessment" in model.systems[0]

    def test_the_incharges_approval_is_still_an_approval(self) -> None:
        written = write_note(
            "accepted ca only", Action.APPROVE,
            model=_Model("Approved: Accepted for the Continuous Assessments (CAs) only."),
            desk=Role.INCHARGE,
        )
        assert written.method == "assistant" and written.message.startswith("Approved:")

    def test_the_standard_phrase_opens_on_being_passed_on(self) -> None:
        assert standard_message("ok all certs good", Action.APPROVE, Role.COMMITTEE) == (
            "Passed to the Category Incharge: All your certificates were checked and are in order."
        )
        assert standard_message("ok all certs good", Action.APPROVE).startswith("Approved:")


EVERY_CA = Grant(exemption="all_ca", course="CSE326")
SOME_CAS = Grant(exemption="some_ca", course="MTH302", cas=(1, 2))


class TestWrittenFromTheGrant:
    """A note that says no more than how much of the course is written from the grant.

    On 8 October 2026 "aceepted for ca full" came back as "one Continuous Assessment
    (CA) only" and "accepted for ca" as the same three words, while the grant - how
    much of which course - sat picked in the same box.
    """

    @pytest.mark.parametrize("typed", ["aceepted for ca full", "accepted ca only", "ok", "ca full"])
    def test_the_committees_pass_says_what_it_put_forward(self, typed: str) -> None:
        model = _Model("unused")
        written = write_note(typed, Action.APPROVE, model=model, desk=Role.COMMITTEE,
                             grant=EVERY_CA)
        assert written.source == "grant" and written.method == "assistant"
        assert written.message == (
            "Passed to the Category Incharge: The Standing Committee put forward exemption "
            "from every CA (Continuous Assessment) of CSE326; the Category Incharge makes the "
            "final decision."
        )
        assert model.prompts == [], "the model is not asked what the grant already says"

    @pytest.mark.parametrize("typed", ["accepted for ca", "ca for mth302 approved", "aprooved"])
    def test_the_incharges_acceptance_says_what_was_granted(self, typed: str) -> None:
        written = write_note(typed, Action.APPROVE, model=_Model("unused"), desk=Role.INCHARGE,
                             grant=SOME_CAS)
        assert written.message == (
            "Approved: Exemption from CA 1 and CA 2 (Continuous Assessments) of MTH302."
        )

    def test_the_whole_course(self) -> None:
        written = write_note("accepted", Action.APPROVE, desk=Role.INCHARGE,
                             grant=Grant(exemption="course", course="CSE326"))
        assert written.message == "Approved: Exemption from the whole course CSE326."

    def test_a_note_that_says_more_goes_to_the_model_with_the_grant_beside_it(self) -> None:
        model = _Model("Approved: Accepted for every CA of CSE326, with thanks for the work.")
        written = write_note("accepted ca, nice work on the project", Action.APPROVE,
                             model=model, desk=Role.INCHARGE, grant=EVERY_CA)
        assert written.source == "model"
        assert "What is granted: Every CA of CSE326 exempted" in model.prompts[0]

    def test_a_benefit_that_is_not_a_course_is_not_written_from_the_grant(self) -> None:
        model = _Model("Approved: All your certificates were checked.")
        written = write_note("accepted ok all fine", Action.APPROVE, model=model,
                             desk=Role.INCHARGE, grant=Grant(exemption="none"))
        assert written.source != "grant"


class TestWhatTheModelMayNotAdd:
    @pytest.mark.parametrize(
        ("reply", "why"),
        [
            ("Approved: Accepted for one Continuous Assessment (CA).", "number"),
            ("Approved: Accepted for the Continuous Assessments (CAs) only.", "narrows"),
            ("Approved: Accepted for the CAs. Please submit the remaining documents.", "asked"),
        ],
    )
    def test_a_scope_or_an_errand_the_reviewer_never_wrote(self, reply: str, why: str) -> None:
        written = write_note("aceepted for ca full", Action.APPROVE, model=_Model(reply),
                             desk=Role.INCHARGE)
        assert written.method == "kept" and why in written.note

    def test_the_opening_alone_is_not_writing_anything_out(self) -> None:
        written = write_note("accepted for ca", Action.APPROVE,
                             model=_Model("Approved: Accepted for CA."), desk=Role.INCHARGE)
        assert written.method == "kept" and "only repeated your words" in written.note


class TestWriting:
    def test_a_few_words_become_a_message(self) -> None:
        model = _Model(
            "Not accepted: The certificate is from a course that is not on the list."
        )
        written = write_note(
            "reject, course not on the list", Action.REJECT, "NPTEL / Proctored MOOC", model=model
        )
        assert written.method == "assistant" and written.changed
        assert "not on the list" in written.message
        assert "rejected" in model.prompts[0] and "NPTEL" in model.prompts[0]

    def test_a_number_the_reviewer_wrote_must_survive(self) -> None:
        model = _Model("Your CGPA is below the minimum.")
        written = write_note("cgpa 7.2 below 7.5", Action.REJECT, model=model)
        assert written.method == "kept" and written.message == "Cgpa 7.2 below 7.5."

    def test_no_new_number_may_appear(self) -> None:
        written = write_note("stipend too low", Action.REJECT,
                             model=_Model("Your stipend of Rs 5000 is below the minimum."))
        assert written.method == "kept"

    def test_the_writer_may_not_judge_a_document(self) -> None:
        written = write_note("no record at issuer", Action.REJECT,
                             model=_Model("The certificate appears to be fake."))
        assert written.method == "kept" and "judged a document" in written.note

    def test_a_reviewer_who_writes_a_verdict_is_told_the_portal_does_not(self) -> None:
        written = write_note("forged certificate", Action.REJECT,
                             model=_Model("Your certificate is forged."))
        assert written.method == "kept" and "could not be accepted as proof" in written.note

    def test_with_the_model_off_the_words_are_kept_and_tidied(self, monkeypatch) -> None:
        monkeypatch.setenv("POLISH_LOCAL", "0")
        written = write_note("dates differ from the offer letter", Action.HOLD)
        assert written.method == "kept" and written.message == "Dates differ from the offer letter."

    def test_no_answer_keeps_the_words(self) -> None:
        written = write_note("receipt amount differs", Action.HOLD, model=_Model(None))
        assert written.method == "kept"

    def test_a_busy_card_answers_at_once_with_the_words_kept(self, monkeypatch) -> None:
        from src.committee import local_polish

        busy = ProviderReply(error=local_polish.BUSY)
        monkeypatch.setattr(local_polish, "respond_within", lambda *args, **kwargs: busy)
        written = write_note("internship not in 6th sem", Action.REJECT, model=_Model("unused"))
        assert written.method == "kept" and "busy" in written.note

    def test_the_card_is_waited_for_only_so_long(self) -> None:
        from src.committee import local_polish

        polisher = local_polish.LocalPolisher.__new__(local_polish.LocalPolisher)
        with local_polish._GENERATE:
            reply = local_polish.respond_within(polisher, 0.05, "system", "prompt", {}, "model")
        assert reply.error == local_polish.BUSY

    def test_tidy(self) -> None:
        assert tidy("  add   the receipt ") == "Add the receipt."
        assert tidy("Done!") == "Done!"


class TestTheRoute:
    @pytest.fixture(autouse=True)
    def no_local_model(self, monkeypatch) -> None:
        monkeypatch.setenv("POLISH_LOCAL", "0")

    def _submitted(self, client: TestClient) -> str:
        student = client.post(
            "/api/session", json={"role": "student", "subject_id": "anon-note"}
        ).json()
        headers = {"X-Session-Token": student["token"]}
        note = "I finished the course in January 2026 and scored 78 percent."
        body = sealed_body(client, headers, {
            "category": "nptel_mooc", "title": "ML", "payload": {"eligibility": [], "packet": {}},
            "student_note": note, "student_note_english": note, "note_confirmed": True,
            "identity": READY_IDENTITY,
        })
        nomination = client.post("/api/nominations", json=body, headers=headers).json()["id"]
        ready_to_send(client, headers, nomination)
        client.post(f"/api/nominations/{nomination}/actions",
                    json={"action": "submit", "confirm": True}, headers=headers)
        get_store().set_route(nomination, "pool", "", {})
        return nomination

    def test_a_reviewer_gets_text_back_and_nothing_moves(self) -> None:
        client = TestClient(app)
        nomination = self._submitted(client)
        committee = client.post(
            "/api/session", json={"role": "committee", "subject_id": "sc-note"}
        ).json()
        response = client.post(
            "/api/review/note",
            json={"nomination_id": nomination, "action": "reject", "text": "no proof"},
            headers={"X-Session-Token": committee["token"]},
        )
        assert response.status_code == 200
        # A standard phrase, written out on the server with the model switched off.
        assert response.json()["message"] == (
            "Not accepted: The nomination did not include proof of the achievement."
        )
        assert get_store().get(nomination).stage.value == "committee_review"

    def test_a_student_is_refused_and_an_unseen_nomination_is_not_found(self) -> None:
        client = TestClient(app)
        nomination = self._submitted(client)
        student = client.post(
            "/api/session", json={"role": "student", "subject_id": "anon-other"}
        ).json()
        refused = client.post(
            "/api/review/note",
            json={"nomination_id": nomination, "action": "reject", "text": "no proof"},
            headers={"X-Session-Token": student["token"]},
        )
        assert refused.status_code == 403
        incharge = client.post(
            "/api/session",
            json={"role": "incharge", "subject_id": "incharge-x", "category": "nptel_mooc"},
        ).json()
        unseen = client.post(
            "/api/review/note",
            json={"nomination_id": nomination, "action": "reject", "text": "no proof"},
            headers={"X-Session-Token": incharge["token"]},
        )
        assert unseen.status_code == 404

    def test_it_draws_from_the_model_bucket(self) -> None:
        assert bucket_for("POST", "/api/review/note").name == "model"
