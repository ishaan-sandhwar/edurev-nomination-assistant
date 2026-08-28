"""Stage B - eligibility determination. Pure rule engine, no ML (design rules §3)."""

from src.eligibility.engine import evaluate_all, evaluate_category

__all__ = ["evaluate_all", "evaluate_category"]
