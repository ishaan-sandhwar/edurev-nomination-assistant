"""Reading and changing the benefit catalogue, with every change recorded.

Layered on the same SQLite file as the nomination store (`Store.connection`), so
there is one database, one WAL journal, and one thing for a test to swap.

Three behaviours are worth knowing before reading the methods.

**Every write leaves an audit row.** Create, update, retire and restore all append
to `benefit_audit` in the same transaction as the change itself, so a change
without a record of who made it cannot exist - the same discipline the nomination
event log follows. An update writes one audit row *per changed field*, because
"someone edited this benefit" is not useful and "someone changed the criteria
summary from X to Y" is.

**Delete retires.** There is no method that drops a row. See
`src/admin/models.py` for why: the catalogue is what nominations were submitted
against, and erasing it erases the record of what was on offer.

**Seeding is idempotent.** `seed_published` fills an empty catalogue from the
categories the project already encodes, so the panel opens with all thirteen
present rather than blank. It skips any category that already has rows, so
running it twice - or after the team has edited something - changes nothing.
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import UTC, datetime

from src.admin.models import (
    Benefit,
    BenefitAction,
    BenefitAudit,
    BenefitProvenance,
)
from src.schemas import Category
from src.workflow.models import Role
from src.workflow.store import Store, get_store

logger = logging.getLogger(__name__)

# Fields a team member may edit, and the order the audit lists them in. Anything
# outside this set is not editable through the panel: the identifier, the
# provenance and the timestamps are the record's own, not content.
EDITABLE_FIELDS = ("title", "description", "criteria_summary", "source_reference", "category")


def _now() -> str:
    """UTC, to the second. Same format the nomination store writes."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_time(raw: str) -> datetime:
    """Read a stored timestamp back, tolerating a row written without a zone."""
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return datetime.now(UTC)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _to_benefit(row: sqlite3.Row) -> Benefit:
    """One database row as a Benefit."""
    return Benefit(
        benefit_id=row["benefit_id"],
        category=Category(row["category"]),
        title=row["title"],
        description=row["description"],
        criteria_summary=row["criteria_summary"],
        provenance=BenefitProvenance(row["provenance"]),
        source_reference=row["source_reference"],
        is_active=bool(row["is_active"]),
        created_at=_parse_time(row["created_at"]),
        updated_at=_parse_time(row["updated_at"]),
    )


class BenefitNotFound(LookupError):
    """No benefit with that identifier."""


class BenefitCatalogue:
    """CRUD over the benefit catalogue, audited."""

    def __init__(self, store: Store | None = None) -> None:
        self.store = store or get_store()

    @property
    def _connection(self) -> sqlite3.Connection:
        """The nomination store's connection for this thread."""
        return self.store.connection()

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def list(
        self,
        category: Category | None = None,
        include_retired: bool = False,
    ) -> list[Benefit]:
        """Benefits, newest category order first, active only unless asked otherwise."""
        clauses = []
        parameters: list[object] = []
        if category is not None:
            clauses.append("category = ?")
            parameters.append(category.value)
        if not include_retired:
            clauses.append("is_active = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        rows = self._connection.execute(
            f"SELECT * FROM benefits {where} ORDER BY category, title",  # noqa: S608
            parameters,
        ).fetchall()
        return [_to_benefit(row) for row in rows]

    def get(self, benefit_id: str) -> Benefit:
        """One benefit, or raise. Retired rows are returned; the caller decides."""
        row = self._connection.execute(
            "SELECT * FROM benefits WHERE benefit_id = ?", (benefit_id,)
        ).fetchone()
        if row is None:
            raise BenefitNotFound(benefit_id)
        return _to_benefit(row)

    def counts_by_category(self, include_retired: bool = False) -> dict[str, int]:
        """How many benefits sit under each category.

        Every category appears, including those with none. A category missing from
        the tab list because it happens to be empty is a category nobody
        remembers to fill in.
        """
        condition = "" if include_retired else "WHERE is_active = 1"
        rows = self._connection.execute(
            f"SELECT category, COUNT(*) AS total FROM benefits {condition} "  # noqa: S608
            f"GROUP BY category"
        ).fetchall()
        found = {row["category"]: row["total"] for row in rows}
        return {item.value: found.get(item.value, 0) for item in Category}

    def history(self, benefit_id: str) -> list[BenefitAudit]:
        """Every recorded change to one benefit, oldest first."""
        rows = self._connection.execute(
            "SELECT * FROM benefit_audit WHERE benefit_id = ? ORDER BY audit_id",
            (benefit_id,),
        ).fetchall()
        return [
            BenefitAudit(
                audit_id=row["audit_id"],
                benefit_id=row["benefit_id"],
                action=BenefitAction(row["action"]),
                actor_role=Role(row["actor_role"]),
                actor_id=row["actor_id"],
                at=_parse_time(row["at"]),
                field_changed=row["field_changed"],
                before=row["before"],
                after=row["after"],
                reason=row["reason"],
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Writing. Each of these audits in the same transaction as its change.
    # ------------------------------------------------------------------

    def _audit(
        self,
        connection: sqlite3.Connection,
        benefit_id: str,
        action: BenefitAction,
        actor_role: Role,
        actor_id: str,
        field_changed: str = "",
        before: str = "",
        after: str = "",
        reason: str = "",
    ) -> None:
        """Append one audit row. Called inside the caller's transaction."""
        connection.execute(
            "INSERT INTO benefit_audit (benefit_id, action, actor_role, actor_id, "
            "field_changed, before, after, reason, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                benefit_id,
                action.value,
                actor_role.value,
                actor_id,
                field_changed,
                before,
                after,
                reason,
                _now(),
            ),
        )

    def create(
        self,
        category: Category,
        title: str,
        actor_role: Role,
        actor_id: str,
        description: str = "",
        criteria_summary: str = "",
        provenance: BenefitProvenance = BenefitProvenance.ADMIN_ENTERED,
        source_reference: str = "",
    ) -> Benefit:
        """Add a benefit. Returns the stored record."""
        benefit_id = f"ben-{uuid.uuid4().hex[:12]}"
        stamp = _now()
        connection = self._connection
        with connection:
            connection.execute(
                "INSERT INTO benefits (benefit_id, category, title, description, "
                "criteria_summary, provenance, source_reference, is_active, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (
                    benefit_id,
                    category.value,
                    title.strip(),
                    description.strip(),
                    criteria_summary.strip(),
                    provenance.value,
                    source_reference.strip(),
                    stamp,
                    stamp,
                ),
            )
            self._audit(
                connection,
                benefit_id,
                BenefitAction.CREATED,
                actor_role,
                actor_id,
                after=title.strip(),
            )
        logger.info("Benefit %s created under %s", benefit_id, category.value)
        return self.get(benefit_id)

    def update(
        self,
        benefit_id: str,
        actor_role: Role,
        actor_id: str,
        reason: str = "",
        **changes: str,
    ) -> Benefit:
        """Change one or more editable fields. Returns the updated record.

        A field whose new value equals the old one is not written and not audited:
        a history full of "changed title from X to X" is a history nobody reads.
        Unknown field names are refused rather than ignored, so a typo in a client
        cannot silently do nothing.
        """
        existing = self.get(benefit_id)

        unknown = set(changes) - set(EDITABLE_FIELDS)
        if unknown:
            raise ValueError(
                f"not editable: {', '.join(sorted(unknown))}. "
                f"Editable fields are {', '.join(EDITABLE_FIELDS)}."
            )

        actual: dict[str, str] = {}
        for name, value in changes.items():
            new_value = value.strip() if isinstance(value, str) else value
            current = getattr(existing, name)
            current_value = current.value if isinstance(current, Category) else current
            if new_value != current_value:
                actual[name] = new_value

        if not actual:
            return existing

        connection = self._connection
        with connection:
            assignments = ", ".join(f"{name} = ?" for name in actual)
            connection.execute(
                f"UPDATE benefits SET {assignments}, updated_at = ? "  # noqa: S608
                f"WHERE benefit_id = ?",
                [*actual.values(), _now(), benefit_id],
            )
            for name, value in actual.items():
                current = getattr(existing, name)
                before = current.value if isinstance(current, Category) else str(current)
                self._audit(
                    connection,
                    benefit_id,
                    BenefitAction.UPDATED,
                    actor_role,
                    actor_id,
                    field_changed=name,
                    before=before,
                    after=str(value),
                    reason=reason,
                )
        logger.info("Benefit %s updated: %s", benefit_id, ", ".join(actual))
        return self.get(benefit_id)

    def retire(
        self, benefit_id: str, actor_role: Role, actor_id: str, reason: str = ""
    ) -> Benefit:
        """Clear a benefit from the active catalogue, keeping the row.

        This is what the panel's Delete does. Retiring an already-retired benefit
        is not an error and writes nothing, so a double-click cannot produce two
        history entries for one action.
        """
        existing = self.get(benefit_id)
        if not existing.is_active:
            return existing

        connection = self._connection
        with connection:
            connection.execute(
                "UPDATE benefits SET is_active = 0, updated_at = ? WHERE benefit_id = ?",
                (_now(), benefit_id),
            )
            self._audit(
                connection,
                benefit_id,
                BenefitAction.RETIRED,
                actor_role,
                actor_id,
                before="active",
                after="retired",
                reason=reason,
            )
        logger.info("Benefit %s retired", benefit_id)
        return self.get(benefit_id)

    def restore(
        self, benefit_id: str, actor_role: Role, actor_id: str, reason: str = ""
    ) -> Benefit:
        """Return a retired benefit to the active catalogue."""
        existing = self.get(benefit_id)
        if existing.is_active:
            return existing

        connection = self._connection
        with connection:
            connection.execute(
                "UPDATE benefits SET is_active = 1, updated_at = ? WHERE benefit_id = ?",
                (_now(), benefit_id),
            )
            self._audit(
                connection,
                benefit_id,
                BenefitAction.RESTORED,
                actor_role,
                actor_id,
                before="retired",
                after="active",
                reason=reason,
            )
        return self.get(benefit_id)

    # ------------------------------------------------------------------
    # Seeding
    # ------------------------------------------------------------------

    def seed_published(self, actor_id: str = "seed") -> int:
        """Fill empty categories from what the project already encodes.

        Returns how many rows were written. Idempotent by category: a category
        that already holds a row is left alone, so seeding never overwrites an
        edit the team has made.

        The seeds are transcriptions, so they carry `PUBLISHED` provenance and name
        their source. The three categories with nothing published carry a row
        saying exactly that, rather than being absent - a blank tab reads as "not
        built yet", and "no criteria published" is a finding this project is
        supposed to surface (docs/data_gaps.md §2).
        """
        from src.admin.seeds import PUBLISHED_SEEDS

        existing = {
            row["category"]
            for row in self._connection.execute("SELECT DISTINCT category FROM benefits")
        }

        written = 0
        for category, entries in PUBLISHED_SEEDS.items():
            if category.value in existing:
                continue
            for entry in entries:
                self.create(
                    category=category,
                    title=entry["title"],
                    actor_role=Role.ADMIN,
                    actor_id=actor_id,
                    description=entry.get("description", ""),
                    criteria_summary=entry.get("criteria_summary", ""),
                    provenance=BenefitProvenance(
                        entry.get("provenance", BenefitProvenance.PUBLISHED.value)
                    ),
                    source_reference=entry.get("source_reference", ""),
                )
                written += 1

        if written:
            logger.info("Seeded %d benefit(s) into the catalogue", written)
        return written


_catalogue: BenefitCatalogue | None = None


def get_catalogue() -> BenefitCatalogue:
    """The process-wide catalogue, bound to the current nomination store.

    Rebuilt when the store is swapped, which is what a test does. Holding a
    catalogue whose store had been replaced would read a database nobody else is
    writing to - a failure that looks like missing data rather than like a bug.
    """
    global _catalogue
    store = get_store()
    if _catalogue is None or _catalogue.store is not store:
        _catalogue = BenefitCatalogue(store)
    return _catalogue


__all__ = [
    "EDITABLE_FIELDS",
    "BenefitCatalogue",
    "BenefitNotFound",
    "get_catalogue",
]
