"""Where discovered recipes wait for a person, and where approved ones are found.

Kept in the workflow database beside the nominations, through the same
connection, so one file, one journal and one test fixture serve it.

A row holds the recipe and the evidence for it, never the person it was tested
with: no holder name, no certificate identifier, no page text (``sandbox.py``).
Approval is a person's act and is recorded with who did it and when. Only an
approved recipe is returned by ``approved_for``, which is the only way the
verification stages reach this table.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from src.discovery.recipe import DiscoveredRecipe

TABLE = """
CREATE TABLE IF NOT EXISTS discovered_recipes (
    id               TEXT PRIMARY KEY,
    issuer_name      TEXT NOT NULL,
    issuer_slug      TEXT NOT NULL,
    source           TEXT NOT NULL DEFAULT '',
    portal_url       TEXT NOT NULL DEFAULT '',
    portal_domain    TEXT NOT NULL DEFAULT '',
    recipe_json      TEXT NOT NULL DEFAULT '',
    synthesizer      TEXT NOT NULL DEFAULT '',
    control_json     TEXT NOT NULL DEFAULT '',
    positive_json    TEXT NOT NULL DEFAULT '',
    sandbox_success  INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL,
    notes_json       TEXT NOT NULL DEFAULT '[]',
    provenance_json  TEXT NOT NULL DEFAULT '{}',
    created_at       TEXT NOT NULL,
    reviewed_at      TEXT,
    reviewed_by      TEXT,
    review_reason    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS discovered_recipes_slug ON discovered_recipes (issuer_slug, status);
"""


class RecipeStatus(str, Enum):
    """Where a discovered recipe stands."""

    CANDIDATE = "candidate"  # passed the sandbox; waiting for a person
    NEEDS_PERSON = "needs_person"  # the agent stopped somewhere a person has to finish
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class StoredRecipe:
    """One row, as the Internal Team reads it."""

    id: str
    issuer_name: str
    issuer_slug: str
    source: str
    portal_url: str
    portal_domain: str
    recipe: dict[str, Any] | None
    synthesizer: str
    control: dict[str, Any] | None
    positive: dict[str, Any] | None
    sandbox_success: bool
    status: RecipeStatus
    notes: list[str]
    provenance: dict[str, Any]
    created_at: str
    reviewed_at: str | None
    reviewed_by: str | None
    review_reason: str

    def to_json(self) -> dict[str, Any]:
        """The row for the Internal Team's screen."""
        return {**asdict(self), "status": self.status.value}

    @property
    def parsed_recipe(self) -> DiscoveredRecipe | None:
        """The recipe as a validated object, or None when there is none."""
        return DiscoveredRecipe.model_validate(self.recipe) if self.recipe else None

    @property
    def control_passed(self) -> bool:
        """True when the control run ran on the portal and showed no name."""
        control = self.control or {}
        return (
            bool(control)
            and not control.get("error")
            and control.get("on_portal_domain")
            and not control.get("names_holder")
        )


def issuer_slug(issuer_name: str) -> str:
    """The issuer's name as a lookup key: lowercase words joined by hyphens."""
    return "-".join(re.findall(r"[a-z0-9]+", issuer_name.lower()))


def _now() -> str:
    """Now, in UTC, to the second."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _connection():
    """The shared workflow connection, with this table in place."""
    from src.workflow.store import get_store

    connection = get_store().connection()
    connection.executescript(TABLE)
    return connection


def _loads(text: str | None, empty: Any) -> Any:
    """JSON from a column, or the empty value."""
    if not text:
        return empty
    return json.loads(text)


def _row(row: Any) -> StoredRecipe:
    """One database row as a StoredRecipe."""
    return StoredRecipe(
        id=row["id"],
        issuer_name=row["issuer_name"],
        issuer_slug=row["issuer_slug"],
        source=row["source"],
        portal_url=row["portal_url"],
        portal_domain=row["portal_domain"],
        recipe=_loads(row["recipe_json"], None),
        synthesizer=row["synthesizer"],
        control=_loads(row["control_json"], None),
        positive=_loads(row["positive_json"], None),
        sandbox_success=bool(row["sandbox_success"]),
        status=RecipeStatus(row["status"]),
        notes=_loads(row["notes_json"], []),
        provenance=_loads(row["provenance_json"], {}),
        created_at=row["created_at"],
        reviewed_at=row["reviewed_at"],
        reviewed_by=row["reviewed_by"],
        review_reason=row["review_reason"],
    )


def save(state: dict[str, Any], status: RecipeStatus) -> str:
    """Record one run of the graph. Takes the state; keeps nothing about the person."""
    from src.discovery.safety import host_of, registrable_domain

    recipe_id = uuid.uuid4().hex
    portal_url = state.get("portal_url") or ""
    provenance = {
        "search_results": state.get("search_results") or [],
        "dom_sha256": state.get("dom_sha256") or "",
        "injection_suspected": bool(state.get("injection_suspected")),
        "discovered_on": _now(),
    }
    with _connection() as connection:
        connection.execute(
            """
            INSERT INTO discovered_recipes (id, issuer_name, issuer_slug, source, portal_url,
                portal_domain, recipe_json, synthesizer, control_json, positive_json,
                sandbox_success, status, notes_json, provenance_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                recipe_id,
                state.get("issuer_name") or "",
                issuer_slug(state.get("issuer_name") or ""),
                state.get("source") or "",
                portal_url,
                registrable_domain(host_of(portal_url)) if portal_url else "",
                json.dumps(state["synthesized_recipe"]) if state.get("synthesized_recipe") else "",
                state.get("synthesizer") or "",
                json.dumps(state["control_result"]) if state.get("control_result") else "",
                json.dumps(state["positive_result"]) if state.get("positive_result") else "",
                int(bool(state.get("sandbox_success"))),
                status.value,
                json.dumps(list(state.get("notes") or [])),
                json.dumps(provenance),
                _now(),
            ),
        )
    return recipe_id


def list_recipes(status: RecipeStatus | None = None) -> list[StoredRecipe]:
    """Every recorded run, newest first, optionally one status only."""
    connection = _connection()
    if status is None:
        rows = connection.execute(
            "SELECT * FROM discovered_recipes ORDER BY created_at DESC"
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT * FROM discovered_recipes WHERE status = ? ORDER BY created_at DESC",
            (status.value,),
        ).fetchall()
    return [_row(row) for row in rows]


def get(recipe_id: str) -> StoredRecipe | None:
    """One recorded run, or None."""
    row = (
        _connection()
        .execute("SELECT * FROM discovered_recipes WHERE id = ?", (recipe_id,))
        .fetchone()
    )
    return _row(row) if row else None


class ReviewRefused(ValueError):
    """A review that cannot be recorded, with the reason a person reads."""


def review(recipe_id: str, *, approve: bool, reviewer: str, reason: str) -> StoredRecipe:
    """Record a person's approval or rejection of one recipe.

    Approval needs a recipe whose control run passed: a person may vouch for a
    portal the agent could not, but not for a page that shows names for records
    that do not exist.
    """
    current = get(recipe_id)
    if current is None:
        raise ReviewRefused("No such method.")
    if current.status in (RecipeStatus.APPROVED, RecipeStatus.REJECTED):
        raise ReviewRefused(f"This method was already {current.status.value}.")
    if approve and current.recipe is None:
        raise ReviewRefused(
            "There is no method to approve - the search stopped before writing one."
        )
    if (
        approve
        and not current.control_passed
        and not (current.parsed_recipe and current.parsed_recipe.is_login_gated)
    ):
        raise ReviewRefused(
            "This method did not pass its control run, so approving it would trust a page "
            "that shows names regardless of the record."
        )
    with _connection() as connection:
        connection.execute(
            """
            UPDATE discovered_recipes
            SET status = ?, reviewed_at = ?, reviewed_by = ?, review_reason = ?
            WHERE id = ?
            """,
            (
                (RecipeStatus.APPROVED if approve else RecipeStatus.REJECTED).value,
                _now(),
                reviewer,
                reason.strip()[:500],
                recipe_id,
            ),
        )
    updated = get(recipe_id)
    assert updated is not None
    return updated


def approved_for(issuer_name: str) -> StoredRecipe | None:
    """The most recently approved recipe for exactly this issuer, or None.

    Exact on the whole name, never by containment: "Infosys" must not reach a
    recipe approved for "Infosys Springboard".
    """
    slug = issuer_slug(issuer_name or "")
    if not slug:
        return None
    row = (
        _connection()
        .execute(
            """
        SELECT * FROM discovered_recipes
        WHERE issuer_slug = ? AND status = ?
        ORDER BY reviewed_at DESC LIMIT 1
        """,
            (slug, RecipeStatus.APPROVED.value),
        )
        .fetchone()
    )
    return _row(row) if row else None


def usable_for_portal(portal_domain: str) -> StoredRecipe | None:
    """The method to use on a portal a certificate itself names, or None.

    Approved first. Failing that, a candidate whose sandbox passed - its control run
    showed no name for a made-up identifier and its real run showed the holder's -
    because the certificate pointing at the portal is the issuer's own claim that
    it verifies there, the same trust a QR code gets. Failing that, a run that found
    a login wall, so a document can say why nothing could be checked. Never a
    rejected method, and never one found only by search.
    """
    domain = (portal_domain or "").strip().lower()
    if not domain:
        return None
    rows = (
        _connection()
        .execute(
            """
            SELECT * FROM discovered_recipes
            WHERE portal_domain = ? AND status IN (?, ?, ?)
            ORDER BY created_at DESC
            """,
            (
                domain,
                RecipeStatus.APPROVED.value,
                RecipeStatus.CANDIDATE.value,
                RecipeStatus.NEEDS_PERSON.value,
            ),
        )
        .fetchall()
    )
    stored = [_row(row) for row in rows]
    approved = [item for item in stored if item.status is RecipeStatus.APPROVED]
    passed = [
        item
        for item in stored
        if item.status is RecipeStatus.CANDIDATE
        and item.sandbox_success
        and item.source in ("qr", "printed")
    ]
    walled = [
        item
        for item in stored
        if item.parsed_recipe is not None and item.parsed_recipe.is_login_gated
    ]
    for group in (approved, passed, walled):
        if group:
            return group[0]
    return None


def usable_for_issuer(issuer_name: str) -> StoredRecipe | None:
    """The method to use for a certificate naming this issuer, when it names no site.

    So the next certificate from an issuer costs one run, not another search (the
    author's ask, 7 October 2026: "search krke humhare system mei save bhi ho jaye
    jisse future mei verification fast hoye"). Approved first. Failing that, a
    candidate whose sandbox passed - no name for a made-up number, the holder's
    name for the real one - which the sandbox only lets happen on a site the
    certificate named or one carrying the issuer's name. Failing that, a login
    wall. Exact on the issuer's whole name, as ``approved_for`` is.
    """
    slug = issuer_slug(issuer_name or "")
    if not slug:
        return None
    rows = (
        _connection()
        .execute(
            """
            SELECT * FROM discovered_recipes
            WHERE issuer_slug = ? AND status IN (?, ?, ?)
            ORDER BY created_at DESC
            """,
            (
                slug,
                RecipeStatus.APPROVED.value,
                RecipeStatus.CANDIDATE.value,
                RecipeStatus.NEEDS_PERSON.value,
            ),
        )
        .fetchall()
    )
    stored = [_row(row) for row in rows]
    approved = [item for item in stored if item.status is RecipeStatus.APPROVED]
    passed = [
        item
        for item in stored
        if item.status is RecipeStatus.CANDIDATE and item.sandbox_success
    ]
    walled = [
        item
        for item in stored
        if item.parsed_recipe is not None and item.parsed_recipe.is_login_gated
    ]
    for group in (approved, passed, walled):
        if group:
            return group[0]
    return None


def recently_tried(issuer_name: str, since_iso: str) -> bool:
    """True when this issuer already has a run on record since a moment."""
    row = (
        _connection()
        .execute(
            "SELECT 1 FROM discovered_recipes WHERE issuer_slug = ? AND created_at >= ? LIMIT 1",
            (issuer_slug(issuer_name or ""), since_iso),
        )
        .fetchone()
    )
    return row is not None
