"""Task-level evaluation for Stage E.

design rules §3 is explicit that Stage E is measured on the task, not on how
the output reads: completion rate, tool-call correctness, step count on held-out
scenarios. Fluency is not a metric here, and neither is anything a planner says
about its own reasoning.

The three numbers mean different things and are worth keeping separate:

* **Completion rate** - did the run reach a draft and hand over? A run that stops
  at the step cap has not completed, however sensible its steps looked.
* **Tool-call correctness** - what share of calls the loop actually allowed. A
  planner that invents tools or calls them out of order scores badly here even if
  it eventually completes, because every refusal is a wasted step in production.
* **Step count** - the deterministic planner sets the floor. A model planner
  taking more steps to reach the same draft is paying for nothing.

A scenario carries its own expected tool set rather than an expected sequence,
because more than one order is legitimate: courses can be ranked before or after
the packet is counted, and marking one of those wrong would measure conformity
rather than correctness.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from src.agent.loop import run
from src.agent.planner import DeterministicPlanner, Planner
from src.agent.state import AgentState, RunResult


@dataclass(frozen=True)
class Scenario:
    """One held-out case, and what a correct run of it establishes."""

    name: str
    state: AgentState
    must_call: frozenset[str]  # tools a correct run has to reach
    must_not_call: frozenset[str] = frozenset()

    def fresh(self) -> AgentState:
        """A clean copy, so one planner's run cannot affect the next."""
        return copy.deepcopy(self.state)


@dataclass(frozen=True)
class ScenarioOutcome:
    """How one planner did on one scenario."""

    scenario: str
    planner: str
    completed: bool
    step_count: int
    refused_calls: int
    missing_tools: tuple[str, ...]
    forbidden_calls: tuple[str, ...]

    @property
    def correct(self) -> bool:
        """A run is correct when it completed, reached every required tool, and
        touched nothing it was told not to."""
        return self.completed and not self.missing_tools and not self.forbidden_calls


@dataclass(frozen=True)
class PlannerReport:
    """One planner's results across every scenario."""

    planner: str
    outcomes: tuple[ScenarioOutcome, ...] = field(default_factory=tuple)

    @property
    def completion_rate(self) -> float:
        """Share of scenarios that reached a draft and handed over."""
        if not self.outcomes:
            return 0.0
        return sum(1 for item in self.outcomes if item.completed) / len(self.outcomes)

    @property
    def correctness_rate(self) -> float:
        """Share of scenarios where every required step was reached."""
        if not self.outcomes:
            return 0.0
        return sum(1 for item in self.outcomes if item.correct) / len(self.outcomes)

    @property
    def tool_call_precision(self) -> float:
        """Share of calls the loop allowed, across all scenarios."""
        total = sum(item.step_count for item in self.outcomes)
        refused = sum(item.refused_calls for item in self.outcomes)
        return (total - refused) / total if total else 0.0

    @property
    def mean_steps(self) -> float:
        """Average steps taken, including refused calls."""
        if not self.outcomes:
            return 0.0
        return sum(item.step_count for item in self.outcomes) / len(self.outcomes)


def score(scenario: Scenario, result: RunResult) -> ScenarioOutcome:
    """Judge one run against what the scenario required."""
    reached = set(result.state.succeeded)
    return ScenarioOutcome(
        scenario=scenario.name,
        planner=result.planner,
        completed=result.completed,
        step_count=result.step_count,
        refused_calls=result.refused_calls,
        missing_tools=tuple(sorted(scenario.must_call - reached)),
        forbidden_calls=tuple(sorted(scenario.must_not_call & reached)),
    )


def evaluate_planner(planner: Planner, scenarios: list[Scenario]) -> PlannerReport:
    """Run one planner over every scenario."""
    outcomes = []
    for scenario in scenarios:
        result = run(scenario.fresh(), planner=planner)
        outcomes.append(score(scenario, result))
    return PlannerReport(planner=planner.name, outcomes=tuple(outcomes))


def compare(planners: list[Planner], scenarios: list[Scenario]) -> list[PlannerReport]:
    """Score every planner on the same scenarios."""
    return [evaluate_planner(planner, scenarios) for planner in planners]


def render_comparison(reports: list[PlannerReport]) -> str:
    """The comparison table, with the deterministic floor visible."""
    if not reports:
        return "No planners evaluated."

    name_width = max(len("planner"), max(len(item.planner) for item in reports))
    header = (
        f"{'planner':<{name_width}}  {'complete':>9}  {'correct':>8}  "
        f"{'allowed':>8}  {'steps':>6}"
    )
    lines = [header, "-" * len(header)]

    for report in reports:
        lines.append(
            f"{report.planner:<{name_width}}  "
            f"{report.completion_rate:>8.0%}  "
            f"{report.correctness_rate:>7.0%}  "
            f"{report.tool_call_precision:>7.0%}  "
            f"{report.mean_steps:>6.1f}"
        )

    baseline = next(
        (item for item in reports if item.planner == DeterministicPlanner.name), None
    )
    if baseline is not None and len(reports) > 1:
        lines.append("")
        lines.append(
            f"The deterministic planner is the floor: {baseline.mean_steps:.1f} steps at "
            f"{baseline.completion_rate:.0%} completion, and it costs nothing to run. "
            f"A model planner has to beat that to be worth its complexity."
        )
    return "\n".join(lines)
