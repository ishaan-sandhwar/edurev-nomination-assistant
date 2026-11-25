"""Issue one-time setup codes from the server's own terminal.

With the published demo accounts switched off (the default), somebody has to hold
the first Internal Team account, and the only place that can be trusted to create
one is the machine the server runs on: whoever has a shell here already has the
database. This is that door. It prints a one-time setup code; the person opens the
sign-in page, chooses "Set up your account" and uses the code once to choose their
password - the page has one form for every desk, and the account opens its own.
Everything it does is also written to the account's audit history, attributed to
``console``.

    python scripts/issue_access_code.py list
    python scripts/issue_access_code.py create --role admin --login-id team.lead \\
        --name "Internal Team"
    python scripts/issue_access_code.py create --role committee --login-id hod.cse \\
        --name "Dr. Neha Kapoor" --designation "Head of Department" --department "School of CSE"
    python scripts/issue_access_code.py create --role incharge --login-id incharge.grade \\
        --name "Grade Upgradation Incharge" --category grade_upgradation
    python scripts/issue_access_code.py create --role hos --login-id hos.cse \\
        --name "Head of School" --department "School of CSE"
    python scripts/issue_access_code.py reissue --login-id hod.cse
    python scripts/issue_access_code.py close-demo

Students normally create their own accounts on the sign-in page; ``create --role
student`` is for a student the Internal Team sets up by hand.

A code is printed once and stored only as a scrypt hash; nothing can read it back.
``reissue`` resets an account: a new setup code, the password cleared, any lock
lifted, the account signed out everywhere. A demo account given one stops being a
demo account, because its code is no longer the published one.

``close-demo`` is for a server other people can reach. Every demo account that
still holds the setup code published in the README is disabled - anyone could
otherwise choose its password and take the desk - after a checked copy of the
database is written to ``backups/`` beside it, and the code is withdrawn, from
demo accounts disabled earlier too, so enabling a desk again does not reopen it to
the README's readers. Accounts already in use, and every account that is not a demo
account, keep working untouched. If the only Internal Team account is one of them,
it is given a fresh code instead, because nobody would be left to issue codes.

The database is the one the server uses: ``NOMINATION_DB`` when set, otherwise
``outputs/nominations.sqlite``. Run this with the same environment as the server.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.env import load as load_env  # noqa: E402 - after the path above
from src.schemas import Category  # noqa: E402
from src.workflow.accounts import (  # noqa: E402
    COMMITTEE_DESIGNATIONS,
    AccountDirectory,
    AccountError,
    get_accounts,
)
from src.workflow.models import ROLE_LABELS, Role  # noqa: E402
from src.workflow.store import DEFAULT_DB, Store, set_store  # noqa: E402

CONSOLE = "console"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """The command line."""
    parser = argparse.ArgumentParser(
        description="Issue one-time setup codes from the server's terminal.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("list", help="every account, without codes")

    create = commands.add_parser("create", help="add a person and print their setup code")
    create.add_argument("--role", required=True, choices=[role.value for role in Role])
    create.add_argument("--login-id", required=True)
    create.add_argument("--name", required=True, help="the name other desks are shown")
    create.add_argument(
        "--designation",
        default="",
        help=f"committee only: one of {', '.join(COMMITTEE_DESIGNATIONS)}",
    )
    create.add_argument("--department", default="")
    create.add_argument(
        "--category", default=None, choices=[category.value for category in Category],
        help="incharge only: the one category held",
    )

    reissue = commands.add_parser(
        "reissue", help="reset: new setup code, password cleared, signed out"
    )
    reissue.add_argument("--login-id", required=True)

    commands.add_parser(
        "close-demo",
        help="disable every demo account still holding its published setup code",
    )
    return parser.parse_args(argv)


def _backup(database: Path) -> Path:
    """A checked copy of the database in ``backups/`` beside it, before a bulk change."""
    folder = database.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{database.stem}-before-close-demo-{time.strftime('%Y%m%d-%H%M%S')}.sqlite"
    source = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    copy = sqlite3.connect(target)
    try:
        source.backup(copy)
        verdict = copy.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        source.close()
        copy.close()
    if verdict != "ok":
        raise SystemExit(f"The backup did not check ok ({verdict}). Nothing was changed.")
    return target


def _close_demo(directory: AccountDirectory, database: Path) -> None:
    """Disable the demo accounts anyone could take, and say what is still open."""
    backup = _backup(database)
    print(f"Backup: {backup}")
    closed, reset, withdrawn = directory.close_demo_codes(actor_id=CONSOLE)
    print(f"Disabled {len(closed)} demo account(s) nobody had opened yet.")
    for account in closed:
        print(f"  {account.login_id}")
    print(
        f"Withdrew the README code from {len(withdrawn)} demo account(s) already disabled."
        + (" Opening one again needs a new code from the People page." if withdrawn else "")
    )
    for account, code in reset:
        print(f"\n{account.login_id} is the only Internal Team account: given a new code instead.")
        _print_code(account.login_id, account.role, code, reset=True)
    in_use = [item for item in directory.list_all() if item.is_demo and item.is_active]
    if in_use:
        print("\nStill open, because someone already chose a password. Reset any you did not")
        print("open yourself: python scripts/issue_access_code.py reissue --login-id <login id>")
        for account in in_use:
            print(f"  {account.login_id:24} password set {account.password_set_at or '?'}")


def _print_code(login_id: str, role: Role, code: str, *, reset: bool) -> None:
    """The code, once, with what to do with it."""
    link = "Forgot password?" if reset or role is Role.STUDENT else "Set up your account"
    print(f"\n  {ROLE_LABELS[role]}  {login_id}")
    print(f"  Setup code:  {code}\n")
    print("  Shown once. Hand it to the person directly; nothing can read it back.")
    print(f'  On the sign-in page: "{link}", their login ID, this code,')
    print("  then a password of their own. The code works once.")


def main(argv: list[str] | None = None) -> int:
    """Run one command. Returns the process exit code."""
    load_env()
    args = parse_args(argv)
    # The server's database, whichever directory this was started from: the
    # default path is relative, and a code issued into a second database opens
    # nothing on the real one.
    database = Path(os.environ.get("NOMINATION_DB") or PROJECT_ROOT / DEFAULT_DB)
    set_store(Store(database))
    directory = get_accounts()
    try:
        if args.command == "close-demo":
            _close_demo(directory, database)
            return 0

        if args.command == "list":
            for account in directory.list_all():
                flags = [
                    "" if account.has_password else "no password yet",
                    "demo" if account.is_demo else "",
                    "disabled" if not account.is_active else "",
                    "locked" if account.locked() else "",
                ]
                held = f" [{account.category.value}]" if account.category else ""
                print(
                    f"{account.login_id:24} {ROLE_LABELS[account.role]:20} "
                    f"{account.display_name}{held} {' '.join(flag for flag in flags if flag)}"
                )
            return 0

        if args.command == "create":
            role = Role(args.role)
            account, code = directory.create(
                role=role,
                login_id=args.login_id,
                display_name=args.name,
                designation=args.designation,
                department=args.department,
                category=Category(args.category) if args.category else None,
                actor_id=CONSOLE,
            )
            _print_code(account.login_id, account.role, code, reset=False)
            return 0

        account, code = directory.reissue(args.login_id, actor_id=CONSOLE)
        _print_code(account.login_id, account.role, code, reset=True)
        return 0
    except AccountError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
