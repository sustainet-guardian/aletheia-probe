# SPDX-License-Identifier: MIT
"""Rules shared by the extractors: what counts as an acronym and as a name."""

from __future__ import annotations

import re

from aletheia_probe.normalizer import venue_key


MIN_KEY_LENGTH = 5

# Words that name the kind of event; a conference name contains one.
EVENT_WORDS = frozenset(
    {
        "colloquium",
        "conference",
        "congress",
        "convention",
        "days",
        "forum",
        "meeting",
        "proceedings",
        "school",
        "seminar",
        "summit",
        "symposium",
        "workshop",
        "workshops",
    }
)
# Words that say nothing about which venue it is ("10th International
# Conference"); a name needs at least one word besides these.
_GENERIC_WORDS = EVENT_WORDS | {
    "acm",
    "and",
    "annual",
    "for",
    "ieee",
    "in",
    "international",
    "joint",
    "of",
    "on",
    "the",
}


def is_acronym(text: str) -> bool:
    """True for a bare acronym ("CCS", "NeurIPS"), not for "Online"."""
    return venue_key(text) == ("", text)


def is_name(name: str, *, needs_event_word: bool = False) -> bool:
    """True if a name identifies a venue and is not just its kind.

    Args:
        name: The venue name.
        needs_event_word: Also require a word like "conference" or
            "workshop" (for conference names cut out of a longer title).
    """
    words = venue_key(name).key.split()
    if len(" ".join(words)) < MIN_KEY_LENGTH:
        return False
    if not set(words) - _GENERIC_WORDS:
        return False
    return not needs_event_word or bool(set(words) & EVENT_WORDS)


def words_removed(name: str) -> int:
    """How many words `venue_key` drops from a name (years, ordinals, ...)."""
    return max(0, len(re.findall(r"\w+", name)) - len(venue_key(name).key.split()))
