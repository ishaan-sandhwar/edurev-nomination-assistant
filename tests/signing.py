"""Signing in through the real door, for tests that need a real account.

Most of the suite signs in through the developer door (tests/test_portal.py,
``sign_in``), which takes a role and a handle. The tests here need the door a
person uses: a password, set the first time with the account's one-time setup code.

The suite shares one database for the whole session, so an account first opened in
one test file is signed in to with a password in the next. Every file uses the
password below, which is what lets that work.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.workflow.accounts import DEMO_ACCOUNTS, get_accounts
from src.workflow.models import Role

# Long, uncommon and containing no login ID: it passes every password rule.
TEST_PASSWORD = "quiet river lamp 42"
DEMO_CODES = {item.login_id: item.access_code for item in DEMO_ACCOUNTS}


def headers_of(response) -> dict[str, str]:
    """The header every later call needs, from a sign-in that succeeded."""
    assert response.status_code == 201, response.text
    return {"X-Session-Token": response.json()["token"]}


def open_account(
    client: TestClient,
    login_id: str,
    code: str | None = None,
    password: str = TEST_PASSWORD,
) -> dict[str, str]:
    """Sign in as ``login_id`` the way its holder would, and return the header.

    The first time, the account has no password: its setup code - the published one
    for a demo account unless ``code`` is given - chooses one. After that, the
    password signs in. Either way the account's own desk tab is used.
    """
    account = get_accounts().get(login_id)
    assert account is not None, f"no account {login_id}"
    if account.has_password:
        response = client.post(
            "/api/login",
            json={"role": account.role.value, "login_id": login_id, "password": password},
        )
    else:
        response = client.post(
            "/api/accounts/activate",
            json={
                "role": account.role.value,
                "login_id": login_id,
                "setup_code": code or DEMO_CODES[login_id],
                "password": password,
            },
        )
    return headers_of(response)


def new_account(role: Role, login_id: str, **fields) -> str:
    """Create an account straight in the directory and return its setup code."""
    defaults = {"display_name": f"Test {login_id}"}
    if role is Role.COMMITTEE:
        defaults["designation"] = "Faculty Member"
    _, code = get_accounts().create(
        role=role, login_id=login_id, actor_id="team-01", **{**defaults, **fields}
    )
    return code
