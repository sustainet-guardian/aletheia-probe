# SPDX-License-Identifier: MIT
"""Tests for acronym normalization functionality."""

import logging

import pytest

from aletheia_probe.cache import AcronymCache
from aletheia_probe.normalizer import InputNormalizer, normalize_for_comparison


@pytest.fixture
def normalizer():
    """Fixture for InputNormalizer."""
    return InputNormalizer()


def test_normalize_html_unescape(normalizer):
    """Test normalize with HTML entities."""
    text = "International Journal of Scientific Research &#038; Management Studies"
    cleaned = normalizer.normalize(text).normalized_venue.name
    assert (
        cleaned == "International Journal of Scientific Research & Management Studies"
    )

    text_accent = (
        "revista iberoamericana para la investigaci&oacute;n y el desarrollo educativo"
    )
    cleaned_accent = normalizer.normalize(text_accent).normalized_venue.name
    assert (
        cleaned_accent
        == "Revista Iberoamericana Para La Investigación Y El Desarrollo Educativo"
    )
