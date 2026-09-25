"""How well the analytics assistant reads questions: the model, the keywords, and both.

The assistant turns a question into a request - a topic, categories, outcomes,
departments, a period and a format - from fixed lists (src/analytics/assistant.py).
Two readers can do that: the local model on this machine's GPU, and a keyword rule
that needs no model at all. A claim that the model helps needs a comparison, so this
runs both on the same hand-written questions (tests/fixtures/assistant_questions.json)
and reports, per field and whole, how often each got it right - and the same for the
merge the server actually uses.

    python scripts/benchmark_assistant.py                # model + keywords + merge
    python scripts/benchmark_assistant.py --keywords-only
    python scripts/benchmark_assistant.py --replay run.json   # re-score saved model answers

The model's raw answers are saved (--save), so a change to the merge can be scored
again without the GPU. Needs the GPU free: stop a server holding the model first.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.analytics.assistant import (  # noqa: E402
    INSTRUCTION,
    Request,
    build_system,
    checked,
    placed,
    read_by_keywords,
)
from src.analytics.scope import Reach  # noqa: E402

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "assistant_questions.json"
FIELDS = ("topic", "categories", "outcomes", "departments", "period", "output")


def fill_gaps(model: Request, keywords: Request) -> Request:
    """The policy served until 25 September: the model's reading, gaps filled by keyword."""
    from dataclasses import replace

    return replace(
        model,
        categories=model.categories or keywords.categories,
        outcomes=model.outcomes or keywords.outcomes,
        departments=model.departments or keywords.departments,
        period=(
            keywords.period
            if model.period == "all" and keywords.period != "all"
            else model.period
        ),
        top=model.top or keywords.top,
        output=(
            keywords.output
            if model.output == "screen" and keywords.output != "screen"
            else model.output
        ),
        student=model.student or keywords.student,
        topic=(
            keywords.topic
            if model.topic == "overview" and keywords.topic != "overview"
            else model.topic
        ),
    )


def as_fields(request: Request) -> dict[str, object]:
    """The compared fields of a request, sets where order does not matter."""
    return {
        "topic": request.topic,
        "categories": sorted(request.categories),
        "outcomes": sorted(request.outcomes),
        "departments": sorted(request.departments),
        "period": request.period,
        "output": request.output,
    }


def expected_fields(item: dict) -> dict[str, object]:
    """What the fixture says the question asks for."""
    return {key: sorted(item[key]) if isinstance(item[key], list) else item[key] for key in FIELDS}


def score(name: str, readings: list[dict[str, object]], wanted: list[dict[str, object]]) -> dict:
    """Per-field and whole-question accuracy of one reader."""
    per_field = {
        field: sum(
            1 for got, want in zip(readings, wanted, strict=True) if got[field] == want[field]
        )
        for field in FIELDS
    }
    exact = sum(1 for got, want in zip(readings, wanted, strict=True) if got == want)
    total = len(wanted)
    print(f"\n{name}: {exact}/{total} questions read exactly")
    for field in FIELDS:
        print(f"  {field:12s} {per_field[field]:3d}/{total}")
    return {"exact": exact, "total": total, "fields": per_field}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keywords-only", action="store_true")
    parser.add_argument("--replay", help="score model answers saved by an earlier --save")
    parser.add_argument("--save", help="write the model's raw answers and the scores here")
    parser.add_argument("--show", action="store_true", help="print every question's readings")
    parser.add_argument(
        "--record",
        action="store_true",
        help="write the scores to outputs/runs (src/mlops/tracking.py)",
    )
    arguments = parser.parse_args()

    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    today = date.fromisoformat(fixture["today"])
    departments = fixture["departments"]
    items = fixture["questions"]
    wanted = [expected_fields(item) for item in items]

    keywords = [read_by_keywords(item["q"], departments, today) for item in items]
    results = {"keywords": score("Keywords", [as_fields(r) for r in keywords], wanted)}
    if arguments.keywords_only:
        return

    raw: list[dict | None]
    seconds: list[float] = []
    if arguments.replay:
        saved = json.loads(Path(arguments.replay).read_text(encoding="utf-8"))
        raw = saved["raw"]
        seconds = saved.get("seconds", [])
        model_name = saved.get("model", "")
    else:
        from src.committee.local_polish import local_polisher

        model = local_polisher()
        if model is None:
            sys.exit("The local model is switched off (POLISH_LOCAL) or not installed.")
        model_name = model.fast_model()
        system = build_system(departments, today, Reach.SCHOOL)
        model._load()  # the load is paid once, and not counted against the first question
        raw = []
        for item in items:
            started = time.perf_counter()
            reply = model.respond(
                system, f"Request: {item['q']}", {}, model_name, instruction=INSTRUCTION
            )
            seconds.append(round(time.perf_counter() - started, 2))
            raw.append(reply.payload)

    alone: list[Request] = []
    gaps: list[Request] = []
    served: list[Request] = []
    for payload, keyword in zip(raw, keywords, strict=True):
        request = (
            checked(payload, departments, Reach.SCHOOL)[0] if payload is not None else Request()
        )
        alone.append(request)
        gaps.append(fill_gaps(request, keyword) if payload is not None else keyword)
        served.append(keyword if placed(keyword) or payload is None else request)
    results["model"] = score("Model alone", [as_fields(r) for r in alone], wanted)
    results["model_then_keywords"] = score(
        "Model first, keywords filling its gaps", [as_fields(r) for r in gaps], wanted
    )
    results["served"] = score(
        "As served: keywords first, the model for what they cannot place",
        [as_fields(r) for r in served],
        wanted,
    )
    if seconds:
        ordered = sorted(seconds)
        print(f"\nModel: {model_name}; median {ordered[len(ordered) // 2]:.1f}s a question, "
              f"slowest {ordered[-1]:.1f}s, {sum(1 for p in raw if p is None)} unusable answers.")

    if arguments.show:
        for item, key, one, two in zip(items, keywords, alone, served, strict=True):
            want = expected_fields(item)
            marks = "".join("k" if as_fields(key) == want else "-" for _ in [0])
            print(f"\n[{marks}] {item['q']}\n   want   {want}\n   keys   {as_fields(key)}"
                  f"\n   model  {as_fields(one)}\n   merged {as_fields(two)}")

    if arguments.record:
        from src.mlops.tracking import DataProvenance, record_run

        total = results["keywords"]["total"]
        with record_run(
            "assistant",
            seed=0,
            data_provenance=DataProvenance.SYNTHETIC_FIXTURE,
            config={"model": model_name, "questions": total, "fixture": FIXTURE.name},
            notes=(
                "Hand-written staff questions. The keyword rules were written against this "
                "same set, so their score is optimistic; the model was not tuned on it."
                + (" Model answers replayed from a saved GPU run." if arguments.replay else "")
            ),
        ) as run:
            run.metrics = {
                "served_exact": results["served"]["exact"] / total,
                "model_exact": results["model"]["exact"] / total,
                "model_then_keywords_exact": results["model_then_keywords"]["exact"] / total,
            }
            run.baselines = {"keywords": {"exact": results["keywords"]["exact"] / total}}
            if seconds:
                run.metrics["model_median_seconds"] = sorted(seconds)[len(seconds) // 2]
        print(run.render())

    if arguments.save:
        Path(arguments.save).write_text(
            json.dumps({"model": model_name, "raw": raw, "seconds": seconds, "scores": results},
                       indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"\nSaved to {arguments.save}")


if __name__ == "__main__":
    main()
