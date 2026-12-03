# SPDX-License-Identifier: MIT
"""Evidence from the OpenAlex sources snapshot (CC0).

An OpenAlex source has a display name and alternate titles. An acronym is
taken from a name that carries one ("Conference on Empirical Methods in
Natural Language Processing (EMNLP)") or from an alternate title that is an
acronym ("PRD" for "Physical Review D"). It is paired with every full name
of the same source; the source id links these names to one venue.

Input is the `sources` entity of the snapshot as published in
`s3://openalex/data/jsonl/sources/` (gzipped JSON lines).
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from aletheia_probe.normalizer import venue_key
from aletheia_probe.venue_names import is_acronym, is_name

from ..evidence import Evidence


SOURCE = "openalex"
LICENSE = "CC0-1.0"

ENTITY_TYPES = {"conference": "conference", "journal": "journal"}


def _source_records(snapshot_dir: Path) -> Iterator[dict[str, Any]]:
    for path in sorted(snapshot_dir.rglob("*.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def evidence_for_source(source: dict[str, Any]) -> list[Evidence]:
    """The acronym evidence of one OpenAlex source record."""
    entity_type = ENTITY_TYPES.get(str(source.get("type") or ""))
    if not entity_type:
        return []

    names = [source.get("display_name"), *(source.get("alternate_titles") or [])]
    if source.get("abbreviated_title"):
        names.append(source["abbreviated_title"])

    acronyms: set[str] = set()
    full_names: list[str] = []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            continue
        name = " ".join(name.split())
        key = venue_key(name)
        if key.acronym and is_acronym(key.acronym):
            acronyms.add(key.acronym)
        if is_name(name) and name not in full_names:
            full_names.append(name)

    record = str(source.get("id") or "").rsplit("/", 1)[-1]
    issns = tuple(sorted({str(i) for i in source.get("issn") or [] if i}))
    return [
        Evidence(
            acronym=acronym,
            name=name,
            entity_type=entity_type,
            source=SOURCE,
            license=LICENSE,
            record=record,
            # One source is one piece of evidence: the first full name (the
            # display name if it is one) carries it, the others only link
            # their keys to this venue.
            count=1 if index == 0 else 0,
            issns=issns if index == 0 else (),
        )
        for acronym in sorted(acronyms)
        for index, name in enumerate(full_names)
    ]


def extract(snapshot_dir: Path) -> Iterator[Evidence]:
    """Yield the acronym evidence of all sources in a snapshot directory."""
    for source in _source_records(snapshot_dir):
        yield from evidence_for_source(source)
