"""The agent's state, carried explicitly across steps.

design rules §3 asks for "explicit state maintained across steps", and the
word that matters is explicit. A conversation transcript is not state: it is a
record of what was said, it grows without bound, and nothing can be asserted
about it. This is a dataclass with named fields, so a step's preconditions can be
checked before it runs and a finished run can be inspected field by field.

Keeping state out of the transcript is also what makes the token budget in
section 6 achievable - "send only relevant state per step, never full context".
The planner is shown a short rendering of this object, not the history.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.schemas import Achievement, Flag, StudentProfile

# design rules §6: a hard cap on steps, then stop and report.
#
# Derived from the tool count rather than written as a number, because it was
# written as a number once and adding an eighth tool silently removed the whole
# recovery margin - a correct run needed every step the cap allowed, so a planner
# that misread once could never finish. The margin is what makes a refused call a
# cost of one step rather than a failed run.
RECOVERY_MARGIN = 4


def step_cap() -> int:
    """One step per tool, plus room to recover from a few refused calls.

    A function rather than a constant because ``tools`` imports this module, so a
    module-level lookup here would be a circular import. Deferring it also means
    the cap is right the moment a tool is added, which is the whole point.
    """
    from src.agent.tools import TOOLS

    return len(TOOLS) + RECOVERY_MARGIN


@dataclass
class Step:
    """One tool call and what came back."""

    number: int
    tool: str
    observation: str
    ok: bool = True
    chosen_by: str = ""  # which planner picked it

    def render(self) -> str:
        """One line, for the planner's view of what has happened."""
        mark = "" if self.ok else " [refused]"
        return f"{self.number}. {self.tool}{mark}: {self.observation}"


@dataclass
class AgentState:
    """Everything one run knows.

    The inputs are set at the start; every other field is filled by a tool. A
    field being absent is what ``Tool.requires`` checks against, which is how the
    loop refuses an out-of-order call rather than crashing inside it.
    """

    goal: str
    profile: StudentProfile
    achievement: Achievement

    # Inputs the run was given.
    uploads: list[tuple[str, bytes]] = field(default_factory=list)
    retriever: Any = None
    cache: Any = None
    allow_model: bool = False

    # Filled by tools.
    extractions: list[Any] | None = None
    supplied_codes: set[str] | None = None
    evidence_flags: list[Flag] | None = None
    verifications: list[Any] | None = None
    eligibility: list[Any] | None = None
    packet: Any = None
    mapping: list[Any] | None = None
    review: Any = None
    draft: dict[str, Any] | None = None

    # Run bookkeeping.
    steps: list[Step] = field(default_factory=list)
    awaiting_confirmation: bool = False
    stopped_reason: str = ""

    def has(self, name: str) -> bool:
        """Whether a tool has filled this field yet."""
        return getattr(self, name, None) is not None

    def apply(self, updates: dict[str, Any]) -> None:
        """Write a tool's results onto the state, ignoring unknown fields.

        Unknown names are dropped rather than set, so a tool cannot introduce a
        field the rest of the system does not expect - the same closed-shape rule
        the extraction schema follows.
        """
        for name, value in updates.items():
            if hasattr(self, name):
                setattr(self, name, value)

    @property
    def called(self) -> list[str]:
        """Tools called so far, in order, including refused calls."""
        return [step.tool for step in self.steps]

    @property
    def succeeded(self) -> list[str]:
        """Tools that actually ran."""
        return [step.tool for step in self.steps if step.ok]

    @property
    def step_count(self) -> int:
        """How many steps the run has taken."""
        return len(self.steps)

    @property
    def finished(self) -> bool:
        """True once the run has handed over to a person."""
        return self.awaiting_confirmation

    def render_for_planner(self) -> str:
        """A short view of the run, for a planner deciding what to do next.

        Deliberately compact. The planner needs to know what has been established
        and what has not, which is a handful of lines - not the full contents of
        every result.
        """
        known = [
            name
            for name in (
                "extractions",
                "eligibility",
                "packet",
                "mapping",
                "review",
                "draft",
            )
            if self.has(name)
        ]
        lines = [
            f"Goal: {self.goal}",
            f"Category claimed: {self.achievement.category.value}",
            f"Documents uploaded: {len(self.uploads)}",
            f"Established so far: {', '.join(known) if known else 'nothing yet'}",
            f"Steps taken: {self.step_count} of {step_cap()}",
        ]
        if self.steps:
            lines.append("History:")
            lines.extend(f"  {step.render()}" for step in self.steps[-4:])
        return "\n".join(lines)


@dataclass(frozen=True)
class RunResult:
    """What a finished run produced, and how it got there."""

    state: AgentState
    planner: str
    completed: bool
    stopped_reason: str

    @property
    def steps(self) -> list[Step]:
        """The tool calls this run made."""
        return self.state.steps

    @property
    def step_count(self) -> int:
        """How many steps it took."""
        return self.state.step_count

    @property
    def refused_calls(self) -> int:
        """Calls the loop refused - an unknown tool, or one called out of order."""
        return sum(1 for step in self.state.steps if not step.ok)

    def render(self) -> str:
        """A plain-text trace, for the console and the report."""
        lines = [
            f"Planner: {self.planner}",
            f"Goal: {self.state.goal}",
            "",
        ]
        lines.extend(step.render() for step in self.state.steps)
        lines.append("")
        lines.append(
            f"{'Completed' if self.completed else 'Stopped'} in {self.step_count} step(s). "
            f"{self.stopped_reason}"
        )
        if self.state.draft:
            lines.append("")
            lines.append("Draft:")
            for key, value in self.state.draft.items():
                rendered = ", ".join(value) if isinstance(value, list) else value
                lines.append(f"  {key:<24} {rendered or '-'}")
        return "\n".join(lines)
