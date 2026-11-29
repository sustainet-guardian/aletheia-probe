# SPDX-License-Identifier: MIT
"""Read a biblatex `.bbl` file (format 2.x or 3.x) into normalized records.

A biblatex `.bbl` is the bibliography that biber produced from the `.bib` file.
Each entry is written as `\\entry{key}{type}{options} ... \\endentry`, with the
fields as `\\field{name}{value}`, the identifiers (DOI, URL, eprint) as
`\\verb{name} \\verb value \\endverb`, and the people as `\\name{...}` lists.

The reader is deliberately small. It reads the fields and people that the
normalized record needs, and it keeps the file hash and format version. Every
value comes from a field of the file, so each field origin is "structured".
"""

from __future__ import annotations

import re
from pathlib import Path

from .identity import identity_basis
from .record import Entry, SourceRecord, sha256_of_bytes


PARSER_VERSION = "0.1.0"

_ENTRY_START = re.compile(r"\\entry\{")
_FIELD_RE = re.compile(r"\\field(?:\[[^\]]*\])?\{(\w+)\}\{")
_NAME_RE = re.compile(r"\\name\{(\w+)\}\{\d+\}\{[^{}]*\}\{")
_VERB_RE = re.compile(r"\\verb\{(\w+)\}\s*\\verb\s+(.*?)\s*\\endverb", re.DOTALL)
_VERSION_RE = re.compile(r"biblatex bbl format version ([0-9.]+)")
_MACRO_RE = re.compile(r"\\bib[a-z]+\b")
_FIELD_MAP = {
    "journaltitle": "journal",
    "journal": "journal",
    "booktitle": "booktitle",
    "title": "title",
    "year": "year",
    "doi": "doi",
    "issn": "issn",
    "url": "url",
    "publisher": "publisher",
}


def read_group(text: str, pos: int) -> tuple[str, int]:
    """Return the content of the brace group that starts at text[pos] and its end.

    Args:
        text: The text.
        pos: Index of the opening brace.

    Returns:
        The content between the braces, and the index after the closing brace.

    Raises:
        ValueError: If the group is not closed.
    """
    if pos >= len(text) or text[pos] != "{":
        raise ValueError(f"expected '{{' at position {pos}")
    depth = 0
    i = pos
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[pos + 1 : i], i + 1
        i += 1
    raise ValueError("unclosed brace group")


def _top_groups(content: str) -> list[str]:
    """Return the top-level brace groups of a text, in order."""
    groups: list[str] = []
    i = 0
    while i < len(content):
        if content[i] == "{":
            group, i = read_group(content, i)
            groups.append(group)
        else:
            i += 1
    return groups


def _people(content: str) -> list[str]:
    """Return 'Family, Given' for each name item of a name list."""
    names: list[str] = []
    for item in _top_groups(content):
        parts = _top_groups(item)
        if len(parts) < 4 or not parts[0].startswith("hash="):
            continue
        family = _clean(parts[1])
        given = _clean(parts[3])
        if family:
            names.append(f"{family}, {given}" if given else family)
    return names


def _clean(value: str) -> str:
    text = _MACRO_RE.sub("", value)
    text = text.replace("~", " ").replace("{", "").replace("}", "")
    text = text.replace("\\&", "&").replace("\\%", "%").replace("\\_", "_")
    return re.sub(r"\s+", " ", text).strip()


def _parse_entry(
    key: str, entry_type: str, body: str, source_file: str, sha: str
) -> Entry:
    raw_fields: dict[str, str] = {}
    people: dict[str, str] = {}
    for match in _FIELD_RE.finditer(body):
        value, _ = read_group(body, match.end() - 1)
        raw_fields.setdefault(match.group(1), _clean(value))
    for match in _NAME_RE.finditer(body):
        value, _ = read_group(body, match.end() - 1)
        names = _people(value)
        if names:
            people.setdefault(match.group(1), " and ".join(names))
    verbs: dict[str, str] = {}
    for match in _VERB_RE.finditer(body):
        verbs.setdefault(match.group(1), _clean(match.group(2)))

    fields: dict[str, str | None] = {
        "journal": None,
        "booktitle": None,
        "title": None,
        "year": None,
        "doi": None,
        "issn": None,
        "url": None,
        "publisher": None,
        "authors": people.get("author"),
        "arxiv_id": None,
    }
    origin: dict[str, str] = {}
    for source_name, target in _FIELD_MAP.items():
        if fields[target] is None and source_name in raw_fields:
            fields[target] = raw_fields[source_name] or None
    if fields["year"] is None and "date" in raw_fields:
        fields["year"] = raw_fields["date"][:4] or None
    if fields["doi"] is None and "doi" in verbs:
        fields["doi"] = verbs["doi"] or None
    if fields["url"] is None and "url" in verbs:
        fields["url"] = verbs["url"] or None
    if "eprint" in verbs and raw_fields.get("eprinttype", "").lower() == "arxiv":
        fields["arxiv_id"] = verbs["eprint"] or None
    if fields["arxiv_id"] is None and "eprint" in verbs:
        candidate = verbs["eprint"]
        if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", candidate):
            fields["arxiv_id"] = candidate

    for field_name, field_value in fields.items():
        origin[field_name] = "structured" if field_value is not None else "absent"

    venue = fields["journal"] or fields["booktitle"]
    return Entry(
        key=key,
        source_kind="bbl",
        source_file=source_file,
        source_sha256=sha,
        entry_type=entry_type.lower(),
        fields=fields,
        field_origin=origin,
        identity_basis=identity_basis(
            doi=fields["doi"],
            issn=fields["issn"],
            arxiv_id=fields["arxiv_id"],
            venue_name=venue,
        ),
    )


def parse_biblatex_text(text: str, source_file: str, sha: str) -> SourceRecord:
    """Parse the entries of a biblatex `.bbl` text.

    Args:
        text: The full text of the file.
        source_file: Name of the file (for the record).
        sha: SHA-256 of the file.

    Returns:
        A SourceRecord with one Entry per `\\entry`, in file order.

    Raises:
        ValueError: If an entry is not closed or the header is missing.
    """
    header = _VERSION_RE.search(text)
    if header is None:
        raise ValueError("not a biblatex bbl file (no format header)")
    record = SourceRecord(
        extraction_method="bbl_biblatex",
        parser_version=PARSER_VERSION,
        parse_mode="biblatex",
        parse_note=f"biblatex bbl format {header.group(1)}",
    )
    for start in _ENTRY_START.finditer(text):
        pos = start.end() - 1
        key, pos = read_group(text, pos)
        entry_type, pos = read_group(text, pos)
        _options, pos = read_group(text, pos)
        end = text.find("\\endentry", pos)
        if end == -1:
            raise ValueError(f"entry {key} is not closed by \\endentry")
        record.entries.append(
            _parse_entry(key, entry_type, text[pos:end], source_file, sha)
        )
    return record


def parse_biblatex_file(path: Path) -> SourceRecord:
    """Parse one biblatex `.bbl` file.

    Args:
        path: Path of the file.

    Returns:
        A SourceRecord with one Entry per `\\entry`.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If the file is not a biblatex bbl or is malformed.
    """
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return parse_biblatex_text(text, path.name, sha256_of_bytes(data))
