"""Suggesting which category a document could support.

Rules first, text routes for what the rules cannot type. See ``rules.py`` for why
that order is the result rather than the convenience.
"""

from src.suggest.rules import suggest_from_extraction, suggest_from_packet
from src.suggest.schema import CategorySuggestion, Evidence, Reason, SuggestionSet

__all__ = [
    "CategorySuggestion",
    "Evidence",
    "Reason",
    "SuggestionSet",
    "suggest_from_extraction",
    "suggest_from_packet",
]
