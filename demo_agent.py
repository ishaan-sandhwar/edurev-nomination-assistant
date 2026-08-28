"""Stage E: one run traced, and the planners compared on the same scenarios.

    python demo_agent.py                 # one run, deterministic planner, full trace
    python demo_agent.py --benchmark     # every locally available planner, scored
    python demo_agent.py --benchmark --models Qwen/Qwen2.5-1.5B-Instruct

The benchmark exists to answer one question with a table instead of a claim: does
this work on any local instruct model, or only on the one it was written against?
Nothing in the planner is tuned to a model family - each model is prompted through
its own chat template and read through the same parser - so adding a name to
``--models`` is the whole of what it takes to test another.

The deterministic planner is the floor. It needs no model, costs nothing, and
completes every scenario; a model planner that does not beat it is not earning its
complexity (design rules §6).

Everything here runs on this machine. No API key is read and no request leaves it.
"""

from __future__ import annotations

import argparse
import logging
import os
import tempfile
from pathlib import Path

from src.agent.evaluate import Scenario, compare, render_comparison
from src.agent.loop import run
from src.agent.planner import (
    KNOWN_MODELS,
    DeterministicPlanner,
    LocalLlmPlanner,
    ModelLoadError,
    planner_from_env,
)
from src.agent.state import AgentState
from src.env import load as load_env
from src.extraction.cache import ExtractionCache
from src.mapping.corpus import load_corpus
from src.mapping.retrieval import TfidfRetriever
from src.schemas import Achievement, Category, StudentProfile
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, OFFER_LETTER_TEXT, make_pdf

FIXTURE_CORPUS = Path(__file__).parent / "tests" / "fixtures" / "courses_synthetic.json"

# Tools a correct run reaches. Ordering is deliberately not checked: ranking courses
# before or after counting the packet are both legitimate, and marking one wrong
# would measure conformity rather than correctness.
REQUIRED_TOOLS = frozenset(
    {
        "read_evidence",
        "check_eligibility",
        "list_missing_documents",
        "assemble_draft",
        "stop_and_confirm",
    }
)

STRONG_PROFILE = StudentProfile(
    student_id="anon-0417",
    cgpa=8.42,
    attendance_excluding_bonus=88.0,
    attendance_excluding_bonus_and_duty_leave=84.0,
    year_of_study=3,
    current_term_number=6,
    active_backlogs=0,
    has_indiscipline_record=False,
)

WEAK_PROFILE = StudentProfile(
    student_id="anon-1183",
    cgpa=6.90,
    attendance_excluding_bonus=76.0,
    attendance_excluding_bonus_and_duty_leave=64.0,
    year_of_study=4,
    current_term_number=8,
    active_backlogs=0,
    has_indiscipline_record=False,
)


def section(title: str) -> None:
    """Print a section header."""
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def build_state(
    achievement: Achievement,
    profile: StudentProfile,
    uploads: list[tuple[str, bytes]],
    retriever: TfidfRetriever,
    slot: str,
) -> AgentState:
    """One run, ready to execute."""
    return AgentState(
        goal="Find the best available benefit for this achievement",
        profile=profile,
        achievement=achievement,
        uploads=uploads,
        retriever=retriever,
        cache=ExtractionCache(Path(tempfile.mkdtemp(prefix=f"edurev-{slot}-"))),
    )


def scenarios(retriever: TfidfRetriever) -> list[Scenario]:
    """Held-out cases with different shapes: a clean MOOC, an internship, a gap."""
    return [
        Scenario(
            name="mooc",
            state=build_state(
                Achievement(
                    category=Category.NPTEL_MOOC,
                    title="Introduction to Machine Learning",
                    description="supervised learning, model evaluation, clustering",
                    seeks_full_course_equivalence=True,
                ),
                STRONG_PROFILE,
                [("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT))],
                retriever,
                "mooc",
            ),
            must_call=REQUIRED_TOOLS,
        ),
        Scenario(
            name="internship",
            state=build_state(
                Achievement(
                    category=Category.INTERNSHIP_BEYOND_CURRICULUM,
                    title="Backend Engineering Internship",
                    description="relational schema design, SQL, normalisation, indexing",
                    stipend_amount_inr=18000.0,
                    duration_months=6.0,
                ),
                STRONG_PROFILE,
                [("offer.pdf", make_pdf(OFFER_LETTER_TEXT))],
                retriever,
                "internship",
            ),
            must_call=REQUIRED_TOOLS,
        ),
        Scenario(
            name="revenue-with-a-gap",
            state=build_state(
                Achievement(
                    category=Category.REVENUE_GENERATION,
                    title="Freelance design and development",
                    description="client projects, invoicing, entrepreneurship",
                    revenue_amount_inr=62000.0,
                ),
                WEAK_PROFILE,
                [],
                retriever,
                "revenue",
            ),
            # No uploads, so read_evidence is not required for a correct run.
            must_call=REQUIRED_TOOLS - {"read_evidence"},
        ),
    ]


def local_planners(names: list[str]) -> list[LocalLlmPlanner]:
    """Build a planner per model, skipping any that will not load."""
    planners = []
    for name in names:
        planner = LocalLlmPlanner(model_name=name)
        try:
            planner._load()  # surface a load failure now, not mid-benchmark
        except ModelLoadError as error:
            print(f"  skipping {name}: {error}")
            continue
        planners.append(planner)
    return planners


def trace_one(retriever: TfidfRetriever, requested: str | None = None) -> None:
    """Run one nomination and print every step.

    ``requested`` overrides AGENT_PLANNER for this run, so both planners can be
    shown one after the other without editing a file - which is the comparison
    worth watching, not either run on its own.
    """
    state = scenarios(retriever)[0].fresh()
    section("One run, traced")
    if requested == "deterministic":
        planner: object = DeterministicPlanner()
        chosen = "deterministic planner (asked for on the command line)"
    else:
        if requested == "local":
            os.environ["AGENT_PLANNER"] = "local"
        planner, chosen = planner_from_env()
    print(f"Planner in use: {chosen}\n")
    print(run(state, planner=planner).render())


def benchmark(retriever: TfidfRetriever, model_names: list[str]) -> None:
    """Score the deterministic planner and every requested model on the same cases."""
    cases = scenarios(retriever)

    section("Loading planners")
    print("  deterministic: no model, no download, no cost")
    models = local_planners(model_names) if model_names else []
    for planner in models:
        print(f"  {planner.name}: loaded")

    if not models:
        print(
            "\n  No local model was available, so only the deterministic planner is scored.\n"
            "  Pull one with:  huggingface-cli download " + KNOWN_MODELS[0]
        )

    section(f"Planner comparison over {len(cases)} scenarios")
    reports = compare([DeterministicPlanner(), *models], cases)
    print(render_comparison(reports))

    print(
        "\ncomplete = reached a draft and handed over."
        "\ncorrect  = every required step reached, nothing forbidden touched."
        "\nallowed  = share of tool calls the loop permitted; the rest were refused."
        "\nsteps    = mean steps taken, refusals included."
    )

    for planner in models:
        planner.unload()


def main() -> None:
    """Trace one run, or benchmark the planners."""
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", action="store_true", help="score every planner")
    parser.add_argument(
        "--models",
        nargs="*",
        default=None,
        help=f"models to score. Default: {', '.join(KNOWN_MODELS)}",
    )
    parser.add_argument("--verbose", action="store_true", help="show model loading logs")
    parser.add_argument(
        "--planner",
        choices=("deterministic", "local"),
        default=None,
        help="which planner traces the run. Default: whatever AGENT_PLANNER says.",
    )
    arguments = parser.parse_args()

    logging.basicConfig(level=logging.INFO if arguments.verbose else logging.WARNING)

    retriever = TfidfRetriever(load_corpus(FIXTURE_CORPUS))

    if arguments.benchmark:
        names = arguments.models if arguments.models is not None else list(KNOWN_MODELS)
        benchmark(retriever, names)
    else:
        trace_one(retriever, arguments.planner)

    print(
        "\nStage E plans across the other stages and stops. It never submits, approves, "
        "or writes anywhere (design rules, section 2)."
    )


if __name__ == "__main__":
    main()
