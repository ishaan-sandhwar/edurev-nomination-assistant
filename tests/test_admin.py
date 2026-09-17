"""Tests for the internal team's benefit catalogue.

The interesting assertions here are not that CRUD works. They are the four
properties that make this panel safe to give an internal team:

* **Authorisation is on the route.** Every admin endpoint refuses a student, a
  committee member and the Category Incharge. A screen that declines to draw a
  button is a courtesy; this is the control (design rules §5).
* **Delete does not destroy.** A retired benefit is still readable and still
  restorable, because a nomination submitted against it has to keep resolving.
* **Every change is attributable.** Create, update and retire all leave an audit
  row naming the role and the pseudonymous handle - never a person.
* **Seeding invents nothing.** The three categories with no published criteria
  come up empty, because a placeholder benefit for them would be exactly the
  invented rule the project notes §4 forbids.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.admin.models import BenefitProvenance, BenefitValidationError, validate_benefit
from src.admin.seeds import PUBLISHED_SEEDS, UNSEEDED_REASONS
from src.admin.store import BenefitCatalogue, BenefitNotFound
from src.api.main import app
from src.schemas import Category
from src.workflow.models import Role
from src.workflow.store import Store, get_store, set_store


@pytest.fixture
def store(tmp_path):
    """A fresh database per test, swapped in globally and put back afterwards.

    Function-scoped rather than sharing the session store, because half of these
    tests are about seeding and counting: one test's rows would decide whether the
    next one's assertion held, which is the failure mode conftest already avoids
    for nominations.
    """
    previous = get_store()
    fresh = Store(tmp_path / "admin.sqlite")
    set_store(fresh)
    yield fresh
    fresh.close()
    set_store(previous)


@pytest.fixture
def catalogue(store) -> BenefitCatalogue:
    """A catalogue over the test store."""
    return BenefitCatalogue(store)


@pytest.fixture
def client(store) -> TestClient:
    """A client whose routes read the per-test store."""
    return TestClient(app)


def _token(client: TestClient, role: str, subject: str) -> dict[str, str]:
    """Open a session and return the header that carries it.

    An Incharge session must name a category. Which one is immaterial here - the
    point of these tests is that no workflow role reaches the catalogue at all.
    """
    body: dict[str, str] = {"role": role, "subject_id": subject}
    if role == "incharge":
        body["category"] = "nptel_mooc"
    response = client.post("/api/session", json=body)
    assert response.status_code == 201
    return {"X-Session-Token": response.json()["token"]}


class TestValidation:
    """What the panel refuses before anything reaches the database."""

    def test_it_reports_every_problem_at_once(self):
        """A form corrected one field per round trip is a form nobody finishes."""
        with pytest.raises(BenefitValidationError) as caught:
            validate_benefit(category="not_a_category", title="", provenance="nonsense")
        assert len(caught.value.problems) == 3

    def test_a_valid_benefit_parses(self):
        """The happy path returns the parsed enums, not the raw strings."""
        category, provenance = validate_benefit(
            category="projects", title="Course equivalence", provenance="published"
        )
        assert category is Category.PROJECTS
        assert provenance is BenefitProvenance.PUBLISHED

    def test_an_over_long_title_is_refused(self):
        """An unbounded string in a catalogue is an unbounded string on every screen."""
        with pytest.raises(BenefitValidationError, match="title"):
            validate_benefit(category="projects", title="x" * 500)


class TestCatalogue:
    """The store itself."""

    def test_a_created_benefit_reads_back(self, catalogue):
        """Round trip, with the fields the panel sent."""
        made = catalogue.create(
            category=Category.PROJECTS,
            title="Course equivalence",
            actor_role=Role.ADMIN,
            actor_id="team-01",
            criteria_summary="CGPA 6.0 or above.",
        )
        assert catalogue.get(made.benefit_id).title == "Course equivalence"

    def test_retire_keeps_the_row(self, catalogue):
        """Delete must not destroy: a nomination may still point at this."""
        made = catalogue.create(
            category=Category.PROJECTS, title="Temporary", actor_role=Role.ADMIN, actor_id="t"
        )
        catalogue.retire(made.benefit_id, Role.ADMIN, "t", reason="superseded")

        assert catalogue.get(made.benefit_id).is_active is False
        assert made.benefit_id not in {item.benefit_id for item in catalogue.list()}
        assert made.benefit_id in {
            item.benefit_id for item in catalogue.list(include_retired=True)
        }

    def test_a_retired_benefit_can_be_restored(self, catalogue):
        """The undo the confirm dialog promises."""
        made = catalogue.create(
            category=Category.PROJECTS, title="Back again", actor_role=Role.ADMIN, actor_id="t"
        )
        catalogue.retire(made.benefit_id, Role.ADMIN, "t")
        catalogue.restore(made.benefit_id, Role.ADMIN, "t")
        assert catalogue.get(made.benefit_id).is_active is True

    def test_retiring_twice_records_one_event(self, catalogue):
        """A double-click must not produce two history entries for one action."""
        made = catalogue.create(
            category=Category.PROJECTS, title="Once", actor_role=Role.ADMIN, actor_id="t"
        )
        catalogue.retire(made.benefit_id, Role.ADMIN, "t")
        catalogue.retire(made.benefit_id, Role.ADMIN, "t")
        retirements = [
            entry for entry in catalogue.history(made.benefit_id) if entry.action.value == "retired"
        ]
        assert len(retirements) == 1

    def test_an_update_audits_each_changed_field(self, catalogue):
        """'Someone edited this' is not useful; which field changed is."""
        made = catalogue.create(
            category=Category.PROJECTS,
            title="Before",
            description="old",
            actor_role=Role.ADMIN,
            actor_id="t",
        )
        catalogue.update(
            made.benefit_id,
            Role.ADMIN,
            "t",
            reason="clarified",
            title="After",
            description="new",
        )
        changed = {
            entry.field_changed
            for entry in catalogue.history(made.benefit_id)
            if entry.action.value == "updated"
        }
        assert changed == {"title", "description"}

    def test_an_unchanged_field_is_not_audited(self, catalogue):
        """A history full of 'changed X from A to A' is a history nobody reads."""
        made = catalogue.create(
            category=Category.PROJECTS, title="Same", actor_role=Role.ADMIN, actor_id="t"
        )
        catalogue.update(made.benefit_id, Role.ADMIN, "t", title="Same")
        assert [entry.action.value for entry in catalogue.history(made.benefit_id)] == ["created"]

    def test_an_unknown_field_is_refused(self, catalogue):
        """A typo in a client must not silently do nothing."""
        made = catalogue.create(
            category=Category.PROJECTS, title="X", actor_role=Role.ADMIN, actor_id="t"
        )
        with pytest.raises(ValueError, match="not editable"):
            catalogue.update(made.benefit_id, Role.ADMIN, "t", provenance="published")

    def test_a_missing_benefit_raises(self, catalogue):
        """Not a silent None: the caller has to handle it."""
        with pytest.raises(BenefitNotFound):
            catalogue.get("ben-nope")

    def test_the_audit_names_a_role_and_a_handle_not_a_person(self, catalogue):
        """design rules §2 rule 8, applied to the catalogue's own log."""
        made = catalogue.create(
            category=Category.PROJECTS, title="X", actor_role=Role.ADMIN, actor_id="team-07"
        )
        entry = catalogue.history(made.benefit_id)[0]
        assert entry.actor_role is Role.ADMIN
        assert entry.actor_id == "team-07"


class TestSeeding:
    """What the panel opens with."""

    def test_seeding_fills_the_documented_categories(self, catalogue):
        """The team should not retype what the Manual already says."""
        written = catalogue.seed_published()
        assert written == sum(len(items) for items in PUBLISHED_SEEDS.values())

    def test_seeding_is_idempotent(self, catalogue):
        """Safe to press twice, and safe to press after the team has edited."""
        catalogue.seed_published()
        assert catalogue.seed_published() == 0

    def test_seeding_does_not_overwrite_an_edit(self, catalogue):
        """A category the team has touched is left exactly as it is."""
        catalogue.create(
            category=Category.PROJECTS,
            title="The team's own wording",
            actor_role=Role.ADMIN,
            actor_id="t",
        )
        catalogue.seed_published()
        titles = [item.title for item in catalogue.list(category=Category.PROJECTS)]
        assert titles == ["The team's own wording"]

    def test_the_undocumented_categories_seed_nothing(self, catalogue):
        """Inventing a placeholder here is exactly the invented rule §4 forbids."""
        catalogue.seed_published()
        for category in (
            Category.PENDING_SOCIAL_MEDIA_PRESENCE,
            Category.PENDING_CO_CURRICULAR,
            Category.PENDING_EARN_EXTRA_CREDITS,
        ):
            assert catalogue.list(category=category) == []
            assert category in UNSEEDED_REASONS

    def test_seeded_rows_name_their_source(self, catalogue):
        """A published claim with no document behind it is the mistake to catch."""
        catalogue.seed_published()
        unsourced = [item.title for item in catalogue.list() if item.needs_source]
        assert unsourced == []

    def test_every_category_appears_in_the_counts(self, catalogue):
        """A category missing because it is empty is one nobody fills in."""
        catalogue.seed_published()
        assert set(catalogue.counts_by_category()) == {item.value for item in Category}


class TestRoutes:
    """The HTTP layer, and who it lets in."""

    def test_the_admin_can_walk_the_whole_cycle(self, client):
        """Add, update, delete, restore, history - the panel's actual flow."""
        headers = _token(client, "admin", "team-01")

        created = client.post(
            "/api/admin/benefits",
            headers=headers,
            json={
                "category": "projects",
                "title": "Course equivalence",
                "description": "Maximum 2 courses.",
                "criteria_summary": "CGPA 6.0 or above.",
                "provenance": "admin_entered",
                "source_reference": "",
            },
        )
        assert created.status_code == 201
        benefit_id = created.json()["benefit_id"]

        updated = client.put(
            f"/api/admin/benefits/{benefit_id}",
            headers=headers,
            json={"title": "Course equivalence (revised)", "reason": "wording"},
        )
        assert updated.json()["title"] == "Course equivalence (revised)"

        removed = client.request(
            "DELETE",
            f"/api/admin/benefits/{benefit_id}",
            headers=headers,
            json={"reason": "superseded"},
        )
        assert removed.json()["retired"] is True
        assert removed.json()["benefit"]["is_active"] is False

        restored = client.post(
            f"/api/admin/benefits/{benefit_id}/restore", headers=headers, json={"reason": ""}
        )
        assert restored.json()["is_active"] is True

        history = client.get(f"/api/admin/benefits/{benefit_id}/history", headers=headers)
        assert [entry["action"] for entry in history.json()["history"]] == [
            "created",
            "updated",
            "retired",
            "restored",
        ]

    def test_the_all_tab_lists_every_category(self, client):
        """One tab for all, which is what the panel was asked for."""
        headers = _token(client, "admin", "team-01")
        client.post("/api/admin/seed", headers=headers)
        body = client.get("/api/admin/categories", headers=headers).json()
        assert len(body["categories"]) == len(Category)
        assert body["total_active"] > 0

    def test_an_undocumented_category_carries_its_reason(self, client):
        """An empty tab has to say why, or it reads as work nobody has done."""
        headers = _token(client, "admin", "team-01")
        client.post("/api/admin/seed", headers=headers)
        body = client.get("/api/admin/categories", headers=headers).json()
        social = next(
            item
            for item in body["categories"]
            if item["category"] == "pending_social_media_presence"
        )
        assert social["active_count"] == 0
        assert "No criteria published" in social["note"]

    def test_a_bad_category_is_refused_with_the_allowed_list(self, client):
        """422 that says what would have worked."""
        headers = _token(client, "admin", "team-01")
        response = client.post(
            "/api/admin/benefits",
            headers=headers,
            json={"category": "invented", "title": "X"},
        )
        assert response.status_code == 422
        assert "invented" in str(response.json()["detail"])

    def test_an_empty_update_is_refused(self, client):
        """A PUT that changes nothing is a client bug, not a no-op to swallow."""
        headers = _token(client, "admin", "team-01")
        created = client.post(
            "/api/admin/benefits", headers=headers, json={"category": "projects", "title": "X"}
        ).json()
        response = client.put(
            f"/api/admin/benefits/{created['benefit_id']}", headers=headers, json={"reason": "x"}
        )
        assert response.status_code == 400

    def test_a_missing_benefit_is_a_404(self, client):
        """A stale tab should learn which row went, not get a 500."""
        headers = _token(client, "admin", "team-01")
        missing = client.get("/api/admin/benefits/ben-gone/history", headers=headers)
        assert missing.status_code == 404

    @pytest.mark.parametrize("role", ["student", "committee", "incharge"])
    def test_no_other_role_reaches_the_panel(self, client, role):
        """The control is the route, not the screen (design rules §5)."""
        headers = _token(client, role, f"{role}-01")
        assert client.get("/api/admin/benefits", headers=headers).status_code == 403
        assert client.get("/api/admin/categories", headers=headers).status_code == 403
        assert (
            client.post(
                "/api/admin/benefits",
                headers=headers,
                json={"category": "projects", "title": "X"},
            ).status_code
            == 403
        )
        assert client.post("/api/admin/seed", headers=headers).status_code == 403

    def test_an_unauthenticated_request_is_refused(self, client):
        """No session, no catalogue."""
        assert client.get("/api/admin/benefits").status_code == 401

    def test_the_admin_takes_no_part_in_the_workflow(self, client):
        """The internal team maintains the catalogue; it does not review anything."""
        headers = _token(client, "admin", "team-01")
        assert client.get("/api/nominations", headers=headers).status_code == 403
