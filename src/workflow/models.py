"""The states a nomination passes through, and who is allowed to move it.

The chain is the one the Division actually runs: a student submits, the Standing
Committee reviews, and only what the Committee passes reaches the Category
Incharge. A nomination the Committee returns stops there and never enters an
Incharge queue - that is not an optimisation, it is how the process works, and the
portal would misrepresent it by showing rejected work to the Incharge.

Heads of Department do the Standing Committee's work, so the software models one
committee whose membership this system does not enumerate. The desk after it is
the Category Incharge, and there is one per nomination category: the person who
holds Revenue Generation is not the person who holds Grade Upgradation. Which
category an Incharge is acting for is carried by their session, not inferred. The
Head of School and the Coordinator of School read the analytics across every
department (src/analytics/) and hold no transition: they review nothing.

Three things this module is careful about:

* **No transition happens without a person.** Every move carries the role that
  made it and, on a return, a reason. There is no automatic advance, no timeout
  that approves, and no path from a model output to a stage change (design rules
  §2, rules 1 and 6).
* **Legality is data, not scattered conditionals.** ``ALLOWED`` is the whole of
  the rule. A transition absent from it cannot happen, and the API refuses it
  before any handler runs.
* **A return is not a verdict on a person.** It carries a reason attached to the
  nomination, and the student-facing rendering of that reason is remediation:
  what to add, not why they were unworthy (design rules §2, rule 7).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum


class Role(str, Enum):
    """Who is acting. Roles are disjoint - nobody holds two at once."""

    STUDENT = "student"
    # The Standing Committee. Heads of School and of Department sit on it; this
    # system does not model its membership, only that it acts as one desk.
    COMMITTEE = "committee"
    # Holder of one nomination category. Always acting for exactly one category
    # at a time - see Session.category, which every Incharge session carries.
    INCHARGE = "incharge"
    # The Division's internal team. Maintains the benefit catalogue (src/admin/)
    # and takes no part in the nomination workflow: there is no transition in
    # TRANSITIONS for this role, so it cannot submit, approve or return anything.
    ADMIN = "admin"
    # The Head of School. Above every other desk, and not a reviewer: the Head of
    # School's portal is for oversight - the analytics across every department
    # (src/analytics/, recorded 25 September 2026). Like ADMIN there is no
    # transition for this role, so it can read that and move nothing.
    HOS = "hos"
    # The Coordinator of School. Sits beside the Head of School with the same
    # analytics, reports and assistant across every department, and like the Head
    # of School reviews nothing and holds no transition (25 September 2026).
    COS = "cos"


ROLE_LABELS: dict[Role, str] = {
    Role.STUDENT: "Student",
    Role.COMMITTEE: "Standing Committee",
    Role.INCHARGE: "Category Incharge",
    Role.ADMIN: "Internal Team",
    Role.HOS: "Head of School",
    Role.COS: "Coordinator of School",
}


class Stage(str, Enum):
    """Where a nomination currently sits."""

    DRAFT = "draft"  # with the student, not yet submitted
    COMMITTEE_REVIEW = "committee_review"
    # Reached only by passing the Committee. Which Incharge sees it follows from
    # the nomination's own category, which is fixed when it is created.
    INCHARGE_REVIEW = "incharge_review"
    ACCEPTED = "accepted"
    RETURNED = "returned"  # sent back with a reason; terminal until resubmitted
    # Settled against the student. Unlike RETURNED there is no way back into
    # DRAFT, which is the whole difference between the two: a return says "fix
    # this and send it again", a rejection says this claim is finished. The
    # student may still prepare a fresh nomination - nothing here bars that.
    REJECTED = "rejected"
    # Incomplete, held by the Committee until a deadline (asked for on 25 September
    # 2026). Unlike a return it stays on the same desk: the student adds what was
    # asked and sends it back before the deadline, and it lands with the same Head
    # of Department without being routed again. After the deadline the student can
    # no longer send it, and the Committee decides - extend, return or reject.
    # Nothing moves on its own when the deadline passes (design rules §2, rule 1).
    ON_HOLD = "on_hold"


STAGE_LABELS: dict[Stage, str] = {
    Stage.DRAFT: "Draft",
    Stage.COMMITTEE_REVIEW: "With the Standing Committee",
    Stage.INCHARGE_REVIEW: "With the Category Incharge",
    Stage.ACCEPTED: "Accepted",
    Stage.RETURNED: "Returned for changes",
    Stage.REJECTED: "Rejected",
    Stage.ON_HOLD: "On hold - waiting for the student",
}

# Stages a nomination can still move out of. Anything else is settled.
OPEN_STAGES = frozenset(
    {Stage.DRAFT, Stage.COMMITTEE_REVIEW, Stage.INCHARGE_REVIEW, Stage.ON_HOLD}
)


class Action(str, Enum):
    """What a person did to a nomination."""

    SUBMIT = "submit"  # student sends a draft into review
    APPROVE = "approve"  # this reviewer passes it on
    RETURN = "return"  # this reviewer sends it back, with a reason
    REJECT = "reject"  # this reviewer settles it against the claim, with a reason
    REOPEN = "reopen"  # student takes a returned nomination back into draft
    HOLD = "hold"  # this reviewer asks for what is missing, by a deadline
    EXTEND = "extend"  # this reviewer moves a hold's deadline


@dataclass(frozen=True)
class Transition:
    """One legal move: a role, acting on a stage, produces a new stage."""

    role: Role
    action: Action
    source: Stage
    destination: Stage
    # A return must say what to fix, or the student learns nothing from it.
    requires_reason: bool = False


# The complete set of legal moves. Anything not listed here cannot happen.
#
# Note what is absent: no route from COMMITTEE_REVIEW to ACCEPTED, so the
# Committee cannot grant a benefit on its own; and no route from any stage to
# INCHARGE_REVIEW except through the Committee, so a returned nomination cannot
# reach a Category Incharge by any path.
ALLOWED: tuple[Transition, ...] = (
    Transition(Role.STUDENT, Action.SUBMIT, Stage.DRAFT, Stage.COMMITTEE_REVIEW),
    Transition(
        Role.COMMITTEE, Action.APPROVE, Stage.COMMITTEE_REVIEW, Stage.INCHARGE_REVIEW
    ),
    Transition(
        Role.COMMITTEE,
        Action.RETURN,
        Stage.COMMITTEE_REVIEW,
        Stage.RETURNED,
        requires_reason=True,
    ),
    Transition(Role.INCHARGE, Action.APPROVE, Stage.INCHARGE_REVIEW, Stage.ACCEPTED),
    Transition(
        Role.INCHARGE,
        Action.RETURN,
        Stage.INCHARGE_REVIEW,
        Stage.RETURNED,
        requires_reason=True,
    ),
    Transition(Role.STUDENT, Action.REOPEN, Stage.RETURNED, Stage.DRAFT),
    # Rejection is a person's decision that this system records, the same way
    # acceptance is (design rules section 2, rule 1 forbids the system deciding,
    # not the committee). Both reviewers can reach it, both must give a reason,
    # and no transition leads out of it - which is what makes it different from
    # a return rather than a harsher word for one.
    Transition(
        Role.COMMITTEE,
        Action.REJECT,
        Stage.COMMITTEE_REVIEW,
        Stage.REJECTED,
        requires_reason=True,
    ),
    Transition(
        Role.INCHARGE,
        Action.REJECT,
        Stage.INCHARGE_REVIEW,
        Stage.REJECTED,
        requires_reason=True,
    ),
    # The hold. Only the Committee holds: a hold at the Category Incharge would let
    # a page added afterwards reach the Incharge without the Committee having seen
    # it. The student sends a held nomination back with SUBMIT, and it returns to
    # the Committee; the deadline is checked by the store, which holds it.
    Transition(
        Role.COMMITTEE,
        Action.HOLD,
        Stage.COMMITTEE_REVIEW,
        Stage.ON_HOLD,
        requires_reason=True,
    ),
    Transition(Role.STUDENT, Action.SUBMIT, Stage.ON_HOLD, Stage.COMMITTEE_REVIEW),
    Transition(Role.COMMITTEE, Action.EXTEND, Stage.ON_HOLD, Stage.ON_HOLD),
    Transition(
        Role.COMMITTEE,
        Action.RETURN,
        Stage.ON_HOLD,
        Stage.RETURNED,
        requires_reason=True,
    ),
    Transition(
        Role.COMMITTEE,
        Action.REJECT,
        Stage.ON_HOLD,
        Stage.REJECTED,
        requires_reason=True,
    ),
)


class TransitionError(ValueError):
    """A move that is not in ALLOWED, or is missing something ALLOWED requires."""


def find_transition(role: Role, action: Action, source: Stage) -> Transition:
    """The legal move for this role and action, or an error naming what is wrong.

    The message distinguishes "you may not do this" from "nobody may do this from
    here", because they are different problems for whoever is reading the screen.
    """
    for candidate in ALLOWED:
        if candidate.role is role and candidate.action is action and candidate.source is source:
            return candidate

    by_stage = [item for item in ALLOWED if item.source is source]
    if not by_stage:
        raise TransitionError(
            f"A nomination that is {STAGE_LABELS[source].lower()} cannot be moved."
        )

    permitted = {item.role for item in by_stage if item.action is action}
    if permitted:
        who = " or ".join(sorted(ROLE_LABELS[item] for item in permitted))
        raise TransitionError(
            f"Only the {who} can {action.value} a nomination at this stage."
        )

    available = sorted({item.action.value for item in by_stage if item.role is role})
    if available:
        raise TransitionError(
            f"{ROLE_LABELS[role]} can {' or '.join(available)} here, not {action.value}."
        )
    raise TransitionError(
        f"{ROLE_LABELS[role]} has nothing to do with a nomination that is "
        f"{STAGE_LABELS[source].lower()}."
    )


def next_stage(role: Role, action: Action, source: Stage, reason: str = "") -> Stage:
    """Where this move lands, refusing a return that does not say why."""
    transition = find_transition(role, action, source)
    if transition.requires_reason and not reason.strip():
        if action is Action.HOLD:
            raise TransitionError(
                "Putting a nomination on hold needs a list of what to add. The student "
                "sees it as what to do before the deadline."
            )
        raise TransitionError(
            "Returning a nomination needs a reason. The student sees it as the list "
            "of what to change, so an empty one leaves them with nothing to act on."
        )
    return transition.destination


def available_actions(role: Role, stage: Stage) -> list[Action]:
    """What this role may do to a nomination at this stage. Drives the buttons."""
    return [item.action for item in ALLOWED if item.role is role and item.source is stage]


@dataclass(frozen=True)
class Event:
    """One entry in a nomination's history. Append-only; never edited."""

    nomination_id: str
    actor_role: Role
    actor_id: str  # pseudonymous - see design rules §5 on anonymised data
    action: Action
    source: Stage
    destination: Stage
    reason: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def describe(self) -> str:
        """One line for the history panel."""
        moved = f"{STAGE_LABELS[self.source]} to {STAGE_LABELS[self.destination]}"
        line = f"{ROLE_LABELS[self.actor_role]} - {self.action.value} - {moved}"
        return f"{line}: {self.reason}" if self.reason else line
