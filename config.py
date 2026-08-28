"""Every path, seed and hyperparameter the project trains or evaluates with.

Nothing here is a rule about the scheme. The published criteria live in
`docs/criteria.md` and are encoded in `src/eligibility/constants.py`; this file
holds only engineering settings - where files go, what a run is seeded with, and
the hyperparameters an experiment is allowed to vary.

Why a module rather than constants scattered through the training scripts: a
number that appears in two places will eventually disagree with itself, and a
result reported against a hyperparameter nobody can find afterwards is not a
result. `RunRecord` (src/mlops/tracking.py) serialises whichever config dataclass
a run used, so every metric in `experiments.md` can be traced back to the exact
settings that produced it.

design rules §13: boring and inspectable. There is no dynamic configuration here,
no YAML layer, and no environment override for a hyperparameter - an environment
variable that silently changes a learning rate makes a run unreproducible. The
environment is read for *deployment* facts only (device, model name), never for
experiment facts.
"""

from __future__ import annotations

import logging
import os
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent

DATA_DIR = PROJECT_ROOT / "data"
DATA_RAW = DATA_DIR / "raw"                    # original inputs, never modified
DATA_PROCESSED = DATA_DIR / "processed"        # after preprocessing
DATA_EXTERNAL = DATA_DIR / "external"          # third-party sources

OUTPUTS_DIR = PROJECT_ROOT / "outputs"
CHECKPOINTS_DIR = OUTPUTS_DIR / "checkpoints"  # trained model artefacts
RUNS_DIR = OUTPUTS_DIR / "runs"                # one JSON record per experiment
REPORTS_DIR = OUTPUTS_DIR / "reports"          # rendered metric tables
LOGS_DIR = OUTPUTS_DIR / "logs"

DOCS_DIR = PROJECT_ROOT / "docs"

# Where the real catalogue lands when it arrives (docs/data_gaps.md item 2).
# Stage C reads this path first and falls back to the synthetic fixture, so the
# switch from fixture to catalogue is a file drop and not a code change.
COURSE_CATALOGUE_PATH = DATA_PROCESSED / "courses.json"
MAPPING_LABELS_PATH = DATA_PROCESSED / "mapping_labels.jsonl"


def ensure_output_dirs() -> None:
    """Create the output directories. Safe to call repeatedly."""
    for directory in (CHECKPOINTS_DIR, RUNS_DIR, REPORTS_DIR, LOGS_DIR):
        directory.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------
# Reproducibility
# --------------------------------------------------------------------------

SEED = 42


def seed_everything(seed: int = SEED) -> int:
    """Seed every RNG the project can reach, and return the seed used.

    Returned rather than swallowed so a caller can record it: a run record saying
    "seed 42" while the process actually seeded something else is worse than no
    record at all. torch and numpy are seeded only if importable, because Stage B
    runs on the standard library alone and must not acquire a dependency through
    this function.
    """
    random.seed(seed)
    os.environ["PYTHONHASHSEED"] = str(seed)

    try:
        import numpy as np

        np.random.seed(seed)
    except ImportError:  # pragma: no cover - numpy is a declared dependency
        logger.debug("numpy is not installed; skipping its seed.")

    try:
        import torch

        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
    except ImportError:  # pragma: no cover - torch is a declared dependency
        logger.debug("torch is not installed; skipping its seed.")

    return seed


def preferred_device() -> str:
    """Return 'cuda' when a GPU is actually usable, otherwise 'cpu'.

    A deployment fact, not an experiment fact, so it is read from the machine
    rather than from a config field. Recorded in every run record because a
    float16 GPU run and a float32 CPU run of the same code can differ in the third
    decimal place, and a reader comparing two rows deserves to know which is which.
    """
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:  # pragma: no cover - torch is a declared dependency
        return "cpu"


# --------------------------------------------------------------------------
# Hyperparameters
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class DocTypeConfig:
    """Settings for the document-type classifier (Stage A1).

    The classifier decides what each page of a merged evidence packet is. The
    baseline it has to beat is the keyword table in `src/extraction/pipeline.py`,
    which is why the baseline is evaluated in the same command: a model number
    with no baseline beside it does not go in the report (design rules §13).
    """

    # Dataset
    samples_per_class: int = 240
    test_size: float = 0.25
    noise_rates: tuple[float, ...] = (0.0, 0.02, 0.05, 0.10, 0.20)
    train_noise_rate: float = 0.03  # light noise in training, mirroring real OCR

    # TF-IDF + linear model
    word_ngram_range: tuple[int, int] = (1, 2)
    char_ngram_range: tuple[int, int] = (3, 5)
    min_document_frequency: int = 2
    max_features: int = 60_000
    inverse_regularisation: float = 4.0  # sklearn's C
    max_iterations: int = 2_000

    # Embedding + linear head
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_batch_size: int = 64

    # Evaluation
    cross_validation_folds: int = 5
    seed: int = SEED

    @property
    def checkpoint_path(self) -> Path:
        """Where the winning classifier is written.

        Deliberately not named after a method. Which model wins is decided by the
        held-out score in `scripts/train_doctype.py`, and a filename asserting
        "tfidf" would be wrong the first time something else won.
        """
        return CHECKPOINTS_DIR / "doctype_classifier.joblib"


@dataclass(frozen=True)
class RetrievalConfig:
    """Settings for Stage C retrieval and the bi-encoder fine-tune.

    `base_model` is the zero-shot retriever's model and the fine-tune's starting
    point, so the comparison in the report is genuinely the same architecture with
    and without training rather than two different models.
    """

    base_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    k_values: tuple[int, ...] = (1, 3, 5, 10)

    # Cross-encoder reranking (design rules §3, the second stage)
    rerank_depth: int = 10        # candidates read jointly; below Recall@10 = 1.000
    rerank_epochs: int = 8
    rerank_batch_size: int = 16
    # Higher than the bi-encoder's, deliberately. The bi-encoder fine-tunes weights
    # that are already trained for this shape of task; the cross-encoder adds a
    # randomly initialised classification head, which needs a larger step to move
    # at all. At 2e-5 for 2 epochs the head stayed at ~0 logits and scored every
    # pair 0.50 - a reranker that reorders nothing, and which would have been
    # reported as "cross-encoders do not help here" if the scores had not been
    # inspected. Positive-negative separation at these settings is +0.57 against
    # +0.01 at the old ones.
    rerank_learning_rate: float = 1e-4

    # Contrastive fine-tune
    epochs: int = 3
    batch_size: int = 16
    learning_rate: float = 2e-5
    warmup_ratio: float = 0.1
    hard_negatives_per_positive: int = 4
    max_sequence_length: int = 256
    seed: int = SEED

    @property
    def checkpoint_path(self) -> Path:
        """Where the fine-tuned bi-encoder is written."""
        return CHECKPOINTS_DIR / "retriever_finetuned"

    @property
    def reranker_path(self) -> Path:
        """Where the fine-tuned cross-encoder is written."""
        return CHECKPOINTS_DIR / "reranker_finetuned"


@dataclass(frozen=True)
class ProjectConfig:
    """Everything at once, for a run record that wants the whole picture."""

    doctype: DocTypeConfig = field(default_factory=DocTypeConfig)
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)
    seed: int = SEED

    def to_dict(self) -> dict[str, Any]:
        """A JSON-serialisable view, for the run record."""
        return asdict(self)


__all__ = [
    "CHECKPOINTS_DIR",
    "COURSE_CATALOGUE_PATH",
    "DATA_EXTERNAL",
    "DATA_PROCESSED",
    "DATA_RAW",
    "DOCS_DIR",
    "DocTypeConfig",
    "LOGS_DIR",
    "MAPPING_LABELS_PATH",
    "OUTPUTS_DIR",
    "PROJECT_ROOT",
    "ProjectConfig",
    "REPORTS_DIR",
    "RUNS_DIR",
    "RetrievalConfig",
    "SEED",
    "ensure_output_dirs",
    "preferred_device",
    "seed_everything",
]
