"""Score every planner in `KNOWN_MODELS` on the same Stage E scenarios.

    python scripts/benchmark_planners.py                      # every cached model
    python scripts/benchmark_planners.py --models Qwen/Qwen2.5-3B-Instruct
    python scripts/benchmark_planners.py --deterministic-only # no model at all

`demo_agent.py --benchmark` shows this comparison on screen. This script is the
recorded version: it writes a run record to `outputs/runs/` and a table to
`outputs/reports/planners.md`, so a claim about which planner won can be traced to
the run that produced it rather than to somebody's memory of a terminal.

The comparison exists because design rules §13 requires it. `LocalLlmPlanner`
carries a list of models it claims to work with, and a list is an assertion until
something scores every entry on the same scenarios. That is what this does.

**A model planner that does not beat the deterministic planner has not earned its
complexity**, and reporting that is a result rather than an embarrassment: the
deterministic planner completes every scenario, costs nothing, cannot hallucinate
a tool and cannot loop. The interesting question is what a small local model gives
up against it, and at what size the gap closes.

Nothing here is scored on fluency. Stage E is measured on the task - completion,
tool-call correctness, step count - which is what `src/agent/evaluate.py` computes
(design rules §3).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import (  # noqa: E402
    REPORTS_DIR,
    SEED,
    ensure_output_dirs,
    preferred_device,
    seed_everything,
)
from src.agent.evaluate import compare, render_comparison  # noqa: E402
from src.agent.planner import (  # noqa: E402
    KNOWN_MODELS,
    DeterministicPlanner,
    LocalLlmPlanner,
)
from src.env import load as load_env  # noqa: E402
from src.mapping.corpus import load_corpus  # noqa: E402
from src.mapping.retrieval import TfidfRetriever  # noqa: E402
from src.mlops.tracking import DataProvenance, record_run  # noqa: E402

logger = logging.getLogger(__name__)

FIXTURE_CORPUS = Path("tests/fixtures/courses_synthetic.json")

CAVEAT = (
    "Scenarios are fixtures and the course corpus is synthetic, so these are\n"
    "task-shape numbers: they say whether a planner can drive the loop, not how\n"
    "well it maps a real achievement. The ranking between planners is the result;\n"
    "the absolute completion rate is a property of three hand-built cases."
)


def parse_args() -> argparse.Namespace:
    """Command-line options for one benchmark."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="*", default=None,
                        help="model names to score (default: every entry in KNOWN_MODELS)")
    parser.add_argument("--deterministic-only", action="store_true",
                        help="score the baseline alone, with no model loaded")
    parser.add_argument("--seed", type=int, default=SEED)
    return parser.parse_args()


def load_planners(names: list[str]) -> list[LocalLlmPlanner]:
    """Build a planner per model, skipping any that will not load.

    A model that is not in the local cache is skipped with its reason printed
    rather than downloaded: a benchmark that silently pulls several gigabytes is a
    benchmark nobody runs twice.
    """
    planners: list[LocalLlmPlanner] = []
    for name in names:
        planner = LocalLlmPlanner(model_name=name)
        try:
            planner._load()
        except Exception as error:  # noqa: BLE001 - a skip, whatever the cause
            # ModelLoadError for a missing or gated repo; OSError for a corrupt
            # cache; torch raises its own for an out-of-memory load. All of them
            # mean the same thing here: score the models that did load.
            print(f"  skipping {name}: {type(error).__name__}: {error}")
            continue
        print(f"  loaded {planner.name}")
        planners.append(planner)
    return planners


def detail_table(reports: list) -> str:
    """Per-scenario outcomes: what completed, and what each planner left undone.

    Kept separate from the summary table because it answers a different question.
    The summary says how often a planner was right; this says what it did wrong,
    which is the only part that tells you whether a bigger model would fix it.
    """
    rows = [("planner", "scenario", "done", "steps", "refused", "skipped")]
    for report in reports:
        for outcome in report.outcomes:
            rows.append(
                (
                    report.planner,
                    outcome.scenario,
                    "yes" if outcome.completed else "no",
                    str(outcome.step_count),
                    str(outcome.refused_calls),
                    ", ".join(outcome.missing_tools) or "-",
                )
            )
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    lines = ["  ".join(cell.ljust(widths[index]) for index, cell in enumerate(rows[0]))]
    lines.append("  ".join("-" * width for width in widths))
    lines += [
        "  ".join(cell.ljust(widths[index]) for index, cell in enumerate(row))
        for row in rows[1:]
    ]
    return "\n".join(lines)


def main() -> int:
    """Score the planners, print the table, and write the run down."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    load_env()
    args = parse_args()
    ensure_output_dirs()
    seed_everything(args.seed)

    print(f"device: {preferred_device()}   seed: {args.seed}")

    # The retriever the scenarios rank against. TF-IDF rather than the encoder:
    # the planner is what is being measured, and a benchmark that also loads a
    # sentence-transformer competes with the planner for 4 GB of VRAM.
    corpus = load_corpus(FIXTURE_CORPUS)
    retriever = TfidfRetriever(corpus)

    # Imported here rather than at module scope: demo_agent builds the scenarios,
    # and importing it pulls in its argument parser and fixtures, which are only
    # wanted when this actually runs.
    from demo_agent import scenarios

    cases = scenarios(retriever)
    print(f"scenarios: {', '.join(case.name for case in cases)}")
    print()

    print("loading planners")
    print("  deterministic: no model, no download, no cost")
    models: list[LocalLlmPlanner] = []
    if not args.deterministic_only:
        models = load_planners(list(args.models) if args.models else list(KNOWN_MODELS))
    print()

    with record_run(
        name="planners",
        seed=args.seed,
        data_provenance=DataProvenance.SYNTHETIC_FIXTURE,
        config={
            "scenarios": [case.name for case in cases],
            "models_requested": list(args.models) if args.models else list(KNOWN_MODELS),
            "models_loaded": [planner.model_name for planner in models],
            "corpus": str(FIXTURE_CORPUS),
            "retriever": retriever.name,
        },
        notes="Stage E planner comparison: deterministic baseline against local models.",
    ) as run:
        reports = compare([DeterministicPlanner(), *models], cases)
        table = render_comparison(reports)
        print(table)
        print()
        print(CAVEAT)
        print()

        for report in reports:
            key = report.planner.replace("[", "_").replace("]", "").replace("/", "_")
            run.metrics[f"{key}_completion"] = report.completion_rate
            run.metrics[f"{key}_correctness"] = report.correctness_rate
            run.metrics[f"{key}_tool_call_precision"] = report.tool_call_precision
            run.metrics[f"{key}_mean_steps"] = report.mean_steps

        # Which steps a planner skipped, per scenario. The aggregate rates say a
        # planner was wrong; only this says how. A planner that completes in fewer
        # steps than the baseline has not found a shortcut - it has skipped
        # something - and the missing tool names are what show that.
        detail = detail_table(reports)
        print(detail)
        print()
        run.notes += "\n" + detail

        baseline = next(
            (item for item in reports if item.planner == DeterministicPlanner.name), None
        )
        if baseline is not None:
            run.baselines[DeterministicPlanner.name] = {
                "completion": baseline.completion_rate,
                "correctness": baseline.correctness_rate,
                "mean_steps": baseline.mean_steps,
            }
        # A verdict is only meaningful when something was actually compared. With
        # no model loaded the baseline has not "won" anything, and saying it did
        # would put a claim in the run record that no run supports.
        if baseline is not None and len(reports) > 1:
            beat = [
                item.planner
                for item in reports
                if item.planner != baseline.planner
                and item.correctness_rate >= baseline.correctness_rate
                and item.mean_steps <= baseline.mean_steps
            ]
            verdict = (
                f"Beat the deterministic baseline: {', '.join(beat)}."
                if beat
                else "No model planner beat the deterministic baseline, so the "
                     "deterministic planner is what ships (design rules §13)."
            )
            print(verdict)
            run.notes += f"\n{verdict}"

        report_path = REPORTS_DIR / "planners.md"
        report_path.write_text(
            "\n".join(
                [
                    "# Stage E - planner comparison",
                    "",
                    f"Scenarios: {', '.join(case.name for case in cases)}",
                    "",
                    "```",
                    table,
                    "```",
                    "",
                    "## Per scenario",
                    "",
                    "```",
                    detail,
                    "```",
                    "",
                    "complete = reached a draft and handed over.  ",
                    "correct = every required step reached, nothing forbidden touched.  ",
                    "allowed = share of tool calls the loop permitted; the rest were refused.  ",
                    "steps = mean steps taken, refusals included.",
                    "",
                    "```",
                    CAVEAT,
                    "```",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        print(f"report  {report_path}")

    for planner in models:
        planner.unload()

    print()
    print(run.render())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
