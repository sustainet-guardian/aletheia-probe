# SPDX-License-Identifier: MIT
"""Normalized reference records (schema version 1).

One record describes one bibliography source file, with its entries. The
output of the parsers is one JSON object per line (JSON Lines).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


SCHEMA_VERSION = "1"

# Where a field value comes from.
#   structured: the source has the field as a field (BibTeX field).
#   markup:     taken from LaTeX markup, e.g. an italic journal name.
#   heuristic:  guessed from the text by a pattern rule.
#   pattern:    an identifier found by a fixed regular expression.
#   absent:     the field is not in the source (value is null).
FieldOrigin = str

# What the entry is identified by.
#   doi, issn, arxiv: a stable identifier is present.
#   name_only:        only a venue name is known.
#   none:             no identifier and no venue name is known.
IdentityBasis = str


@dataclass
class Entry:
    """One reference entry of a source file."""

    key: str
    source_kind: str  # "bib", "bbl" or "bibitem"
    source_file: str
    source_sha256: str
    entry_type: str | None
    fields: dict[str, str | None]
    field_origin: dict[str, FieldOrigin]
    identity_basis: IdentityBasis
    raw_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable form of the entry."""
        data: dict[str, Any] = {
            "key": self.key,
            "source_kind": self.source_kind,
            "source_file": self.source_file,
            "source_sha256": self.source_sha256,
            "entry_type": self.entry_type,
            "fields": self.fields,
            "field_origin": self.field_origin,
            "identity_basis": self.identity_basis,
        }
        if self.raw_text is not None:
            data["raw_text"] = self.raw_text
        return data


@dataclass
class SourceRecord:
    """All entries of one source file, plus the parser that produced them."""

    extraction_method: str  # "bib" or "bibitem"
    parser_version: str
    entries: list[Entry] = field(default_factory=list)
    nocite_star: bool = False
    parse_mode: str | None = None  # "strict" or "relaxed", for BibTeX
    parse_note: str | None = None  # why a fallback was used, for BibTeX

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable form of the record."""
        data: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "extraction_method": self.extraction_method,
            "parser_version": self.parser_version,
            "nocite_star": self.nocite_star,
            "entries": [entry.to_dict() for entry in self.entries],
        }
        if self.parse_mode is not None:
            data["parse_mode"] = self.parse_mode
        if self.parse_note is not None:
            data["parse_note"] = self.parse_note
        return data

    def to_json_line(self) -> str:
        """Return the record as one line of JSON, with stable key order."""
        return json.dumps(
            self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )


def sha256_of_bytes(data: bytes) -> str:
    """Return the hex SHA-256 digest of the given bytes."""
    return hashlib.sha256(data).hexdigest()
