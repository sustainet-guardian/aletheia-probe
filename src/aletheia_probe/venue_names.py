# SPDX-License-Identifier: MIT
"""What counts as a venue acronym and as a venue name.

Shared by the DBLP data source and the `ap-acronym` extractors.
"""

from __future__ import annotations

import re

from .normalizer import venue_key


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


# "HCI (12)", "ICA3PP (2)": the volume number of a multi-volume edition
_VOLUME_SUFFIX = re.compile(r"\s*\(\d+\)$")
# "SocialNLP@NAACL": the host conference of a workshop
_HOST_SUFFIX = re.compile(r"@.*$")


def booktitle_acronym(booktitle: str) -> str | None:
    """The acronym of a DBLP booktitle ("CCS", "HCI (12)"), or None."""
    text = _HOST_SUFFIX.sub("", _VOLUME_SUFFIX.sub("", booktitle)).strip()
    return text if is_acronym(text) else None


def name_for_acronym(title: str, acronym: str) -> str | None:
    """The venue name that a proceedings title gives for an acronym.

    The pair is only taken when the title contains the acronym itself,
    either as "ACRONYM YEAR" next to the name or as a prefix or trailing
    acronym of the name.

    Args:
        title: The proceedings title, e.g. "Full Name, ACR 2023, City, ...".
        acronym: The acronym from the booktitle.

    Returns:
        The full name, or None if the title does not tie a conference name
        to the acronym.
    """
    segments = [segment.strip() for segment in title.split(", ")]
    folded = acronym.casefold()
    edition = re.compile(
        rf"^{re.escape(acronym)}(@\S+)?\s*['`’]?\d{{2,4}}\b", re.IGNORECASE
    )
    for index, segment in enumerate(segments):
        key = venue_key(segment)
        if key.acronym and key.acronym.casefold() == folded and key.key:
            # "CCS '21: Name" or "Name (LCN 2003)"; the name may contain
            # commas, so it is everything up to this segment.
            candidate = ", ".join(segments[: index + 1])
        elif edition.match(segment):
            # "Name, ACR 2023, City": everything before; "ACR 2023, Name, ...":
            # the next segment.
            if index > 0:
                candidate = ", ".join(segments[:index])
            elif index + 1 < len(segments):
                candidate = segments[index + 1]
            else:
                return None
        else:
            continue
        return candidate if is_name(candidate, needs_event_word=True) else None
    return None
