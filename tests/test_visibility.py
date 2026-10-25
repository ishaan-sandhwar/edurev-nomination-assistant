"""One visibility rule, asked two ways (src/workflow/store.py, _visibility).

Until 25 October 2026 ``can_see`` read the caller's whole queue - every payload,
tens of kilobytes each - and looked for one id in it, on every page a reviewer
opened. It now asks the same condition of one row. These tests pin that the two
readings of the rule agree for every desk, and that a queue read without payloads
is the same queue.
"""

from __future__ import annotations

import pytest

from src.schemas import Category
from src.workflow.models import Action, Role
from src.workflow.store import Store


@pytest.fixture
def store(tmp_path) -> Store:
    """Nominations at every stage, in two categories, on two Heads' desks and the pool."""
    held = Store(tmp_path / "visibility.sqlite")

    def made(student: str, category: Category) -> str:
        record = held.create(
            student_id=student, category=category.value, title="A claim", payload={"x": 1}
        )
        return record.id

    def sent(student: str, category: Category, route: str, assignee: str = "") -> str:
        nomination = made(student, category)
        held.apply(nomination, role=Role.STUDENT, actor_id=student, action=Action.SUBMIT)
        held.set_route(nomination, route, assignee, {})
        return nomination

    made("anon-1", Category.GRADE_UPGRADATION)  # a draft
    sent("anon-1", Category.GRADE_UPGRADATION, "pool")
    sent("anon-2", Category.REVENUE_GENERATION, "assigned", "sc-01")
    sent("anon-2", Category.GRADE_UPGRADATION, "assigned", "sc-02")
    sent("anon-3", Category.GRADE_UPGRADATION, "waiting")
    passed = sent("anon-3", Category.GRADE_UPGRADATION, "assigned", "sc-01")
    held.apply(passed, role=Role.COMMITTEE, actor_id="sc-01", action=Action.APPROVE)
    other = sent("anon-1", Category.REVENUE_GENERATION, "pool")
    held.apply(other, role=Role.COMMITTEE, actor_id="sc-02", action=Action.APPROVE)
    returned = sent("anon-2", Category.GRADE_UPGRADATION, "assigned", "sc-01")
    held.apply(
        returned, role=Role.COMMITTEE, actor_id="sc-01", action=Action.RETURN, reason="Add a page"
    )
    yield held
    held.close()


DESKS = [
    (Role.STUDENT, "anon-1", None),
    (Role.STUDENT, "anon-2", None),
    (Role.STUDENT, "anon-9", None),
    (Role.COMMITTEE, "sc-01", None),
    (Role.COMMITTEE, "sc-02", None),
    (Role.COMMITTEE, "sc-03", None),
    (Role.INCHARGE, "incharge-01", Category.GRADE_UPGRADATION),
    (Role.INCHARGE, "incharge-02", Category.REVENUE_GENERATION),
    (Role.INCHARGE, "incharge-03", None),
    (Role.ADMIN, "team-01", None),
]


@pytest.mark.parametrize(("role", "subject", "category"), DESKS)
def test_opening_one_agrees_with_the_queue_for_every_desk(store, role, subject, category) -> None:
    every = [row[0] for row in store.connection().execute("SELECT id FROM nominations")]
    queue = {item.id for item in store.visible_to(role, subject, category)}
    for nomination in every:
        assert store.can_see(role, subject, nomination, category) is (nomination in queue)


@pytest.mark.parametrize(("role", "subject", "category"), DESKS)
def test_a_queue_read_without_payloads_is_the_same_queue(store, role, subject, category) -> None:
    full = store.visible_to(role, subject, category)
    light = store.visible_to(role, subject, category, with_payload=False)
    assert [item.id for item in light] == [item.id for item in full]
    assert all(item.payload == {} for item in light)
    assert [(item.stage, item.title, item.route_state) for item in light] == [
        (item.stage, item.title, item.route_state) for item in full
    ]


def test_the_rule_still_reaches_what_it_did(store) -> None:
    """The rule itself, unchanged: what each desk sees."""
    committee = store.visible_to(Role.COMMITTEE, "sc-01")
    assert {item.route_state for item in committee} <= {"pool", "assigned"}
    assert all(item.stage.value != "draft" for item in committee)
    incharge = store.visible_to(Role.INCHARGE, "incharge-01", Category.GRADE_UPGRADATION)
    assert [item.category for item in incharge] == ["grade_upgradation"]
    assert store.visible_to(Role.ADMIN, "team-01") == []
    assert store.can_see(Role.ADMIN, "team-01", incharge[0].id) is False


def test_the_routing_reads_agree_with_reading_every_row(store) -> None:
    """Rebalancing asks the database the questions it used to answer by reading all."""
    assigned = store.in_route_state("assigned")
    for active in (set(), {"sc-01"}, {"sc-01", "sc-02"}):
        orphaned = {item.id for item in store.orphaned_assignments(active)}
        assert orphaned == {item.id for item in assigned if item.assigned_to not in active}
    waiting = store.in_route_state("waiting")
    light = store.in_route_state("waiting", with_payload=False)
    assert [item.id for item in light] == [item.id for item in waiting]
    assert [item.routing for item in light] == [item.routing for item in waiting]
    assert all(item.payload == {} for item in light)
    assert store.count_in_route_state("pool") == len(store.in_route_state("pool"))
