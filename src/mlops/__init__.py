"""Experiment tracking, checkpoint registry and model cards.

The operational half of the machine-learning work: what was trained, on what, with
which settings, and whether the number it produced is allowed to be reported.
"""

from src.mlops.registry import (
    Checkpoint,
    CheckpointMetadata,
    load_checkpoint,
    render_model_card,
    save_checkpoint,
)
from src.mlops.tracking import DataProvenance, RunRecord, git_state, record_run

__all__ = [
    "Checkpoint",
    "CheckpointMetadata",
    "DataProvenance",
    "RunRecord",
    "git_state",
    "load_checkpoint",
    "record_run",
    "render_model_card",
    "save_checkpoint",
]
