# SPDX-License-Identifier: MIT
"""Read an amsrefs `.bbl` file into normalized records.

The amsrefs package writes its bibliography as a `biblist` environment with one
`\\bib{key}{type}{fields}` command per entry. The reader turns each command into
the BibTeX entry `@type{key, fields}` and reads the result with the BibTeX reader.
The fields therefore get the same cleanup and the same macro handling as in a
`.bib` file.

Two rules are specific to amsrefs:

- A top-level field `date` is read as `year` when its value starts with four
  digits and the entry has no `year`. amsrefs uses `date` for the year.
- Only the `\\bib` commands are read. Text around them (the `biblist` and
  `bibdiv` environments) is dropped.

The `raw_text` of an entry is the original text of the command, except that
`\\bib{key}{type}{` is written as `@type{key,`.
"""

from __future__ import annotations

import re
from pathlib import Path

from .bibtex import decode_bibtex, parse_bibtex_bytes
from .record import SourceRecord, sha256_of_bytes


PARSER_VERSION = "0.1.0"

_BIB_START_RE = re.compile(r"\\bib\s*\{([^{}]*)\}\s*\{([^{}]*)\}\s*\{")
_BIBLIST_RE = re.compile(r"\\begin\{biblist\}")
_DATE_FIELD_RE = re.compile(r"^(\s*)date", re.IGNORECASE)
_YEAR_VALUE_RE = re.compile(r"=\s*\{?\s*\d{4}")
_PERSON_FIELDS = ("author", "editor")


def has_biblist_environment(text: str) -> bool:
    """Return True if the text has a `\\begin{biblist}` (amsrefs bibliography)."""
    return _BIBLIST_RE.search(text) is not None


def _closing_brace(text: str, open_index: int) -> int | None:
    """Return the index of the brace that closes the one at open_index, or None.

    An escaped brace (preceded by a backslash) does not count.
    """
    depth = 0
    index = open_index
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _top_level_fields(body: str) -> list[str]:
    """Split an entry body at the commas that are not inside braces."""
    parts: list[str] = []
    depth = 0
    start = 0
    index = 0
    while index < len(body):
        char = body[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(body[start:index])
            start = index + 1
        index += 1
    parts.append(body[start:])
    return parts


def _field_name(part: str) -> str:
    """Return the lower-case field name of one top-level field, or "" for other text."""
    if "=" not in part:
        return ""
    return part.split("=", 1)[0].strip().lower()


def _unquoted(value: str) -> str:
    """Remove one outer pair of braces or quotes from a field value."""
    value = value.strip()
    if value.startswith("{") and _closing_brace(value, 0) == len(value) - 1:
        return value[1:-1]
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def _normalize_fields(body: str) -> str:
    """Make the top-level fields of one amsrefs entry valid BibTeX.

    - Repeated `author` or `editor` fields are merged into one field joined by
      " and ", which is how BibTeX writes several names.
    - A `date` field that starts with a year becomes `year`, unless the entry
      already has a `year`.
    """
    parts = _top_level_fields(body)
    names = [_field_name(part) for part in parts]
    has_year = "year" in names
    out: list[str] = []
    merged: set[str] = set()
    for part, name in zip(parts, names, strict=True):
        if name in _PERSON_FIELDS:
            if name in merged:
                continue
            merged.add(name)
            values = [
                _unquoted(q.split("=", 1)[1])
                for q, n in zip(parts, names, strict=True)
                if n == name
            ]
            indent = part[: len(part) - len(part.lstrip())]
            out.append(f"{indent}{name}={{{' and '.join(values)}}}")
        elif name == "date" and not has_year and _YEAR_VALUE_RE.search(part):
            out.append(_DATE_FIELD_RE.sub(r"\1year", part, count=1))
        else:
            out.append(part)
    return ",".join(out)


def _commands(text: str) -> list[tuple[str, str, str, str]]:
    """Return (key, type, original text, body) for each `\\bib` command, in file order.

    The body is the text between the braces of the fields, without them.
    """
    commands: list[tuple[str, str, str, str]] = []
    for match in _BIB_START_RE.finditer(text):
        key, entry_type = match.group(1).strip(), match.group(2).strip()
        open_index = match.end() - 1
        close = _closing_brace(text, open_index)
        if close is None:
            raise ValueError(f"amsrefs entry {key!r} has no closing brace")
        original = text[match.start() : close + 1]
        commands.append((key, entry_type, original, text[open_index + 1 : close]))
    return commands


def amsrefs_entry_texts(text: str) -> dict[str, str]:
    """Return the original text of each `\\bib` command, by citation key."""
    return {key: original for key, _, original, _ in _commands(text)}


def amsrefs_to_bibtex(text: str) -> str:
    """Convert the `\\bib` commands of an amsrefs bibliography to BibTeX entries.

    Args:
        text: The text of the `.bbl` file.

    Returns:
        The BibTeX entries, one after the other, in file order.

    Raises:
        ValueError: If a `\\bib` command has no closing brace.
    """
    return "".join(
        f"@{entry_type.lower()}{{{key},{_normalize_fields(body)}}}\n"
        for key, entry_type, _, body in _commands(text)
    )


def parse_amsrefs_text(text: str, source_file: str, sha: str) -> SourceRecord:
    """Parse the entries of an amsrefs `.bbl` text.

    The `raw_text` of each entry is its original `\\bib` command.

    Args:
        text: The text of the `.bbl` file.
        source_file: File name stored in each entry.
        sha: SHA-256 of the file as it is (the bytes the text came from).

    Returns:
        A SourceRecord with extraction_method "amsrefs".

    Raises:
        ValueError: If the text has no `\\bib` command.
        pybtex.scanner.PybtexError: If the converted entries cannot be parsed.
    """
    converted = amsrefs_to_bibtex(text)
    if not converted:
        raise ValueError("no amsrefs \\bib command in the text")
    record = parse_bibtex_bytes(
        converted.encode("utf-8"),
        source_file,
        sha,
        allow_relaxed=False,
        extraction_method="amsrefs",
    )
    record.parser_version = PARSER_VERSION
    originals = amsrefs_entry_texts(text)
    for entry in record.entries:
        entry.raw_text = originals.get(entry.key)
    return record


def parse_amsrefs_file(path: Path) -> SourceRecord:
    """Parse one amsrefs `.bbl` file.

    Args:
        path: Path of the `.bbl` file.

    Returns:
        A SourceRecord with extraction_method "amsrefs".

    Raises:
        OSError: If the file cannot be read.
        ValueError: If the file has no `\\bib` command.
    """
    data = path.read_bytes()
    return parse_amsrefs_text(decode_bibtex(data), path.name, sha256_of_bytes(data))
