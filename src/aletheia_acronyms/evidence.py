# SPDX-License-Identifier: MIT
"""One piece of evidence: a source names a venue and its acronym together."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Evidence:
    """A source record that gives an acronym together with a venue name.

    Attributes:
        acronym: The acronym as written by the source ("CCS", "NeurIPS").
        name: The full venue name as written by the source.
        entity_type: "conference" or "journal".
        source: Short source name ("dblp", "openalex").
        license: SPDX identifier of the source's data license ("CC0-1.0").
        record: Stable identifier of the source record that links names of
            the same venue, e.g. the DBLP series "conf/ccs" or the OpenAlex
            source id. Names sharing a record are one venue.
        count: How often the source gives this pair (e.g. proceedings
            volumes). 0 for a further name of a record that is already
            counted: it only links its key to the venue.
        issns: ISSNs the source gives for the venue.
    """

    acronym: str
    name: str
    entity_type: str
    source: str
    license: str
    record: str
    count: int = 1
    issns: tuple[str, ...] = ()


def write_evidence(path: Path, evidence: Iterable[Evidence]) -> int:
    """Write evidence as JSON lines, one object per line; return the count."""
    written = 0
    with open(path, "w", encoding="utf-8") as f:
        for item in evidence:
            f.write(json.dumps(asdict(item), ensure_ascii=False, sort_keys=True))
            f.write("\n")
            written += 1
    return written


def read_evidence(paths: Iterable[Path]) -> Iterator[Evidence]:
    """Read evidence written by `write_evidence` from one or more files."""
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line_number, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    fields = json.loads(line)
                    fields["issns"] = tuple(fields.get("issns") or ())
                    yield Evidence(**fields)
                except (TypeError, ValueError) as e:
                    raise ValueError(f"{path}:{line_number}: {e}") from e
