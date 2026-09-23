"""Deep Document Intelligence: what an uploaded document is, what it is worth, where it fits.

``engine.research`` is the one entry point. It reads the extraction Stage A
produced, recognises the credential (the University's MOOC list, the researched
catalogue, or a lookup on this laptop), ranks the categories it supports and
preselects the best one - which the student can change with one click.
"""

from src.research.engine import research
from src.research.schema import CredentialKind, FactSource, FeeTier, Finding, ResearchStatus

__all__ = ["CredentialKind", "FactSource", "FeeTier", "Finding", "ResearchStatus", "research"]
