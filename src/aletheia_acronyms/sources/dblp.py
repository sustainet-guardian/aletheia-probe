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

from aletheia_probe.venue_names import booktitle_acronym, name_for_acronym

from ..evidence import Evidence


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


def _field(record: str, name: str) -> str | None:
    match = _FIELD[name].search(record)
    if not match:
        return None
    return " ".join(html.unescape(_TAG.sub("", match.group(1))).split())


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
        acronym = booktitle_acronym(booktitle)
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
