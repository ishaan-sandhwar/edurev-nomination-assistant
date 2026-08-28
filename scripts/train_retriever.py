"""Stage C: the three mandatory baselines, then the fine-tune, on the same queries.

    python scripts/train_retriever.py                 # stand-in corpus, full run
    python scripts/train_retriever.py --no-finetune   # baselines only
    python scripts/train_retriever.py --corpus data/processed/courses.json

design rules §3 names the baselines that must all be reported - random ranking,
TF-IDF cosine, zero-shot embeddings - and says that **if the fine-tuned pipeline
does not beat TF-IDF meaningfully, that is a negative result to report and the
simpler method is what to recommend**. This script produces that table either way.

Two splits protect the comparison:

* **Queries are held out**, not pairs. The fine-tune never sees a test
  achievement, so it cannot be scored on a query it was pulled toward.
* **Hard negatives are mined from the zero-shot retriever's own errors** on the
  training queries only, so nothing about the test set reaches training.

The reportability gate runs regardless of which corpus is loaded. On the stand-in
corpus it stays closed and says so on the table; the day
`data/processed/courses.json` holds the real catalogue, the same command produces
the same table with the gate open.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import (  # noqa: E402
    REPORTS_DIR,
    RetrievalConfig,
    ensure_output_dirs,
    preferred_device,
    seed_everything,
)
from src.mapping.achievements import parse_descriptors  # noqa: E402
from src.mapping.corpus import parse_corpus  # noqa: E402
from src.mapping.evaluate import evaluate_retrievers, render_report  # noqa: E402
from src.mapping.finetune import (  # noqa: E402
    build_pairs,
    finetune,
    labels_for,
    mine_hard_negatives,
    positives_seen,
    split_by_achievement,
)
from src.mapping.rerank import CrossEncoderReranker, train_reranker  # noqa: E402
from src.mapping.retrieval import EmbeddingRetriever, RandomRetriever, TfidfRetriever  # noqa: E402
from src.mapping.stand_in import (  # noqa: E402
    build_corpus,
    build_descriptors_and_labels,
    descriptors_to_json,
)
from src.mlops.registry import CheckpointMetadata, card_path, render_model_card  # noqa: E402
from src.mlops.tracking import DataProvenance, file_digest, record_run  # noqa: E402

logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    """Command-line options for one Stage C run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=None,
                        help="course catalogue JSON (default: the generated stand-in)")
    parser.add_argument("--no-finetune", action="store_true",
                        help="score the three baselines and stop")
    parser.add_argument("--rerank", action="store_true",
                        help="also train and score the cross-encoder second stage. Off by "
                             "default: on this data it overfits and ranks worse than the "
                             "bi-encoder it reranks (experiments.md, 28 Aug)")
    parser.add_argument("--epochs", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    return parser.parse_args()


def main() -> int:
    """Score every retriever on the same held-out queries, and write the run down."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args()
    ensure_output_dirs()

    config = RetrievalConfig(epochs=args.epochs or RetrievalConfig().epochs)
    seed = args.seed if args.seed is not None else config.seed
    seed_everything(seed)

    print(f"device: {preferred_device()}   seed: {seed}")

    # ------------------------------------------------------------------
    # Data. The real catalogue when it exists, the stand-in otherwise.
    # ------------------------------------------------------------------
    if args.corpus and args.corpus.exists():
        import json

        corpus = parse_corpus(json.loads(args.corpus.read_text(encoding="utf-8")),
                              source=str(args.corpus))
        provenance = DataProvenance.INSTITUTIONAL
        print(f"corpus: {args.corpus} ({len(corpus)} courses)")
        raise SystemExit(
            "A real catalogue is loaded, but the descriptors and labels to evaluate it "
            "against are still the generated ones. Supply the UMS mapping table "
            "(docs/data_gaps.md item 3) before running this against a real corpus - "
            "otherwise the table would carry an institutional corpus and invented "
            "labels, and read as more real than it is."
        )

    corpus = build_corpus(seed=seed)
    descriptors_list, labels_list = build_descriptors_and_labels(corpus, seed=seed)
    provenance = DataProvenance.GENERATED

    from src.mapping.labels import resolve

    descriptors = parse_descriptors(descriptors_to_json(descriptors_list), source="stand-in")
    labels = resolve(labels_list)

    coverage = corpus.coverage()
    print(f"corpus: {len(corpus)} courses, stand-in "
          f"({coverage.described_share:.0%} described)")
    print(f"queries: {len(descriptors)}   labels: {len(labels)}")
    print()

    train_queries, test_queries = split_by_achievement(descriptors, test_share=0.25, seed=seed)
    print(f"query split: {len(train_queries)} train / {len(test_queries)} held out")
    print()

    # ------------------------------------------------------------------
    # The three mandatory baselines, on the held-out queries
    # ------------------------------------------------------------------
    retrievers = [
        RandomRetriever(corpus, seed=seed),
        TfidfRetriever(corpus),
        EmbeddingRetriever(corpus, model_name=config.base_model),
    ]

    with record_run(
        name="retriever",
        seed=seed,
        data_provenance=provenance,
        config=config,
        notes="Stage C: random, TF-IDF and zero-shot baselines, then the fine-tune.",
    ) as run:
        finetuned_path = None
        pair_count = 0

        if not args.no_finetune:
            # ----------------------------------------------------------
            # Hard negatives, from the zero-shot retriever's own errors,
            # on training queries only.
            # ----------------------------------------------------------
            zero_shot = retrievers[2]
            train_labels = labels_for(labels, train_queries)
            negatives = mine_hard_negatives(
                zero_shot,
                corpus,
                train_queries,
                train_labels,
                per_positive=config.hard_negatives_per_positive,
            )
            pairs = build_pairs(corpus, train_queries, train_labels, negatives)
            pair_count = len(pairs)
            print(f"hard negatives mined for {len(negatives)} queries -> {pair_count} triples")

            # The check that the split held. A held-out query contributing a
            # training positive would silently invalidate every number below, so it
            # is asserted rather than assumed.
            held_out = set(test_queries.ids)
            leaked = {aid for aid, _ in positives_seen(pairs)} & held_out
            if leaked:
                raise SystemExit(
                    f"{len(leaked)} held-out quer(ies) reached the training set. "
                    f"The comparison would be invalid; fix the split before reporting."
                )
            print("split check: no held-out query contributed a training pair")
            print()

            finetuned_path = finetune(
                pairs,
                base_model=config.base_model,
                output_dir=config.checkpoint_path,
                epochs=config.epochs,
                batch_size=config.batch_size,
                learning_rate=config.learning_rate,
                warmup_ratio=config.warmup_ratio,
                max_sequence_length=config.max_sequence_length,
                seed=seed,
            )
            tuned = EmbeddingRetriever(corpus, model_name=str(finetuned_path))
            tuned.name = f"embedding-finetuned[{config.base_model.split('/')[-1]}]"
            retrievers.append(tuned)

            # ----------------------------------------------------------
            # Second stage: read query and course together, over the top
            # candidates the bi-encoder already found.
            # ----------------------------------------------------------
            if args.rerank:
                reranker_path = train_reranker(
                    pairs,
                    base_model=config.base_model,
                    output_dir=config.reranker_path,
                    epochs=config.rerank_epochs,
                    batch_size=config.rerank_batch_size,
                    learning_rate=config.rerank_learning_rate,
                    max_sequence_length=config.max_sequence_length,
                    seed=seed,
                )
                reranked = CrossEncoderReranker(
                    first_stage=tuned,
                    corpus=corpus,
                    model_path=reranker_path,
                    depth=config.rerank_depth,
                )
                retrievers.append(reranked)
                print(f"reranking the top {config.rerank_depth} of the fine-tuned bi-encoder")
                print()

        report = evaluate_retrievers(
            retrievers,
            corpus,
            test_queries,
            labels,
            k_values=config.k_values,
            # The stand-in labels are generated fixtures, so the evaluation split
            # of them is empty and nothing would be scored at all. Opting in
            # produces numbers; it does not make them reportable - the gate below
            # still fails on all three inputs and says so on the table.
            score_on_all_labels=provenance is DataProvenance.GENERATED,
        )
        rendered = render_report(report)
        print()
        print(rendered)
        print()

        for metrics in report.metrics:
            key = metrics.retriever.replace("[", "_").replace("]", "").replace("-", "_")
            run.metrics[f"{key}_p_at_1"] = metrics.precision_at_1
            run.metrics[f"{key}_mrr"] = metrics.mrr
            for k, value in metrics.recall_at_k.items():
                run.metrics[f"{key}_recall_at_{k}"] = value

        # design rules §3: TF-IDF is the bar the fine-tune has to clear, and not
        # clearing it is a result to report rather than a run to repeat until it
        # does.
        by_name = {metrics.retriever: metrics for metrics in report.metrics}
        tfidf = next((m for name, m in by_name.items() if name.startswith("tfidf")), None)
        tuned_metrics = next(
            (m for name, m in by_name.items() if "finetuned" in name), None
        )
        if tfidf is not None and tuned_metrics is not None:
            margin = tuned_metrics.mrr - tfidf.mrr
            verdict = (
                f"The fine-tuned bi-encoder beats TF-IDF by {margin:+.3f} MRR."
                if margin > 0
                else f"The fine-tuned bi-encoder does NOT beat TF-IDF ({margin:+.3f} MRR). "
                     f"design rules §3: report the negative result and recommend the "
                     f"simpler method."
            )
            print(verdict)
            run.metrics["finetune_margin_over_tfidf_mrr"] = margin
            run.notes += f"\n{verdict}"

        if finetuned_path is not None:
            metadata = CheckpointMetadata(
                name="stage-c-bi-encoder",
                task="ranking courses against an achievement description",
                intended_use=(
                    "Proposing candidate mapped courses for the Head of School, who "
                    "decides the mapping. Stage C proposes; it does not assign "
                    "(design rules §2, rule 1)."
                ),
                limits=(
                    "Fine-tuned on generated achievement-course pairs over a stand-in "
                    "corpus, so it has learned to bridge a paraphrase barrier over a "
                    "known topic structure - not to reproduce the committee's academic "
                    "judgement. The ground truth for that is the UMS mapping table "
                    "(docs/data_gaps.md item 3). Retrain against the real catalogue "
                    "before any number from it is quoted."
                ),
                training_data=(
                    f"{pair_count} (query, positive, hard-negative) triples from "
                    f"{len(train_queries)} training queries over {len(corpus)} stand-in "
                    f"courses. Negatives mined from the zero-shot retriever's own top-"
                    f"{config.hard_negatives_per_positive} errors. Test queries "
                    f"({len(test_queries)}) held out entirely."
                ),
                data_provenance=provenance,
                metrics={
                    "precision_at_1": tuned_metrics.precision_at_1 if tuned_metrics else 0.0,
                    "mrr": tuned_metrics.mrr if tuned_metrics else 0.0,
                },
                baselines={
                    metrics.retriever: {"p_at_1": metrics.precision_at_1, "mrr": metrics.mrr}
                    for metrics in report.metrics
                    if "finetuned" not in metrics.retriever
                },
                config=config.__dict__,
                seed=seed,
            )
            metadata.digest = file_digest(finetuned_path)
            metadata.run_id = run.run_id
            (Path("docs") / "model-card-retriever.md").write_text(
                render_model_card(metadata), encoding="utf-8"
            )
            # Written through card_path so the card sits where the registry's
            # convention puts it. The artefact itself is a sentence-transformers
            # directory, loaded by EmbeddingRetriever rather than by
            # load_checkpoint - the registry's joblib path does not apply to it,
            # and pretending otherwise would give a card that cannot be honoured.
            import json as _json

            card_path(finetuned_path).write_text(
                _json.dumps(metadata.to_dict(), indent=2), encoding="utf-8"
            )

        report_path = REPORTS_DIR / "retrieval.md"
        report_path.write_text(
            "\n".join(
                [
                    "# Stage C - course mapping",
                    "",
                    f"Corpus: {len(corpus)} courses (stand-in). "
                    f"Queries: {len(test_queries)} held out of {len(descriptors)}.",
                    "",
                    "```",
                    rendered,
                    "```",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        print(f"report  {report_path}")

    print()
    print(run.render())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
