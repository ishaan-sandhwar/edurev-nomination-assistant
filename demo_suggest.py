"""Command-line demonstration of category suggestion.

Run with:  python demo_suggest.py

Answers the first question a student has after uploading something: which of the
portal's categories does this belong under? Three routes are scored on the same
documents so the answer comes with the comparison design rules §13 requires.

Nothing here needs a key. The rule route is a lookup, TF-IDF is local, and the
encoder runs on this machine.
"""

from __future__ import annotations

import argparse

from src.env import load as load_env
from src.suggest.evaluate import RuleSuggester, compare, label_summary, render
from src.suggest.fixtures import DOCUMENTS
from src.suggest.rules import suggest_from_extraction
from src.suggest.text import RandomSuggester, TfidfSuggester

# How many suggestions a student is shown. Three fits the screen and covers the
# genuine ambiguity - a completion letter really does support three categories.
SHOWN = 3


def section(title: str) -> None:
    """Print a section header."""
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def walk_through() -> None:
    """Show what a student sees for four documents, with the reasons."""
    section("What a student is shown")
    chosen = ("typed-mooc-1", "typed-offer-1", "loose-revenue-1", "loose-project-1")
    by_id = {item.document_id: item for item in DOCUMENTS}
    tfidf = TfidfSuggester()

    for document_id in chosen:
        document = by_id[document_id]
        rules_result = suggest_from_extraction(document.to_extraction())
        result = rules_result if rules_result.suggestions else tfidf.suggest(
            document_id, document.text
        )

        print(f"\n  {document_id}   [{document.document_type.value}]")
        print(f'  "{document.text[:96]}..."')
        print(f"  route: {result.method}")

        if not result.suggestions:
            for note in result.notes:
                print(f"    {note}")
            continue

        for rank, suggestion in enumerate(result.ranked(SHOWN), start=1):
            label = suggestion.category.value.replace("_", " ")
            print(f"    {rank}. {label:<32} {suggestion.score:.2f}")
            print(f"       {suggestion.why}")


def benchmark(with_encoder: bool) -> None:
    """Score every route on the same documents."""
    section("Inputs")
    print(label_summary())

    routes = [RuleSuggester(), TfidfSuggester(), RandomSuggester()]
    if with_encoder:
        from src.suggest.text import EmbeddingSuggester

        routes.insert(2, EmbeddingSuggester())

    section("Route comparison")
    print(render(compare(routes)))


def main() -> None:
    """Walk through four documents, then score the routes."""
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-encoder",
        action="store_true",
        help="skip the sentence encoder and score only the local routes",
    )
    arguments = parser.parse_args()

    walk_through()
    benchmark(with_encoder=not arguments.no_encoder)

    print(
        "\nSuggestions only. A category that scored nothing is absent from the ranking, "
        "not unavailable:\nnothing here restricts what a student may nominate under "
        "(design rules, section 2, rule 7)."
    )


if __name__ == "__main__":
    main()
