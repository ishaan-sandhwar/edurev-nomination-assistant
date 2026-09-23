"""Signing in with an access code, and what the next desk is told about who acted.

Three claims this file defends:

* **No UMS password can get in.** The only secret the login takes is an access
  code this system issued, in a fixed shape. Anything else is refused before it is
  hashed or stored, and the refusal never repeats it (design rules §2, rule 5).
* **The door is real.** Codes are stored hashed, wrong codes lock an account, a
  disabled account cannot sign in, and the developer door is shut unless a server
  is started with it open.
* **The Category Incharge sees who on the Committee passed a nomination**, with
  their designation - and the event log still holds handles only, while a
  student's own view names nobody.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.schemas import Category
from src.workflow.accounts import (
    ACCESS_CODE_SHAPE,
    COMMITTEE_DESIGNATIONS,
    DEMO_ACCOUNTS,
    MAX_FAILED_ATTEMPTS,
    NO_MATCH,
    AccountValidationError,
    get_accounts,
    issue_code,
    normalise_code,
)
from src.workflow.models import Role
from src.workflow.store import get_store
from tests.sealing import sealed_body

MOOC = {
    "category": "nptel_mooc",
    "title": "Introduction to Machine Learning",
    "payload": {"eligibility": [], "packet": {}},
    "student_note": "I finished the course in the January 2026 session and scored 78 percent.",
    "student_note_english": (
        "I finished the course in the January 2026 session and scored 78 percent."
    ),
    "note_confirmed": True,
}

DEMO_CODES = {item.login_id: item.access_code for item in DEMO_ACCOUNTS}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def log_in(client: TestClient, login_id: str, code: str | None = None) -> dict[str, str]:
    """Sign in through the real door and return the header later calls need."""
    response = client.post(
        "/api/login",
        json={"login_id": login_id, "access_code": code or DEMO_CODES[login_id]},
    )
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def new_account(role: Role, login_id: str, **fields) -> str:
    """Create an account straight in the directory and return its code."""
    defaults = {"display_name": f"Test {login_id}"}
    if role is Role.COMMITTEE:
        defaults["designation"] = "Faculty Member"
    _, code = get_accounts().create(
        role=role, login_id=login_id, actor_id="team-01", **{**defaults, **fields}
    )
    return code


def act(client: TestClient, headers: dict[str, str], nomination_id: str, action: str, reason=""):
    """One confirmed move."""
    return client.post(
        f"/api/nominations/{nomination_id}/actions",
        json={"action": action, "reason": reason, "confirm": True},
        headers=headers,
    )


class TestAccessCodes:
    """What a code looks like, and that nothing else is one."""

    def test_an_issued_code_has_the_published_shape(self) -> None:
        for _ in range(50):
            assert ACCESS_CODE_SHAPE.fullmatch(issue_code())

    def test_an_issued_code_avoids_characters_that_misread(self) -> None:
        body = "".join(issue_code()[4:].replace("-", "") for _ in range(200))
        assert not set(body) & set("01ILO")

    @pytest.mark.parametrize(
        "typed",
        ["EDU-DEMO-HOD1", "edu-demo-hod1", " EDU-DEMO-HOD1 ", "EDUDEMOHOD1", "edu demo hod1"],
    )
    def test_case_spaces_and_missing_hyphens_are_forgiven(self, typed: str) -> None:
        assert normalise_code(typed) == "EDU-DEMO-HOD1"

    @pytest.mark.parametrize(
        "typed",
        ["", "Student@1234", "password123", "EDU-DEM-HOD1", "EDU-DEMO-HOD1X", "EDU_DEMO_HOD1"],
    )
    def test_anything_else_is_not_a_code(self, typed: str) -> None:
        assert normalise_code(typed) is None

    def test_the_demo_codes_are_codes(self) -> None:
        for item in DEMO_ACCOUNTS:
            assert normalise_code(item.access_code) == item.access_code

    def test_the_login_body_has_exactly_two_fields(self, client: TestClient) -> None:
        """Pinned, like the session body: the one secret field is an access code."""
        schema = app.openapi()
        body = schema["components"]["schemas"]["LoginRequest"]["properties"]
        assert set(body) == {"login_id", "access_code"}


class TestSigningIn:
    """The real door, used the way the sign-in screen uses it."""

    def test_a_demo_student_signs_in_as_their_own_handle(self, client: TestClient) -> None:
        body = client.post(
            "/api/login", json={"login_id": "12416912", "access_code": "EDU-DEMO-0417"}
        ).json()
        assert body["role"] == "student"
        assert body["subject_id"] == "anon-0417"
        assert body["account"]["name"] == "Ishaan Sandhwar"
        assert "not a University login" in body["note"]

    def test_the_role_and_category_come_from_the_account(self, client: TestClient) -> None:
        body = client.post(
            "/api/login",
            json={"login_id": "incharge.attendance", "access_code": "EDU-INCH-ATTN"},
        ).json()
        assert body["role"] == "incharge"
        assert body["category"] == "attendance_benefit_10_percent"

    def test_a_committee_member_carries_their_designation(self, client: TestClient) -> None:
        headers = log_in(client, "hod.cse")
        who = client.get("/api/session", headers=headers).json()
        assert who["account"]["designation"] == "Head of Department"
        assert who["account"]["login_id"] == "hod.cse"

    def test_a_wrong_code_and_an_unknown_id_get_the_same_answer(self, client: TestClient) -> None:
        wrong = client.post(
            "/api/login", json={"login_id": "hos.cse", "access_code": "EDU-AAAA-BBBB"}
        )
        unknown = client.post(
            "/api/login", json={"login_id": "nobody.here", "access_code": "EDU-AAAA-BBBB"}
        )
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json()["detail"] == unknown.json()["detail"] == NO_MATCH

    def test_a_ums_password_is_refused_without_being_repeated(self, client: TestClient) -> None:
        typed = "Student@UMS1234"
        response = client.post("/api/login", json={"login_id": "12416912", "access_code": typed})
        assert response.status_code == 422
        assert "not your UMS password" in response.json()["detail"]
        assert typed not in response.text

    def test_a_refused_code_is_not_counted_or_stored(self, client: TestClient) -> None:
        """Not a code means not looked at: no failed-attempt tick, nothing in the table."""
        code = new_account(Role.STUDENT, "91000001")
        for _ in range(MAX_FAILED_ATTEMPTS + 2):
            client.post(
                "/api/login", json={"login_id": "91000001", "access_code": "some-password"}
            )
        assert get_accounts().get("91000001").failed_attempts == 0
        log_in(client, "91000001", code)

    def test_codes_are_stored_hashed(self) -> None:
        code = new_account(Role.STUDENT, "91000002")
        connection = get_store().connection()
        row = connection.execute(
            "SELECT * FROM accounts WHERE login_id = ?", ("91000002",)
        ).fetchone()
        assert code not in " ".join(str(value) for value in tuple(row))
        assert len(row["code_hash"]) == 64

    def test_five_wrong_codes_lock_the_account(self, client: TestClient) -> None:
        code = new_account(Role.STUDENT, "91000003")
        for _ in range(MAX_FAILED_ATTEMPTS):
            assert client.post(
                "/api/login", json={"login_id": "91000003", "access_code": "EDU-AAAA-BBBB"}
            ).status_code == 401
        locked = client.post("/api/login", json={"login_id": "91000003", "access_code": code})
        assert locked.status_code == 429
        assert "Internal Team" in locked.json()["detail"]
        assert any(entry["action"] == "locked" for entry in get_accounts().audit("91000003"))

    def test_a_new_code_lifts_the_lock(self, client: TestClient) -> None:
        new_account(Role.STUDENT, "91000004")
        for _ in range(MAX_FAILED_ATTEMPTS):
            client.post("/api/login", json={"login_id": "91000004", "access_code": "EDU-AAAA-BBBB"})
        _, fresh = get_accounts().reissue("91000004", actor_id="team-01")
        log_in(client, "91000004", fresh)

    def test_a_disabled_account_cannot_sign_in_and_is_signed_out(
        self, client: TestClient
    ) -> None:
        code = new_account(Role.COMMITTEE, "faculty.test1")
        headers = log_in(client, "faculty.test1", code)
        get_accounts().set_active("faculty.test1", False, actor_id="team-01")
        assert client.get("/api/session", headers=headers).status_code == 401
        refused = client.post(
            "/api/login", json={"login_id": "faculty.test1", "access_code": code}
        )
        assert refused.status_code == 401

    def test_the_developer_door_is_shut_unless_opened(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("PORTAL_OPEN_SIGN_IN", raising=False)
        response = client.post("/api/session", json={"role": "committee", "subject_id": "sc-01"})
        assert response.status_code == 403
        assert "/api/login" in response.json()["detail"]

    def test_demo_accounts_can_be_switched_off(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PORTAL_DEMO_ACCOUNTS", "0")
        assert client.get("/api/login/demo-accounts").json()["accounts"] == []
        refused = client.post(
            "/api/login", json={"login_id": "hod.cse", "access_code": "EDU-DEMO-HOD1"}
        )
        assert refused.status_code == 401

    def test_the_demo_listing_matches_what_signs_in(self, client: TestClient) -> None:
        listing = client.get("/api/login/demo-accounts").json()["accounts"]
        assert {item["login_id"] for item in listing} >= {"12416912", "hod.cse", "team.admin"}
        for item in listing:
            assert item["access_code"] == DEMO_CODES[item["login_id"]]


class TestTheInternalTeam:
    """People and access, from the panel's routes."""

    def test_adding_a_committee_member_returns_their_code_once(
        self, client: TestClient
    ) -> None:
        admin = log_in(client, "team.admin")
        created = client.post(
            "/api/admin/accounts",
            headers=admin,
            json={
                "role": "committee",
                "login_id": "hod.ece",
                "display_name": "Dr. Test ECE",
                "designation": "Head of Department",
                "department": "School of Electronics",
            },
        )
        assert created.status_code == 201, created.text
        code = created.json()["access_code"]
        assert ACCESS_CODE_SHAPE.fullmatch(code)

        listed = client.get("/api/admin/accounts", headers=admin).json()
        assert code not in str(listed)
        row = next(item for item in listed["accounts"] if item["login_id"] == "hod.ece")
        assert row["designation"] == "Head of Department"
        assert "code_hash" not in row and "code_salt" not in row
        log_in(client, "hod.ece", code)

    def test_a_committee_designation_is_one_of_the_fixed_set(self, client: TestClient) -> None:
        admin = log_in(client, "team.admin")
        refused = client.post(
            "/api/admin/accounts",
            headers=admin,
            json={
                "role": "committee",
                "login_id": "someone.cse",
                "display_name": "Someone",
                "designation": "Chief Approver",
            },
        )
        assert refused.status_code == 422
        assert refused.json()["detail"]["field"] == "designation"
        assert set(COMMITTEE_DESIGNATIONS) == {
            "Head of School",
            "Head of Department",
            "Faculty Member",
        }

    def test_one_incharge_per_category(self) -> None:
        with pytest.raises(AccountValidationError) as refused:
            new_account(Role.INCHARGE, "second.nptel", category=Category.NPTEL_MOOC)
        assert refused.value.field == "category"

    def test_nobody_but_the_internal_team_manages_accounts(self, client: TestClient) -> None:
        for login_id in ("12416912", "hod.cse", "incharge.grade"):
            headers = log_in(client, login_id)
            assert client.get("/api/admin/accounts", headers=headers).status_code == 403

    def test_disabling_needs_a_confirmation(self, client: TestClient) -> None:
        admin = log_in(client, "team.admin")
        new_account(Role.STUDENT, "91000005")
        unconfirmed = client.post(
            "/api/admin/accounts/91000005/active", headers=admin, json={"active": False}
        )
        assert unconfirmed.status_code == 400
        assert get_accounts().get("91000005").is_active

    def test_the_internal_team_cannot_lock_itself_out(self) -> None:
        with pytest.raises(AccountValidationError):
            get_accounts().set_active("team.admin", False, actor_id="team-01")

    def test_a_new_code_ends_the_demo_status(self, client: TestClient) -> None:
        admin = log_in(client, "team.admin")
        new_account(Role.STUDENT, "91000006")
        issued = client.post(
            "/api/admin/accounts/91000006/code", headers=admin, json={"confirm": True}
        )
        assert issued.status_code == 200, issued.text
        assert not issued.json()["account"]["is_demo"]
        log_in(client, "91000006", issued.json()["access_code"])

    def test_every_change_is_in_the_account_history(self, client: TestClient) -> None:
        admin = log_in(client, "team.admin")
        new_account(Role.COMMITTEE, "faculty.test2")
        client.patch(
            "/api/admin/accounts/faculty.test2",
            headers=admin,
            json={"display_name": "Dr. Renamed"},
        )
        entries = client.get(
            "/api/admin/accounts/faculty.test2/history", headers=admin
        ).json()["entries"]
        assert [entry["action"] for entry in entries][:2] == ["updated", "created"]


class TestWhoPassedIt:
    """The Category Incharge reads which Committee member passed a nomination."""

    def _passed_nomination(self, client: TestClient, student_login: str) -> tuple[str, dict]:
        """A nomination the demo Head of Department has passed to the NPTEL Incharge."""
        code = new_account(Role.STUDENT, student_login)
        student = log_in(client, student_login, code)
        body = sealed_body(client, student, MOOC)
        created = client.post("/api/nominations", json=body, headers=student)
        assert created.status_code == 201, created.text
        nomination = created.json()["id"]
        act(client, student, nomination, "submit")

        committee = log_in(client, "hod.cse")
        client.put(
            f"/api/nominations/{nomination}/checks/identity:full_name",
            headers=committee,
            json={"checked": True},
        )
        passed = act(client, committee, nomination, "approve", reason="Certificate checked.")
        assert passed.json()["stage"] == "incharge_review", passed.text
        return nomination, student

    def test_the_incharge_queue_names_the_committee_member(self, client: TestClient) -> None:
        nomination, _ = self._passed_nomination(client, "91000101")
        incharge = log_in(client, "incharge.nptel")
        queue = client.get("/api/nominations", headers=incharge).json()["nominations"]
        row = next(item for item in queue if item["id"] == nomination)
        assert row["passed_by"]["person"]["name"] == "Dr. Neha Kapoor"
        assert row["passed_by"]["person"]["designation"] == "Head of Department"

    def test_the_incharge_detail_names_them_with_their_note(self, client: TestClient) -> None:
        nomination, _ = self._passed_nomination(client, "91000102")
        incharge = log_in(client, "incharge.nptel")
        detail = client.get(f"/api/nominations/{nomination}", headers=incharge).json()
        assert detail["passed_by"]["person"]["designation"] == "Head of Department"
        assert detail["passed_by"]["note"] == "Certificate checked."
        assert detail["checks"]["identity:full_name"]["person"]["name"] == "Dr. Neha Kapoor"
        committee_rows = [row for row in detail["history"] if row["actor_role"] == "committee"]
        assert committee_rows[-1]["actor"]["name"] == "Dr. Neha Kapoor"

    def test_a_student_is_not_shown_reviewer_names(self, client: TestClient) -> None:
        nomination, student = self._passed_nomination(client, "91000103")
        detail = client.get(f"/api/nominations/{nomination}", headers=student).json()
        assert detail["passed_by"] is None
        assert all(row["actor"] is None for row in detail["history"])
        assert "Neha Kapoor" not in str(detail)

    def test_the_event_log_keeps_handles_not_names(self, client: TestClient) -> None:
        nomination, _ = self._passed_nomination(client, "91000104")
        rows = get_store().connection().execute(
            "SELECT * FROM events WHERE nomination_id = ?", (nomination,)
        ).fetchall()
        logged = " ".join(" ".join(str(value) for value in tuple(row)) for row in rows)
        assert "sc-01" in logged
        assert "Neha Kapoor" not in logged and "Head of Department" not in logged
