# SPDX-License-Identifier: MIT
"""Totals over the records of `aletheia-probe json --mode assess` (#1279).

The counts and their definitions are in ``docs/summarize.md``. Everything is
computed from the records alone; grouping (e.g. by subject) is left to the
user, who adds up the ``per_file`` rows.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..enums import AssessmentType


SUMMARY_VERSION = "1"
SUMMARY_FILE_NAME = "summary.json"
PER_FILE_NAME = "per_file.jsonl"

#: The negative list types; a match on such a list is reported per type.
NEGATIVE_LIST_TYPES = (AssessmentType.PREDATORY.value, AssessmentType.HIJACKED.value)
#: Strategies that match an identifier of the citation or of its DOI.
IDENTIFIER_STRATEGIES = frozenset({"issn", "eissn"})
#: Venue tables, in output order (see RecordClasses).
VENUE_CLASSES = (
    "predatory",
    "predatory_list_match",
    "hijacked_list_match",
    "suspicious",
)

# Tables of counts: name -> names of the key fields. Each becomes a list of
# rows {field: value, ..., "n": count}.
TABLES: dict[str, tuple[str, ...]] = {
    "state": ("state",),
    "final_assessment": ("final_assessment",),
    "list_match": ("list_type", "match", "by"),
    "list_matches": ("list", "list_type", "strategy", "final_assessment"),
    "list_combinations": ("lists",),
    "list_match_confidence": ("list", "strategy", "confidence"),
    "backends": ("backend", "status", "assessment"),
    "issn_origins": ("origins",),
    "doi_venue": ("final_assessment", "doi_venue", "doi_venue_conflict"),
    "identifiers": ("issn", "doi"),
    "cite_count": ("outcome", "cite_count"),
    "venue_origin": ("state", "venue_origin"),
}


def normalize_venue(name: str) -> str:
    """Key of a venue in the venue tables: lower case, single spaces."""
    return " ".join(name.lower().split())


@dataclass(frozen=True)
class RecordClasses:
    """The classes of one record, as summarize counts them (docs/summarize.md).

    Only an assessed record has a class; for any other record every field is
    false, None or empty.
    """

    #: Final assessment ``predatory``.
    predatory: bool = False
    #: Final assessment ``suspicious``.
    suspicious: bool = False
    #: ``"identifier"`` or ``"name_only"`` if a list of type predatory
    #: matches, else None.
    predatory_list_match: str | None = None
    #: The same for lists of type hijacked.
    hijacked_list_match: str | None = None
    #: Sorted names of the matching lists of a negative type.
    negative_lists: tuple[str, ...] = ()

    def list_match(self, list_type: str) -> str | None:
        """How a list of ``list_type`` (predatory or hijacked) matches, or None."""
        if list_type == AssessmentType.PREDATORY.value:
            return self.predatory_list_match
        if list_type == AssessmentType.HIJACKED.value:
            return self.hijacked_list_match
        raise ValueError(f"Not a negative list type: {list_type}")

    def venue_classes(self) -> list[str]:
        """The venue tables (VENUE_CLASSES) the record belongs to."""
        member = {
            "predatory": self.predatory,
            "predatory_list_match": self.predatory_list_match is not None,
            "hijacked_list_match": self.hijacked_list_match is not None,
            "suspicious": self.suspicious,
        }
        return [cls for cls in VENUE_CLASSES if member[cls]]


def record_classes(record: dict[str, Any]) -> RecordClasses:
    """Classify one record written by ``json --mode assess``.

    For scripts that group records by data the tool does not have (e.g. the
    place of a citation in the text) and want the same definitions as
    summarize. Raises ValueError for an assessed record without
    ``list_matches`` (written before #1276).
    """
    if record.get("state") != "assessed":
        return RecordClasses()
    if "list_matches" not in record:
        raise ValueError(
            f"Record {record.get('record_id')} has no list_matches: written by a "
            "version of aletheia-probe before list_matches was added (#1276); "
            "assess again with this version"
        )
    final = record.get("final_assessment")
    matches = record.get("list_matches") or []
    by_type: dict[str, str | None] = {}
    for list_type in NEGATIVE_LIST_TYPES:
        strategies = {
            m.get("strategy") for m in matches if m.get("list_type") == list_type
        }
        if not strategies:
            by_type[list_type] = None
        elif strategies & IDENTIFIER_STRATEGIES:
            by_type[list_type] = "identifier"
        else:
            by_type[list_type] = "name_only"
    return RecordClasses(
        predatory=final == AssessmentType.PREDATORY.value,
        suspicious=final == AssessmentType.SUSPICIOUS.value,
        predatory_list_match=by_type[AssessmentType.PREDATORY.value],
        hijacked_list_match=by_type[AssessmentType.HIJACKED.value],
        negative_lists=tuple(
            sorted(
                {
                    m.get("backend_name")
                    for m in matches
                    if m.get("list_type") in NEGATIVE_LIST_TYPES
                }
            )
        ),
    )


@dataclass
class Counts:
    """Counts over a set of records."""

    records: int = 0
    has_conflict: int = 0
    tables: dict[str, Counter[tuple[Any, ...]]] = field(
        default_factory=lambda: {name: Counter() for name in TABLES}
    )
    # class -> normalized venue -> entries
    venues: dict[str, Counter[str]] = field(
        default_factory=lambda: {cls: Counter() for cls in VENUE_CLASSES}
    )
    # normalized venue -> raw name -> entries (for the most frequent spelling)
    spellings: dict[str, Counter[str]] = field(default_factory=dict)

    def add(self, record: dict[str, Any]) -> None:
        """Count one record."""
        self.records += 1
        tables = self.tables
        state = record.get("state")
        tables["state"][(state,)] += 1
        tables["venue_origin"][(state, record.get("venue_origin"))] += 1
        final = record.get("final_assessment")
        if record.get("cited"):
            outcome = final if state == "assessed" else state
            tables["cite_count"][(outcome, int(record.get("cite_count") or 0))] += 1
        if state != "assessed":
            return
        classes = record_classes(record)

        tables["final_assessment"][(final,)] += 1
        self.has_conflict += bool(record.get("has_conflict"))
        tables["identifiers"][
            (bool(record.get("issn") or record.get("eissn")), bool(record.get("doi")))
        ] += 1
        origins = tuple(sorted(set((record.get("issn_origins") or {}).values())))
        tables["issn_origins"][(origins,)] += 1
        tables["doi_venue"][
            (
                final,
                record.get("doi_venue") is not None,
                bool(record.get("doi_venue_conflict")),
            )
        ] += 1
        for result in record.get("backend_results") or []:
            tables["backends"][
                (
                    result.get("backend_name"),
                    result.get("status"),
                    result.get("assessment"),
                )
            ] += 1

        matches = record.get("list_matches") or []
        for match in matches:
            name, strategy = match.get("backend_name"), match.get("strategy")
            confidence = match.get("confidence")
            tables["list_matches"][(name, match.get("list_type"), strategy, final)] += 1
            tables["list_match_confidence"][
                (name, strategy, None if confidence is None else round(confidence, 2))
            ] += 1

        if classes.negative_lists:
            tables["list_combinations"][(classes.negative_lists,)] += 1
        for list_type in NEGATIVE_LIST_TYPES:
            by = classes.list_match(list_type)
            tables["list_match"][(list_type, by is not None, by)] += 1
        raw = record.get("venue_raw") or ""
        venue = normalize_venue(raw)
        for cls in classes.venue_classes():
            self.venues[cls][venue] += 1
            self.spellings.setdefault(venue, Counter())[raw] += 1

    def merge(self, other: Counts) -> None:
        """Add the counts of ``other``."""
        self.records += other.records
        self.has_conflict += other.has_conflict
        for name, counter in other.tables.items():
            self.tables[name].update(counter)
        for cls, venues in other.venues.items():
            self.venues[cls].update(venues)
        for venue, raws in other.spellings.items():
            self.spellings.setdefault(venue, Counter()).update(raws)

    def tables_json(self) -> dict[str, list[dict[str, Any]]]:
        """The tables as rows, largest count first."""
        out: dict[str, list[dict[str, Any]]] = {}
        for name, fields in TABLES.items():
            rows = []
            for key, n in sorted(
                self.tables[name].items(), key=lambda kv: (-kv[1], repr(kv[0]))
            ):
                row = {
                    f: list(v) if isinstance(v, tuple) else v
                    for f, v in zip(fields, key, strict=True)
                }
                rows.append({**row, "n": n})
            out[name] = rows
        return out


@dataclass
class FileCounts:
    """Counts of one output file."""

    file: str
    arxiv_id: str | None = None
    source_file: str | None = None
    bad_lines: int = 0
    duplicate_records: int = 0
    counts: Counts = field(default_factory=Counts)


def count_file(path: Path) -> FileCounts:
    """Count the records of one output file.

    A line that is not JSON is counted, not fatal (a file still being written
    can end in a partial line); a record id seen before in the file is counted
    and skipped.
    """
    result = FileCounts(file=path.name)
    seen: set[str] = set()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                result.bad_lines += 1
                continue
            record_id = record.get("record_id")
            if record_id in seen:
                result.duplicate_records += 1
                continue
            seen.add(record_id)
            if result.arxiv_id is None:
                result.arxiv_id = record.get("arxiv_id")
                result.source_file = record.get("source_file")
            result.counts.add(record)
    return result


def _per_file_row(item: FileCounts) -> dict[str, Any]:
    counts = item.counts
    return {
        "file": item.file,
        "arxiv_id": item.arxiv_id,
        "source_file": item.source_file,
        "records": counts.records,
        "has_conflict": counts.has_conflict,
        "bad_lines": item.bad_lines,
        "duplicate_records": item.duplicate_records,
        **counts.tables_json(),
        "venues": {
            cls: dict(sorted(counter.items())) for cls, counter in counts.venues.items()
        },
    }


def _count_files(paths: list[Path], workers: int) -> Iterator[FileCounts]:
    if workers <= 1:
        yield from map(count_file, paths)
        return
    with ProcessPoolExecutor(max_workers=workers) as pool:
        yield from pool.map(count_file, paths, chunksize=16)


def summarize(results_dir: Path, output_dir: Path, workers: int = 1) -> dict[str, Any]:
    """Write summary.json and per_file.jsonl for the records in ``results_dir``.

    Returns the content of summary.json.
    """
    paths = sorted(results_dir.glob("*.jsonl"))
    if not paths:
        raise ValueError(f"No .jsonl files in {results_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    total = Counts()
    files_with: dict[str, Counter[str]] = {cls: Counter() for cls in VENUE_CLASSES}
    bad_lines = duplicate_records = 0
    with (output_dir / PER_FILE_NAME).open("w", encoding="utf-8") as per_file:
        for item in _count_files(paths, workers):
            total.merge(item.counts)
            bad_lines += item.bad_lines
            duplicate_records += item.duplicate_records
            for cls, counter in item.counts.venues.items():
                files_with[cls].update(counter.keys())
            per_file.write(
                json.dumps(_per_file_row(item), ensure_ascii=False, sort_keys=True)
                + "\n"
            )
    summary = {
        "summary_version": SUMMARY_VERSION,
        "files": len(paths),
        "bad_lines": bad_lines,
        "duplicate_records": duplicate_records,
        "records": total.records,
        "has_conflict": total.has_conflict,
        **total.tables_json(),
        "venues": {
            cls: _venue_rows(total, cls, files_with[cls]) for cls in VENUE_CLASSES
        },
    }
    (output_dir / SUMMARY_FILE_NAME).write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return summary


def _venue_rows(total: Counts, cls: str, files: Counter[str]) -> list[dict[str, Any]]:
    rows: Iterable[dict[str, Any]] = (
        {
            "venue": venue,
            "spelling": total.spellings[venue].most_common(1)[0][0],
            "entries": n,
            "files": files[venue],
        }
        for venue, n in total.venues[cls].items()
    )
    return sorted(rows, key=lambda row: (-row["entries"], row["venue"]))
