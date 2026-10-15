"""Signing in, creating an account, setup codes, and who the next desk is told acted.

Five claims this file defends:

* **The door is real.** A password is stored only as a salted scrypt hash that names
  its own cost, and is never logged or repeated back. Wrong tries lock a device out
  of an ID; a wrong password, an unknown ID and an account with no password yet all
  get the same answer; a disabled account cannot sign in; the developer door is shut
  unless a server is started with it open.
* **One form opens every desk.** A login ID and a password open the desk the account
  belongs to; nobody names one, and a body that tries is refused. A staff account
  exists only once the Internal Team has made it; a student can create only a student
  account, under digits.
* **One account, one live session.** A newer sign-in ends the older one, and the
  window left behind is told why.
* **The Head of School has a desk of their own**, reaches no nomination, and is no
  longer a Standing Committee designation.
* **The Category Incharge sees who on the Committee passed a nomination**, with their
  designation - and the event log still holds handles only, while a student's own view
  names nobody.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.security import ENDED_BY_NEWER_SIGN_IN
from src.schemas import Category
from src.workflow import accounts
from src.workflow.accounts import (
    ACCESS_CODE_SHAPE,
    COMMITTEE_DESIGNATIONS,
    DEMO_ACCOUNTS,
    DEMO_SWITCHED_OFF,
    MAX_FAILED_ATTEMPTS,
    NO_CODE_MATCH,
    NO_MATCH,
    AccountValidationError,
    check_password,
    get_accounts,
    hash_password,
    issue_code,
    normalise_code,
    verify_password,
)
from src.workflow.models import Role
from src.workflow.store import get_store
from tests.ready import READY_IDENTITY, ready_to_send
from tests.sealing import sealed_body
from tests.signing import TEST_PASSWORD, headers_of, new_account, open_account
from tests.test_portal import sign_in

MOOC = {
    "category": "nptel_mooc",
    "title": "Introduction to Machine Learning",
    "payload": {"eligibility": [], "packet": {}},
    "student_note": "I finished the course in the January 2026 session and scored 78 percent.",
    "student_note_english": (
        "I finished the course in the January 2026 session and scored 78 percent."
    ),
    "note_confirmed": True,
    "identity": READY_IDENTITY,
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def from_address(address: str) -> TestClient:
    """A client at its own network address, so its wrong tries lock nobody else."""
    return TestClient(app, client=(address, 4000))


def log_in(client: TestClient, login_id: str, password: str = TEST_PASSWORD):
    """One sign-in attempt: a login ID and a password, no desk. Returns the raw response."""
    return client.post("/api/login", json={"login_id": login_id, "password": password})


def activate(client: TestClient, login_id: str, code: str, password: str = TEST_PASSWORD):
    """One attempt to choose a password with a setup code. Returns the raw response."""
    return client.post(
        "/api/accounts/activate",
        json={"login_id": login_id, "setup_code": code, "password": password},
    )


# A fictional student's full name, as the registration form now asks for one.
TEST_NAME = "Asha Verma"


def register(
    client: TestClient, login_id: str, password: str = TEST_PASSWORD, full_name: str = TEST_NAME
):
    """One attempt to create a student account. Returns the raw response."""
    return client.post(
        "/api/accounts/register",
        json={"login_id": login_id, "password": password, "full_name": full_name},
    )


def everything_stored() -> str:
    """Every value in every table a sign-in writes to, as one string to search."""
    connection = get_store().connection()
    values = []
    for table in ("accounts", "login_attempts", "account_audit", "security_events", "sessions"):
        for row in connection.execute(f"SELECT * FROM {table}").fetchall():  # noqa: S608
            values.extend(str(value) for value in tuple(row))
    return " ".join(values)


def act(client: TestClient, headers: dict[str, str], nomination_id: str, action: str, reason=""):
    """One confirmed move. A send first gives the draft a readable page."""
    if action == "submit":
        ready_to_send(client, headers, nomination_id)
    return client.post(
        f"/api/nominations/{nomination_id}/actions",
        json={"action": action, "reason": reason, "confirm": True},
        headers=headers,
    )


class TestSetupCodes:
    """What a setup code looks like, and that nothing else is one."""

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

    def test_codes_are_stored_hashed(self) -> None:
        code = new_account(Role.STUDENT, "91000002")
        row = get_store().connection().execute(
            "SELECT * FROM accounts WHERE login_id = ?", ("91000002",)
        ).fetchone()
        assert code not in " ".join(str(value) for value in tuple(row))
        assert len(row["code_hash"]) == 64


class TestPasswords:
    """How a password is kept, and which ones are refused."""

    def test_the_shipped_cost_is_owasp_strength(self) -> None:
        """N=2^15, r=8, p=3: OWASP's equal of N=2^17, r=8, p=1, at 32 MB."""
        n, r, p = accounts.PASSWORD_COST
        assert (n, r, p) == (2**15, 8, 3)
        assert n * p >= 3 * 2**15 and 128 * r * n >= 32 * 1024 * 1024

    def test_a_stored_password_names_its_cost_and_never_the_password(self) -> None:
        stored = hash_password(TEST_PASSWORD)
        scheme, n, r, p, salt, digest = stored.split("$")
        assert scheme == "scrypt"
        assert (int(n), int(r), int(p)) == (
            accounts.PASSWORD_SCRYPT_N,
            accounts.PASSWORD_SCRYPT_R,
            accounts.PASSWORD_SCRYPT_P,
        )
        assert len(salt) == 32 and len(digest) == 64
        assert "river" not in stored
        assert verify_password(TEST_PASSWORD, stored)
        assert not verify_password(TEST_PASSWORD + "!", stored)

    def test_the_same_password_hashes_differently_each_time(self) -> None:
        assert hash_password(TEST_PASSWORD) != hash_password(TEST_PASSWORD)

    @pytest.mark.parametrize(
        "stored",
        [
            "",
            "garbage",
            "scrypt$1024$8$1$zz$" + "0" * 64,
            f"scrypt${2**30}$8$1${'ab' * 16}${'0' * 64}",
        ],
    )
    def test_a_damaged_stored_value_matches_nothing(self, stored: str) -> None:
        """Including one that asks for a gigabyte of memory: it is refused unread."""
        assert not verify_password(TEST_PASSWORD, stored)

    def test_the_same_characters_typed_differently_are_one_password(self) -> None:
        """Full-width letters from a phone keyboard normalise to the plain ones (NFKC)."""
        stored = hash_password("ｑｕｉｅｔ ｒｉｖｅｒ ｌａｍｐ ４２")
        assert verify_password(TEST_PASSWORD, stored)

    @pytest.mark.parametrize(
        ("typed", "says"),
        [
            ("short1", "at least 8"),
            ("        ", "at least 8"),
            ("x" * 129, "at most 128"),
            ("password", "first anybody would try"),
            ("Password123", "first anybody would try"),
            ("abababab", "first anybody would try"),
            ("my92000009pass", "registration number"),
        ],
    )
    def test_the_rules(self, typed: str, says: str) -> None:
        with pytest.raises(AccountValidationError) as refused:
            check_password(typed, "92000009")
        assert refused.value.field == "password"
        assert says in str(refused.value)

    def test_a_phrase_passes(self) -> None:
        assert check_password("tea on the terrace", "92000009") == "tea on the terrace"

    def test_an_older_cost_is_raised_at_the_next_sign_in(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code = new_account(Role.STUDENT, "91000020")
        directory = get_accounts()
        directory.activate("91000020", code, TEST_PASSWORD, client="10.40.0.1")
        monkeypatch.setattr(accounts, "PASSWORD_SCRYPT_N", 2**11)
        directory.authenticate("91000020", TEST_PASSWORD, client="10.40.0.1")
        stored = get_store().connection().execute(
            "SELECT password_hash FROM accounts WHERE login_id = ?", ("91000020",)
        ).fetchone()["password_hash"]
        assert stored.split("$")[1] == str(2**11)
        assert directory.authenticate("91000020", TEST_PASSWORD, client="10.40.0.1")


class TestCreatingAnAccount:
    """A student makes their own account from a registration number and a password."""

    def test_a_student_creates_an_account_and_is_signed_in(self, client: TestClient) -> None:
        response = register(client, "92000001")
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["role"] == "student"
        assert body["subject_id"].startswith("anon-")
        assert body["account"]["login_id"] == "92000001"
        assert client.get("/api/session", headers=headers_of(response)).status_code == 200
        account = get_accounts().get("92000001")
        assert account.has_password and not account.code_outstanding
        assert get_accounts().audit("92000001")[0]["action"] == "registered"

    def test_the_new_account_signs_in_with_its_password(self, client: TestClient) -> None:
        register(client, "92000004")
        assert log_in(client, "92000004").status_code == 201

    def test_the_password_is_never_stored_or_repeated(self, client: TestClient) -> None:
        secret = "violet kettle over marble"
        response = register(client, "92000002", secret)
        assert response.status_code == 201
        assert secret not in response.text
        assert secret not in everything_stored()

    @pytest.mark.parametrize(
        "typed", ["hod.cse", "team.admin", "abc123", "30648", "1241691", "124169120", "12"]
    )
    def test_only_a_registration_number_can_be_claimed(
        self, client: TestClient, typed: str
    ) -> None:
        """8 digits only: no staff number (30648) or staff ID can be taken first."""
        response = register(client, typed)
        assert response.status_code == 422
        assert response.json()["detail"]["field"] == "login_id"

    def test_a_taken_number_is_refused(self, client: TestClient) -> None:
        register(client, "92000003")
        again = register(client, "92000003", "another quiet phrase")
        assert again.status_code == 409
        assert "already exists" in again.json()["detail"]

    def test_a_weak_password_creates_nothing(self, client: TestClient) -> None:
        response = register(client, "92000005", "password")
        assert response.status_code == 422
        assert response.json()["detail"]["field"] == "password"
        assert get_accounts().get("92000005") is None

    def test_one_address_creates_only_so_many_accounts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(accounts, "MAX_REGISTRATIONS_PER_CLIENT", 2)
        lab = from_address("10.30.0.1")
        assert register(lab, "92000011").status_code == 201
        assert register(lab, "92000012").status_code == 201
        refused = register(lab, "92000013")
        assert refused.status_code == 429
        assert "this device" in refused.json()["detail"]
        assert int(refused.headers["retry-after"]) >= 1
        assert register(from_address("10.30.0.2"), "92000013").status_code == 201


class TestSigningIn:
    """The real door, used the way the sign-in page uses it."""

    def test_the_login_body_is_pinned(self) -> None:
        """A login ID and a password: nothing else is accepted, a desk included."""
        schemas = app.openapi()["components"]["schemas"]
        assert set(schemas["LoginRequest"]["properties"]) == {"login_id", "password"}
        assert set(schemas["ActivateRequest"]["properties"]) == {
            "login_id",
            "setup_code",
            "password",
        }

    def test_a_demo_student_signs_in_as_their_own_handle(self, client: TestClient) -> None:
        open_account(client, "12416912")
        body = log_in(client, "12416912").json()
        assert body["role"] == "student"
        assert body["subject_id"] == "anon-0417"
        assert body["account"]["name"] == "Ishaan Sandhwar"
        assert "portal only" in body["note"]

    def test_the_role_and_category_come_from_the_account(self, client: TestClient) -> None:
        headers = open_account(client, "incharge.attendance")
        who = client.get("/api/session", headers=headers).json()
        assert who["role"] == "incharge"
        assert who["category"] == "attendance_benefit_10_percent"

    def test_a_committee_member_carries_their_designation(self, client: TestClient) -> None:
        headers = open_account(client, "hod.cse")
        who = client.get("/api/session", headers=headers).json()
        assert who["account"]["designation"] == "Head of Department"
        assert who["account"]["login_id"] == "hod.cse"

    def test_three_kinds_of_wrong_get_one_answer(self, client: TestClient) -> None:
        """Wrong password, unknown ID, account with no password yet: nothing tells them apart."""
        open_account(client, "hod.cse")
        new_account(Role.COMMITTEE, "pw.nopass")
        guesser = from_address("10.31.0.1")
        answers = [
            log_in(guesser, login_id, "not the password at all")
            for login_id in ("hod.cse", "nobody.here", "pw.nopass")
        ]
        assert {response.status_code for response in answers} == {401}
        assert {response.json()["detail"] for response in answers} == {NO_MATCH}

    def test_a_refused_password_is_not_repeated(self) -> None:
        typed = "my secret ums password"
        response = log_in(from_address("10.31.0.2"), "12416912", typed)
        assert response.status_code == 401
        assert typed not in response.text
        assert typed not in everything_stored()

    @pytest.mark.parametrize(
        ("login_id", "desk"),
        [
            ("12416912", "student"),
            ("hod.cse", "committee"),
            ("incharge.attendance", "incharge"),
            ("team.admin", "admin"),
        ],
    )
    def test_one_form_opens_the_accounts_own_desk(
        self, client: TestClient, login_id: str, desk: str
    ) -> None:
        """No desk is chosen on the sign-in page: the account says which one opens."""
        open_account(client, login_id)
        response = log_in(client, login_id)
        assert response.status_code == 201, response.text
        assert response.json()["role"] == desk

    def test_a_body_naming_a_desk_is_refused_unread(self, client: TestClient) -> None:
        """An old page that still sends a desk is refused before any password is compared."""
        open_account(client, "hod.cse")
        before = get_accounts().get("hod.cse").failed_attempts
        response = client.post(
            "/api/login",
            json={"role": "student", "login_id": "hod.cse", "password": TEST_PASSWORD},
        )
        assert response.status_code == 422
        assert TEST_PASSWORD not in response.text
        assert "token" not in response.text
        assert get_accounts().get("hod.cse").failed_attempts == before

    def test_five_wrong_passwords_lock_the_device(self) -> None:
        device = from_address("10.31.0.3")
        headers_of(activate(device, "91000003", new_account(Role.STUDENT, "91000003")))
        for _ in range(MAX_FAILED_ATTEMPTS):
            assert log_in(device, "91000003", "wrong guess here").status_code == 401
        locked = log_in(device, "91000003")
        assert locked.status_code == 429
        assert "Internal Team" in locked.json()["detail"]
        assert any(entry["action"] == "locked" for entry in get_accounts().audit("91000003"))
        assert log_in(from_address("10.31.0.4"), "91000003").status_code == 201

    def test_a_reset_lifts_the_lock_and_clears_the_password(self) -> None:
        device = from_address("10.31.0.5")
        headers_of(activate(device, "91000004", new_account(Role.STUDENT, "91000004")))
        for _ in range(MAX_FAILED_ATTEMPTS):
            log_in(device, "91000004", "wrong guess here")
        _, fresh = get_accounts().reissue("91000004", actor_id="team-01")
        assert log_in(device, "91000004").status_code == 401
        headers_of(activate(device, "91000004", fresh, "a new phrase entirely"))
        assert log_in(device, "91000004", "a new phrase entirely").status_code == 201

    def test_a_disabled_account_cannot_sign_in_and_is_signed_out(
        self, client: TestClient
    ) -> None:
        code = new_account(Role.COMMITTEE, "faculty.test1")
        headers = open_account(client, "faculty.test1", code)
        get_accounts().set_active("faculty.test1", False, actor_id="team-01")
        assert client.get("/api/session", headers=headers).status_code == 401
        assert log_in(client, "faculty.test1").status_code == 401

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
        refused = activate(client, "faculty.cse", "EDU-DEMO-FAC1")
        assert refused.status_code == 401
        assert refused.json()["detail"] == DEMO_SWITCHED_OFF
        assert not get_accounts().get("faculty.cse").has_password

    def test_there_is_no_demo_listing_any_more(self, client: TestClient) -> None:
        """The sign-in page lists no accounts; the route that fed it is gone."""
        assert client.get("/api/login/demo-accounts").status_code in {404, 405}


class TestOneSessionPerAccount:
    """A newer sign-in ends the older one, and says so."""

    def test_a_newer_sign_in_ends_the_older_one_and_says_why(self, client: TestClient) -> None:
        register(client, "92000021")
        first = headers_of(log_in(client, "92000021"))
        second = headers_of(log_in(client, "92000021"))
        ended = client.get("/api/session", headers=first)
        assert ended.status_code == 401
        assert ended.json()["detail"] == ENDED_BY_NEWER_SIGN_IN
        assert client.get("/api/session", headers=second).status_code == 200

    def test_creating_an_account_is_the_first_sign_in(self, client: TestClient) -> None:
        created = headers_of(register(client, "92000022"))
        headers_of(log_in(client, "92000022"))
        assert client.get("/api/session", headers=created).status_code == 401

    def test_other_accounts_are_untouched(self, client: TestClient) -> None:
        mine = headers_of(register(client, "92000023"))
        headers_of(register(client, "92000024"))
        headers_of(log_in(client, "92000024"))
        assert client.get("/api/session", headers=mine).status_code == 200

    def test_an_ended_session_is_not_a_security_event(self, client: TestClient) -> None:
        register(client, "92000025")
        first = headers_of(log_in(client, "92000025"))
        headers_of(log_in(client, "92000025"))
        before = len(get_store().connection().execute(
            "SELECT * FROM security_events WHERE kind = 'session_refused'"
        ).fetchall())
        client.get("/api/session", headers=first)
        after = len(get_store().connection().execute(
            "SELECT * FROM security_events WHERE kind = 'session_refused'"
        ).fetchall())
        assert after == before

    def test_the_developer_door_keeps_several(self, client: TestClient) -> None:
        """The test suite's door is not a sign-in and closes nobody's session."""
        first = sign_in(client, "committee", "sc-many")
        second = sign_in(client, "committee", "sc-many")
        assert client.get("/api/session", headers=first).status_code == 200
        assert client.get("/api/session", headers=second).status_code == 200


class TestSettingAPasswordWithACode:
    """How a staff account made by the Internal Team is first opened."""

    def test_a_staff_account_starts_without_a_password(self, client: TestClient) -> None:
        new_account(Role.COMMITTEE, "pw.hod1")
        account = get_accounts().get("pw.hod1")
        assert not account.has_password and account.code_outstanding

    def test_the_code_chooses_the_password_once(self) -> None:
        device = from_address("10.32.0.1")
        code = new_account(Role.COMMITTEE, "pw.hod2")
        response = activate(device, "pw.hod2", code)
        assert response.status_code == 201
        assert response.json()["role"] == "committee"
        again = activate(device, "pw.hod2", code, "some other phrase")
        assert again.status_code == 401
        assert again.json()["detail"] == NO_CODE_MATCH
        assert log_in(device, "pw.hod2").status_code == 201
        account = get_accounts().get("pw.hod2")
        assert account.has_password and not account.code_outstanding

    def test_the_code_opens_the_accounts_own_desk(self) -> None:
        device = from_address("10.32.0.2")
        code = new_account(Role.COMMITTEE, "pw.hod3")
        response = activate(device, "pw.hod3", code)
        assert response.status_code == 201, response.text
        assert response.json()["role"] == "committee"

    def test_a_password_in_the_code_box_is_refused_unseen(self) -> None:
        device = from_address("10.32.0.3")
        new_account(Role.COMMITTEE, "pw.hod4")
        typed = "my own long password"
        for _ in range(MAX_FAILED_ATTEMPTS + 2):
            response = activate(device, "pw.hod4", typed)
            assert response.status_code == 422
            assert response.json()["detail"]["field"] == "setup_code"
            assert typed not in response.text
        assert get_accounts().get("pw.hod4").failed_attempts == 0
        assert typed not in everything_stored()

    def test_a_weak_new_password_is_refused_before_the_code_is_spent(self) -> None:
        device = from_address("10.32.0.4")
        code = new_account(Role.COMMITTEE, "pw.hod5")
        weak = activate(device, "pw.hod5", code, "password1")
        assert weak.status_code == 422
        assert weak.json()["detail"]["field"] == "password"
        assert get_accounts().get("pw.hod5").code_outstanding
        assert activate(device, "pw.hod5", code).status_code == 201

    def test_wrong_codes_and_wrong_passwords_share_one_lock(self) -> None:
        device = from_address("10.32.0.5")
        code = new_account(Role.COMMITTEE, "pw.hod6")
        for _ in range(MAX_FAILED_ATTEMPTS):
            assert activate(device, "pw.hod6", "EDU-AAAA-BBBB").status_code == 401
        assert activate(device, "pw.hod6", code).status_code == 429


class TestCoordinatorOfSchool:
    """Beside the Head of School: the same analytics, a door of its own, and no reviewing."""

    def test_the_internal_team_adds_a_coordinator(self, client: TestClient) -> None:
        admin = open_account(client, "team.admin")
        created = client.post(
            "/api/admin/accounts",
            headers=admin,
            json={"role": "cos", "login_id": "cos.test", "display_name": "Dr. Test Coordinator"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["account"]["designation"] == "Coordinator of School"
        assert created.json()["account"]["role_label"] == "Coordinator of School"

    def test_a_coordinator_opens_their_own_desk(self) -> None:
        device = from_address("10.34.0.1")
        code = new_account(Role.COS, "cos.test2")
        response = activate(device, "cos.test2", code)
        assert response.status_code == 201
        assert response.json()["role"] == "cos"

    def test_a_coordinator_reads_analytics_and_reviews_nothing(self) -> None:
        device = from_address("10.34.0.2")
        code = new_account(Role.COS, "cos.test3")
        headers = headers_of(activate(device, "cos.test3", code))
        assert device.get("/api/analytics/overview", headers=headers).status_code == 200
        for path in ("/api/nominations", "/api/workflow", "/api/admin/accounts"):
            assert device.get(path, headers=headers).status_code in {403, 404}, path


class TestHeadOfSchool:
    """Above every desk, with a door of its own, and no reviewer."""

    def test_the_internal_team_adds_a_head_of_school(self, client: TestClient) -> None:
        admin = open_account(client, "team.admin")
        created = client.post(
            "/api/admin/accounts",
            headers=admin,
            json={
                "role": "hos",
                "login_id": "hos.test",
                "display_name": "Dr. Test School",
                "department": "School of Computer Science and Engineering",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["account"]["designation"] == "Head of School"
        assert body["account"]["role_label"] == "Head of School"
        assert ACCESS_CODE_SHAPE.fullmatch(body["setup_code"])

    def test_a_head_of_school_opens_their_own_desk(self) -> None:
        device = from_address("10.33.0.1")
        code = new_account(Role.HOS, "hos.test2")
        response = activate(device, "hos.test2", code)
        assert response.status_code == 201
        assert response.json()["role"] == "hos"
        assert response.json()["role_label"] == "Head of School"

    def test_a_head_of_school_reaches_no_nomination_and_no_panel(self) -> None:
        device = from_address("10.33.0.2")
        code = new_account(Role.HOS, "hos.test3")
        headers = headers_of(activate(device, "hos.test3", code))
        assert device.get("/api/session", headers=headers).status_code == 200
        for path in ("/api/nominations", "/api/workflow", "/api/admin/accounts"):
            assert device.get(path, headers=headers).status_code in {403, 404}, path

    def test_head_of_school_is_no_longer_a_committee_designation(self, client: TestClient) -> None:
        assert COMMITTEE_DESIGNATIONS == ("Head of Department", "Faculty Member")
        admin = open_account(client, "team.admin")
        refused = client.post(
            "/api/admin/accounts",
            headers=admin,
            json={
                "role": "committee",
                "login_id": "hos.as.committee",
                "display_name": "Dr. Old Style",
                "designation": "Head of School",
            },
        )
        assert refused.status_code == 422
        assert refused.json()["detail"]["field"] == "designation"
        assert "desk of their own" in refused.json()["detail"]["message"]

    def test_an_account_made_before_keeps_its_designation(self) -> None:
        """The demo hos.cse sits on the Committee as Head of School; renaming it still works."""
        renamed = get_accounts().update(
            "hos.cse", display_name="Dr. Rajiv Menon", actor_id="team-01"
        )
        assert renamed.designation == "Head of School"
        assert renamed.role is Role.COMMITTEE


class TestTheInternalTeam:
    """People and access, from the panel's routes."""

    def test_adding_a_committee_member_returns_their_setup_code_once(
        self, client: TestClient
    ) -> None:
        admin = open_account(client, "team.admin")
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
        code = created.json()["setup_code"]
        assert ACCESS_CODE_SHAPE.fullmatch(code)

        listed = client.get("/api/admin/accounts", headers=admin).json()
        assert code not in str(listed)
        row = next(item for item in listed["accounts"] if item["login_id"] == "hod.ece")
        assert row["designation"] == "Head of Department"
        assert "code_hash" not in row and "password_hash" not in row
        assert row["code_outstanding"] and not row["password_set"]

        open_account(client, "hod.ece", code)
        admin = open_account(client, "team.admin")
        listed = client.get("/api/admin/accounts", headers=admin).json()
        row = next(item for item in listed["accounts"] if item["login_id"] == "hod.ece")
        assert row["password_set"] and not row["code_outstanding"]

    def test_a_committee_designation_is_one_of_the_fixed_set(self, client: TestClient) -> None:
        admin = open_account(client, "team.admin")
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

    def test_one_incharge_per_category(self) -> None:
        with pytest.raises(AccountValidationError) as refused:
            new_account(Role.INCHARGE, "second.nptel", category=Category.NPTEL_MOOC)
        assert refused.value.field == "category"

    def test_nobody_but_the_internal_team_manages_accounts(self, client: TestClient) -> None:
        for login_id in ("12416912", "hod.cse", "incharge.grade"):
            headers = open_account(client, login_id)
            assert client.get("/api/admin/accounts", headers=headers).status_code == 403

    def test_disabling_needs_a_confirmation(self, client: TestClient) -> None:
        admin = open_account(client, "team.admin")
        new_account(Role.STUDENT, "91000005")
        unconfirmed = client.post(
            "/api/admin/accounts/91000005/active", headers=admin, json={"active": False}
        )
        assert unconfirmed.status_code == 400
        assert get_accounts().get("91000005").is_active

    def test_the_internal_team_cannot_lock_itself_out(self) -> None:
        with pytest.raises(AccountValidationError):
            get_accounts().set_active("team.admin", False, actor_id="team-01")

    def test_a_reset_clears_the_password_and_ends_the_session(self, client: TestClient) -> None:
        student = open_account(client, "91000006", new_account(Role.STUDENT, "91000006"))
        admin = open_account(client, "team.admin")
        reset = client.post(
            "/api/admin/accounts/91000006/code", headers=admin, json={"confirm": True}
        )
        assert reset.status_code == 200, reset.text
        body = reset.json()
        assert not body["account"]["is_demo"]
        assert not body["account"]["password_set"] and body["account"]["code_outstanding"]
        assert client.get("/api/session", headers=student).status_code == 401
        assert log_in(client, "91000006").status_code == 401
        open_account(client, "91000006", body["setup_code"])

    def test_a_reset_needs_a_confirmation(self, client: TestClient) -> None:
        admin = open_account(client, "team.admin")
        new_account(Role.STUDENT, "91000007")
        unconfirmed = client.post(
            "/api/admin/accounts/91000007/code", headers=admin, json={"confirm": False}
        )
        assert unconfirmed.status_code == 400

    def test_every_change_is_in_the_account_history(self, client: TestClient) -> None:
        admin = open_account(client, "team.admin")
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
        student = open_account(client, student_login, new_account(Role.STUDENT, student_login))
        body = sealed_body(client, student, MOOC)
        created = client.post("/api/nominations", json=body, headers=student)
        assert created.status_code == 201, created.text
        nomination = created.json()["id"]
        act(client, student, nomination, "submit")

        committee = open_account(client, "hod.cse")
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
        incharge = open_account(client, "incharge.nptel")
        queue = client.get("/api/nominations", headers=incharge).json()["nominations"]
        row = next(item for item in queue if item["id"] == nomination)
        assert row["passed_by"]["person"]["name"] == "Dr. Neha Kapoor"
        assert row["passed_by"]["person"]["designation"] == "Head of Department"

    def test_the_incharge_detail_names_them_with_their_note(self, client: TestClient) -> None:
        nomination, _ = self._passed_nomination(client, "91000102")
        incharge = open_account(client, "incharge.nptel")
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


class TestAFullName:
    """A student gives their real full name before using the portal (5 October 2026)."""

    @pytest.mark.parametrize(
        "name",
        ["Test User", "abc xyz", "Fake Name", "Ishaan", "Ishaan 123", "Asdf Ghjk", "R. Sharma"],
    )
    def test_registration_refuses_what_is_not_a_name(self, client: TestClient, name: str) -> None:
        refused = register(client, "91000901", full_name=name)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["field"] == "full_name"
        assert accounts.get_accounts().get("91000901") is None

    def test_registration_keeps_the_name_and_fills_the_form(self, client: TestClient) -> None:
        created = register(client, "91000902", full_name="niyati mahajan")
        assert created.status_code == 201, created.text
        assert created.json()["account"]["name"] == "Niyati Mahajan"
        assert created.json()["example_identity"]["full_name"] == "Niyati Mahajan"

    def test_an_older_unnamed_account_gives_its_name(self, client: TestClient) -> None:
        headers = open_account(
            client, "91000903", new_account(Role.STUDENT, "91000903", display_name="")
        )
        refused = client.post("/api/account/name", json={"full_name": "Test Test"}, headers=headers)
        assert refused.status_code == 422
        named = client.post("/api/account/name", json={"full_name": "Ravi Kumar"}, headers=headers)
        assert named.status_code == 200, named.text
        assert named.json()["account"]["name"] == "Ravi Kumar"

    def test_staff_cannot_use_the_student_name_route(self, client: TestClient) -> None:
        staff = sign_in(client, "committee", "sc-name-1")
        answer = client.post("/api/account/name", json={"full_name": "Ravi Kumar"}, headers=staff)
        assert answer.status_code in (403, 404)
