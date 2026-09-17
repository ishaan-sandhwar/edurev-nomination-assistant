"""Learning from what the committee actually decided.

Every other stage in this system is fixed at build time: the criteria are
transcribed, the layouts are hand-written, the checklist is published. This package
is the one part that gets better as the Division uses it, and it learns from the
only ground truth the process produces - a decision a person made.

Two things are learned from the same record, and they are not the same problem.

* **Which category a document belongs under.** Real labels: a nomination carries a
  category, and a decision says how it went. Supervised, works at small N, and is
  worth having after a dozen accepted nominations.
* **What an accepted document from one issuer looks like.** No labels at all, in
  the sense that matters: nobody ever hands this system a confirmed forgery. Only
  positives exist, so it can only be a one-class problem - learn the shape of the
  accepted, measure distance from it, and name the differences.

What is stored is a feature vector and a category, never a page. Evidence is still
deleted when a decision is reached (design rules §5); a vector of geometry
statistics is not the document, the same argument the claim ledger makes about a
hash.
"""

from src.learning.features import DocumentProfile, profile_document
from src.learning.store import LearningStore, get_learning_store

__all__ = [
    "DocumentProfile",
    "LearningStore",
    "get_learning_store",
    "profile_document",
]
