"""Demo accounts on a server other people can reach (security review, 25 November 2026).

Every demo account is seeded with a setup code published in the README. The first
person to use one chooses its password, so on a server reachable beyond this machine
every demo desk nobody has opened yet is anyone's to take - the Internal Team's
included, and that one can reset every other account. On a copy of the hub's set-up
the README's codes opened 20 of 22 desks.

``TestClosingThem`` - the accounts still holding their code are disabled, accounts in
use keep working, and the last Internal Team account gets a fresh code instead.

``TestTheConsoleCommand`` - ``issue_access_code.py close-demo`` backs up, then closes.

``TestTheLauncher`` - serve.py does not start a server with a tunnel in its allowed
hosts while such an account is open.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from src.workflow.accounts import (
    COMMITTEE_DESIGNATIONS,
    DEMO_ACCOUNTS,
    Account,
    AccountDirectory,
    SignInRefused,
)
from src.workflow.models import Role
from src.workflow.store import Store, get_store, set_store
from tests.signing import TEST_PASSWORD

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
TUNNEL = ["--allowed-host", "words.trycloudflare.com"]


def load_script(name: str) -> ModuleType:
    """A script under scripts/ as a module, without running it."""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def published(login_id: str) -> str:
    """The setup code the README prints for a demo account."""
    return next(item.access_code for item in DEMO_ACCOUNTS if item.login_id == login_id)


def take(directory: AccountDirectory, login_id: str, client: str = "outsider") -> Account:
    """What someone who has read the README does: the published code, their own password."""
    return directory.activate(login_id, published(login_id), TEST_PASSWORD, client=client)


@pytest.fixture
def directory(tmp_path: Path) -> Iterator[AccountDirectory]:
    """A database as a first start with demo accounts on leaves it: every desk seeded."""
    store = Store(tmp_path / "nominations.sqlite")
    yield AccountDirectory(store)
    store.close()


class TestClosingThem:
    """Disable what anyone could take; leave what is in use."""

    def test_an_unopened_demo_desk_is_anyones_until_closed(
        self, directory: AccountDirectory
    ) -> None:
        """The hole itself: a Head of Department's desk, taken with the README's code."""
        assert take(directory, "hod.eee").has_password

    def test_only_accounts_still_holding_their_code_are_listed(
        self, directory: AccountDirectory
    ) -> None:
        take(directory, "hod.cse", client="owner")
        listed = {account.login_id for account in directory.open_demo_codes()}
        assert "hod.cse" not in listed
        assert {"hod.eee", "team.admin", "incharge.grade"} <= listed

    def test_closing_disables_them_and_accounts_in_use_keep_working(
        self, directory: AccountDirectory
    ) -> None:
        take(directory, "hod.cse", client="owner")
        take(directory, "team.admin", client="owner")

        closed, reset, withdrawn = directory.close_demo_codes(actor_id="console")

        assert reset == []
        assert withdrawn == []
        closed_ids = {account.login_id for account in closed}
        assert "hod.eee" in closed_ids
        assert closed_ids.isdisjoint({"hod.cse", "team.admin"})
        assert directory.open_demo_codes() == []
        with pytest.raises(SignInRefused):
            take(directory, "hod.eee")
        assert directory.authenticate("hod.cse", TEST_PASSWORD, client="owner").is_active

    def test_closing_twice_changes_nothing_more(self, directory: AccountDirectory) -> None:
        directory.close_demo_codes(actor_id="console")
        assert directory.close_demo_codes(actor_id="console") == ([], [], [])

    def test_a_closed_desk_enabled_again_does_not_open_with_the_readme_code(
        self, directory: AccountDirectory
    ) -> None:
        """Disabling alone left the code in place: enabling the desk reopened it to anyone."""
        directory.close_demo_codes(actor_id="console")
        directory.set_active("hod.eee", True, actor_id="team-01")
        with pytest.raises(SignInRefused):
            take(directory, "hod.eee")

    def test_a_desk_disabled_earlier_has_its_code_withdrawn_too(
        self, directory: AccountDirectory
    ) -> None:
        """As the laptop's unused desks were on 25 October: disabled, code still held."""
        directory.set_active("incharge.nptel", False, actor_id="team-01")

        closed, _, withdrawn = directory.close_demo_codes(actor_id="console")

        assert "incharge.nptel" in {account.login_id for account in withdrawn}
        assert "incharge.nptel" not in {account.login_id for account in closed}
        directory.set_active("incharge.nptel", True, actor_id="team-01")
        with pytest.raises(SignInRefused):
            take(directory, "incharge.nptel")

    def test_a_closed_desk_opens_again_with_a_code_issued_for_it(
        self, directory: AccountDirectory
    ) -> None:
        """What the People page does to give a desk to someone: enable, then issue a code."""
        directory.close_demo_codes(actor_id="console")
        directory.set_active("hod.eee", True, actor_id="team-01")
        _, code = directory.reissue("hod.eee", actor_id="team-01")
        assert directory.activate("hod.eee", code, TEST_PASSWORD, client="faculty").has_password

    def test_desks_in_use_and_accounts_people_made_are_untouched(
        self, directory: AccountDirectory
    ) -> None:
        """A desk someone opened, a student's own account, and a code the Internal Team issued."""
        take(directory, "hod.cse", client="owner")
        student = directory.register_student(
            "12345678", TEST_PASSWORD, client="friend", full_name="Riya Sharma"
        )
        staff, _ = directory.create(
            role=Role.COMMITTEE,
            login_id="hod.mech",
            display_name="Dr. Arun Kumar",
            designation=COMMITTEE_DESIGNATIONS[0],
            department="School of Mechanical Engineering",
            category=None,
            actor_id="team-01",
        )
        kept = ("hod.cse", student.login_id, staff.login_id)

        def rows() -> dict[str, tuple]:
            found = directory.store.connection().execute(
                "SELECT login_id, is_active, is_demo, password_hash, code_hash FROM accounts"
            )
            return {row[0]: tuple(row) for row in found if row[0] in kept}

        before = rows()
        directory.close_demo_codes(actor_id="console")
        assert rows() == before

    def test_the_only_internal_team_account_gets_a_fresh_code_instead(
        self, directory: AccountDirectory
    ) -> None:
        """Disabling it would leave nobody able to issue a code."""
        _, reset, _ = directory.close_demo_codes(actor_id="console")

        assert [account.login_id for account, _ in reset] == ["team.admin"]
        code = reset[0][1]
        assert code != published("team.admin")
        account = directory.get("team.admin")
        assert account is not None and account.is_active and not account.is_demo
        with pytest.raises(SignInRefused):
            take(directory, "team.admin")
        assert directory.activate("team.admin", code, TEST_PASSWORD, client="owner").has_password


class TestTheConsoleCommand:
    """``python scripts/issue_access_code.py close-demo``."""

    def test_it_backs_up_the_database_then_closes_them(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        database = tmp_path / "nominations.sqlite"
        first_start = Store(database)
        AccountDirectory(first_start)
        first_start.close()
        monkeypatch.setenv("NOMINATION_DB", str(database))
        script = load_script("issue_access_code")

        suite_store = get_store()
        try:
            assert script.main(["close-demo"]) == 0
        finally:
            if get_store() is not suite_store:
                get_store().close()
            set_store(suite_store)

        backups = list((tmp_path / "backups").glob("nominations-before-close-demo-*.sqlite"))
        assert len(backups) == 1
        reopened = Store(database)
        try:
            assert AccountDirectory(reopened).open_demo_codes() == []
        finally:
            reopened.close()
        printed = capsys.readouterr().out
        assert "Disabled" in printed
        assert "Withdrew the README code" in printed
        assert "team.admin" in printed


class TestTheLauncher:
    """serve.py and the allowed hosts."""

    @pytest.fixture
    def serve(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
        monkeypatch.setenv("NOMINATION_DB", str(tmp_path / "nominations.sqlite"))
        monkeypatch.setenv("PORTAL_ALLOWED_HOSTS", "")
        monkeypatch.delenv("PORTAL_OPEN_SIGN_IN", raising=False)
        return load_script("serve")

    @staticmethod
    def stopped_by_demo(serve: ModuleType, argv: list[str]) -> list[str]:
        """The reasons not to start that are about demo codes."""
        args = serve.parse_args(["--api-only", *argv])
        serve.configure(args)
        return [problem for problem in serve.preflight(args) if "close-demo" in problem]

    def test_a_tunnel_with_an_unopened_demo_desk_does_not_start(self, serve: ModuleType) -> None:
        stopped = self.stopped_by_demo(serve, TUNNEL)
        assert len(stopped) == 1
        assert "README" in stopped[0]

    def test_a_server_for_this_machine_alone_is_not_stopped(self, serve: ModuleType) -> None:
        assert self.stopped_by_demo(serve, []) == []

    def test_red_team_needs_no_closing(self, serve: ModuleType) -> None:
        """Demo accounts are off for the run, so no published code opens anything."""
        assert self.stopped_by_demo(serve, [*TUNNEL, "--red-team"]) == []

    def test_once_closed_the_tunnel_starts(self, serve: ModuleType, tmp_path: Path) -> None:
        store = Store(tmp_path / "nominations.sqlite")
        try:
            AccountDirectory(store).close_demo_codes(actor_id="console")
        finally:
            store.close()
        assert self.stopped_by_demo(serve, TUNNEL) == []

    def test_with_student_desks_only_a_staff_code_does_not_count(
        self, serve: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Staff demo accounts cannot sign in under that setting, open code or not."""
        monkeypatch.setenv("PORTAL_DEMO_ACCOUNTS", "students")
        store = Store(tmp_path / "nominations.sqlite")
        try:
            directory = AccountDirectory(store)
            for account in directory.open_demo_codes():
                if account.role is Role.STUDENT:
                    directory.set_active(account.login_id, False, actor_id="console")
        finally:
            store.close()
        assert self.stopped_by_demo(serve, TUNNEL) == []
