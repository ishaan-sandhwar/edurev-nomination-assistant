"""Saving a trained model together with the facts that make it usable.

A `.joblib` file on its own is an unlabelled artefact: nobody downstream can tell
what it was trained on, what its classes mean, what it scored, or whether the
number beside it was measured on real data. Every checkpoint written here has a
sidecar `<name>.card.json` holding exactly that, and `save_checkpoint` will not
write one without it.

The model card is not decoration. Two of this project's hard rules (design rules
§2, rules 2 and 7) are about what a model output may be read as, and a card that
states the intended use and the known limits is where those rules become legible
to whoever picks the artefact up next. `render_model_card` produces the Markdown
version that goes in `docs/`.

Loading is the same discipline in reverse: `load_checkpoint` re-hashes the file
and refuses a checkpoint whose contents do not match its card, because a model
silently swapped under a card that describes a different one is worse than a
missing file - it fails as a wrong answer rather than as an error.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.mlops.tracking import DataProvenance, file_digest, git_state, library_versions

logger = logging.getLogger(__name__)


class CheckpointError(RuntimeError):
    """A checkpoint could not be written, read, or verified."""


@dataclass
class CheckpointMetadata:
    """The card that travels with a checkpoint.

    `intended_use` and `limits` are required arguments rather than optional
    niceties. A model whose author could not say what it is for, in one sentence,
    is a model nobody should deploy behind a student's nomination.
    """

    name: str
    task: str
    intended_use: str
    limits: str
    training_data: str
    data_provenance: DataProvenance
    metrics: dict[str, float] = field(default_factory=dict)
    baselines: dict[str, dict[str, float]] = field(default_factory=dict)
    classes: tuple[str, ...] = ()
    config: dict[str, Any] = field(default_factory=dict)
    seed: int = 0

    # Filled in at save time
    created_at: str = ""
    git_sha: str = ""
    git_dirty: bool = False
    digest: str = ""
    libraries: dict[str, str] = field(default_factory=dict)
    run_id: str = ""

    @property
    def is_reportable(self) -> bool:
        """Whether the metrics on this card may be quoted as a result."""
        return self.data_provenance.is_real

    def to_dict(self) -> dict[str, Any]:
        """A JSON-serialisable view."""
        body = asdict(self)
        body["data_provenance"] = self.data_provenance.value
        body["classes"] = list(self.classes)
        body["reportable"] = self.is_reportable
        return body

    @classmethod
    def from_dict(cls, body: dict[str, Any]) -> CheckpointMetadata:
        """Rebuild a card from its JSON form."""
        body = dict(body)
        body.pop("reportable", None)
        body["data_provenance"] = DataProvenance(body["data_provenance"])
        body["classes"] = tuple(body.get("classes", ()))
        known = {item for item in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in body.items() if key in known})


@dataclass(frozen=True)
class Checkpoint:
    """A loaded model and the card that describes it."""

    model: Any
    metadata: CheckpointMetadata
    path: Path


def card_path(path: str | Path) -> Path:
    """Where the card for a checkpoint lives."""
    path = Path(path)
    return path.with_suffix(path.suffix + ".card.json") if path.suffix else path / "card.json"


def save_checkpoint(
    model: Any,
    path: str | Path,
    metadata: CheckpointMetadata,
    run_id: str = "",
) -> Path:
    """Write a model and its card. Returns the path written.

    The model is written first and hashed afterwards, so the digest on the card is
    of the bytes that actually landed rather than of what was meant to land.
    """
    try:
        import joblib
    except ImportError as error:  # pragma: no cover - arrives with scikit-learn
        raise CheckpointError(
            "joblib is required to save a checkpoint; it installs with scikit-learn."
        ) from error

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, path)

    sha, dirty = git_state()
    metadata.created_at = datetime.now(UTC).isoformat(timespec="seconds")
    metadata.git_sha = sha
    metadata.git_dirty = dirty
    metadata.digest = file_digest(path)
    metadata.libraries = library_versions()
    metadata.run_id = run_id

    card_path(path).write_text(json.dumps(metadata.to_dict(), indent=2), encoding="utf-8")
    logger.info("Checkpoint %s written (%s)", path.name, metadata.digest)
    return path


def load_checkpoint(path: str | Path, verify: bool = True) -> Checkpoint:
    """Load a model and its card, refusing a mismatch.

    `verify=False` exists for the one legitimate case - inspecting a checkpoint
    whose card is known to be stale - and is never the default.
    """
    try:
        import joblib
    except ImportError as error:  # pragma: no cover - arrives with scikit-learn
        raise CheckpointError("joblib is required to load a checkpoint.") from error

    path = Path(path)
    if not path.exists():
        raise CheckpointError(
            f"No checkpoint at {path}. Train one with: python scripts/train_doctype.py"
        )

    sidecar = card_path(path)
    if not sidecar.exists():
        raise CheckpointError(
            f"{path.name} has no model card at {sidecar.name}. A checkpoint without a "
            f"card cannot say what it was trained on, so it is not loaded."
        )

    metadata = CheckpointMetadata.from_dict(json.loads(sidecar.read_text(encoding="utf-8")))

    if verify:
        actual = file_digest(path)
        if actual != metadata.digest:
            raise CheckpointError(
                f"{path.name} does not match its card: the file hashes to {actual}, the "
                f"card records {metadata.digest}. Retrain rather than trusting either."
            )

    return Checkpoint(model=joblib.load(path), metadata=metadata, path=path)


def render_model_card(metadata: CheckpointMetadata) -> str:
    """The Markdown model card, for `docs/` and for the report appendix."""
    lines = [
        f"# Model card - {metadata.name}",
        "",
        f"**Task.** {metadata.task}",
        "",
        f"**Intended use.** {metadata.intended_use}",
        "",
        f"**Limits.** {metadata.limits}",
        "",
        "## Training data",
        "",
        f"{metadata.training_data}",
        "",
        f"Provenance: `{metadata.data_provenance.value}`. "
        + (
            "Metrics below are reportable."
            if metadata.is_reportable
            else "**Metrics below are not reportable** - they describe generated data, "
            "not the scheme (docs/data_gaps.md)."
        ),
        "",
    ]

    if metadata.classes:
        lines += ["## Classes", "", ", ".join(f"`{item}`" for item in metadata.classes), ""]

    if metadata.metrics:
        lines += ["## Metrics", "", "| metric | value |", "|---|---|"]
        lines += [f"| {key} | {value:.4f} |" for key, value in metadata.metrics.items()]
        lines.append("")

    if metadata.baselines:
        lines += ["## Baselines", "", "| baseline | " ]
        metric_names = sorted({key for scores in metadata.baselines.values() for key in scores})
        lines[-1] = "| baseline | " + " | ".join(metric_names) + " |"
        lines.append("|---" * (len(metric_names) + 1) + "|")
        for label, scores in metadata.baselines.items():
            cells = " | ".join(f"{scores.get(name, float('nan')):.4f}" for name in metric_names)
            lines.append(f"| {label} | {cells} |")
        lines.append("")

    lines += [
        "## Provenance",
        "",
        f"- Created: {metadata.created_at}",
        f"- Code: `{metadata.git_sha}`" + (" (working tree dirty)" if metadata.git_dirty else ""),
        f"- Seed: {metadata.seed}",
        f"- Digest: `{metadata.digest}`",
        f"- Run: `{metadata.run_id or 'not recorded'}`",
        "",
        "## Libraries",
        "",
        "".join(f"- {name} {version}\n" for name, version in sorted(metadata.libraries.items())),
    ]
    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "Checkpoint",
    "CheckpointError",
    "CheckpointMetadata",
    "card_path",
    "load_checkpoint",
    "render_model_card",
    "save_checkpoint",
]
