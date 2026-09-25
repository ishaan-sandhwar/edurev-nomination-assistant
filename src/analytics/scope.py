"""Who is looking at the analytics, and how much of the portal they may count.

Two reaches, and nothing in between:

* **DEPARTMENT** - a Head of Department. Their department is the ``department``
  on their account, and its students are the ones the Internal Team allocated to a
  Head of Department of that department (``src/routing/profiles.py``). Two Heads of
  Department with the same department on their accounts share one department.
* **SCHOOL** - the Head of School and the Coordinator of School. Every department,
  every reviewer, every student.

A Faculty Member on the Committee, a Category Incharge, a student and the Internal
Team have no analytics desk: the route refuses them before anything is read.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from src.routing.profiles import is_head_of_department
from src.workflow.accounts import Account, get_accounts
from src.workflow.models import ROLE_LABELS, Role
from src.workflow.store import Session

NOT_AN_ANALYTICS_DESK = (
    "Analytics are for Heads of Department, the Head of School and the Coordinator "
    "of School."
)
# Where a student with no allocated Head of Department is counted.
NOT_ALLOCATED = "Not allocated to a department"


class Reach(str, Enum):
    """How much of the portal a desk may count."""

    DEPARTMENT = "department"
    SCHOOL = "school"


class NotAnAnalyticsDesk(PermissionError):
    """A session whose desk has no analytics."""


@dataclass(frozen=True)
class Viewer:
    """The desk reading the analytics, with its reach settled."""

    role: Role
    subject_id: str
    reach: Reach
    name: str
    designation: str
    # The department a Head of Department heads, as their account names it. Empty
    # for the school-wide desks.
    department: str = ""
    # Every Head of Department of that department, this one included. A student
    # allocated to any of them is in this department.
    department_hods: frozenset[str] = frozenset()

    @property
    def sees_names_beside_outcomes(self) -> bool:
        """Whether a student's name may sit beside what was decided about them."""
        return self.reach is Reach.SCHOOL

    @property
    def scope_label(self) -> str:
        """What the page is counting, said in words."""
        if self.reach is Reach.SCHOOL:
            return "All departments"
        return self.department

    def to_json(self) -> dict[str, object]:
        """For the page header."""
        return {
            "role": self.role.value,
            "role_label": ROLE_LABELS[self.role],
            "reach": self.reach.value,
            "name": self.name,
            "designation": self.designation,
            "department": self.department,
            "scope_label": self.scope_label,
            "sees_names": self.sees_names_beside_outcomes,
        }


def department_key(label: str) -> str:
    """A department name folded for comparison: case and spacing do not matter."""
    return " ".join((label or "").split()).casefold()


def department_of(account: Account) -> str:
    """The department a Head of Department's account names, or a stand-in that says whose."""
    named = " ".join((account.department or "").split())
    return named or f"{account.display_name} (department not set)"


def hods_by_department() -> dict[str, tuple[str, frozenset[str]]]:
    """Every department with a Head of Department: folded name -> (label, their handles)."""
    grouped: dict[str, tuple[str, set[str]]] = {}
    for account in get_accounts().list_all():
        if not is_head_of_department(account):
            continue
        label = department_of(account)
        key = department_key(label)
        if key not in grouped:
            grouped[key] = (label, set())
        grouped[key][1].add(account.subject_id)
    return {key: (label, frozenset(handles)) for key, (label, handles) in grouped.items()}


def viewer_for(session: Session) -> Viewer:
    """The analytics desk behind a session, or NotAnAnalyticsDesk."""
    account = get_accounts().by_subject(session.subject_id, session.role)
    if session.role in (Role.HOS, Role.COS):
        return Viewer(
            role=session.role,
            subject_id=session.subject_id,
            reach=Reach.SCHOOL,
            name=account.display_name if account else ROLE_LABELS[session.role],
            designation=account.designation if account else ROLE_LABELS[session.role],
        )
    if session.role is Role.COMMITTEE and is_head_of_department(account):
        assert account is not None
        label = department_of(account)
        _, colleagues = hods_by_department().get(
            department_key(label), (label, frozenset())
        )
        return Viewer(
            role=session.role,
            subject_id=session.subject_id,
            reach=Reach.DEPARTMENT,
            name=account.display_name,
            designation=account.designation,
            department=label,
            department_hods=colleagues | {session.subject_id},
        )
    raise NotAnAnalyticsDesk(NOT_AN_ANALYTICS_DESK)


__all__ = [
    "NOT_ALLOCATED",
    "NOT_AN_ANALYTICS_DESK",
    "NotAnAnalyticsDesk",
    "Reach",
    "Viewer",
    "department_key",
    "department_of",
    "hods_by_department",
    "viewer_for",
]
