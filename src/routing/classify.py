"""What subject domain a claim is about, read from what its documents say.

Two readings, combined:

* **Keywords** (``domains.py``): the phrases that point at a domain, counted once
  each, a phrase of several words weighing more than a single word and a word that
  means many things ("management", "sensor") weighing less. This is the part a
  routing reason can quote: "matched: machine learning, tensorflow".
* **Meaning**, when a sentence encoder is loaded - the same one course mapping uses
  (``src/mapping/retrieval.py``). The document's text is compared with each
  domain's description, which catches a patent about "a controller that waters a
  field when the soil is dry" that names no keyword of the IoT domain.

Without an encoder - the test suite, a machine with no model downloaded - the
keywords decide alone, and routing still works.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from src.routing.domains import DOMAINS, Domain

logger = logging.getLogger(__name__)

# Words that point at a domain but also mean other things.
GENERIC = frozenset(
    {
        "management",
        "business",
        "finance",
        "automation",
        "programming",
        "analog",
        "sensor",
        "sensors",
        "robot",
        "statistics",
        "python",
        "java",
        "marketing",
        "startup",
        "embedded",
        "android",
        "ios",
        "html",
        "css",
        "sql",
    }
)
# The least a domain must score to be called what a claim is about.
CONFIDENT = 1.0
# How much meaning adds: cosine similarity above the floor, scaled.
MEANING_FLOOR = 0.25
MEANING_WEIGHT = 4.0
# When no keyword is decisive, meaning alone decides - but only when one domain is
# clearly nearest: at least this similar, and this far ahead of the next. Measured
# with all-MiniLM-L6-v2 on patent-style sentences naming no keyword ("a device that
# waters crops when the ground is dry": IoT 0.23, the next 0.18).
MEANING_ALONE = 0.22
MEANING_LEAD = 0.04

Encoder = Callable[[Sequence[str]], Sequence[Sequence[float]]]

_encoder: Encoder | None = None
_domain_vectors: list[Sequence[float]] | None = None
_lock = threading.Lock()


@dataclass(frozen=True)
class DomainScore:
    """How strongly a text points at one domain, and why."""

    key: str
    label: str
    score: float
    matched: tuple[str, ...]
    meaning: float = 0.0

    def to_json(self) -> dict[str, object]:
        """For the routing record a reviewer reads."""
        return {
            "key": self.key,
            "label": self.label,
            "score": round(float(self.score), 3),
            "matched": list(self.matched),
            "meaning": round(float(self.meaning), 3),
        }


def use_encoder(encoder: Encoder | None) -> None:
    """Give the classifier a sentence encoder (normalised vectors), or take it away."""
    global _encoder, _domain_vectors
    with _lock:
        _encoder = encoder
        _domain_vectors = None


def _weight(keyword: str) -> float:
    """What one matched keyword counts for."""
    if keyword.lower() in GENERIC:
        return 0.5
    return 2.0 if any(char in keyword for char in " ./+-") else 1.0


def keyword_score(domain: Domain, text: str) -> tuple[float, tuple[str, ...]]:
    """The keyword half: each distinct phrase once, weighted."""
    found = sorted({match.group(0).lower() for match in domain.pattern.finditer(text)})
    return sum(_weight(word) for word in found), tuple(found)


def _meanings(text: str) -> list[float]:
    """Cosine similarity of ``text`` with each domain's description, or zeros."""
    global _domain_vectors
    with _lock:
        encoder = _encoder
    if encoder is None or not text.strip():
        return [0.0] * len(DOMAINS)
    try:
        if _domain_vectors is None:
            vectors = encoder([f"{domain.label}: {domain.description}" for domain in DOMAINS])
            with _lock:
                _domain_vectors = [[float(value) for value in vector] for vector in vectors]
        query = [float(value) for value in encoder([text[:4000]])[0]]
        # Plain floats, not numpy scalars: the scores end up in the routing record,
        # which is JSON, and json cannot write a numpy float32.
        return [
            float(sum(a * float(b) for a, b in zip(query, vector, strict=False)))
            for vector in _domain_vectors
        ]
    except Exception as error:  # noqa: BLE001 - meaning is a bonus; keywords still decide
        logger.warning("Domain meaning could not be computed: %s", error)
        return [0.0] * len(DOMAINS)


def classify(text: str) -> list[DomainScore]:
    """Every domain the text points at, strongest first. Empty when it points at none."""
    if not text or not text.strip():
        return []
    meanings = _meanings(text)
    scores: list[DomainScore] = []
    for domain, meaning in zip(DOMAINS, meanings, strict=True):
        keywords, matched = keyword_score(domain, text)
        score = keywords + MEANING_WEIGHT * max(0.0, meaning - MEANING_FLOOR)
        if score > 0 or meaning > 0:
            scores.append(DomainScore(domain.key, domain.label, score, matched, meaning))
    return sorted(scores, key=lambda item: (-item.score, -item.meaning, item.key))


def confident(scores: list[DomainScore]) -> list[DomainScore]:
    """The domains strong enough to route on.

    Keywords first. When none is decisive, the domain nearest in meaning, if it is
    clearly nearest (``MEANING_ALONE``, ``MEANING_LEAD``) - so a patent that names
    no keyword of its field still reaches someone who covers it.
    """
    strong = [item for item in scores if item.score >= CONFIDENT]
    if strong:
        return strong
    by_meaning = sorted(scores, key=lambda item: -item.meaning)
    if not by_meaning or by_meaning[0].meaning < MEANING_ALONE:
        return []
    if len(by_meaning) > 1 and by_meaning[0].meaning - by_meaning[1].meaning < MEANING_LEAD:
        return []
    return [by_meaning[0]]


__all__ = ["CONFIDENT", "DomainScore", "classify", "confident", "keyword_score", "use_encoder"]
