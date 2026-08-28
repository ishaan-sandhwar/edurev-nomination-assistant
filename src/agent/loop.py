"""The agent loop.

The loop is deliberately small and strict, because its job is to constrain a
planner rather than to be clever. Every turn it computes which tools are ready,
asks the planner for one name, and either runs it or records a refusal. It stops
on the terminal tool, on the step cap, or when the planner has nothing left to do.

Three refusals are enforced here rather than requested in a prompt:

* A tool name the planner invented is refused, and the planner is told so.
* A tool called before its inputs exist is refused, with what is missing named.
* A tool that has already run is refused, which is what stops a small model
  looping on the step it is most confident about.
* A reply with no tool name in it is refused, and the available tools are listed.
* **Finishing with applicable work outstanding is refused**, naming what is left.
  A 3B planner reached ``stop_and_confirm`` in five steps on 28 August by never
  calling ``read_evidence`` - it handed over a draft assembled without reading the
  student's documents, and the completion rate scored that run a success. Only the
  task-level ``correct`` metric caught it. Nothing in the loop had required a run
  to be *sufficient*, only legal, and that is now enforced here rather than asked
  for in a prompt.

Every refusal costs a step and is reported back, which is the point: a weaker planner
degrades into more steps rather than into a wrong action, and it gets told enough to
recover. A run only gives up after two consecutive failures to choose anything at all.

The step cap is design rules §6's, and hitting it is not a failure mode to be
hidden - the run stops and reports, which is the behaviour that section asks for.

Nothing in the loop can finish a nomination. ``stop_and_confirm`` hands over to a
person and is the only exit that counts as completion.
"""

from __future__ import annotations

import logging

from src.agent.planner import DeterministicPlanner, Planner
from src.agent.state import AgentState, RunResult, Step, step_cap
from src.agent.tools import BY_NAME, TOOLS, Tool

logger = logging.getLogger(__name__)

# How many times in a row a planner may fail to name any tool before the run gives
# up. One is a misread and worth a second chance; two in a row means the planner is
# not going to recover, and burning the remaining budget on it teaches nothing.
MAX_CONSECUTIVE_FAILURES = 2


def ready_tools(state: AgentState) -> list[Tool]:
    """Tools whose inputs exist and which still have something to contribute.

    Excluding what has already succeeded is what keeps a planner from repeating a
    step: the tool is simply not offered again.

    The one exception is a summarising tool that has been overtaken - a draft
    assembled before the evidence was verified. It is offered again because it is
    also outstanding, and a tool that blocks the handover while never being
    offered would deadlock the run.
    """
    done = set(state.succeeded)
    ready = []
    for tool in TOOLS:
        if tool.name in done and not tool.is_outstanding(state):
            continue
        satisfied, _ = tool.is_ready(state)
        if satisfied:
            ready.append(tool)
    return ready



def outstanding_work(state: AgentState) -> list[Tool]:
    """Tools that still have real work to do before a run may finish.

    Ready, applicable, and not yet run. Applicability is what keeps this honest on
    a nomination with no uploads: ``read_evidence`` can always run, but with
    nothing to read it is not work left undone, and blocking the handover on it
    would refuse a correct run.
    """
    return [tool for tool in TOOLS if tool.is_outstanding(state)]


def _stuck_reason(failures: int, state: AgentState) -> str:
    """Why a run stopped when the planner kept choosing something it cannot run.

    Named separately because the honest phrasing matters: the planner is stuck, and
    what the earlier steps established is still worth keeping. A run that stops here
    is not a failed nomination - it is a nomination that needs a person sooner.
    """
    last = state.steps[-1].tool if state.steps else "nothing"
    return (
        f"The planner chose a step it could not run {failures} times running "
        f"(last: {last}). What was established is kept; the rest needs a person."
    )

def run(
    state: AgentState,
    planner: Planner | None = None,
    max_steps: int | None = None,
) -> RunResult:
    """Drive one nomination to a draft, or stop and say why it could not.

    The planner chooses; the loop decides whether the choice is allowed. That
    split is what makes a run with a small local model safe: the worst a bad
    choice can do is waste a step.
    """
    planner = planner or DeterministicPlanner()
    max_steps = max_steps or step_cap()
    consecutive_failures = 0

    while state.step_count < max_steps:
        available = ready_tools(state)
        if not available:
            state.stopped_reason = "No tool can run from here."
            break

        step_number = state.step_count + 1
        choice = planner.choose(state, available)

        if choice is None:
            consecutive_failures += 1
            state.steps.append(
                Step(
                    number=step_number,
                    tool="(no choice)",
                    observation=(
                        "No tool name in that reply. Choose one of: "
                        + ", ".join(item.name for item in available)
                    ),
                    ok=False,
                    chosen_by=planner.name,
                )
            )
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                state.stopped_reason = (
                    f"The planner failed to name a tool {consecutive_failures} times "
                    f"running. What was established is kept."
                )
                break
            continue

        tool = BY_NAME.get(choice)
        if tool is None:
            state.steps.append(
                Step(
                    number=step_number,
                    tool=choice,
                    observation=(
                        f"There is no tool called '{choice}'. Choose one of: "
                        + ", ".join(item.name for item in available)
                    ),
                    ok=False,
                    chosen_by=planner.name,
                )
            )
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                state.stopped_reason = _stuck_reason(consecutive_failures, state)
                break
            continue

        satisfied, missing = tool.is_ready(state)
        if not satisfied:
            state.steps.append(
                Step(
                    number=step_number,
                    tool=tool.name,
                    observation=f"Cannot run {tool.name} yet: it {missing}.",
                    ok=False,
                    chosen_by=planner.name,
                )
            )
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                state.stopped_reason = _stuck_reason(consecutive_failures, state)
                break
            continue

        # A stale summariser is the one thing worth running twice, so the repeat
        # refusal does not apply to it.
        if tool.name in set(state.succeeded) and not tool.is_outstanding(state):
            state.steps.append(
                Step(
                    number=step_number,
                    tool=tool.name,
                    observation=f"{tool.name} has already run. Choose a different step.",
                    ok=False,
                    chosen_by=planner.name,
                )
            )
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                state.stopped_reason = _stuck_reason(consecutive_failures, state)
                break
            continue

        # A run may not finish while something applicable has not been done. The
        # refusal names what is left, so a planner that reached here by skipping a
        # step is told exactly which one and can recover on the next turn.
        if tool.terminal and (pending := outstanding_work(state)):
            names = ", ".join(item.name for item in pending)
            plural = len(pending) > 1
            state.steps.append(
                Step(
                    number=step_number,
                    tool=tool.name,
                    observation=(
                        f"Cannot hand over yet: {names} still "
                        f"{'have' if plural else 'has'} work to do on this nomination. "
                        f"A draft assembled without {'them' if plural else 'it'} is "
                        f"incomplete."
                    ),
                    ok=False,
                    chosen_by=planner.name,
                )
            )
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                state.stopped_reason = _stuck_reason(consecutive_failures, state)
                break
            continue

        consecutive_failures = 0
        result = tool.run(state)
        state.apply(result.updates)
        state.steps.append(
            Step(
                number=step_number,
                tool=tool.name,
                observation=result.observation,
                ok=result.ok,
                chosen_by=planner.name,
            )
        )

        if tool.terminal:
            state.stopped_reason = "Handed to the student for confirmation."
            break
    else:
        state.stopped_reason = (
            f"Reached the {max_steps}-step cap before finishing. "
            f"What was established is kept; the rest needs a person."
        )

    return RunResult(
        state=state,
        planner=planner.name,
        completed=state.finished,
        stopped_reason=state.stopped_reason,
    )
