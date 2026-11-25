"""No request, document or model answer can become SQL (security review, 25 November 2026).

Every value reaches SQLite as a bound parameter (``?``), so ``' OR 1=1 --`` is text and
nothing else. A few statements assemble their SQL text in code - placeholder lists,
migration column names, the admin's editable fields - and every one of those was read
and found to be built from constants alone. These tests keep it that way.

``TestTheSqlText`` - reads every SQL call in ``src/`` and ``scripts/``. A call whose SQL
text is not a plain literal must be one of the sites reviewed below; a new one fails
here until somebody has read it, the same way a new write route has to join the list in
tests/test_api.py.

``TestOverHttp`` - classic injection strings sent through sign-in, sign-up, the setup
code, the session header, ids in addresses, a filter and a saved title. No server error,
no table gone, no role changed, and the title comes back exactly as typed.
"""

from __future__ import annotations

import ast
import urllib.parse
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.workflow.store import get_store
from tests.sealing import sealed_body
from tests.test_portal import MOOC, sign_in

ROOT = Path(__file__).resolve().parents[1]

# Calls that run SQL, and which argument holds the SQL text.
SQL_CALLS = {"execute": 0, "executemany": 0, "executescript": 0, "_lock_from": 1}

# (file, function, what the SQL text is built from). Each was read on 25 November 2026:
# placeholder strings made only of "?", column names from fixed tuples or from the
# EDITABLE_FIELDS allowlist, WHERE clauses of literal fragments, and schema constants.
REVIEWED = {
    ("scripts/seed_demo_analytics.py", "clear", ("table",)),
    ("src/admin/store.py", "BenefitCatalogue.list", ("where",)),
    ("src/admin/store.py", "BenefitCatalogue.counts_by_category", ("condition",)),
    ("src/admin/store.py", "BenefitCatalogue.update", ("assignments",)),
    ("src/analytics/assistant.py", "FileShelf._connection", ("SHELF_SCHEMA",)),
    ("src/committee/note_style.py", "_connection", ("TABLE",)),
    ("src/discovery/store.py", "_connection", ("TABLE",)),
    ("src/learning/store.py", "LearningStore.__init__", ("SCHEMA",)),
    ("src/learning/store.py", "LearningStore.rows", ("where",)),
    ("src/learning/store.py", "LearningStore.category_counts", ("' AND '.join(clauses)",)),
    ("src/learning/typed_levels.py", "TypedLevels.__init__", ("SCHEMA",)),
    ("src/research/store.py", "_connection", ("TABLE",)),
    ("src/routing/profiles.py", "HodDirectory.__init__", ("SCHEMA",)),
    ("src/workflow/accounts.py", "AccountDirectory.__init__", ("SCHEMA",)),
    ("src/workflow/accounts.py", "AccountDirectory._add_password_columns", ("column",)),
    ("src/workflow/accounts.py", "AccountDirectory.cards_for", ("marks",)),
    ("src/workflow/accounts.py", "AccountDirectory._reserve_attempt", ("counted",)),
    ("src/workflow/accounts.py", "AccountDirectory._lock_from", ("query",)),
    ("src/workflow/accounts.py", "AccountDirectory.update", ("column",)),
    ("src/workflow/security_log.py", "SecurityLog.__init__", ("SCHEMA",)),
    ("src/workflow/store.py", "Store.__init__", ("SCHEMA",)),
    ("src/workflow/store.py", "Store._migrate", ("column",)),
    ("src/workflow/store.py", "Store._migrate", ("column", "default")),
    ("src/workflow/store.py", "Store._migrate", ("column", "column")),
    ("src/workflow/store.py", "Store.visible_to", ("columns", "condition")),
    ("src/workflow/store.py", "Store.can_see", ("condition",)),
    ("src/workflow/store.py", "Store.in_route_state", ("columns", "marks")),
    ("src/workflow/store.py", "Store.orphaned_assignments", ("keep",)),
    ("src/workflow/store.py", "Store.release_evidence", ("marks",)),
    ("src/workflow/store.py", "Store.committee_passes", ("marks",)),
}


def _is_literal(node: ast.expr) -> bool:
    """A string constant, or constants joined with +."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_literal(node.left) and _is_literal(node.right)
    return False


def _built_from(node: ast.expr) -> tuple[str, ...]:
    """What a non-literal SQL text is made of, as source text."""
    if isinstance(node, ast.JoinedStr):
        return tuple(
            ast.unparse(part.value) for part in node.values if isinstance(part, ast.FormattedValue)
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _built_from(node.left) + _built_from(node.right)
    if _is_literal(node):
        return ()
    return (ast.unparse(node),)


class _Finder(ast.NodeVisitor):
    """Every SQL call whose text is built, with the function it sits in."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.sites: set[tuple[str, str, tuple[str, ...]]] = set()

    def _enter(self, node: ast.AST) -> None:
        self.scope.append(node.name)  # type: ignore[attr-defined]
        self.generic_visit(node)
        self.scope.pop()

    visit_ClassDef = _enter
    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        name = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        index = SQL_CALLS.get(name)
        if index is not None and len(node.args) > index and not _is_literal(node.args[index]):
            self.sites.add((self.path, ".".join(self.scope), _built_from(node.args[index])))
        self.generic_visit(node)


def sql_sites() -> set[tuple[str, str, tuple[str, ...]]]:
    """Every built SQL text under src/ and scripts/."""
    found: set[tuple[str, str, tuple[str, ...]]] = set()
    for path in sorted([*(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")]):
        finder = _Finder(path.relative_to(ROOT).as_posix())
        finder.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        found |= finder.sites
    return found


class TestTheSqlText:
    """SQL text is written by this code, never by what arrives."""

    def test_every_built_sql_text_has_been_reviewed(self) -> None:
        unreviewed = sql_sites() - REVIEWED
        assert not unreviewed, (
            "SQL text built from something other than a literal. Bind values with ? "
            "instead; if only constants go into it, read it and add it to REVIEWED: "
            f"{sorted(unreviewed)}"
        )

    def test_the_finder_sees_a_value_put_into_sql(self) -> None:
        """The check itself: an f-string with a request value in it is caught."""
        source = (
            "def find(connection, title):\n"
            "    return connection.execute(f\"SELECT * FROM nominations WHERE title = '{title}'\")"
        )
        finder = _Finder("example.py")
        finder.visit(ast.parse(source))
        assert finder.sites == {("example.py", "find", ("title",))}


PASSWORD = "quiet river lamp 42"
PAYLOADS = [
    "' OR '1'='1",
    "' OR 1=1 --",
    "admin'--",
    "'; DROP TABLE nominations; --",
    '"; DROP TABLE accounts; --',
    "') OR ('1'='1",
    "1 UNION SELECT password_hash, code_hash FROM accounts --",
    "%' OR '%'='",
    "x'); UPDATE accounts SET role='admin' WHERE '1'='1'; --",
    "\\'; SELECT sqlite_version(); --",
]


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def _tables() -> set[str]:
    rows = get_store().connection().execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row[0] for row in rows}


def _roles() -> dict[str, str]:
    rows = get_store().connection().execute("SELECT login_id, role FROM accounts")
    return {row[0]: row[1] for row in rows}


class TestOverHttp:
    """The strings an attacker types first, through the doors a browser has."""

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_a_payload_is_only_text(self, client: TestClient, payload: str) -> None:
        student = sign_in(client, "student", "anon-sql-1")
        admin = sign_in(client, "admin", "team-sql-1")
        school = sign_in(client, "hos", "hos-sql-1")
        tables, roles = _tables(), _roles()
        quoted = urllib.parse.quote(payload, safe="")

        answers = {
            "sign in": client.post(
                "/api/login", json={"login_id": payload, "password": payload}
            ).status_code,
            "create an account": client.post(
                "/api/accounts/register",
                json={"login_id": payload, "password": PASSWORD, "full_name": payload},
            ).status_code,
            "setup code": client.post(
                "/api/accounts/activate",
                json={"login_id": payload, "setup_code": payload, "password": PASSWORD},
            ).status_code,
            "session header": client.get(
                "/api/session", headers={"X-Session-Token": payload}
            ).status_code,
            "nomination id": client.get(f"/api/nominations/{quoted}", headers=student).status_code,
            "page id": client.get(
                f"/api/nominations/{quoted}/evidence/{quoted}", headers=student
            ).status_code,
            "registration number": client.get(
                f"/api/analytics/students/{quoted}", headers=school
            ).status_code,
            "category filter": client.get(
                "/api/admin/benefits", params={"category": payload}, headers=admin
            ).status_code,
        }
        assert all(code < 500 for code in answers.values()), answers
        assert answers["sign in"] in (401, 429)
        assert answers["session header"] == 401
        assert answers["nomination id"] == 404

        body = sealed_body(client, student, {**MOOC, "title": payload, "description": payload})
        saved = client.post("/api/nominations", json=body, headers=student)
        assert saved.status_code == 201, saved.text
        opened = client.get(f"/api/nominations/{saved.json()['id']}", headers=student).json()
        assert opened["title"] == payload

        assert tables <= _tables(), "a table is gone"
        after = _roles()
        assert all(after.get(login) == role for login, role in roles.items())
        assert "admin" not in {role for login, role in after.items() if login not in roles}
