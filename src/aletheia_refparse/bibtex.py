# SPDX-License-Identifier: MIT
"""Read a BibTeX file into normalized records.

Fields are taken as they are in the file. Only LaTeX markup that is trivially
removable is cleaned (braces, a few escapes, whitespace). Venue normalization
for matching is not done here; that is the job of the assessment tool.

A file that cannot be parsed raises an error. It is never skipped silently.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from pybtex import errors as pybtex_errors  # type: ignore
from pybtex.database import parse_file  # type: ignore

from .identity import identity_basis
from .record import Entry, SourceRecord, sha256_of_bytes


PARSER_VERSION = "0.1.0"

_FIELDS = (
    "journal",
    "booktitle",
    "title",
    "year",
    "doi",
    "issn",
    "url",
    "publisher",
)

_ESCAPES = {"\\&": "&", "\\%": "%", "\\_": "_", "\\$": "$", "\\#": "#"}


def clean_latex(value: str) -> str:
    """Remove braces and simple escapes from a BibTeX field value.

    Args:
        value: The raw field value as written in the file.

    Returns:
        The value without braces, with simple escapes replaced and whitespace
        collapsed.
    """
    text = value
    for escaped, plain in _ESCAPES.items():
        text = text.replace(escaped, plain)
    text = text.replace("~", " ").replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", text).strip()


def _field(entry: Any, name: str) -> str | None:
    raw = entry.fields.get(name)
    if raw is None:
        return None
    cleaned = clean_latex(str(raw))
    return cleaned or None


def _authors(entry: Any) -> str | None:
    persons = entry.persons.get("author")
    if not persons:
        return None
    return " and ".join(str(person) for person in persons)


def _entry_from_bibtex(entry: Any, key: str, source_file: str, sha: str) -> Entry:
    fields: dict[str, str | None] = {name: _field(entry, name) for name in _FIELDS}
    fields["authors"] = _authors(entry)
    eprint = _field(entry, "eprint")
    prefix = _field(entry, "archiveprefix")
    arxiv_id = eprint if eprint and prefix and prefix.lower() == "arxiv" else None
    fields["arxiv_id"] = arxiv_id

    origin: dict[str, str] = {
        name: ("structured" if value is not None else "absent")
        for name, value in fields.items()
    }
    return Entry(
        key=key,
        source_kind="bib",
        source_file=source_file,
        source_sha256=sha,
        entry_type=str(entry.type).lower(),
        fields=fields,
        field_origin=origin,
        identity_basis=identity_basis(
            doi=fields.get("doi"),
            issn=fields.get("issn"),
            arxiv_id=arxiv_id,
            venue_name=fields.get("journal") or fields.get("booktitle"),
        ),
    )


def parse_bib_file(path: Path, *, strict: bool = True) -> SourceRecord:
    """Parse one BibTeX file.

    The default is strict. Relaxed mode also accepts syntax errors and recovers
    from them silently (pybtex only prints a warning), so entries can be merged
    or lost without an error. Relaxed mode is therefore only used on request,
    and the output records which mode was used.

    Args:
        path: Path of the `.bib` file.
        strict: If True (the default), any BibTeX problem raises an error.

    Returns:
        A SourceRecord with one Entry per BibTeX entry, in file order.

    Raises:
        OSError: If the file cannot be read.
        pybtex.scanner.PybtexError: If the file cannot be parsed.
    """
    data = path.read_bytes()
    sha = sha256_of_bytes(data)
    original = pybtex_errors.strict
    pybtex_errors.set_strict_mode(strict)
    try:
        bib = parse_file(str(path), bib_format="bibtex")
    finally:
        pybtex_errors.set_strict_mode(original)
    mode = "strict" if strict else "relaxed"
    record = SourceRecord(
        extraction_method="bib", parser_version=PARSER_VERSION, parse_mode=mode
    )
    for key, entry in bib.entries.items():
        record.entries.append(_entry_from_bibtex(entry, key, path.name, sha))
    return record
