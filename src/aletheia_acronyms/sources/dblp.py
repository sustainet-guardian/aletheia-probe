# SPDX-License-Identifier: MIT
"""Evidence from the DBLP XML dump (CC0).

A DBLP proceedings record gives the acronym in `booktitle` ("CCS") and the
full name in `title` ("Proceedings of the 2023 ACM SIGSAC Conference on
Computer and Communications Security, CCS 2023, Copenhagen, Denmark, ...").
The pair is only taken when the title contains the acronym itself, either
as "ACRONYM YEAR" next to the name or as a prefix or trailing acronym of
the name; titles without it are skipped.
"""

from __future__ import annotations

import gzip
import html
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from aletheia_probe.normalizer import venue_key

from ..evidence import Evidence
from ..names import is_acronym, is_name


SOURCE = "dblp"
LICENSE = "CC0-1.0"

_RECORD_START = "<proceedings "
_RECORD_END = "</proceedings>"
_KEY = re.compile(r'\bkey="([^"]+)"')
_FIELD = {
    name: re.compile(rf"<{name}>(.*?)</{name}>", re.S)
    for name in ("booktitle", "title")
}
_TAG = re.compile(r"<[^>]+>")
# "HCI (12)", "ICA3PP (2)": the volume number of a multi-volume edition
_VOLUME_SUFFIX = re.compile(r"\s*\(\d+\)$")
# "SocialNLP@NAACL": the host conference of a workshop
_HOST_SUFFIX = re.compile(r"@.*$")


def _field(record: str, name: str) -> str | None:
    match = _FIELD[name].search(record)
    if not match:
        return None
    return " ".join(html.unescape(_TAG.sub("", match.group(1))).split())


def _acronym(booktitle: str) -> str | None:
    """The acronym of a booktitle, or None if it is not an acronym."""
    text = _HOST_SUFFIX.sub("", _VOLUME_SUFFIX.sub("", booktitle)).strip()
    return text if is_acronym(text) else None


def name_for_acronym(title: str, acronym: str) -> str | None:
    """The venue name that a proceedings title gives for an acronym.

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


def _records(dump_path: Path) -> Iterator[tuple[str, str]]:
    """Yield (key, text) of each conference proceedings record in the dump."""
    lines: list[str] = []
    with gzip.open(dump_path, "rt", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.startswith(_RECORD_START):
                lines = [line]
            elif lines:
                lines.append(line)
                if line.startswith(_RECORD_END):
                    record = "".join(lines)
                    lines = []
                    key = _KEY.search(record)
                    if key and key.group(1).startswith("conf/"):
                        yield key.group(1), record


def extract(dump_path: Path) -> Iterator[Evidence]:
    """Yield one evidence per (acronym, name, series), counting volumes.

    Args:
        dump_path: Path of `dblp.xml.gz`.
    """
    counts: Counter[tuple[str, str, str]] = Counter()
    for key, record in _records(dump_path):
        booktitle = _field(record, "booktitle")
        title = _field(record, "title")
        if not booktitle or not title:
            continue
        acronym = _acronym(booktitle)
        if not acronym:
            continue
        name = name_for_acronym(title, acronym)
        if not name:
            continue
        series = "/".join(key.split("/")[:2])
        counts[(acronym, name, series)] += 1

    for (acronym, name, series), count in sorted(counts.items()):
        yield Evidence(
            acronym=acronym,
            name=name,
            entity_type="conference",
            source=SOURCE,
            license=LICENSE,
            record=series,
            count=count,
        )
