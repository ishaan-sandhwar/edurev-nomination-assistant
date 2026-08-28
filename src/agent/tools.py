"""The tools the agent may call, and nothing else.

Stage E receives a goal - "find the best available benefit for this achievement" -
and plans across the earlier stages to reach it (design rules §3). This module
is the whole of what it can do. There is no shell, no filesystem, no network, and
no tool that writes anywhere: every tool is a read over work the other stages
already do.

Two properties are structural rather than enforced by prompting:

* **The agent cannot take a terminal action.** No tool submits, approves, or
  records anything. The only way a run finishes is ``stop_and_confirm``, which
  hands the draft to a person and ends the loop (section 2, rules 1, 3 and 6).
* **The tool set is closed.** A planner returns a tool name; a name outside this
  registry is refused by the loop rather than resolved. A model that hallucinates
  a tool gets an error observation, not an action.

Each tool takes the run's state and returns an observation plus the state fields
it filled. Keeping them pure makes a run replayable, which is what lets Stage E be
evaluated on tool-call correctness rather than on how fluent its output reads.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.agent.state import AgentState
from src.committee.review import build_review_checklist
from src.documents.checklist import missing_documents
from src.eligibility.constants import CATEGORY_LABELS
from src.eligibility.engine import evaluate_all
from src.extraction.cache import ExtractionCache
from src.extraction.pipeline import compare_with_claim, extract, supplied_document_codes
from src.extraction.schema import summarise_cost
from src.verification.live import check_packet
from src.verification.verify import summarise as summarise_verification
from src.verification.verify import verify_packet

# How many course suggestions a mapping call returns. Three is what the interface
# shows; asking for more would cost nothing here but would pad the agent's context
# with options no one reads.
MAPPING_TOP_K = 3


@dataclass(frozen=True)
class ToolResult:
    """What one tool call produced."""

    observation: str  # what the planner is told, in one or two lines
    updates: dict[str, Any]  # state fields this call filled
    ok: bool = True


def _always(_: AgentState) -> bool:
    """Most tools have something to do in every run."""
    return True


def _has_uploads(state: AgentState) -> bool:
    """Reading evidence is only meaningful when there is evidence."""
    return bool(state.uploads)


@dataclass(frozen=True)
class Tool:
    """One callable capability, with the description a planner sees."""

    name: str
    description: str
    requires: tuple[str, ...]  # state fields that must be present before calling
    run: Callable[[AgentState], ToolResult]
    terminal: bool = False  # ends the run, and hands over to a person
    # Whether this tool has anything to do in this particular run. Distinct from
    # `requires`, which asks whether it *can* run. `read_evidence` can always run -
    # it needs nothing - but on a nomination with no uploads it is a no-op, and the
    # loop must not treat skipping it as work left undone.
    applies: Callable[[AgentState], bool] = _always
    # True for a tool that summarises everything established so far. Such a tool
    # goes stale the moment another one runs after it, so it becomes outstanding
    # again rather than standing as a summary of a state that has moved on.
    summarises_run: bool = False

    def is_ready(self, state: AgentState) -> tuple[bool, str]:
        """Whether the run has what this tool needs, and what is missing if not."""
        missing = [name for name in self.requires if not state.has(name)]
        if missing:
            return False, f"needs {', '.join(missing)} first"
        return True, ""

    def is_outstanding(self, state: AgentState) -> bool:
        """Whether this tool still has real work to do in this run.

        Used only to decide whether the run may finish. Three cases:

        * a terminal tool is never outstanding - it is what the check gates;
        * a tool that has not run, and is ready and applicable, is work undone;
        * a **summarising** tool that ran and was then overtaken is stale. A draft
          assembled before the evidence was verified says "no documents checked
          against an issuing authority" - which is a false statement to the
          student, not merely an incomplete one. It is rebuilt rather than shipped.
        """
        if self.terminal:
            return False

        ready, _ = self.is_ready(state)
        if self.name not in set(state.succeeded):
            return ready and self.applies(state)

        if not self.summarises_run:
            return False
        return ready and self._overtaken(state)

    def _overtaken(self, state: AgentState) -> bool:
        """Whether another tool succeeded after this one last did."""
        last_run = max(
            (index for index, step in enumerate(state.steps) if step.tool == self.name and step.ok),
            default=-1,
        )
        if last_run < 0:
            return False
        return any(
            step.ok and step.tool != self.name for step in state.steps[last_run + 1 :]
        )


# --------------------------------------------------------------------------
# Tool implementations
# --------------------------------------------------------------------------


def _read_evidence(state: AgentState) -> ToolResult:
    """Run Stage A over the uploaded files."""
    if not state.uploads:
        return ToolResult(
            observation="No files were uploaded, so there is no evidence to read.",
            updates={"extractions": [], "supplied_codes": set()},
        )

    cache = state.cache or ExtractionCache()
    extractions = [
        extract(data, name, cache=cache, allow_model=state.allow_model)
        for name, data in state.uploads
    ]
    flags = [
        flag
        for extraction in extractions
        for flag in (*extraction.flags, *compare_with_claim(extraction, state.achievement))
    ]
    cost = summarise_cost(extractions)
    read = sum(1 for item in extractions if item.succeeded)

    return ToolResult(
        observation=(
            f"Read {read} of {len(extractions)} document(s). {cost.summary()} "
            f"{len(flags)} point(s) flagged for a person."
        ),
        updates={
            "extractions": extractions,
            "supplied_codes": supplied_document_codes(extractions),
            "evidence_flags": flags,
        },
    )



def _verify_evidence(state: AgentState) -> ToolResult:
    """Work out which documents an issuing authority can be asked about.

    Reports what the issuer publishes and where to read it. It never concludes
    that a document is genuine or false - that verdict is not the system's to
    issue, and it is not the agent's either (design rules §2, rule 2).
    """
    extractions = state.extractions or []
    if not extractions:
        return ToolResult(
            observation="No evidence has been read yet, so there is nothing to look up.",
            updates={"verifications": []},
            ok=False,
        )

    results = check_packet(verify_packet(list(extractions)))
    attention = sum(1 for item in results if item.needs_reviewer_attention)
    issuers = sorted({item.issuer_name for item in results if item.issuer_name})

    detail = f" Registers available: {', '.join(issuers)}." if issuers else ""
    if attention:
        detail += f" {attention} document(s) need a person to look before being relied on."

    return ToolResult(
        observation=summarise_verification(results) + detail,
        updates={"verifications": results},
    )

def _check_eligibility(state: AgentState) -> ToolResult:
    """Run Stage B over every documented category."""
    results = evaluate_all(state.profile, state.achievement)
    eligible = [item for item in results if item.is_eligible]
    indeterminate = [item for item in results if item.status.value == "indeterminate"]

    if eligible:
        names = ", ".join(CATEGORY_LABELS[item.category] for item in eligible[:4])
        detail = f"Eligible for: {names}."
    else:
        detail = "No category meets every published criterion yet."

    return ToolResult(
        observation=(
            f"Checked {len(results)} categories. {detail} "
            f"{len(indeterminate)} need more information."
        ),
        updates={"eligibility": results},
    )


def _list_missing_documents(state: AgentState) -> ToolResult:
    """Compare the packet against the checklist for the claimed category."""
    packet = missing_documents(
        state.achievement.category, state.achievement, state.supplied_codes or set()
    )
    applicable = len(packet.supplied) + len(packet.missing)
    still_needed = [item.label for item in packet.missing]

    return ToolResult(
        observation=(
            f"{packet.completeness_count} of {applicable} documents supplied. "
            + (f"Still needed: {'; '.join(still_needed[:4])}." if still_needed else "Complete.")
        ),
        updates={"packet": packet},
    )


def _suggest_courses(state: AgentState) -> ToolResult:
    """Rank courses against the achievement text (Stage C)."""
    query = " ".join(
        part for part in (state.achievement.title, state.achievement.description) if part
    )
    if not query.strip():
        return ToolResult(
            observation="The achievement has no title or description, so nothing can be ranked.",
            updates={"mapping": []},
        )

    retriever = state.retriever
    if retriever is None:
        return ToolResult(
            observation="No course corpus is loaded, so no mapping can be suggested.",
            updates={"mapping": []},
            ok=False,
        )

    ranked = retriever.rank(query, k=MAPPING_TOP_K)
    named = [(item.course_code, round(item.score, 3)) for item in ranked]
    return ToolResult(
        observation=(
            "Top course suggestions: "
            + ", ".join(f"{code} ({score})" for code, score in named)
            + ". These are proposals for the Head of School, who decides the mapping."
        ),
        updates={"mapping": ranked},
    )


def _build_review_worklist(state: AgentState) -> ToolResult:
    """Generate the committee's worklist for the prepared packet."""
    review = build_review_checklist(
        state.achievement.category, state.eligibility or [], state.packet
    )
    return ToolResult(
        observation=(
            f"{review.needs_a_person} point(s) on this packet need a person."
            if not review.is_clear
            else "Nothing on this packet needs a second look."
        ),
        updates={"review": review},
    )


def _assemble_draft(state: AgentState) -> ToolResult:
    """Compose the draft from what the earlier steps established."""
    eligible = [item for item in (state.eligibility or []) if item.is_eligible]

    # The claimed category wins when it qualifies. Leading with some other category
    # the student did not ask about reads as though the claim was overruled - the
    # others belong in "also available", not in the headline.
    claimed = next(
        (item for item in eligible if item.category is state.achievement.category), None
    )
    best = claimed or (eligible[0] if eligible else None)
    also = [
        CATEGORY_LABELS[item.category] for item in eligible if best and item is not best
    ]
    top_course = state.mapping[0].course_code if state.mapping else None

    draft = {
        "category": CATEGORY_LABELS[state.achievement.category],
        "achievement": state.achievement.title or "(untitled)",
        "best_available_benefit": (
            CATEGORY_LABELS[best.category] if best else "none yet - see the gaps below"
        ),
        "also_available": also,
        "suggested_course": top_course or "no suggestion",
        "documents_supplied": state.packet.completeness_count if state.packet else 0,
        "documents_missing": [item.label for item in state.packet.missing] if state.packet else [],
        "points_for_review": state.review.needs_a_person if state.review else 0,
        "provenance": (
            summarise_verification(state.verifications)
            if state.verifications
            else "no documents checked against an issuing authority"
        ),
    }
    extra = f" {len(also)} other category(ies) also available." if also else ""
    return ToolResult(
        observation=(
            f"Draft assembled: {draft['best_available_benefit']}, "
            f"{draft['documents_supplied']} document(s) attached, "
            f"{len(draft['documents_missing'])} still to add.{extra}"
        ),
        updates={"draft": draft},
    )


def _stop_and_confirm(state: AgentState) -> ToolResult:
    """End the run and hand the draft to a person.

    This is the only way a run finishes. The agent has no tool that submits,
    approves, or records anything, so handing over is not a policy applied on top
    of the loop - it is the only exit the loop has.
    """
    return ToolResult(
        observation=(
            "Draft ready for your review. Nothing has been submitted and nothing has been "
            "written to any institutional system. Read it, confirm the values against your "
            "documents, and submit it yourself on the official portal."
        ),
        updates={"awaiting_confirmation": True},
    )


TOOLS: tuple[Tool, ...] = (
    Tool(
        name="read_evidence",
        description=(
            "Read the uploaded documents and pull out organisation, role, dates, duration, "
            "stipend and verification id. Flags anything that disagrees with the claim."
        ),
        requires=(),
        run=_read_evidence,
        applies=_has_uploads,
    ),
    Tool(
        name="verify_evidence",
        description=(
            "Find which uploaded documents an issuing authority can be asked about, and "
            "build the address that answers. Reports what the issuer publishes; never "
            "judges a document."
        ),
        requires=("extractions",),
        run=_verify_evidence,
    ),
    Tool(
        name="check_eligibility",
        description=(
            "Check the student against the published criteria for every documented category, "
            "not only the one claimed."
        ),
        requires=(),
        run=_check_eligibility,
    ),
    Tool(
        name="list_missing_documents",
        description="Compare the packet against the checklist and name what is still needed.",
        requires=(),
        run=_list_missing_documents,
    ),
    Tool(
        name="suggest_courses",
        description=(
            "Rank courses by how much of their syllabus the achievement covers. Suggestions "
            "only - the Head of School decides the mapping."
        ),
        requires=(),
        run=_suggest_courses,
    ),
    Tool(
        name="build_review_worklist",
        description="Generate the list of points a committee reviewer needs to settle.",
        requires=("eligibility", "packet"),
        run=_build_review_worklist,
    ),
    Tool(
        name="assemble_draft",
        description="Compose the nomination draft from what the earlier steps established.",
        requires=("eligibility", "packet"),
        run=_assemble_draft,
        summarises_run=True,
    ),
    Tool(
        name="stop_and_confirm",
        description=(
            "Hand the finished draft to the student for confirmation. This ends the run. "
            "Call it once the draft is assembled."
        ),
        requires=("draft",),
        run=_stop_and_confirm,
        terminal=True,
    ),
)

BY_NAME: dict[str, Tool] = {tool.name: tool for tool in TOOLS}


def describe_tools() -> str:
    """The tool list as a planner sees it."""
    return "\n".join(f"- {tool.name}: {tool.description}" for tool in TOOLS)
