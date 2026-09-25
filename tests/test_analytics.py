"""The analytics desks: who may count what, and what may never leave a desk.

The claims under test, in the order ``src/analytics/`` states them:

* reach is settled per session: a Head of Department counts their own department,
  the Head of School and the Coordinator of School count everything, and every
  other desk is refused;
* a Head of Department's page, reports and assistant never put a student's name
  beside an outcome - not directly, not through an outcome filter on the "who
  applied most" list, not through a claim title, not through a reason that names
  the student;
* reports are built in memory, carry no live formula, and are recorded when taken;
* the assistant's model chooses from fixed lists only, and every number is the
  server's;
* the rejection summary is checked: no invented number, no name, no verdict word.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from src.analytics import assistant, metrics, reasons, reports
from src.analytics.facts import Filters, build_snapshot
from src.analytics.scope import NotAnAnalyticsDesk, Reach, viewer_for
from src.api.hardening import bucket_for
from src.api.main import app
from src.extraction.providers import ProviderReply
from src.routing.profiles import get_hods
from src.workflow import security_log
from src.workflow.accounts import get_accounts
from src.workflow.identity import StudentIdentity
from src.workflow.models import Action, Role
from src.workflow.store import Session, Store, get_store, set_store

ALPHA = "Department of Alpha Studies"
BETA = "Department of Beta Studies"


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def no_local_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing here loads the model: the tests hand in a stand-in where they want one."""
    monkeypatch.setenv("POLISH_LOCAL", "0")
    assistant.SHELF.clear()


def _account(role: Role, login: str, name: str, **fields) -> str:
    """Create an account and return its handle."""
    account, _ = get_accounts().create(
        role=role, login_id=login, display_name=name, actor_id="team-01", **fields
    )
    return account.subject_id


def _reading(issuer: str, kind: str = "mooc_certificate") -> dict:
    """What Stage A read off one page, as a saved payload holds it."""
    return {
        "document_id": f"doc-{issuer}",
        "document_type": kind,
        "fields": [{"name": "organization", "value": issuer}],
        "verification": {"issuer": issuer, "outcome": "confirmed"},
    }


class World:
    """A small portal: two departments, a few students, every kind of outcome."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.hod_alpha = _account(Role.COMMITTEE, "hod.alpha", "Dr. Alpha",
                                  designation="Head of Department", department=ALPHA)
        self.hod_beta = _account(Role.COMMITTEE, "hod.beta", "Dr. Beta",
                                 designation="Head of Department", department=BETA)
        self.faculty = _account(Role.COMMITTEE, "fac.one", "Mr. Faculty",
                                designation="Faculty Member")
        # One Incharge per category: the suite's demo accounts already hold NPTEL.
        self.incharge = get_accounts().get("incharge.nptel").subject_id
        self.hos = _account(Role.HOS, "hos.one", "Dr. School")
        self.cos = _account(Role.COS, "cos.one", "Dr. Coordinator")
        self.admin = _account(Role.ADMIN, "team.one", "Team")
        self.rahul = self._student("91000001", "Rahul Verma", "hod.alpha")
        self.priya = self._student("91000002", "Priya Nair", "hod.alpha")
        self.karan = self._student("91000003", "Karan Mehta", "hod.beta")
        self.anu = self._student("91000004", "Anu Das", None)

        self.accepted = self._nomination(self.rahul, "Rahul Verma", "91000001", "nptel_mooc",
                                         "NPTEL Deep Learning", "NPTEL", path="accept")
        self.rejected = self._nomination(
            self.rahul, "Rahul Verma", "91000001", "nptel_mooc", "Rahul's second NPTEL", "NPTEL",
            path="reject",
            reason="Rahul Verma's certificate shows no record; 91000001 must give another link.",
        )
        self.returned = self._nomination(
            self.priya, "Priya Nair", "91000002", "internship_beyond_curriculum",
            "Infosys internship", "Infosys",
            path="return", reason="Offer letter missing, attach the completion letter.",
        )
        self.held = self._nomination(
            self.priya, "Priya Nair", "91000002", "internship_beyond_curriculum",
            "=HYPERLINK(\"http://x\")", "TCS",
            path="hold", reason="Add the completion certificate.",
        )
        self.beta_rejected = self._nomination(
            self.karan, "Karan Mehta", "91000003", "grade_upgradation",
            "Hackathon participation", "Smart India Hackathon",
            path="reject", reason="Participation only, no position.", hod=self.hod_beta,
        )
        self.beta_open = self._nomination(self.karan, "Karan Mehta", "91000003", "nptel_mooc",
                                          "NPTEL Cloud", "NPTEL", path="submit", hod=self.hod_beta)
        self.draft = self._nomination(self.anu, "Anu Das", "91000004", "nptel_mooc",
                                      "Private draft title", "NPTEL", path="draft")

    def _student(self, login: str, name: str, hod_login: str | None) -> str:
        handle = _account(Role.STUDENT, login, name)
        if hod_login:
            get_hods().allocate(login, hod_login, "team-01")
        return handle

    def _nomination(self, student, name, registration, category, title, issuer, *, path,
                    reason="", hod=None) -> str:
        record = self.store.create(
            student_id=student,
            category=category,
            title=title,
            payload={"evidence": [_reading(issuer)]},
            identity=StudentIdentity(full_name=name, registration_number=registration),
        )
        if path == "draft":
            return record.id
        committee = hod or self.hod_alpha
        self.store.apply(record.id, Role.STUDENT, student, Action.SUBMIT)
        self.store.set_route(record.id, "assigned", committee, {})
        if path == "accept":
            self.store.apply(record.id, Role.COMMITTEE, committee, Action.APPROVE)
            self.store.apply(record.id, Role.INCHARGE, self.incharge, Action.APPROVE)
        elif path == "reject":
            self.store.apply(record.id, Role.COMMITTEE, committee, Action.REJECT, reason=reason)
        elif path == "return":
            self.store.apply(record.id, Role.COMMITTEE, committee, Action.RETURN, reason=reason)
        elif path == "hold":
            self.store.apply(record.id, Role.COMMITTEE, committee, Action.HOLD, reason=reason,
                             hold_until=datetime.now(UTC) + timedelta(days=3))
        return record.id


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """One database for the module, with the world above in it."""
    previous = get_store()
    store = Store(tmp_path_factory.mktemp("analytics") / "analytics.sqlite")
    set_store(store)
    built = World(store)
    yield built
    store.close()
    set_store(previous)


def viewer(handle: str, role: Role):
    return viewer_for(Session(token="t", role=role, subject_id=handle))


def headers(client: TestClient, role: str, handle: str) -> dict[str, str]:
    response = client.post("/api/session", json={"role": role, "subject_id": handle})
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


class TestReach:
    """Who may count what, settled from the session alone."""

    def test_the_school_desks_count_everything(self, world: World) -> None:
        for handle, role in ((world.hos, Role.HOS), (world.cos, Role.COS)):
            seen = build_snapshot(viewer(handle, role))
            assert seen.viewer.reach is Reach.SCHOOL
            assert {fact.nomination_id for fact in seen.nominations} >= {
                world.accepted, world.beta_rejected, world.beta_open, world.draft,
            }

    def test_a_head_of_department_counts_their_own_department_only(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hod_alpha, Role.COMMITTEE))
        assert seen.viewer.reach is Reach.DEPARTMENT
        assert seen.viewer.department == ALPHA
        ids = {fact.nomination_id for fact in seen.nominations}
        assert world.accepted in ids and world.held in ids
        assert world.beta_rejected not in ids and world.beta_open not in ids
        assert seen.reach_registered == 2
        assert seen.school_registered >= 4

    @pytest.mark.parametrize("role", [Role.INCHARGE, Role.STUDENT, Role.ADMIN])
    def test_every_other_desk_is_refused(self, world: World, role: Role) -> None:
        handle = {
            Role.INCHARGE: world.incharge, Role.STUDENT: world.rahul, Role.ADMIN: world.admin
        }[role]
        with pytest.raises(NotAnAnalyticsDesk):
            viewer(handle, role)

    def test_a_faculty_member_is_refused(self, world: World) -> None:
        with pytest.raises(NotAnAnalyticsDesk):
            viewer(world.faculty, Role.COMMITTEE)

    def test_the_routes_follow_the_same_reach(self, client: TestClient, world: World) -> None:
        hos = headers(client, "hos", world.hos)
        cos = headers(client, "cos", world.cos)
        assert client.get("/api/analytics/overview", headers=hos).status_code == 200
        assert client.get("/api/analytics/overview", headers=cos).status_code == 200
        hod = headers(client, "committee", world.hod_alpha)
        body = client.get("/api/analytics/overview", headers=hod).json()
        assert body["viewer"]["reach"] == "department" and body["by_department"] == []
        others = (("committee", world.faculty), ("student", world.rahul), ("admin", world.admin))
        for role, handle in others:
            signed_in = headers(client, role, handle)
            assert client.get("/api/analytics/overview", headers=signed_in).status_code == 403

    def test_a_head_of_department_cannot_ask_for_another_department(
        self, client: TestClient, world: World
    ) -> None:
        hod = headers(client, "committee", world.hod_alpha)
        refused = client.get("/api/analytics/overview", params={"department": BETA}, headers=hod)
        assert refused.status_code == 403

    def test_unknown_filters_are_refused_not_ignored(
        self, client: TestClient, world: World
    ) -> None:
        hos = headers(client, "hos", world.hos)
        for params in ({"category": "nonsense"}, {"outcome": "approved"}, {"period": "forever"},
                       {"department": "Nowhere"}):
            response = client.get("/api/analytics/overview", params=params, headers=hos)
            assert response.status_code == 422


class TestNoNamesBesideOutcomesForAHead:
    """design rules §2 rule 8, as decided with the author on 25 September 2026."""

    def test_who_applied_most_carries_counts_only(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hod_alpha, Role.COMMITTEE))
        rows = metrics.applicants(seen)
        assert rows and all("rejected" not in row and "accepted" not in row for row in rows)

    def test_an_outcome_filter_cannot_turn_it_into_most_rejected(self, world: World) -> None:
        whole = build_snapshot(viewer(world.hod_alpha, Role.COMMITTEE))
        narrowed = whole.narrowed(Filters(outcomes=frozenset({"rejected"})))
        assert metrics.applicants(narrowed) == metrics.applicants(whole)

    def test_the_school_desks_do_see_outcomes_beside_names(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hos, Role.HOS))
        rahul = next(row for row in metrics.applicants(seen) if row["name"] == "Rahul Verma")
        assert rahul["accepted"] == 1 and rahul["rejected"] == 1

    def test_the_student_routes_are_the_school_desks_only(
        self, client: TestClient, world: World
    ) -> None:
        hod = headers(client, "committee", world.hod_alpha)
        assert client.get("/api/analytics/students", headers=hod).status_code == 403
        assert client.get("/api/analytics/students/91000001", headers=hod).status_code == 403
        hos = headers(client, "hos", world.hos)
        record = client.get("/api/analytics/students/91000001", headers=hos).json()
        assert record["name"] == "Rahul Verma" and len(record["nominations"]) == 2

    def test_a_heads_nominations_report_has_no_names_titles_or_numbers(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hod_alpha, Role.COMMITTEE))
        table = reports.nominations_table(seen)
        keys = {column.key for column in table.columns}
        assert not keys & {"student", "registration_number", "claim", "programme"}
        written = " ".join(str(value) for row in table.rows for value in row.values())
        for private in ("Rahul", "Verma", "91000001", "Priya", "Rahul's second NPTEL"):
            assert private not in written

    def test_reasons_are_redacted_everywhere_a_head_reads_them(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hod_alpha, Role.COMMITTEE))
        themes = metrics.reasons(seen)["themes"]
        examples = " ".join(example for theme in themes for example in theme["examples"])
        assert "Rahul" not in examples and "91000001" not in examples
        assert "the student" in examples

    def test_the_students_report_is_not_a_heads(self, client: TestClient, world: World) -> None:
        hod = headers(client, "committee", world.hod_alpha)
        refused = client.get("/api/analytics/report", params={"kind": "students"}, headers=hod)
        assert refused.status_code == 404
        assert "students" not in {kind["key"] for kind in reports.available(Reach.DEPARTMENT)}

    def test_drafts_are_counted_never_listed(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hos, Role.HOS))
        assert metrics.headline(seen)["drafts"] >= 1
        listed = reports.nominations_table(seen)
        assert all(row["claim"] != "Private draft title" for row in listed.rows)


class TestFigures:
    """The counts the page shows."""

    def test_outcomes_are_counted_once_each(self, world: World) -> None:
        top = metrics.headline(build_snapshot(viewer(world.hos, Role.HOS)))
        assert top["accepted"] >= 1 and top["rejected"] >= 2
        assert top["returned"] >= 1 and top["on_hold"] >= 1 and top["in_review"] >= 1
        assert top["acceptance_rate"] == pytest.approx(top["accepted"] / top["decided"], abs=1e-4)

    def test_what_gets_accepted_names_every_categorys_issuers(self, world: World) -> None:
        found = metrics.accepted_most(build_snapshot(viewer(world.hos, Role.HOS)))
        issuers = {row["name"] for category in found["categories"] for row in category["issuers"]}
        assert {"NPTEL", "Infosys", "Smart India Hackathon"} <= issuers

    def test_the_timeline_counts_a_submission_once(self, world: World) -> None:
        line = metrics.timeline(build_snapshot(viewer(world.hos, Role.HOS)))
        submitted = sum(bucket["submitted"] for bucket in line["buckets"])
        assert submitted == len(metrics.submitted(build_snapshot(viewer(world.hos, Role.HOS))))

    def test_holds_are_counted_as_on_hold(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hos, Role.HOS))
        held = next(fact for fact in seen.nominations if fact.nomination_id == world.held)
        assert held.outcome == "on_hold" and held.hold_until is not None
        assert held.reason == "Add the completion certificate."


class TestReports:
    """Files built in memory, legal, guarded and recorded."""

    def test_the_master_workbook_opens_with_its_cover_and_charts(self, world: World) -> None:
        built = reports.build("master", build_snapshot(viewer(world.hos, Role.HOS)))
        book = load_workbook(io.BytesIO(built.body))
        assert book.sheetnames[0] == "Overview"
        assert "Nominations" in book.sheetnames and "Students" in book.sheetnames
        assert sum(len(sheet._charts) for sheet in book.worksheets) >= 3

    def test_a_typed_formula_is_written_as_text(self, world: World) -> None:
        seen = build_snapshot(viewer(world.hos, Role.HOS))
        book = load_workbook(io.BytesIO(reports.build("nominations", seen).body))
        cells = [cell for row in book["Nominations"].iter_rows() for cell in row]
        formula = [
            cell
            for cell in cells
            if isinstance(cell.value, str) and cell.value.startswith("=HYPERLINK")
        ]
        assert formula and all(cell.data_type == "s" for cell in formula)
        text = reports.build("nominations", seen, "csv").body.decode("utf-8-sig")
        assert "'=HYPERLINK" in text
        assert next(csv.reader(io.StringIO(text)))[0] == "Registration number"

    def test_the_master_report_in_csv_is_a_zip_of_sheets(self, world: World) -> None:
        built = reports.build("master", build_snapshot(viewer(world.hos, Role.HOS)), "csv")
        assert built.filename.endswith(".zip")
        names = zipfile.ZipFile(io.BytesIO(built.body)).namelist()
        assert any(name.endswith("nominations.csv") for name in names)

    def test_a_download_is_recorded_with_who_took_it(
        self, client: TestClient, world: World
    ) -> None:
        hos = headers(client, "hos", world.hos)
        response = client.get("/api/analytics/report", params={"kind": "master"}, headers=hos)
        assert response.status_code == 200
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.headers["cache-control"] == "no-store"
        logged = security_log.get_security_log().recent(limit=20)
        assert any(
            entry["kind"] == "report_downloaded" and world.hos in entry["subject"]
            for entry in logged
        )

    def test_reports_draw_from_the_report_bucket(self) -> None:
        assert bucket_for("GET", "/api/analytics/report").name == "report"
        assert bucket_for("GET", "/api/analytics/files/abc").name == "report"
        assert bucket_for("POST", "/api/analytics/ask").name == "model"
        assert bucket_for("POST", "/api/analytics/reasons/summary").name == "model"


class _Model:
    """Stands in for the local model: answers with a fixed object and counts calls."""

    def __init__(self, payload: dict | None) -> None:
        self.payload = payload
        self.calls = 0
        self.prompts: list[str] = []

    def fast_model(self) -> str:
        return "stand-in"

    def respond(self, system, prompt, schema, model, instruction=None) -> ProviderReply:
        self.calls += 1
        self.prompts.append(system + "\n" + prompt)
        return ProviderReply(payload=self.payload)


DEPARTMENTS = ["School of Computer Science and Engineering", "School of Mechanical Engineering"]
FIXTURE = Path(__file__).parent / "fixtures" / "assistant_questions.json"
TODAY = date(2026, 9, 25)


class TestReadingQuestions:
    """The keyword reading: always available, and the fallback."""

    @pytest.mark.parametrize(
        ("question", "topic", "categories", "outcomes", "output"),
        [
            ("mujhe CSE ke rejected NPTEL ka designed excel chahiye", "nominations",
             ("nptel_mooc",), ("rejected",), "xlsx"),
            ("which teacher decided the most last month", "staff", (), (), "screen"),
            ("internship kyun reject ho rahe hai", "reasons", ("internship_beyond_curriculum",),
             ("rejected",), "screen"),
            ("give me the master report", "master", (), (), "screen"),
            ("what gets accepted most in internship", "accepted",
             ("internship_beyond_curriculum",), (), "screen"),
            ("plain excel of grade upgradation on hold", "nominations", ("grade_upgradation",),
             ("on_hold",), "xlsx"),
            ("NPTEL accepted in september as csv", "nominations", ("nptel_mooc",),
             ("accepted",), "csv"),
        ],
    )
    def test_questions_are_read(self, question, topic, categories, outcomes, output) -> None:
        read = assistant.read_by_keywords(question, DEPARTMENTS, TODAY)
        got = (read.topic, read.categories, read.outcomes, read.output)
        assert got == (topic, categories, outcomes, output)

    def test_initials_name_a_department_but_me_does_not(self) -> None:
        cse = assistant.read_by_keywords("CSE students", DEPARTMENTS, TODAY)
        assert cse.departments == ("School of Computer Science and Engineering",)
        me = assistant.read_by_keywords("give me the timeline", DEPARTMENTS, TODAY)
        assert me.departments == ()

    def test_a_month_becomes_its_dates_and_may_stays_a_word(self) -> None:
        september = assistant.read_by_keywords("accepted in september", DEPARTMENTS, TODAY)
        assert (september.start, september.end) == (date(2026, 9, 1), date(2026, 9, 30))
        polite = assistant.read_by_keywords("may I see the timeline", DEPARTMENTS, TODAY)
        assert polite.period == "all"


class TestTheModelChoosesFromListsOnly:
    """Whatever the model says, only listed values survive; the numbers are the server's."""

    def test_unknown_values_are_dropped_and_said(self, world: World) -> None:
        model = _Model({"topic": "categories", "categories": ["nptel_mooc", "free_money"],
                        "outcomes": ["approved"], "departments": ["Mars"], "period": "all",
                        "output": "screen"})
        read = assistant.read("kuch dikhao", DEPARTMENTS, TODAY, Reach.SCHOOL, model=model)
        assert read.method == "assistant"
        assert read.request.categories == ("nptel_mooc",)
        assert read.request.outcomes == () and read.request.departments == ()
        assert any("free_money" in note for note in read.notes)

    def test_a_question_the_rules_can_place_never_waits_for_the_model(self) -> None:
        model = _Model({"topic": "overview"})
        read = assistant.read(
            "NPTEL rejected in CSE", DEPARTMENTS, TODAY, Reach.SCHOOL, model=model
        )
        assert read.method == "keywords" and model.calls == 0

    def test_the_question_set_stays_read(self) -> None:
        """The keyword reading on the benchmark's own questions (scripts/benchmark_assistant.py).

        Its rules were written against these questions, so this guards against a
        regression rather than proving accuracy on questions nobody has asked yet.
        """
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        today = date.fromisoformat(fixture["today"])
        exact = 0
        for item in fixture["questions"]:
            got = assistant.read_by_keywords(item["q"], fixture["departments"], today)
            fields = {
                "topic": got.topic,
                "categories": sorted(got.categories),
                "outcomes": sorted(got.outcomes),
                "departments": sorted(got.departments),
                "period": got.period,
                "output": got.output,
            }
            want = {
                key: sorted(item[key]) if isinstance(item[key], list) else item[key]
                for key in fields
            }
            exact += fields == want
        assert exact >= len(fixture["questions"]) - 1

    def test_the_model_is_never_shown_a_row(self, world: World) -> None:
        model = _Model({"topic": "overview"})
        assistant.answer("how many were rejected", build_snapshot(viewer(world.hos, Role.HOS)),
                         today=TODAY, model=model)
        shown = " ".join(model.prompts)
        for private in ("Rahul", "91000001", "Priya", "Infosys internship"):
            assert private not in shown

    def test_a_head_asking_for_students_gets_counts_and_is_told(self, world: World) -> None:
        answered = assistant.answer("which students were rejected most",
                                    build_snapshot(viewer(world.hod_alpha, Role.COMMITTEE)),
                                    today=TODAY, model=_Model(None))
        assert answered.table is not None
        assert "Rejected" not in answered.table["columns"]
        assert any(
            "without outcomes" in note or "never shows who was rejected" in note
            for note in answered.notes
        )

    def test_a_file_is_held_for_the_desk_that_asked(self, client: TestClient, world: World) -> None:
        hos = headers(client, "hos", world.hos)
        cos = headers(client, "cos", world.cos)
        question = {"question": "master report as excel"}
        body = client.post("/api/analytics/ask", json=question, headers=hos).json()
        token = body["file"]["token"]
        assert client.get(f"/api/analytics/files/{token}", headers=hos).status_code == 200
        assert client.get(f"/api/analytics/files/{token}", headers=cos).status_code == 404


class TestTheSummaryIsChecked:
    """The model writes; the checks decide what anyone reads."""

    def _request(self, world: World):
        seen = build_snapshot(viewer(world.hos, Role.HOS))
        return reasons.SummaryRequest(reasons=metrics.reasons_of(seen), scope="test",
                                      names=metrics.student_names(seen))

    def test_invented_numbers_names_and_verdicts_are_dropped(self, world: World) -> None:
        reasons.clear_cache()
        model = _Model({
            "summary": "Most rejections lacked proof. 87 students failed. Rahul was careless. "
                       "One certificate looked fake.",
            "points": ["Proof was missing", "12345 cases were late"],
            "advice": ["Attach the completion letter before applying"],
        })
        written = reasons.summarise(self._request(world), model=model)
        assert written.method == "assistant"
        assert written.text == "Most rejections lacked proof."
        assert written.points == ("Proof was missing",)
        assert written.dropped == 4

    def test_a_written_summary_is_kept_and_not_asked_for_twice(self, world: World) -> None:
        reasons.clear_cache()
        model = _Model({"summary": "Proof was often missing.", "points": [], "advice": []})
        request = self._request(world)
        reasons.summarise(request, model=model)
        reasons.summarise(request, model=model)
        assert model.calls == 1

    def test_with_the_model_off_the_counts_speak(self, world: World) -> None:
        reasons.clear_cache()
        written = reasons.summarise(self._request(world), model=None)
        assert written.method == "rules"
        assert "rejected" in written.text

    def test_names_are_out_of_the_prompt(self, world: World) -> None:
        reasons.clear_cache()
        model = _Model({"summary": "Fine.", "points": [], "advice": []})
        reasons.summarise(self._request(world), model=model)
        assert "Rahul" not in model.prompts[0] and "91000001" not in model.prompts[0]
