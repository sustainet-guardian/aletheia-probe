# SPDX-License-Identifier: MIT
"""Standard confidence scoring utilities for backends."""

from enum import Enum, auto


class MatchQuality(Enum):
    """Quality of a match found by a backend."""

    EXACT_ISSN = auto()
    EXACT_NAME = auto()
    EXACT_ALIAS = auto()
    VENUE_KEY = auto()
    NO_MATCH = auto()


def calculate_base_confidence(match_quality: MatchQuality) -> float:
    """Get the base confidence score for a given match quality.

    Args:
        match_quality: The quality level of the match

    Returns:
        Base confidence score (0.0-1.0)
    """
    match match_quality:
        case MatchQuality.EXACT_ISSN:
            return 1.0
        case MatchQuality.EXACT_NAME:
            return 0.95
        case MatchQuality.EXACT_ALIAS:
            return 0.90
        case MatchQuality.VENUE_KEY:
            return 0.85
        case _:
            return 0.0
