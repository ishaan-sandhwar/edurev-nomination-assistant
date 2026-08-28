"""Stage C baseline comparison, run end to end on the synthetic fixtures.

    python demo_mapping.py                # random, TF-IDF, zero-shot embeddings
    python demo_mapping.py --no-embedding # skip the model download

Everything printed here is a wiring check. The corpus, the achievements and the
labels are all fixtures, so the report gates itself as not reportable and says so.
Real numbers wait on the course catalogue and the UMS mapping table
(docs/data_gaps.md items 2 and 3).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from src.env import load as load_env
from src.mapping import achievements as achievements_module
from src.mapping import corpus as corpus_module
from src.mapping import labels as labels_module
from src.mapping.achievements import load_descriptors
from src.mapping.corpus import load_corpus
from src.mapping.evaluate import evaluate_retrievers, render_report
from src.mapping.labels import load_labels
from src.mapping.retrieval import EmbeddingRetriever, RandomRetriever, Retriever, TfidfRetriever

FIXTURES = Path(__file__).parent / "tests" / "fixtures"
TOP_K_SHOWN = 3


def section(title: str) -> None:
    """Print a section header."""
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def main() -> None:
    """Load the fixtures, score every baseline, print the comparison table."""
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-embedding",
        action="store_true",
        help="skip the zero-shot embedding baseline (avoids a model download)",
    )
    arguments = parser.parse_args()

    courses = load_corpus(FIXTURES / "courses_synthetic.json")
    descriptors = load_descriptors(FIXTURES / "achievements_synthetic.json")
    labels = load_labels(FIXTURES / "labels_synthetic.jsonl")

    section("Inputs")
    print(corpus_module.render_coverage(courses.coverage()))
    print()
    print(achievements_module.render_coverage(descriptors.coverage()))
    print()
    print(labels_module.render_coverage(labels.coverage(), labels.conflicts))

    unknown = labels.unknown_courses(courses)
    if unknown:
        print(f"\nLabels point at {len(unknown)} course(s) absent from the corpus: {unknown}")

    retrievers: list[Retriever] = [RandomRetriever(courses), TfidfRetriever(courses)]
    if not arguments.no_embedding:
        retrievers.append(EmbeddingRetriever(courses))

    section("Baseline comparison")
    report = evaluate_retrievers(retrievers, courses, descriptors, labels)
    print(render_report(report))

    section(f"Top {TOP_K_SHOWN} suggestions per achievement - {retrievers[-1].name}")
    judgements = labels.qrels()
    for descriptor in descriptors:
        pairs = judgements.get(descriptor.achievement_id, {})
        print(f"\n{descriptor.achievement_id}  {descriptor.title}  [{descriptor.category.value}]")
        for ranked in retrievers[-1].rank(descriptor.query_text(), k=TOP_K_SHOWN):
            grade = pairs.get(ranked.course_code)
            mark = {2: "exact", 1: "partial", 0: "labelled irrelevant"}.get(grade, "unjudged")
            course = courses.by_code(ranked.course_code)
            print(
                f"  {ranked.rank}. {ranked.course_code:<8} {course.title:<38} "
                f"score {ranked.score:.3f}  ({mark})"
            )

    print(
        "\nSuggestions only. Stage C proposes a mapping; the Head of School decides it "
        "(design rules §2)."
    )


if __name__ == "__main__":
    main()
