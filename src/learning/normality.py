"""What accepted documents from one issuer look like, and how a new one differs.

One-class by necessity. Nobody hands this system a confirmed forgery, so there is
no negative class and there never will be: what can be learned is the shape of the
documents a committee accepted, and what can be reported is the distance from it,
broken down into the measurements that account for it.

The statistic is a median and a median absolute deviation per measurement, not a
mean and a standard deviation. With thirty samples one unusual certificate moves a
mean and inflates a standard deviation enough to hide itself, and the corpus is
guaranteed to contain unusual ones - a rescan, a reissued template, a page
photographed off a screen. A median does not move.

Three refusals are built in, and each is a place this could have overclaimed:

* **Below ``MIN_SAMPLES_FOR_NORMALITY`` it reports nothing.** A distance from four
  documents is a distance from four documents.
* **A measurement with no spread is skipped.** When every accepted certificate has
  the same value the deviation is zero, and dividing by it turns a one-bit
  difference into an unbounded score.
* **The output is a list of named differences, never a verdict and never a bare
  number presented as suspicion.** "The upper-middle of the page carries more ink
  than on the 31 accepted Oracle certificates" is a sentence a reviewer can act
  on. "Anomaly score 4.7" is one they can only defer to (design rules §2, rule 2).

The base-rate argument applies here in full and is the reason for the wording. If
one nomination in a hundred carries a document worth questioning, a measure that
flags one in five is wrong four times for every time it is right - so what it
produces has to be something a reviewer can check in ten seconds against the page,
not a score they are invited to believe.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from src.learning.features import INK_GRID, DocumentProfile
from src.learning.store import MIN_SAMPLES_FOR_NORMALITY

logger = logging.getLogger(__name__)

# How far from the median, in robust deviations, before a measurement is worth a
# sentence. 3.5 is the conventional cut for the modified z-score and is kept
# rather than tuned, because there is no labelled set to tune it against - and a
# threshold fitted to no data is a threshold chosen to look good.
DEVIATION_THRESHOLD = 3.5

# The constant that puts a median absolute deviation on the same scale as a
# standard deviation for normally distributed data.
MAD_TO_SIGMA = 0.6745

# At most this many differences are reported. A reviewer reads three sentences
# about a page; they do not read forty.
MAX_OBSERVATIONS = 3

_VERTICAL = ("the top", "the upper", "the middle", "the lower", "the bottom")
_HORIZONTAL = ("left", "centre-left", "centre", "centre-right", "right")


def describe_cell(row: int, column: int) -> str:
    """Turn a grid index into somewhere a person can look on the page."""
    band = _VERTICAL[min(row * len(_VERTICAL) // INK_GRID, len(_VERTICAL) - 1)]
    side = _HORIZONTAL[min(column * len(_HORIZONTAL) // INK_GRID, len(_HORIZONTAL) - 1)]
    return f"{band} {side} of the page"


# What each non-grid measurement is called in a sentence.
PLAIN_NAMES: dict[str, str] = {
    "aspect": "the page's proportions",
    "ink_share": "how much of the page carries ink",
    "paper_tone": "the paper tone",
    "ink_contrast": "the contrast between ink and paper",
    "margin_top": "the top margin",
    "margin_bottom": "the bottom margin",
    "margin_left": "the left margin",
    "margin_right": "the right margin",
    "centroid_y": "where the ink sits vertically",
    "centroid_x": "where the ink sits horizontally",
    "edge_share": "how much of the page is a hard edge",
    "sharpness": "how sharp the page is",
    "gradient_mean": "how gradual the page's tones are",
    "producer_bucket": "the software that produced the file",
}


def plain_name(name: str) -> str:
    """A measurement's name as a sentence uses it.

    ``ink_share`` also begins with ``ink_`` and is not a grid cell, so the shape is
    checked rather than the prefix.
    """
    parts = name.split("_")
    if len(parts) == 3 and parts[0] == "ink" and parts[1].isdigit() and parts[2].isdigit():
        return f"the ink in {describe_cell(int(parts[1]), int(parts[2]))}"
    return PLAIN_NAMES.get(name, name.replace("_", " "))


@dataclass(frozen=True)
class Observation:
    """One measurement that differs, and by how much."""

    name: str
    plain: str
    observed: float
    typical: float
    deviations: float

    @property
    def direction(self) -> str:
        """Which way it differs, in the words the measurement wants."""
        return "more than" if self.observed > self.typical else "less than"

    def describe(self, sample_count: int) -> str:
        """One sentence, with what it was compared against in it.

        The sample count is not decoration. A difference from 31 documents and a
        difference from 300 are different findings, and a reviewer who is not told
        which one they are looking at cannot weigh it.
        """
        return (
            f"{self.plain.capitalize()} is {self.direction} on the "
            f"{sample_count} accepted documents from this issuer "
            f"({self.observed:.3f} against a typical {self.typical:.3f})."
        )


@dataclass(frozen=True)
class IssuerModel:
    """The accepted shape of one issuer's documents."""

    issuer: str
    sample_count: int
    names: tuple[str, ...] = ()
    medians: tuple[float, ...] = ()
    deviations: tuple[float, ...] = ()

    @property
    def is_usable(self) -> bool:
        """True when there are enough accepted documents to compare against."""
        return self.sample_count >= MIN_SAMPLES_FOR_NORMALITY and bool(self.names)


@dataclass(frozen=True)
class NormalityReport:
    """How one document sits against its issuer's accepted shape."""

    issuer: str
    sample_count: int
    observations: tuple[Observation, ...] = ()
    # Why nothing was reported, when nothing was. Always set in that case, because
    # "no differences found" and "not enough documents to look" are opposite
    # statements and an interface must never render them the same.
    unavailable_reason: str = ""

    @property
    def was_compared(self) -> bool:
        """True when a comparison actually happened."""
        return not self.unavailable_reason

    @property
    def has_observations(self) -> bool:
        """True when something differed enough to be worth a sentence."""
        return bool(self.observations)

    def headline(self) -> str:
        """What to show above the list."""
        if self.unavailable_reason:
            return self.unavailable_reason
        if not self.observations:
            return (
                f"This page measures like the {self.sample_count} accepted documents "
                f"from {self.issuer}."
            )
        return (
            f"This page differs from the {self.sample_count} accepted documents from "
            f"{self.issuer} in the ways below. Differences are not findings - "
            "issuers reissue templates, and a photograph of a page is not a "
            "download of it. Look at the page."
        )

    def lines(self) -> tuple[str, ...]:
        """The differences, as sentences."""
        return tuple(item.describe(self.sample_count) for item in self.observations)


def fit(issuer: str, vectors: list[tuple[float, ...]], names: tuple[str, ...]) -> IssuerModel:
    """Learn one issuer's accepted shape from its accepted documents."""
    usable = [vector for vector in vectors if len(vector) == len(names)]
    if len(usable) < MIN_SAMPLES_FOR_NORMALITY or not names:
        return IssuerModel(issuer=issuer, sample_count=len(usable))

    import numpy

    matrix = numpy.asarray(usable, dtype=float)
    medians = numpy.median(matrix, axis=0)
    # Median absolute deviation, scaled so it reads like a standard deviation.
    absolute = numpy.median(numpy.abs(matrix - medians), axis=0) / MAD_TO_SIGMA
    return IssuerModel(
        issuer=issuer,
        sample_count=len(usable),
        names=names,
        medians=tuple(float(value) for value in medians),
        deviations=tuple(float(value) for value in absolute),
    )


def compare(profile: DocumentProfile, model: IssuerModel) -> NormalityReport:
    """Measure one document against its issuer's accepted shape.

    Returns a report that says it could not compare, rather than an empty one, in
    every case where it could not: too few documents, an unmeasurable page, a
    vector measured under a different feature version.
    """
    if not model.is_usable:
        return NormalityReport(
            issuer=model.issuer,
            sample_count=model.sample_count,
            unavailable_reason=(
                f"Only {model.sample_count} accepted documents from this issuer are on "
                f"record. Comparison starts at {MIN_SAMPLES_FOR_NORMALITY}, because a "
                "difference from a handful of pages is not a difference from a template."
            ),
        )

    if not profile.is_usable:
        return NormalityReport(
            issuer=model.issuer,
            sample_count=model.sample_count,
            unavailable_reason=(
                profile.note or "This page could not be measured, so it was not compared."
            ),
        )

    if profile.names != model.names:
        return NormalityReport(
            issuer=model.issuer,
            sample_count=model.sample_count,
            unavailable_reason=(
                "This page was measured under a different version of the measurements "
                "than the documents on record, so the two are not comparable."
            ),
        )

    found: list[Observation] = []
    for name, observed, median, deviation in zip(
        model.names, profile.vector, model.medians, model.deviations, strict=True
    ):
        # A measurement every accepted document agrees on has no scale to divide
        # by. Skipped rather than treated as infinitely surprising.
        if deviation <= 1e-9:
            continue
        score = abs(observed - median) / deviation
        if score >= DEVIATION_THRESHOLD:
            found.append(
                Observation(
                    name=name,
                    plain=plain_name(name),
                    observed=observed,
                    typical=median,
                    deviations=score,
                )
            )

    found.sort(key=lambda item: item.deviations, reverse=True)
    return NormalityReport(
        issuer=model.issuer,
        sample_count=model.sample_count,
        observations=tuple(found[:MAX_OBSERVATIONS]),
    )
