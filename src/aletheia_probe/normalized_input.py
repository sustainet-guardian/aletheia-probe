# SPDX-License-Identifier: MIT
"""Reader for normalized bibliography records (JSON Lines, schema version 4).

The format is described in ``docs/input-format.md``. Each line of
``entries.jsonl`` is turned into a pybtex ``Entry`` and classified by the same
code as a BibTeX entry, so both inputs give the same states and venue names.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pybtex.bibtex.utils import split_name_list  # type: ignore
from pybtex.database import Entry, Person  # type: ignore

from .bibtex_parser import BibtexParser
from .models import BibtexEntry


SUPPORTED_SCHEMA_VERSIONS: frozenset[str] = frozenset({"5"})
ENTRIES_FILE_NAME = "entries.jsonl"
SUBMISSIONS_FILE_NAME = "submissions.jsonl"

# Fields of ``fields`` that are BibTeX fields of the same name. ``author`` is
# handled separately (it becomes the persons of the entry). ``authors``,
# ``arxiv_id`` and ``archiveprefix`` are not read by the tool.
_BIBTEX_FIELD_NAMES: tuple[str, ...] = (
    "journal",
    "journaltitle",
    "booktitle",
    "series",
    "organization",
    "title",
    "year",
    "doi",
    "issn",
    "isbn",
    "url",
    "publisher",
    "howpublished",
    "eprint",
)

# A line without entry type (``\bibitem`` text) is read as a journal article
# when its journal comes from markup or a journal macro (docs/input-format.md).
_INFERRED_ENTRY_TYPE = "article"
_JOURNAL_ORIGINS_FOR_INFERRED_TYPE = frozenset({"markup", "macro"})


class NormalizedInputError(ValueError):
    """The input does not follow the normalized record format."""


@dataclass(frozen=True)
class EntryUnit:
    """Entries of one bibliography file of one submission.

    The entries are the ``line_count`` lines of ``entries.jsonl`` that start
    at byte ``offset``.
    """

    arxiv_id: str
    source_file: str
    offset: int
    line_count: int

    @property
    def key(self) -> str:
        """Identifier of the unit, used for checkpoints and record ids."""
        return f"{self.arxiv_id}/{self.source_file}"


def _check_schema_version(record: Any, location: str) -> None:
    """Raise if a line is not an object with a known ``schema_version``."""
    if not isinstance(record, dict):
        raise NormalizedInputError(f"{location}: line is not a JSON object")
    version = record.get("schema_version")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise NormalizedInputError(
            f"{location}: unsupported schema_version {version!r} "
            f"(supported: {', '.join(sorted(SUPPORTED_SCHEMA_VERSIONS))})"
        )


def _require_str(record: dict[str, Any], name: str, location: str) -> str:
    value = record.get(name)
    if not isinstance(value, str) or not value:
        raise NormalizedInputError(f"{location}: field '{name}' is missing or empty")
    return value


def read_submission_ids(submissions_path: Path) -> set[str]:
    """Read and check ``submissions.jsonl``; return the submission identifiers."""
    ids: set[str] = set()
    with open(submissions_path, encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            location = f"{submissions_path}:{line_number}"
            try:
                record = json.loads(line)
            except json.JSONDecodeError as e:
                raise NormalizedInputError(f"{location}: invalid JSON: {e}") from e
            _check_schema_version(record, location)
            ids.add(_require_str(record, "arxiv_id", location))
    return ids


def index_entry_units(entries_path: Path, submission_ids: set[str]) -> list[EntryUnit]:
    """Check ``entries.jsonl`` and split it into units, in file order.

    The entries of a unit must be on consecutive lines (the format sorts by
    ``arxiv_id``, then ``source_file``, then ``key``).
    """
    units: list[EntryUnit] = []
    seen: set[tuple[str, str]] = set()
    current: tuple[str, str] | None = None
    start_offset = 0
    count = 0
    offset = 0
    with open(entries_path, "rb") as handle:
        for line_number, raw_line in enumerate(handle, start=1):
            location = f"{entries_path}:{line_number}"
            try:
                record = json.loads(raw_line)
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                raise NormalizedInputError(f"{location}: invalid JSON: {e}") from e
            _check_schema_version(record, location)
            arxiv_id = _require_str(record, "arxiv_id", location)
            source_file = _require_str(record, "source_file", location)
            if arxiv_id not in submission_ids:
                raise NormalizedInputError(
                    f"{location}: arxiv_id {arxiv_id!r} is not in submissions"
                )
            unit_id = (arxiv_id, source_file)
            if unit_id != current:
                if current is not None:
                    units.append(EntryUnit(*current, start_offset, count))
                if unit_id in seen:
                    raise NormalizedInputError(
                        f"{location}: entries of {arxiv_id}/{source_file} "
                        "are not on consecutive lines"
                    )
                seen.add(unit_id)
                current = unit_id
                start_offset = offset
                count = 0
            count += 1
            offset += len(raw_line)
    if current is not None:
        units.append(EntryUnit(*current, start_offset, count))
    return units


def read_unit_records(entries_path: Path, unit: EntryUnit) -> list[dict[str, Any]]:
    """Read the lines of one unit."""
    records: list[dict[str, Any]] = []
    with open(entries_path, "rb") as handle:
        handle.seek(unit.offset)
        for _ in range(unit.line_count):
            records.append(json.loads(handle.readline()))
    return records


def _field_text(value: Any) -> str | None:
    """Field value as pybtex gives it when it reads a BibTeX file.

    pybtex replaces each run of whitespace (including line breaks) with a
    single space.
    """
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _build_pybtex_entry(entry_type: str, fields: dict[str, Any]) -> Entry:
    """Build the pybtex entry that a BibTeX file with these fields would give."""
    bibtex_fields: dict[str, str] = {}
    for name in _BIBTEX_FIELD_NAMES:
        text = _field_text(fields.get(name))
        if text is not None:
            bibtex_fields[name] = text
    entry = Entry(entry_type, fields=bibtex_fields)
    author = _field_text(fields.get("author"))
    if author is not None:
        try:
            for name in split_name_list(author):
                entry.add_person(Person(name), "author")
        except Exception:  # pybtex raises several kinds of name errors
            # Same fallback as for BibTeX: the raw author field is used.
            entry.persons.pop("author", None)
            entry.fields["author"] = author
    return entry


def entry_from_record(
    record: dict[str, Any], require_identifier: bool = False, cited_only: bool = False
) -> BibtexEntry:
    """Classify one ``entries.jsonl`` line like the BibTeX entry it describes.

    With ``cited_only`` a line that is not cited gets state ``not_cited`` and
    is not assessed.
    """
    key = str(record.get("key", ""))
    duplicate_of = record.get("duplicate_of")
    if duplicate_of:
        # The same reference read from another file of the submission (for
        # example the .bbl next to the .bib); only that entry is assessed.
        return BibtexEntry(
            key=key,
            entry_type="",
            state="duplicate",
            state_reason=f"Same key as the entry in {duplicate_of}",
        )
    if cited_only and record.get("cited") is not True:
        return BibtexEntry(
            key=key,
            entry_type="",
            state="not_cited",
            state_reason="Entry is not cited (--cited-only)",
        )
    fields = record.get("fields")
    if not isinstance(fields, dict):
        return BibtexEntry(
            key=key,
            entry_type="unknown",
            state="parse_error",
            state_reason="Field 'fields' is not an object",
        )

    entry_type = record.get("entry_type")
    if not isinstance(entry_type, str) or not entry_type:
        entry_type = inferred_entry_type(record)
    if entry_type is None:
        title = fields.get("title")
        return BibtexEntry(
            key=key,
            entry_type="",
            title=title if isinstance(title, str) else None,
            state="unsupported_type",
            state_reason="Entry has no BibTeX entry type and no journal from "
            "markup or a journal macro (\\bibitem text)",
        )

    return BibtexParser.classify_entry(
        key, _build_pybtex_entry(entry_type, fields), require_identifier
    )


def inferred_entry_type(record: dict[str, Any]) -> str | None:
    """Entry type for a line without one, or None if it cannot be inferred.

    A ``\\bibitem`` line whose journal comes from markup or a journal macro
    is read as a journal article; other lines without entry type are not
    assessed.
    """
    if record.get("entry_type"):
        return None
    fields = record.get("fields")
    origins = record.get("field_origin")
    if not isinstance(fields, dict) or not isinstance(origins, dict):
        return None
    if _field_text(fields.get("journal")) is None:
        return None
    if origins.get("journal") not in _JOURNAL_ORIGINS_FOR_INFERRED_TYPE:
        return None
    return _INFERRED_ENTRY_TYPE


def record_extras(record: dict[str, Any], entry: BibtexEntry) -> dict[str, Any]:
    """Fields of a line that are added to its output record.

    ``arxiv_id``, ``source_file``, ``cited``, ``only_nocite``, ``cite_count``
    and ``duplicate_of`` are copied unchanged. ``entry_type_inferred`` is true if the line has no entry type
    and was read as a journal article. ``venue_origin`` is the
    ``field_origin`` of the field the venue name was taken from (null if
    there is no venue name).
    """
    origins = record.get("field_origin")
    venue_origin = None
    if entry.venue_field and isinstance(origins, dict):
        venue_origin = origins.get(entry.venue_field)
    return {
        "arxiv_id": record.get("arxiv_id"),
        "source_file": record.get("source_file"),
        "cited": record.get("cited"),
        "only_nocite": record.get("only_nocite"),
        "cite_count": record.get("cite_count"),
        "duplicate_of": record.get("duplicate_of"),
        "entry_type_inferred": inferred_entry_type(record) is not None,
        "venue_origin": venue_origin,
    }


def load_unit(
    entries_path: Path,
    unit: EntryUnit,
    require_identifier: bool = False,
    cited_only: bool = False,
) -> tuple[list[BibtexEntry], list[dict[str, Any]]]:
    """Read and classify one unit; return entries and their output extras.

    Module-level so that it can run in a ``ProcessPoolExecutor``.
    """
    records = read_unit_records(entries_path, unit)
    entries = [entry_from_record(r, require_identifier, cited_only) for r in records]
    return entries, [
        record_extras(record, entry)
        for record, entry in zip(records, entries, strict=True)
    ]


__all__ = [
    "ENTRIES_FILE_NAME",
    "SUBMISSIONS_FILE_NAME",
    "SUPPORTED_SCHEMA_VERSIONS",
    "EntryUnit",
    "NormalizedInputError",
    "entry_from_record",
    "index_entry_units",
    "inferred_entry_type",
    "load_unit",
    "read_submission_ids",
    "read_unit_records",
    "record_extras",
]
