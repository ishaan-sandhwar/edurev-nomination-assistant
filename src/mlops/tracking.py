"""What a training or evaluation run was, written down while it happens.

A metric is only a result if somebody can get it again. This module records the
five things that decide whether they can: the code (git SHA and whether the tree
was dirty), the settings (the config dataclass, serialised), the machine (device,
library versions), the seed, and the provenance of the data.

The last one is the reason this module exists at all rather than a print
statement. Stage C already refuses to report numbers computed on synthetic
courses (`CorpusCoverage.is_metric_grade`), and Stage A1's classifier is trained
on generated pages for the same reason the corpus is synthetic - the institutional
data has not arrived (docs/data_gaps.md §3). A run carries its
:class:`DataProvenance` and `RunRecord.is_reportable` is false whenever any input
was generated. The rendered table says so on its own line, so a figure cannot be
lifted out of `outputs/runs/` into a report without its caveat coming too.

That gate is deliberately annoying. It is the same discipline as design rules §13
("every model claim needs a baseline comparison"), applied to the data instead of
to the method: a number measured on data we invented describes the data we
invented.

Nothing here writes to an external service. Runs are JSON files under
`outputs/runs/` plus one CSV index, which is enough to plot a history and cheap
enough that no run is skipped to save time. No API key, no account, and nothing
about a nomination leaves the machine (design rules §5).
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import platform
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from config import RUNS_DIR, ensure_output_dirs, preferred_device

logger = logging.getLogger(__name__)

# The columns of outputs/runs/index.csv. Fixed and ordered, so appending to an
# existing index never shifts a column under a reader that already has it open.
INDEX_COLUMNS = (
    "run_id",
    "name",
    "started_at",
    "duration_seconds",
    "git_sha",
    "git_dirty",
    "seed",
    "device",
    "data_provenance",
    "reportable",
    "headline_metric",
    "headline_value",
)

INDEX_PATH = RUNS_DIR / "index.csv"


class DataProvenance(str, Enum):
    """Where the data a run measured on came from.

    Mirrors `CourseProvenance` and `LabelProvenance` rather than inventing a third
    vocabulary, because a reader who has understood one should not have to learn
    another.
    """

    GENERATED = "generated"        # produced by this repository's own generators
    SYNTHETIC_FIXTURE = "synthetic_fixture"  # hand-written test fixtures
    AUTHOR_DOCUMENTS = "author_documents"    # the author's own real certificates
    INSTITUTIONAL = "institutional"          # supplied by the Division
    MIXED = "mixed"                          # more than one of the above

    @property
    def is_real(self) -> bool:
        """True when the data describes the world rather than our own assumptions."""
        return self in (DataProvenance.AUTHOR_DOCUMENTS, DataProvenance.INSTITUTIONAL)


def git_state() -> tuple[str, bool]:
    """The current commit and whether the working tree is dirty.

    A dirty tree is recorded rather than refused. Refusing would push people to
    commit noise mid-experiment; recording means a reader knows the SHA alone will
    not reproduce the row. Returns ("unknown", True) outside a repository, which is
    the honest answer and never blocks a run.
    """
    def _git(*args: str) -> str | None:
        try:
            result = subprocess.run(
                ["git", *args],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            logger.debug("git %s failed: %s", " ".join(args), error)
            return None
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    sha = _git("rev-parse", "--short", "HEAD")
    if sha is None:
        # A repository with no commits yet is the normal state early on, not an
        # error worth interrupting a run for.
        return "unknown", True

    status = _git("status", "--porcelain")
    return sha, bool(status)


def library_versions() -> dict[str, str]:
    """Versions of the libraries whose behaviour can move a metric.

    Only libraries that can change a number are listed. Recording every installed
    package would bury the three that matter under two hundred that do not.
    """
    wanted = ("numpy", "scikit-learn", "torch", "sentence_transformers", "transformers")
    found: dict[str, str] = {"python": platform.python_version()}
    for name in wanted:
        try:
            module = __import__(name)
        except ImportError:
            continue
        found[name] = getattr(module, "__version__", "unknown")
    return found


def _serialisable(value: Any) -> Any:
    """Turn a config object into something json can write.

    Dataclasses, Paths, Enums and tuples all appear in the config objects and none
    of them survives `json.dump` untouched.
    """
    if is_dataclass(value) and not isinstance(value, type):
        return {key: _serialisable(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): _serialisable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialisable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    return value


@dataclass
class RunRecord:
    """One training or evaluation run, and everything needed to repeat it."""

    name: str
    seed: int
    data_provenance: DataProvenance
    config: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    baselines: dict[str, dict[str, float]] = field(default_factory=dict)
    artefacts: dict[str, str] = field(default_factory=dict)  # label -> sha256
    notes: str = ""

    # Filled in by record_run
    run_id: str = ""
    started_at: str = ""
    duration_seconds: float = 0.0
    git_sha: str = ""
    git_dirty: bool = False
    device: str = ""
    libraries: dict[str, str] = field(default_factory=dict)

    @property
    def is_reportable(self) -> bool:
        """Whether these numbers may be quoted as a result.

        False on generated or fixture data. The run still happens, still writes,
        and is still useful - it proves the pipeline works - but it describes the
        generator rather than the world.
        """
        return self.data_provenance.is_real

    @property
    def caveat(self) -> str:
        """One line saying why a figure is or is not reportable."""
        if self.is_reportable:
            return f"Measured on {self.data_provenance.value} data. Reportable."
        return (
            f"Measured on {self.data_provenance.value} data, so these figures describe "
            f"the generator, not the scheme. Not reportable until real data lands "
            f"(docs/data_gaps.md)."
        )

    def headline(self) -> tuple[str, float]:
        """The first metric, for the CSV index. ('', 0.0) when there are none."""
        for key, value in self.metrics.items():
            return key, value
        return "", 0.0

    def to_dict(self) -> dict[str, Any]:
        """The JSON body written to outputs/runs/."""
        body = _serialisable(asdict(self))
        body["reportable"] = self.is_reportable
        body["caveat"] = self.caveat
        return body

    def render(self) -> str:
        """A short human-readable summary, for the console and the report."""
        lines = [
            f"run {self.run_id}  ({self.name})",
            f"  code       {self.git_sha}{' +dirty' if self.git_dirty else ''}",
            f"  seed       {self.seed}   device {self.device}",
            f"  data       {self.data_provenance.value}",
            f"  duration   {self.duration_seconds:.1f}s",
        ]
        if self.metrics:
            lines.append("  metrics")
            width = max(len(key) for key in self.metrics)
            for key, value in self.metrics.items():
                lines.append(f"    {key:<{width}}  {value:.4f}")
        for label, scores in self.baselines.items():
            rendered = "  ".join(f"{key}={value:.4f}" for key, value in scores.items())
            lines.append(f"  baseline {label}: {rendered}")
        lines.append(f"  {self.caveat}")
        return "\n".join(lines)


def _write_index_row(record: RunRecord) -> None:
    """Append one row to the CSV index, writing the header if the file is new."""
    metric_name, metric_value = record.headline()
    row = {
        "run_id": record.run_id,
        "name": record.name,
        "started_at": record.started_at,
        "duration_seconds": f"{record.duration_seconds:.2f}",
        "git_sha": record.git_sha,
        "git_dirty": str(record.git_dirty).lower(),
        "seed": record.seed,
        "device": record.device,
        "data_provenance": record.data_provenance.value,
        "reportable": str(record.is_reportable).lower(),
        "headline_metric": metric_name,
        "headline_value": f"{metric_value:.4f}" if metric_name else "",
    }
    is_new = not INDEX_PATH.exists()
    with INDEX_PATH.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(INDEX_COLUMNS))
        if is_new:
            writer.writeheader()
        writer.writerow(row)


def file_digest(path: str | Path) -> str:
    """SHA-256 of a file, or of a directory's contents, as a short hex string.

    A checkpoint is identified by what it contains rather than by when it was
    written, so a rerun that produces an identical model is visibly identical.
    Directories are hashed over their sorted relative paths and contents, which is
    what a sentence-transformers checkpoint needs.
    """
    path = Path(path)
    digest = hashlib.sha256()
    if path.is_dir():
        for item in sorted(path.rglob("*")):
            if item.is_file():
                digest.update(str(item.relative_to(path)).replace("\\", "/").encode())
                digest.update(item.read_bytes())
    else:
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


@contextmanager
def record_run(
    name: str,
    seed: int,
    data_provenance: DataProvenance,
    config: Any = None,
    notes: str = "",
) -> Iterator[RunRecord]:
    """Record a run, writing it to disk whether or not the body succeeds.

    A failed run is written too, with whatever metrics it managed and the
    exception in its notes. Discarding failures is how a project ends up
    remembering only the attempts that worked, which is the opposite of what
    `experiments.md` is for.
    """
    ensure_output_dirs()
    started = datetime.now(UTC)
    clock = time.perf_counter()
    sha, dirty = git_state()

    record = RunRecord(
        name=name,
        seed=seed,
        data_provenance=data_provenance,
        config=_serialisable(config) if config is not None else {},
        notes=notes,
        run_id=f"{started.strftime('%Y%m%dT%H%M%S')}_{name}",
        started_at=started.isoformat(timespec="seconds"),
        git_sha=sha,
        git_dirty=dirty,
        device=preferred_device(),
        libraries=library_versions(),
    )

    try:
        yield record
    except Exception as error:  # noqa: BLE001 - recorded, then re-raised unchanged
        record.notes = f"{record.notes}\nFAILED: {type(error).__name__}: {error}".strip()
        raise
    finally:
        record.duration_seconds = time.perf_counter() - clock
        path = RUNS_DIR / f"{record.run_id}.json"
        path.write_text(json.dumps(record.to_dict(), indent=2), encoding="utf-8")
        _write_index_row(record)
        logger.info("Run written to %s", path)


def load_runs(limit: int | None = None) -> list[dict[str, Any]]:
    """Every run record on disk, newest first. For the history table in the report."""
    if not RUNS_DIR.exists():
        return []
    paths = sorted(RUNS_DIR.glob("*.json"), reverse=True)
    if limit is not None:
        paths = paths[:limit]
    records = []
    for path in paths:
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as error:
            logger.warning("Skipping unreadable run record %s: %s", path.name, error)
    return records


__all__ = [
    "INDEX_COLUMNS",
    "INDEX_PATH",
    "DataProvenance",
    "RunRecord",
    "file_digest",
    "git_state",
    "library_versions",
    "load_runs",
    "record_run",
]
