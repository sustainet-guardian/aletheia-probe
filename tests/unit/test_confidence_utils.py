# SPDX-License-Identifier: MIT
"""Tests for confidence scoring utilities."""

from aletheia_probe.confidence_utils import MatchQuality, calculate_base_confidence


class TestConfidenceUtils:
    """Tests for confidence utility functions."""

    def test_calculate_base_confidence(self) -> None:
        """Test base confidence mapping."""
        assert calculate_base_confidence(MatchQuality.EXACT_ISSN) == 1.0
        assert calculate_base_confidence(MatchQuality.EXACT_NAME) == 0.95
        assert calculate_base_confidence(MatchQuality.EXACT_ALIAS) == 0.90
        assert calculate_base_confidence(MatchQuality.VENUE_KEY) == 0.85
        assert calculate_base_confidence(MatchQuality.NO_MATCH) == 0.0
