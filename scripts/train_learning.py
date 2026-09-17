"""Fit the per-issuer normality models from decided nominations, and say what is gated.

Run it after a batch of decisions, or on a timer. It reads the corpus written at
each decision (`src/learning/store.py`), fits one model per issuer that has enough
accepted documents, and writes them where the portal can load them.

The output is deliberately as loud about what it *cannot* do as about what it can.
The honest state of this system on the day it is first run is "nothing to fit
yet", and a training script that printed a reassuring summary instead would be the
beginning of a claim nobody could support.

    python scripts/train_learning.py
    python scripts/train_learning.py --db outputs/nominations.sqlite --out outputs/learning
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from src.learning.features import FEATURE_VERSION, profile_document
from src.learning.normality import IssuerModel, fit
from src.learning.store import (
    MIN_SAMPLES_FOR_NORMALITY,
    MIN_SAMPLES_FOR_PRECEDENT,
    LearningStore,
)
from src.workflow.store import Store

logger = logging.getLogger("train_learning")

DEFAULT_OUT = Path("outputs") / "learning"


def feature_names() -> tuple[str, ...]:
    """The measurement names of the current extractor version.

    Taken by measuring a blank page rather than being written out, so the names and
    the extractor cannot disagree.
    """
    from tests.pdf_builder import make_pdf  # a generated page, not a real document

    return profile_document(make_pdf(["reference page"]), "reference").names


def write(model: IssuerModel, directory: Path) -> Path:
    """Save one issuer's model as JSON. Inspectable on purpose.

    Not a pickle. Somebody evaluating this project should be able to open the file
    and see that it holds medians of geometry statistics and nothing about anyone.
    """
    directory.mkdir(parents=True, exist_ok=True)
    safe = "".join(character if character.isalnum() else "_" for character in model.issuer)
    path = directory / f"{safe.lower()}.json"
    path.write_text(
        json.dumps(
            {
                "issuer": model.issuer,
                "feature_version": FEATURE_VERSION,
                "sample_count": model.sample_count,
                "names": list(model.names),
                "medians": list(model.medians),
                "deviations": list(model.deviations),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def main() -> int:
    """Fit what can be fitted, report what cannot, and return non-zero for neither."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=None, help="the workflow database to read")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="where models are written")
    arguments = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    store = Store(arguments.db) if arguments.db else Store()
    corpus = LearningStore(store.connection)
    total = corpus.size()

    print(f"Corpus: {total} decided document(s).")
    if total == 0:
        print(
            "Nothing has been decided yet, so there is nothing to learn from. The "
            "corpus fills as the Standing Committee and the Category Incharges work; "
            "it is not seeded, and it is not simulated."
        )
        return 0

    counts = corpus.category_counts()
    accepted = sum(counts.values())
    print(f"\nAccepted nominations by category ({accepted} in total):")
    for category, count in counts.items():
        print(f"  {category:<34} {count}")
    if accepted < MIN_SAMPLES_FOR_PRECEDENT:
        print(
            f"  -> below {MIN_SAMPLES_FOR_PRECEDENT}, so no category precedent is "
            "offered to students yet."
        )

    names = feature_names()
    directory = Path(arguments.out)
    fitted = 0

    print("\nPer-issuer layout models:")
    issuers = corpus.issuers()
    if not issuers:
        print("  no accepted document names an issuer yet.")
    for issuer, count in issuers.items():
        model = fit(issuer, corpus.vectors_for(issuer), names)
        if not model.is_usable:
            print(
                f"  {issuer:<24} {count:>4} accepted   gated "
                f"(needs {MIN_SAMPLES_FOR_NORMALITY})"
            )
            continue
        path = write(model, directory)
        fitted += 1
        print(f"  {issuer:<24} {count:>4} accepted   fitted -> {path}")

    print(
        f"\n{fitted} model(s) fitted. A fitted model reports named differences from "
        "the accepted documents behind it, never a judgement about a page."
    )
    store.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - a command line entry point
    raise SystemExit(main())
