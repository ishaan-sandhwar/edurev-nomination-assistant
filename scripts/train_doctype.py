"""Train and measure the Stage A1 document-type classifier.

    python scripts/train_doctype.py                 # every candidate, full report
    python scripts/train_doctype.py --no-embedding  # skip the GPU model
    python scripts/train_doctype.py --quick         # smaller run, for a smoke test

Everything the run produces is written down: the metrics table to
`outputs/reports/`, the winning model and its card to `outputs/checkpoints/`, and
the run record to `outputs/runs/`. Nothing is printed and then lost.

Two splits are reported and both matter.

* **random** - pages split at random. Train and test share templates, so the model
  has read the wording before. This is the optimistic number and it is labelled
  as such; it is here to be compared against, not quoted.
* **unseen-template** - whole templates held out, so the test pages are phrasings
  the model has never read. This estimates what happens on a real packet, and it
  is the number that decides which model ships.

Five candidates are measured against the same held-out set: the keyword table
already in `src/extraction/pipeline.py` (the baseline), two learned models, and
the two orders of consulting a learned model together with the keyword table. The
best on the unseen-template split is written to the checkpoint that
`src/models/doctype/infer.py` loads, so what runs in Stage A is what won here
rather than what seemed likely.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Running a script from scripts/ must not depend on how the shell was started.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import (  # noqa: E402
    REPORTS_DIR,
    DocTypeConfig,
    ensure_output_dirs,
    preferred_device,
    seed_everything,
)
from src.mlops.registry import CheckpointMetadata, render_model_card, save_checkpoint  # noqa: E402
from src.mlops.tracking import DataProvenance, record_run  # noqa: E402
from src.models.doctype.baseline import KeywordBaseline  # noqa: E402
from src.models.doctype.dataset import CLASSES, generate_dataset, split_by_template  # noqa: E402
from src.models.doctype.evaluate import (  # noqa: E402
    cross_validate,
    evaluate_classifier,
    noise_sweep,
    render_comparison,
    render_confusion,
    render_noise_sweep,
    render_per_class,
)
from src.models.doctype.hybrid import KeywordThenModel, ModelThenKeyword  # noqa: E402
from src.models.doctype.train import (  # noqa: E402
    EmbeddingDocTypeClassifier,
    TfidfDocTypeClassifier,
)

logger = logging.getLogger(__name__)

CAVEAT = (
    "Measured on generated pages (src/models/doctype/dataset.py), not on real packets.\n"
    "The institutional sample packets have not arrived (docs/data_gaps.md §4, item 3),\n"
    "so these figures describe the generator. The pipeline, the splits and the\n"
    "baseline comparison are what carry over when real packets land."
)


def parse_args() -> argparse.Namespace:
    """Command-line options for one training run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-embedding", action="store_true",
                        help="skip the sentence-transformer model and its hybrids")
    parser.add_argument("--quick", action="store_true",
                        help="fewer samples and no cross-validation, for a smoke test")
    parser.add_argument("--samples", type=int, default=None,
                        help="pages per class (overrides the config default)")
    parser.add_argument("--seed", type=int, default=None, help="random seed")
    return parser.parse_args()


def main() -> int:
    """Run the full training and evaluation, and write everything it produced."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args()
    ensure_output_dirs()

    config = DocTypeConfig()
    if args.samples or args.quick:
        config = DocTypeConfig(samples_per_class=args.samples or (60 if args.quick else 240))
    seed = args.seed if args.seed is not None else config.seed
    seed_everything(seed)

    print(f"device: {preferred_device()}   seed: {seed}")
    print()

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------
    dataset = generate_dataset(
        samples_per_class=config.samples_per_class,
        seed=seed,
        noise_rate=config.train_noise_rate,
        classes=CLASSES,
    )
    print(dataset.describe())
    print()

    train_set, unseen_set = split_by_template(dataset, held_out_per_class=2, seed=seed)
    print(f"unseen-template split: {len(train_set)} train / {len(unseen_set)} test")

    from sklearn.model_selection import train_test_split

    random_train_texts, random_test_texts, random_train_labels, random_test_labels = (
        train_test_split(
            dataset.texts,
            dataset.labels,
            test_size=config.test_size,
            random_state=seed,
            stratify=dataset.labels,
        )
    )
    print(f"random split:          {len(random_train_texts)} train / "
          f"{len(random_test_texts)} test")
    print()

    with record_run(
        name="doctype",
        seed=seed,
        data_provenance=DataProvenance.GENERATED,
        config=config,
        notes="Stage A1 document-type classifier: keyword baseline, two learned models, "
              "two hybrid orders. The winner on unseen templates is written to the checkpoint.",
    ) as run:
        results = []

        # --------------------------------------------------------------
        # Baseline - the keyword table already in src/extraction/pipeline.py
        # --------------------------------------------------------------
        baseline = KeywordBaseline()
        baseline_random = evaluate_classifier(
            baseline, random_test_texts, random_test_labels, split="random"
        )
        baseline_unseen = evaluate_classifier(
            baseline, unseen_set.texts, unseen_set.labels, split="unseen-template"
        )
        results += [baseline_random, baseline_unseen]
        run.baselines[baseline.name] = baseline_unseen.headline()

        unreachable = baseline.unreachable_classes
        if unreachable:
            print(f"baseline cannot reach {len(unreachable)} of {len(CLASSES)} classes: "
                  f"{', '.join(unreachable)}")
            print("Its recall is capped by that, whatever the wording.")
            print()

        # --------------------------------------------------------------
        # Learned models, fitted on the templates the held-out set excludes
        # --------------------------------------------------------------
        learned: list = []

        tfidf = TfidfDocTypeClassifier(config=config)
        tfidf.fit(train_set.texts, train_set.labels)
        learned.append(tfidf)

        if not args.no_embedding:
            if not EmbeddingDocTypeClassifier.available():
                print("sentence-transformers is not installed; skipping the embedding model.")
            else:
                embedding = EmbeddingDocTypeClassifier(config=config)
                embedding.fit(train_set.texts, train_set.labels)
                learned.append(embedding)

        # The two orders of consulting a learned model and the keyword table. They
        # wrap models that are already fitted, so nothing is trained twice.
        candidates = list(learned)
        for model in learned:
            candidates.append(ModelThenKeyword(model))
            candidates.append(KeywordThenModel(model))

        # The optimistic split, for the leakage comparison. Only the TF-IDF model
        # is refitted for it - the point is the size of the gap, and one model
        # demonstrates it at a fraction of the cost.
        tfidf_random = TfidfDocTypeClassifier(config=config)
        tfidf_random.fit(random_train_texts, random_train_labels)
        results.append(
            evaluate_classifier(
                tfidf_random, random_test_texts, random_test_labels, split="random"
            )
        )

        scored = []
        for model in candidates:
            metrics = evaluate_classifier(
                model, unseen_set.texts, unseen_set.labels, split="unseen-template"
            )
            scored.append((metrics, model))
            results.append(metrics)
            key = model.name.replace(" ", "").replace("[", "_").replace("]", "").replace("->", "_")
            run.metrics.update(
                {f"{key}_{name}": value for name, value in metrics.headline().items()}
            )

        # --------------------------------------------------------------
        # Report
        # --------------------------------------------------------------
        results.sort(key=lambda item: (item.split, -item.macro_f1))
        comparison = render_comparison(results, CAVEAT)
        print()
        print(comparison)
        print()

        best_metrics, best_model = max(scored, key=lambda item: item[0].macro_f1)
        margin = best_metrics.macro_f1 - baseline_unseen.macro_f1
        print(f"winner on unseen templates: {best_model.name}")
        print(f"  macro F1 {best_metrics.macro_f1:.3f} against the keyword baseline's "
              f"{baseline_unseen.macro_f1:.3f}  (+{margin:.3f})")
        print()
        run.metrics["winner_macro_f1"] = best_metrics.macro_f1
        run.metrics["winner_margin_over_baseline"] = margin
        run.notes += f"\nWinner: {best_model.name}."

        print(f"per class, {best_model.name} on unseen templates")
        print(render_per_class(best_metrics))
        print()

        print(f"confusion, {best_model.name} on unseen templates (rows = truth)")
        print(render_confusion(best_metrics))
        print()

        sweep = noise_sweep(best_model, unseen_set, config.noise_rates, seed=seed)
        baseline_sweep = noise_sweep(baseline, unseen_set, config.noise_rates, seed=seed)
        print(f"OCR noise sweep, {best_model.name} on unseen templates")
        print(render_noise_sweep(sweep))
        print()
        print("OCR noise sweep, keyword baseline on unseen templates")
        print(render_noise_sweep(baseline_sweep))
        print()
        for item in sweep:
            run.metrics[f"winner_macro_f1_noise_{item.noise_rate:.2f}"] = item.macro_f1
        for item in baseline_sweep:
            run.baselines[baseline.name][f"macro_f1_noise_{item.noise_rate:.2f}"] = item.macro_f1

        if not args.quick:
            mean, spread, folds = cross_validate(
                lambda: TfidfDocTypeClassifier(config=config),
                dataset,
                folds=config.cross_validation_folds,
                seed=seed,
            )
            print(f"grouped {len(folds)}-fold CV, TF-IDF macro F1: {mean:.3f} +/- {spread:.3f}")
            print(f"  folds: {', '.join(f'{score:.3f}' for score in folds)}")
            print()
            run.metrics["tfidf_cv_macro_f1_mean"] = mean
            run.metrics["tfidf_cv_macro_f1_std"] = spread

        # --------------------------------------------------------------
        # Checkpoint and model card
        # --------------------------------------------------------------
        metadata = CheckpointMetadata(
            name=f"doctype-{best_model.name}",
            task="13-way classification of one page of a merged evidence packet",
            intended_use=(
                "Routing a page to the right field extractor and to the right checklist "
                "entry inside this project. It reports what a page appears to be. It is "
                "never evidence about a document's authenticity, and never about a "
                "person (design rules §2, rules 2 and 8)."
            ),
            limits=(
                "Trained on generated pages, so an unseen real layout is the untested "
                "case. Abstains rather than guessing when its margin is thin, returning "
                "'unrecognised': a wrong type silently removes a checklist requirement a "
                "student never sees, while an abstention leaves the requirement standing "
                "and costs one glance. Not calibrated - the probabilities order "
                "predictions, they are not frequencies. Degrades steadily under OCR "
                "damage; the sweep in outputs/reports/doctype.md gives the shape."
            ),
            training_data=(
                f"{len(train_set)} generated pages across {len(CLASSES)} classes from "
                f"{len(set(train_set.groups))} templates, OCR noise at "
                f"{config.train_noise_rate}. Held-out set is {len(unseen_set)} pages from "
                f"{len(set(unseen_set.groups))} templates the model never saw."
            ),
            data_provenance=DataProvenance.GENERATED,
            metrics=best_metrics.headline(),
            baselines={baseline.name: baseline_unseen.headline()},
            classes=tuple(sorted(set(unseen_set.labels))),
            config=config.__dict__,
            seed=seed,
        )
        save_checkpoint(best_model, config.checkpoint_path, metadata, run_id=run.run_id)

        card_file = Path("docs") / "model-card-doctype.md"
        card_file.write_text(render_model_card(metadata), encoding="utf-8")

        report_path = REPORTS_DIR / "doctype.md"
        report_path.write_text(
            "\n".join(
                [
                    "# Stage A1 - document-type classifier",
                    "",
                    f"Winner on unseen templates: **{best_model.name}**, "
                    f"macro F1 {best_metrics.macro_f1:.3f} against the keyword baseline's "
                    f"{baseline_unseen.macro_f1:.3f}.",
                    "",
                    "```",
                    comparison,
                    "```",
                    "",
                    "## Per class (winner, unseen templates)",
                    "",
                    "```",
                    render_per_class(best_metrics),
                    "```",
                    "",
                    "## Confusion (winner, unseen templates)",
                    "",
                    "```",
                    render_confusion(best_metrics),
                    "```",
                    "",
                    "## OCR noise sweep",
                    "",
                    "```",
                    best_model.name,
                    render_noise_sweep(sweep),
                    "",
                    "keyword baseline",
                    render_noise_sweep(baseline_sweep),
                    "```",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        print(f"checkpoint  {config.checkpoint_path}")
        print(f"model card  {card_file}")
        print(f"report      {report_path}")
        print()

    # Printed after the context manager closes, because that is where the run
    # record's duration is finalised. Printing inside reports every run as 0.0s.
    print(run.render())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
