"""Routing a submitted nomination to one Head of Department.

The rules under test are the faculty's own (23 September 2026), in the order
``src/routing/assign.py`` states them:

* an administrative document goes to the student's own Head of Department, only;
* anything else goes by subject domain, to a Head of Department covering it;
* the student's own Head of Department takes it whenever they cover the domain,
  whatever they already hold;
* otherwise the best match with room, at most ``PORTAL_HOD_CAPACITY`` each;
* everyone full: it waits, unseen, and moves on its own when room opens;
* nobody for the domain: the student's own, else the whole Committee.

Every test here runs on a database of its own, so the Heads of Department it makes
never receive another file's nominations.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.routing import assign
from src.routing.assign import Decision, RoutingInput, decide
from src.routing.profiles import HodCard, Statement, get_hods
from src.routing.statements import read_statement
from src.workflow.accounts import get_accounts
from src.workflow.models import Role
from src.workflow.store import Store, get_store, set_store
from tests.pdf_builder import make_pdf
from tests.sealing import sealed_body

NOTE = "I finished the course in the January 2026 session and scored 78 percent."


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def own_database(tmp_path):
    """A database per test: the Heads of Department made here stay here."""
    previous = get_store()
    store = Store(tmp_path / "routing.sqlite")
    set_store(store)
    yield store
    store.close()
    set_store(previous)


def sign_in(client: TestClient, role: str, subject: str) -> dict[str, str]:
    """A session through the developer door, for a handle an account already holds."""
    response = client.post("/api/session", json={"role": role, "subject_id": subject})
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def make_hod(login: str, domains: list[str], courses=(), statements=()) -> str:
    """A Head of Department account with a profile. Returns the handle."""
    account, _ = get_accounts().create(
        role=Role.COMMITTEE,
        login_id=login,
        display_name=f"Dr. {login}",
        designation="Head of Department",
        actor_id="team-01",
    )
    hods = get_hods()
    hods.set_domains(account.subject_id, domains, "admin", "team-01")
    for code, name in courses:
        hods.add_course(account.subject_id, code, name, "admin", "team-01")
    for text in statements:
        hods.add_statement(account.subject_id, text, "admin", "team-01")
    return account.subject_id


def make_student(login: str, hod_login: str | None = None) -> str:
    """A student account, allocated to a Head of Department when one is named."""
    account, _ = get_accounts().create(
        role=Role.STUDENT, login_id=login, display_name=f"Student {login}", actor_id="team-01"
    )
    if hod_login:
        get_hods().allocate(login, hod_login, "team-01")
    return account.subject_id


def reading(document_type: str, title: str) -> dict:
    """One page's reading, as /api/extract would have returned it."""
    return {
        "document_id": f"doc-{abs(hash((document_type, title))) % 10**8}",
        "document_type": document_type,
        "fields": [{"name": "course_title", "value": title}],
    }


def submit(
    client: TestClient,
    student: str,
    title: str,
    readings: list[dict],
    category: str = "grade_upgradation",
) -> str:
    """Save a sealed draft carrying these readings, submit it, and return its id."""
    headers = sign_in(client, "student", student)
    body = sealed_body(
        client,
        headers,
        {
            "category": category,
            "title": title,
            "payload": {"eligibility": [], "packet": {}, "evidence": readings},
            "student_note": NOTE,
            "student_note_english": NOTE,
            "note_confirmed": True,
        },
    )
    created = client.post("/api/nominations", json=body, headers=headers)
    assert created.status_code == 201, created.text
    nomination = created.json()["id"]
    moved = client.post(
        f"/api/nominations/{nomination}/actions",
        json={"action": "submit", "confirm": True},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text
    return nomination


def queue(client: TestClient, subject: str) -> list[str]:
    """The ids a Committee member's queue lists."""
    body = client.get("/api/nominations", headers=sign_in(client, "committee", subject)).json()
    return [item["id"] for item in body["nominations"]]


# ---------------------------------------------------------------------------
# The decision itself, without a database
# ---------------------------------------------------------------------------


def card(subject: str, domains: tuple[str, ...], courses=(), statements=(), active=True):
    return HodCard(
        subject_id=subject,
        login_id=subject,
        name=subject,
        department="",
        active=active,
        domains=domains,
        courses=tuple(courses),
        statements=tuple(
            Statement(f"s{index}", text, read_statement(text), "", "")
            for index, text in enumerate(statements)
        ),
    )


def source(text: str, types=("mooc_certificate",), category="grade_upgradation", codes=()):
    return RoutingInput("n1", "anon-s", category, text, tuple(types), tuple(codes))


class TestTheDecision:
    AI_A = card("hod-a", ("ai_ml",))
    AI_B = card("hod-b", ("ai_ml",))
    IOT = card("hod-iot", ("iot_embedded",))

    def test_a_domain_claim_goes_to_a_head_of_department_covering_it(self) -> None:
        decision = decide(
            source("AWS Certified Machine Learning Specialty"),
            [self.IOT, self.AI_A],
            None,
            {},
            10,
        )
        assert (decision.state, decision.assigned_to) == ("assigned", "hod-a")
        assert decision.routing["domain"] == "ai_ml"
        assert "machine learning" in " ".join(decision.routing["matched"])

    def test_the_students_own_head_of_department_takes_it_whatever_they_hold(self) -> None:
        decision = decide(
            source("Deep Learning Specialization"),
            [self.AI_A, self.AI_B],
            "hod-b",
            {"hod-b": 50},
            10,
        )
        assert decision.assigned_to == "hod-b" and decision.routing["own_hod"]

    def test_past_the_limit_the_next_in_the_domain_takes_it(self) -> None:
        decision = decide(
            source("Machine Learning with TensorFlow"),
            [self.AI_A, self.AI_B],
            None,
            {"hod-a": 10, "hod-b": 3},
            10,
        )
        assert decision.assigned_to == "hod-b"

    def test_everyone_full_means_it_waits(self) -> None:
        decision = decide(
            source("Machine Learning with TensorFlow"),
            [self.AI_A, self.AI_B],
            None,
            {"hod-a": 10, "hod-b": 10},
            10,
        )
        assert decision.state == "waiting" and decision.assigned_to == ""

    def test_the_best_match_is_the_one_who_teaches_the_course(self) -> None:
        teacher = card("hod-t", ("ai_ml",), courses=[("INT395", "Machine Learning")])
        decision = decide(
            source("Machine Learning course certificate", codes=("INT395",)),
            [self.AI_A, teacher],
            None,
            {"hod-a": 0, "hod-t": 5},
            10,
        )
        assert decision.assigned_to == "hod-t"
        assert decision.routing["shared_courses"] == ["INT395"]

    def test_a_benefit_sentence_that_fits_wins_the_tie(self) -> None:
        writer = card(
            "hod-w",
            ("ai_ml",),
            statements=["An AWS machine learning certification earns a grade upgradation."],
        )
        decision = decide(
            source("AWS Certified Machine Learning Specialty"), [self.AI_A, writer], None, {}, 10
        )
        assert decision.assigned_to == "hod-w"
        assert decision.routing["statement"]["summary"]

    def test_an_admit_card_goes_only_to_the_students_own(self) -> None:
        decision = decide(
            source("GATE 2026 admit card", types=("admit_card",)),
            [self.AI_A, self.IOT],
            "hod-iot",
            {"hod-iot": 99},
            10,
        )
        assert (decision.assigned_to, decision.routing["kind"]) == ("hod-iot", "admin")

    def test_an_administrative_category_is_the_departments(self) -> None:
        decision = decide(
            source("Machine learning workshop", category="attendance_benefit_10_percent"),
            [self.AI_A],
            "hod-iot",
            {},
            10,
        )
        assert decision.state == "pool"  # the allocated one is not an active HOD here
        decision = decide(
            source("Machine learning workshop", category="attendance_benefit_10_percent"),
            [self.AI_A, self.IOT],
            "hod-iot",
            {},
            10,
        )
        assert decision.assigned_to == "hod-iot"

    def test_nobody_for_the_domain_falls_back_to_the_students_own(self) -> None:
        decision = decide(
            source("Blockchain with Solidity"), [self.AI_A, self.IOT], "hod-iot", {}, 10
        )
        assert (decision.assigned_to, decision.routing["kind"]) == ("hod-iot", "fallback")

    def test_nobody_at_all_is_the_whole_committee(self) -> None:
        assert decide(source("Blockchain with Solidity"), [self.AI_A], None, {}, 10).state == "pool"

    def test_a_disabled_head_of_department_is_never_chosen(self) -> None:
        away = card("hod-away", ("ai_ml",), active=False)
        decision = decide(
            source("Deep learning with PyTorch"), [away, self.AI_B], "hod-away", {}, 10
        )
        assert decision.assigned_to == "hod-b"

    def test_a_patent_is_read_for_what_it_is_about(self) -> None:
        decision = decide(
            source(
                "Patent: an irrigation controller that reads a soil moisture sensor through an "
                "Arduino and switches the pump",
                types=("patent",),
            ),
            [self.AI_A, self.IOT],
            None,
            {},
            10,
        )
        assert decision.assigned_to == "hod-iot"


# ---------------------------------------------------------------------------
# Over HTTP, on a database of its own
# ---------------------------------------------------------------------------


class TestOverHttp:
    def test_it_reaches_the_domain_head_and_nobody_else(self, client: TestClient) -> None:
        ai = make_hod("hod.ai", ["ai_ml"])
        iot = make_hod("hod.iot", ["iot_embedded"])
        student = make_student("91100001")
        nomination = submit(
            client,
            student,
            "AWS Machine Learning",
            [reading("mooc_certificate", "AWS Certified Machine Learning Specialty")],
        )
        assert nomination in queue(client, ai)
        assert nomination not in queue(client, iot)
        assert nomination not in queue(client, "sc-anyone")
        stranger = sign_in(client, "committee", iot)
        assert client.get(f"/api/nominations/{nomination}", headers=stranger).status_code == 404

        detail = client.get(
            f"/api/nominations/{nomination}", headers=sign_in(client, "committee", ai)
        ).json()
        assert detail["routing"]["domain"] == "ai_ml"
        assert "AI / Machine Learning" in detail["routing"]["reason"]

    def test_the_student_is_told_where_not_who(self, client: TestClient) -> None:
        make_hod("hod.ai2", ["ai_ml"])
        student = make_student("91100002")
        nomination = submit(
            client,
            student,
            "Deep Learning",
            [reading("mooc_certificate", "Deep Learning Specialization")],
        )
        mine = client.get(
            f"/api/nominations/{nomination}", headers=sign_in(client, "student", student)
        ).json()
        assert set(mine["routing"]) == {"state", "note"}
        assert "Dr." not in mine["routing"]["note"]
        assert "AI / Machine Learning" in mine["routing"]["note"]

    def test_the_limit_switches_then_waits_then_moves_on_its_own(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PORTAL_HOD_CAPACITY", "1")
        first = make_hod("hod.aa", ["ai_ml"])
        second = make_hod("hod.ab", ["ai_ml"])
        student = make_student("91100003")
        ids = [
            submit(
                client, student, f"ML {index}", [reading("mooc_certificate", "Machine Learning")]
            )
            for index in range(3)
        ]
        holders = {nomination: get_store().get(nomination).assigned_to for nomination in ids}
        assert sorted(holders[ids[0]] + holders[ids[1]]) == sorted(first + second)
        assert get_store().get(ids[2]).route_state == "waiting"
        assert all(ids[2] not in queue(client, hod) for hod in (first, second))
        waiting_note = client.get(
            f"/api/nominations/{ids[2]}", headers=sign_in(client, "student", student)
        ).json()["routing"]["note"]
        assert "Waiting for a Head of Department" in waiting_note

        # One decision opens room, and the waiting form moves without anyone asking.
        holder = holders[ids[0]]
        passed = client.post(
            f"/api/nominations/{ids[0]}/actions",
            json={"action": "approve", "confirm": True},
            headers=sign_in(client, "committee", holder),
        )
        assert passed.status_code == 200, passed.text
        moved = get_store().get(ids[2])
        assert (moved.route_state, moved.assigned_to) == ("assigned", holder)

    def test_the_students_own_head_takes_it_even_when_full(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PORTAL_HOD_CAPACITY", "1")
        own = make_hod("hod.own", ["ai_ml"])
        make_hod("hod.other", ["ai_ml"])
        student = make_student("91100004", hod_login="hod.own")
        ids = [
            submit(
                client, student, f"AI {index}", [reading("mooc_certificate", "Machine Learning")]
            )
            for index in range(2)
        ]
        assert [get_store().get(nomination).assigned_to for nomination in ids] == [own, own]

    def test_a_score_card_goes_to_the_allocated_head_only(self, client: TestClient) -> None:
        make_hod("hod.ai3", ["ai_ml"])
        mine = make_hod("hod.mine", ["management"])
        student = make_student("91100005", hod_login="hod.mine")
        nomination = submit(
            client,
            student,
            "GATE score",
            [reading("score_card", "GATE 2026 Data Science and Artificial Intelligence")],
        )
        record = get_store().get(nomination)
        assert (record.assigned_to, record.routing["kind"]) == (mine, "admin")

    def test_with_no_allocation_a_score_card_is_the_whole_committees(
        self, client: TestClient
    ) -> None:
        make_hod("hod.ai4", ["ai_ml"])
        student = make_student("91100006")
        nomination = submit(
            client, student, "GATE score", [reading("score_card", "GATE 2026 score card")]
        )
        assert get_store().get(nomination).route_state == "pool"
        assert nomination in queue(client, "sc-anyone")

    def test_a_patent_page_is_read_for_its_domain(self, client: TestClient) -> None:
        iot = make_hod("hod.iot2", ["iot_embedded"])
        make_hod("hod.ai5", ["ai_ml"])
        student = make_student("91100007")
        headers = sign_in(client, "student", student)
        body = sealed_body(
            client,
            headers,
            {
                "category": "grade_upgradation",
                "title": "Granted patent",
                "payload": {
                    "eligibility": [],
                    "packet": {},
                    "evidence": [{"document_id": "p1", "document_type": "patent", "fields": []}],
                },
                "student_note": NOTE,
                "student_note_english": NOTE,
                "note_confirmed": True,
            },
        )
        nomination = client.post("/api/nominations", json=body, headers=headers).json()["id"]
        page = make_pdf(
            [
                "Patent Office - Government of India",
                "Title: Automatic irrigation controller using a soil moisture sensor",
                "An Arduino microcontroller reads the sensor and switches the pump.",
            ]
        )
        attached = client.post(
            f"/api/nominations/{nomination}/evidence",
            files={"file": ("patent.pdf", page, "application/pdf")},
            headers=headers,
        )
        assert attached.status_code == 201, attached.text
        client.post(
            f"/api/nominations/{nomination}/actions",
            json={"action": "submit", "confirm": True},
            headers=headers,
        )
        record = get_store().get(nomination)
        assert (record.assigned_to, record.routing["domain"]) == (iot, "iot_embedded")

    def test_a_disabled_head_hands_their_forms_on(self, client: TestClient) -> None:
        leaving = make_hod("hod.leaving", ["ai_ml"])
        staying = make_hod("hod.staying", ["ai_ml"])
        student = make_student("91100008")
        ids = [
            submit(
                client, student, f"ML {index}", [reading("mooc_certificate", "Machine Learning")]
            )
            for index in range(2)
        ]
        held_by_leaving = [n for n in ids if get_store().get(n).assigned_to == leaving]
        assert held_by_leaving
        get_accounts().set_active("hod.leaving", False, actor_id="team-01")
        assign.rebalance(get_store())
        assert all(get_store().get(n).assigned_to == staying for n in held_by_leaving)

    def test_with_no_profiles_the_committee_works_as_it_always_did(
        self, client: TestClient
    ) -> None:
        student = make_student("91100009")
        nomination = submit(
            client, student, "ML", [reading("mooc_certificate", "Machine Learning")]
        )
        assert get_store().get(nomination).route_state == "pool"
        assert nomination in queue(client, "sc-anyone")


class TestProfiles:
    def test_a_head_of_department_keeps_their_own_profile(self, client: TestClient) -> None:
        hod = make_hod("hod.self", [])
        headers = sign_in(client, "committee", hod)
        assert (
            client.put(
                "/api/hod/profile/domains",
                json={"domains": ["ai_ml", "data_science"]},
                headers=headers,
            ).status_code
            == 200
        )
        added = client.post(
            "/api/hod/profile/courses",
            json={"code": "int 395", "name": "Machine Learning"},
            headers=headers,
        )
        assert added.status_code == 201, added.text
        preview = client.post(
            "/api/hod/profile/statements/preview",
            json={"text": "INT395 me AWS ML certification ya ML patent ho to grade upgradation"},
            headers=headers,
        ).json()["reading"]
        assert preview["courses"] == ["INT395"]
        assert set(preview["achievements"]) >= {"certification", "patent"}
        assert preview["benefit"] == "grade_upgradation"
        saved = client.post(
            "/api/hod/profile/statements",
            json={"text": "INT395 me AWS ML certification ya ML patent ho to grade upgradation"},
            headers=headers,
        )
        assert saved.status_code == 201
        profile = client.get("/api/hod/profile", headers=headers).json()["profile"]
        assert [item["key"] for item in profile["domains"]] == ["ai_ml", "data_science"]
        assert profile["courses"] == [{"code": "INT395", "name": "Machine Learning"}]
        assert len(profile["statements"]) == 1
        assert profile["capacity"] == 10
        history = [row["detail"] for row in get_accounts().audit("hod.self")]
        assert any("course added: INT395" in line for line in history)

    def test_only_a_head_of_department_has_one(self, client: TestClient) -> None:
        get_accounts().create(
            role=Role.COMMITTEE,
            login_id="hos.x",
            display_name="Dr. HoS",
            designation="Head of School",
            actor_id="team-01",
        )
        hos = get_accounts().get("hos.x").subject_id
        assert (
            client.get("/api/hod/profile", headers=sign_in(client, "committee", hos)).status_code
            == 403
        )
        assert (
            client.get("/api/hod/profile", headers=sign_in(client, "student", "anon-x")).status_code
            == 403
        )

    def test_a_domain_must_be_one_the_portal_knows(self, client: TestClient) -> None:
        hod = make_hod("hod.bad", [])
        refused = client.put(
            "/api/hod/profile/domains",
            json={"domains": ["underwater basket weaving"]},
            headers=sign_in(client, "committee", hod),
        )
        assert refused.status_code == 422

    def test_the_internal_team_edits_a_profile_and_allocates_students(
        self, client: TestClient
    ) -> None:
        make_hod("hod.byteam", [])
        make_student("91100010")
        admin = sign_in(client, "admin", "team-01")
        assert (
            client.put(
                "/api/admin/hods/hod.byteam/domains",
                json={"domains": ["cybersecurity"]},
                headers=admin,
            ).status_code
            == 200
        )
        refused = client.put(
            "/api/admin/accounts/91100010/allocation",
            json={"hod_login_id": "hod.byteam"},
            headers=admin,
        )
        assert refused.status_code == 400
        allocated = client.put(
            "/api/admin/accounts/91100010/allocation",
            json={"hod_login_id": "hod.byteam", "confirm": True},
            headers=admin,
        )
        assert allocated.status_code == 200, allocated.text
        overview = client.get("/api/admin/routing", headers=admin).json()
        assert {
            "student_login_id": "91100010",
            "hod_login_id": "hod.byteam",
            "hod_name": "Dr. hod.byteam",
        } in overview["allocations"]
        hod_row = next(row for row in overview["hods"] if row["login_id"] == "hod.byteam")
        assert hod_row["domains"] == [{"key": "cybersecurity", "label": "Cybersecurity"}]

    def test_a_student_is_not_allocated_to_someone_who_is_not_a_head(
        self, client: TestClient
    ) -> None:
        make_student("91100011")
        admin = sign_in(client, "admin", "team-01")
        refused = client.put(
            "/api/admin/accounts/91100011/allocation",
            json={"hod_login_id": "12418804", "confirm": True},
            headers=admin,
        )
        assert refused.status_code == 403

    def test_nobody_but_the_internal_team_sees_the_overview(self, client: TestClient) -> None:
        hod = make_hod("hod.peek", ["ai_ml"])
        assert (
            client.get("/api/admin/routing", headers=sign_in(client, "committee", hod)).status_code
            == 403
        )


def test_a_decision_is_a_plain_record() -> None:
    """What routing stores can be read back by anything that reads JSON."""
    import json

    decision = decide(source("Machine Learning"), [TestTheDecision.AI_A], None, {}, 10)
    assert isinstance(decision, Decision)
    assert json.loads(json.dumps(decision.routing))["domain"] == "ai_ml"


class TestMeaning:
    """With a sentence encoder loaded, meaning decides when no keyword does."""

    def _encoder(self, near: float, others: float):
        from src.routing.domains import DOMAINS

        iot = [domain.key for domain in DOMAINS].index("iot_embedded")
        size = len(DOMAINS)

        def encode(texts):
            if len(texts) == size:  # the domains' descriptions: one axis each
                return [[1.0 if row == col else 0.0 for col in range(size)] for row in range(size)]
            return [[near if col == iot else others for col in range(size)]]

        return encode

    def test_a_clear_lead_in_meaning_routes_a_text_with_no_keyword(self) -> None:
        from src.routing import classify

        classify.use_encoder(self._encoder(near=0.25, others=0.15))
        try:
            scores = classify.confident(classify.classify("A device that waters crops when dry"))
        finally:
            classify.use_encoder(None)
        assert [item.key for item in scores] == ["iot_embedded"]

    def test_a_close_call_in_meaning_routes_nowhere(self) -> None:
        from src.routing import classify

        classify.use_encoder(self._encoder(near=0.24, others=0.22))
        try:
            scores = classify.confident(classify.classify("Participation in the cultural fest"))
        finally:
            classify.use_encoder(None)
        assert scores == []

    def test_an_encoders_numpy_floats_still_make_a_record_json_can_write(self) -> None:
        """Found on the real server: float32 scores in the routing record hung a submit."""
        import json

        import numpy as np

        from src.routing import classify
        from src.routing.domains import DOMAINS

        size = len(DOMAINS)

        def encode(texts):
            if len(texts) == size:
                return np.eye(size, dtype=np.float32)
            return np.full((1, size), 0.3, dtype=np.float32)

        classify.use_encoder(encode)
        try:
            decision = decide(
                source("Machine Learning with TensorFlow"), [TestTheDecision.AI_A], None, {}, 10
            )
        finally:
            classify.use_encoder(None)
        json.dumps(decision.routing)
        assert all(type(item["meaning"]) is float for item in decision.routing["scores"])
