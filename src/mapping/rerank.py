"""Second-stage reranking: read the query and the course together, not apart.

design rules §3 specifies Stage C as "bi-encoder retrieval, then cross-encoder
reranking". The bi-encoder is what makes retrieval possible at all - it embeds
every course once and compares vectors, so ranking 60 courses costs one query
encode. The price of that speed is that the query and the course never meet: each
is compressed to a vector before either has seen the other, so a distinction that
only matters in context cannot survive the compression.

A cross-encoder pays the opposite price. It reads `[query] [SEP] [course]` as one
sequence and scores the pair jointly, which is far more accurate and far too slow
to run over a whole catalogue - it would be 60 forward passes per query here, and
thousands against a real one. So it runs over the top handful the bi-encoder
already found, which is the standard two-stage arrangement and the only one that
is both affordable and worth having.

**What reranking can and cannot change.** It reorders the top `depth` candidates
and nothing else. Precision@1, MRR and nDCG can improve; Recall@k for any k at or
above `depth` is *arithmetically unchanged*, because the same set is being
reordered. A report showing a reranker "improving" deep recall is measuring a bug.
`evaluate_retrievers` scores this the same way it scores everything else, so the
flat recall column is visible rather than explained away.

**It is off by default, and the reason is measured.** On the stand-in data this
reranker overfits comprehensively: trained on 720 pairs drawn from 90 queries it
separates positives from hard negatives by +0.66 on the queries it trained on and
by **-0.04** on held-out ones - not merely weak transfer but very slightly
inverted. Held-out P@1 falls from the bi-encoder's 0.600 to 0.200. design rules §3
says that a stage which does not beat the simpler method is a negative result to
report and the simpler method is what to recommend, so `--rerank` is opt-in and
the bi-encoder alone is what ships. The mechanism is sound and the code is here
for the day there are enough real query-course pairs to train it on; 90 queries is
not that day.

**The base model is the one already on disk.** The reranker is initialised from
the same MiniLM checkpoint the bi-encoder uses, with a fresh single-logit head, so
a laptop that can run Stage C can train this without downloading anything further.
That is a deployment decision, not a modelling claim: a purpose-built reranker
would very likely start higher, and the comparison in the report is against the
bi-encoder it reranks rather than against other rerankers.
"""

from __future__ import annotations

import logging
from pathlib import Path

from src.mapping.corpus import RETRIEVAL_FIELD_ORDER, CourseCorpus
from src.mapping.retrieval import RankedCourse, Retriever

logger = logging.getLogger(__name__)

# How many of the first stage's candidates get read jointly. Ten because the
# fine-tuned bi-encoder's Recall@10 on the stand-in corpus is 1.000: the right
# answer is inside the top ten, so a deeper window costs forward passes to
# reorder courses that are already known not to be it.
DEFAULT_RERANK_DEPTH = 10


class CrossEncoderReranker:
    """A first-stage retriever plus a cross-encoder over its top candidates.

    Implements the same `rank(query, k)` protocol as every other retriever, so it
    drops into `evaluate_retrievers` beside the baselines and is scored by exactly
    the same code. A reranker measured by its own harness is not comparable to the
    thing it reranks.
    """

    def __init__(
        self,
        first_stage: Retriever,
        corpus: CourseCorpus,
        model_path: str | Path | None = None,
        depth: int = DEFAULT_RERANK_DEPTH,
        fields: tuple[str, ...] = RETRIEVAL_FIELD_ORDER,
        device: str | None = None,
        batch_size: int = 32,
        model: object | None = None,
    ) -> None:
        self.first_stage = first_stage
        self.depth = depth
        self.batch_size = batch_size
        self.documents = {
            course.code: course.retrieval_text(fields) for course in corpus
        }
        self.name = f"rerank[{first_stage.name}]"

        # `model` is injectable so the ordering contract - what the window does,
        # what the tail keeps, what recall cannot change - can be tested against a
        # stub scorer instead of a 90 MB checkpoint. The tests then assert the
        # arrangement, which is where the bugs are, rather than the weights.
        if model is not None:
            self.model = model
            return
        if model_path is None:
            raise ValueError("give either a model_path to load or a model to use")

        from sentence_transformers import CrossEncoder

        from config import preferred_device

        self.model = CrossEncoder(str(model_path), device=device or preferred_device())

    def rank(self, query: str, k: int | None = None) -> tuple[RankedCourse, ...]:
        """Retrieve, then reorder the top `depth` by joint score.

        Candidates below the window keep their first-stage order and follow the
        reranked ones. Dropping them instead would silently cap Recall@k at
        `depth` and make this look better than it is on exactly the metric it
        cannot improve.
        """
        wanted = k or len(self.documents)
        candidates = self.first_stage.rank(query, k=max(wanted, self.depth))
        if not candidates:
            return ()

        window = candidates[: self.depth]
        tail = candidates[self.depth :]

        pairs = [(query, self.documents[item.course_code]) for item in window]
        scores = self.model.predict(
            pairs, batch_size=self.batch_size, show_progress_bar=False
        )

        reordered = sorted(
            zip(window, scores, strict=True), key=lambda pair: float(pair[1]), reverse=True
        )

        ranked = [
            RankedCourse(course_code=item.course_code, score=float(score), rank=position)
            for position, (item, score) in enumerate(reordered, start=1)
        ]
        # The tail keeps its first-stage order, renumbered to follow the window.
        ranked += [
            RankedCourse(course_code=item.course_code, score=item.score, rank=position)
            for position, item in enumerate(tail, start=len(ranked) + 1)
        ]
        return tuple(ranked[:wanted])


def train_reranker(
    pairs: list,
    base_model: str,
    output_dir: Path,
    epochs: int = 2,
    batch_size: int = 16,
    learning_rate: float = 2e-5,
    max_sequence_length: int = 256,
    seed: int = 42,
    device: str | None = None,
) -> Path:
    """Fine-tune a cross-encoder on the mined triples. Returns the saved path.

    Each `TrainingPair` becomes two labelled examples - the positive at 1.0 and the
    mined hard negative at 0.0 - because a cross-encoder scores one pair at a time
    and has no in-batch negatives to learn from the way the bi-encoder's
    contrastive loss does.

    The negatives are the same ones the bi-encoder trained against: courses the
    zero-shot retriever actually ranked highly and got wrong. Training the second
    stage on random negatives would teach it to separate pairs the first stage
    already separates, which is the one thing a reranker cannot usefully add.
    """
    if not pairs:
        raise ValueError("no training pairs - mine negatives first")

    import torch
    from sentence_transformers import CrossEncoder, InputExample
    from torch.utils.data import DataLoader

    from config import preferred_device

    torch.manual_seed(seed)
    device = device or preferred_device()

    model = CrossEncoder(
        base_model,
        num_labels=1,
        max_length=max_sequence_length,
        device=device,
    )

    examples = []
    for pair in pairs:
        examples.append(InputExample(texts=[pair.query, pair.positive], label=1.0))
        examples.append(InputExample(texts=[pair.query, pair.negative], label=0.0))

    loader = DataLoader(examples, shuffle=True, batch_size=batch_size, drop_last=True)

    logger.info(
        "Fine-tuning a cross-encoder from %s on %d labelled pairs for %d epoch(s), device %s",
        base_model,
        len(examples),
        epochs,
        device,
    )

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    model.old_fit(
        train_dataloader=loader,
        epochs=epochs,
        warmup_steps=max(1, int(len(loader) * epochs * 0.1)),
        optimizer_params={"lr": learning_rate},
        show_progress_bar=False,
        use_amp=device == "cuda",
    )
    model.save(str(output_dir))
    logger.info("Reranker saved to %s", output_dir)
    return output_dir


__all__ = ["DEFAULT_RERANK_DEPTH", "CrossEncoderReranker", "train_reranker"]
