"""Fine-tuning the Stage C bi-encoder, with hard negatives mined from its own errors.

design rules §3 specifies this stage as "bi-encoder retrieval, then cross-encoder
reranking, fine-tuned with a contrastive objective and **hard negatives mined from
first-round retrieval errors** - semantically adjacent but incorrect courses, which
is the failure mode that matters". This module is that sentence, implemented.

Why hard negatives rather than random ones. With random negatives the model learns
to separate "machine learning" from "financial management", which it already does
zero-shot and which no committee ever gets wrong. The mistake that costs a student
something is *Introduction to Machine Learning* against *Statistical Learning* -
two real courses that overlap. Those are the pairs the zero-shot retriever actually
confuses, so those are the pairs mined here: rank each query with the untrained
model, and take the top-ranked courses that are not positives.

**The evaluation split is by achievement, not by pair.** A query whose positive
course was seen in training is not a test of retrieval, it is a test of memory -
the same trap the Stage A1 template split exists to avoid. `split_by_achievement`
holds out whole queries, and the fine-tuned model is scored only on those.

**What a number from here means.** As long as the corpus is the stand-in
(`src/mapping/stand_in.py`), a result says the pipeline can learn to bridge a
paraphrase barrier over a known topic structure. It does not say the mapping is
academically right; the ground truth for that is the UMS mapping table, which has
been requested (docs/data_gaps.md item 3). `RetrievalReport.is_reportable` stays
false throughout, and the gate is in code rather than in a footnote.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from pathlib import Path

from src.mapping.achievements import DescriptorSet
from src.mapping.corpus import RETRIEVAL_FIELD_ORDER, CourseCorpus
from src.mapping.labels import LabelSet, MappingLabel

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TrainingPair:
    """One contrastive example: a query, a course that matches, one that nearly does."""

    query: str
    positive: str
    negative: str
    achievement_id: str
    positive_code: str
    negative_code: str


def split_by_achievement(
    descriptors: DescriptorSet,
    test_share: float = 0.25,
    seed: int = 42,
) -> tuple[DescriptorSet, DescriptorSet]:
    """Hold out whole queries, so a test query was never trained on.

    Splitting by pair instead would put the same achievement on both sides with
    different courses, and the model would be scored on a query it had already been
    pulled toward. That is the retrieval version of the leak the Stage A1 template
    split avoids, and it inflates a fine-tune far more than it inflates a baseline -
    which would make the comparison actively misleading rather than merely
    optimistic.
    """
    items = list(descriptors)
    rng = random.Random(seed)
    rng.shuffle(items)
    cut = max(1, int(len(items) * test_share))
    test = tuple(items[:cut])
    train = tuple(items[cut:])
    return (
        DescriptorSet(descriptors=train, source=f"{descriptors.source} [train split]"),
        DescriptorSet(descriptors=test, source=f"{descriptors.source} [test split]"),
    )


def labels_for(labels: LabelSet, descriptors: DescriptorSet) -> LabelSet:
    """The subset of labels belonging to these achievements."""
    wanted = set(descriptors.ids)
    kept = tuple(item for item in labels.labels if item.achievement_id in wanted)
    return LabelSet(labels=kept, conflicts=labels.conflicts, superseded_count=0)


def mine_hard_negatives(
    retriever,
    corpus: CourseCorpus,
    descriptors: DescriptorSet,
    labels: LabelSet,
    per_positive: int = 4,
    depth: int = 20,
) -> dict[str, list[str]]:
    """Rank every query with the untrained retriever and keep its top mistakes.

    Returns achievement id -> course codes to train against as negatives. A course
    with any positive grade is never a negative, including a grade-1 partial: a
    partial match is a real answer in this scheme, and teaching the model to push
    it away would be teaching it the wrong thing.
    """
    judgements = labels.qrels()
    mined: dict[str, list[str]] = {}

    for descriptor in descriptors:
        pairs = judgements.get(descriptor.achievement_id, {})
        positives = {code for code, grade in pairs.items() if grade > 0}
        if not positives:
            continue

        ranked = retriever.rank(descriptor.query_text(), k=depth)
        negatives = [item.course_code for item in ranked if item.course_code not in positives]
        mined[descriptor.achievement_id] = negatives[:per_positive]

    total = sum(len(items) for items in mined.values())
    logger.info("Mined %d hard negatives across %d queries", total, len(mined))
    return mined


def build_pairs(
    corpus: CourseCorpus,
    descriptors: DescriptorSet,
    labels: LabelSet,
    negatives: dict[str, list[str]],
    fields: tuple[str, ...] = RETRIEVAL_FIELD_ORDER,
) -> list[TrainingPair]:
    """Turn labels and mined negatives into (query, positive, negative) triples.

    Only grade-2 labels become training positives. A grade-1 partial is a correct
    thing to *retrieve* and a confusing thing to train on: pulling a query equally
    hard toward a full match and a partial one teaches the encoder that the two are
    the same, which is exactly the distinction the benefit structure depends on.
    """
    pairs: list[TrainingPair] = []
    for descriptor in descriptors:
        query = descriptor.query_text()
        full_matches = [
            item.course_code
            for item in labels.for_achievement(descriptor.achievement_id)
            if int(item.relevance) == 2
        ]
        mined = negatives.get(descriptor.achievement_id, [])
        if not full_matches or not mined:
            continue

        for positive_code in full_matches:
            positive_text = corpus.by_code(positive_code).retrieval_text(fields)
            for negative_code in mined:
                pairs.append(
                    TrainingPair(
                        query=query,
                        positive=positive_text,
                        negative=corpus.by_code(negative_code).retrieval_text(fields),
                        achievement_id=descriptor.achievement_id,
                        positive_code=positive_code,
                        negative_code=negative_code,
                    )
                )
    logger.info("Built %d training triples", len(pairs))
    return pairs


def finetune(
    pairs: list[TrainingPair],
    base_model: str,
    output_dir: Path,
    epochs: int = 3,
    batch_size: int = 16,
    learning_rate: float = 2e-5,
    warmup_ratio: float = 0.1,
    max_sequence_length: int = 256,
    seed: int = 42,
    device: str | None = None,
) -> Path:
    """Train the bi-encoder on the triples and save it. Returns the saved path.

    `MultipleNegativesRankingLoss` on (anchor, positive, negative) triples: each
    example's positive is pulled toward the query while every other item in the
    batch, including the mined negative, is pushed away. It suits this task because
    the supervision available is "this course matches", not "this course scores
    0.7" - there are no graded similarity targets to regress against, and inventing
    some would be inventing data.

    `old_fit` rather than `SentenceTransformerTrainer`: the Trainer path requires
    the `datasets` package, which is a large dependency to add for a run of a few
    hundred triples on one laptop. The classic loop is a DataLoader and a loss, it
    is what this scale wants, and it keeps `requirements.txt` honest.
    """
    if not pairs:
        raise ValueError("no training pairs - mine negatives first")

    import torch
    from sentence_transformers import InputExample, SentenceTransformer
    from sentence_transformers.sentence_transformer import losses
    from torch.utils.data import DataLoader

    from config import preferred_device

    torch.manual_seed(seed)
    device = device or preferred_device()

    model = SentenceTransformer(base_model, device=device)
    model.max_seq_length = max_sequence_length

    examples = [
        InputExample(texts=[pair.query, pair.positive, pair.negative]) for pair in pairs
    ]
    loader = DataLoader(examples, shuffle=True, batch_size=batch_size, drop_last=True)
    loss = losses.MultipleNegativesRankingLoss(model)

    steps_per_epoch = max(1, len(loader))
    warmup_steps = int(steps_per_epoch * epochs * warmup_ratio)

    logger.info(
        "Fine-tuning %s on %d triples for %d epoch(s), batch %d, lr %g, device %s",
        base_model,
        len(examples),
        epochs,
        batch_size,
        learning_rate,
        device,
    )

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    model.old_fit(
        train_objectives=[(loader, loss)],
        epochs=epochs,
        warmup_steps=warmup_steps,
        optimizer_params={"lr": learning_rate},
        show_progress_bar=False,
        use_amp=device == "cuda",  # halves the memory on a 4 GB card
    )
    model.save(str(output_dir))
    logger.info("Fine-tuned encoder saved to %s", output_dir)
    return output_dir


def positives_seen(pairs: list[TrainingPair]) -> set[tuple[str, str]]:
    """The (achievement, course) pairs the fine-tune was actually pulled toward.

    Used by the training script to assert that no held-out query contributed one,
    which is the check that the split held.
    """
    return {(pair.achievement_id, pair.positive_code) for pair in pairs}


def label_subset(labels: LabelSet, descriptors: DescriptorSet) -> list[MappingLabel]:
    """Raw label records for these achievements, for writing a split back out."""
    wanted = set(descriptors.ids)
    return [item for item in labels.labels if item.achievement_id in wanted]


__all__ = [
    "TrainingPair",
    "build_pairs",
    "finetune",
    "label_subset",
    "labels_for",
    "mine_hard_negatives",
    "positives_seen",
    "split_by_achievement",
]
