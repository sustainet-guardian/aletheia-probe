# SPDX-License-Identifier: MIT
"""Read the `\\bibitem` entries of a `thebibliography` environment.

A `\\bibitem` has no fields. Identifiers (DOI, arXiv identifier, ISSN) and the
year are found with fixed regular expressions. The venue name is a heuristic
(italic markup first, then the text after the title). Every value records how
it was found in `field_origin`, and the raw text is kept in every entry.

The rules are fixed and versioned by PARSER_VERSION. No language model is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .identity import identity_basis
from .record import Entry, SourceRecord, sha256_of_bytes


PARSER_VERSION = "0.1.0"

_ENV_RE = re.compile(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", re.S)
_ITEM_RE = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}")
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>{}]+")
_ARXIV_RE = re.compile(
    r"(?:arXiv:\s*|arxiv\.org/abs/)(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE
)
_ISSN_RE = re.compile(r"(?<![\d-])(\d{4})-(\d{3}[\dXx])(?![\d-])")
_YEAR_RE = re.compile(r"(?<![\d.])((?:19|20)\d{2})[a-z]?(?![\d])")
_URL_RE = re.compile(r"https?://[^\s}\"<>]+")
_ITALIC_RE = re.compile(r"\\(?:emph|textit)\{([^{}]+)\}")
_TRAILING = ".,;:)]}'\""


@dataclass
class BibitemItem:
    """One `\\bibitem` as found in the source text."""

    key: str
    raw_text: str


_COMMENT_RE = re.compile(r"(?<!\\)%.*$", re.MULTILINE)


def _strip_comments(text: str) -> str:
    """Remove LaTeX comments (an unescaped % up to the end of the line)."""
    return _COMMENT_RE.sub("", text)


def find_bibitems(text: str) -> list[BibitemItem]:
    """Return the `\\bibitem` items of the first `thebibliography` environment.

    Args:
        text: The full text of a `.tex` or `.bbl` file.

    Returns:
        The items in file order.

    Raises:
        ValueError: If the text has no `thebibliography` environment. The file is
            not skipped silently.
    """
    env = _ENV_RE.search(text)
    if env is None:
        raise ValueError("no thebibliography environment found")
    body = _strip_comments(env.group(0))
    matches = list(_ITEM_RE.finditer(body))
    items: list[BibitemItem] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        raw = body[match.end() : end]
        raw = raw.replace("\\end{thebibliography}", "").strip()
        items.append(BibitemItem(key=match.group(1), raw_text=raw))
    return items


def _strip_trailing(value: str) -> str:
    return value.rstrip(_TRAILING)


def _valid_issn(digits: str) -> bool:
    """Check the ISSN check digit of e.g. '01389130' (8 characters, no hyphen)."""
    body, check = digits[:7], digits[7].upper()
    total = sum(int(d) * (8 - i) for i, d in enumerate(body))
    check_value = (11 - total % 11) % 11
    expected = "X" if check_value == 10 else str(check_value)
    return check == expected


def _find_issn(raw: str) -> str | None:
    for match in _ISSN_RE.finditer(raw):
        left, right = match.group(1), match.group(2)
        if _valid_issn(left + right):
            return f"{left}-{right.upper()}"
    return None


def _plain(raw: str) -> str:
    """Remove markup that does not change the words, keep the words."""
    text = _ITALIC_RE.sub(r"\1", raw)
    text = text.replace("~", " ").replace("{", "").replace("}", "")
    text = re.sub(r"\\newblock\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _journal_from_italic(raw: str, after: int) -> str | None:
    for match in _ITALIC_RE.finditer(raw, after):
        candidate = match.group(1).strip()
        if candidate:
            return candidate
    return None


def _journal_from_plain(text: str) -> str | None:
    """Heuristic: after 'Title. ', the journal runs up to the first comma + digit."""
    parts = text.split(". ", 1)
    if len(parts) < 2:
        return None
    rest = parts[1]
    candidate = re.split(r",\s*(?=\d|\(|pp?\.|vol)", rest, maxsplit=1)[0]
    candidate = _strip_trailing(candidate.strip())
    if not candidate or len(candidate) > 200:
        return None
    return candidate


def parse_item(item: BibitemItem, source_file: str, sha: str) -> Entry:
    """Turn one `\\bibitem` into a normalized entry.

    Args:
        item: The item with its key and raw text.
        source_file: Name of the file the item came from (for the record).
        sha: SHA-256 of the file.

    Returns:
        An Entry with fields, their origin, identity basis and raw text.
    """
    raw = item.raw_text
    origin: dict[str, str] = {}
    fields: dict[str, str | None] = {}

    # Identifiers, found first so that their digits do not count as a year.
    doi_match = _DOI_RE.search(raw)
    doi = _strip_trailing(doi_match.group(0)) if doi_match else None
    arxiv_match = _ARXIV_RE.search(raw)
    arxiv_id = arxiv_match.group(1) if arxiv_match else None
    issn = _find_issn(raw)
    url_match = _URL_RE.search(raw)
    url = _strip_trailing(url_match.group(0)) if url_match else None

    spans: list[tuple[int, int]] = []
    for pattern in (_DOI_RE, _ARXIV_RE, _URL_RE):
        spans.extend(m.span() for m in pattern.finditer(raw))
    masked_chars = list(raw)
    for start, end in spans:
        for i in range(start, end):
            masked_chars[i] = " "
    masked = "".join(masked_chars)
    year_match = _YEAR_RE.search(masked)
    year = year_match.group(1) if year_match else None

    journal: str | None = None
    journal_origin = "absent"
    if year_match:
        journal = _journal_from_italic(raw, year_match.end())
        if journal is not None:
            journal_origin = "markup"
        else:
            after_year = _plain(masked[year_match.end() :]).lstrip(" .)")
            journal = _journal_from_plain(after_year)
            if journal is not None:
                journal_origin = "heuristic"

    authors: str | None = None
    if year_match:
        head = _plain(raw[: year_match.start()]).rstrip(" (,")
        authors = head or None

    def put(name: str, value: str | None, origin_if_set: str) -> None:
        fields[name] = value
        origin[name] = origin_if_set if value is not None else "absent"

    put("journal", journal, journal_origin)
    put("booktitle", None, "absent")
    put("title", None, "absent")
    put("authors", authors, "heuristic")
    put("year", year, "pattern")
    put("doi", doi, "pattern")
    put("issn", issn, "pattern")
    put("url", url, "pattern")
    put("publisher", None, "absent")
    put("arxiv_id", arxiv_id, "pattern")

    basis = identity_basis(
        doi=doi,
        issn=issn,
        arxiv_id=arxiv_id,
        venue_name=journal,
    )
    return Entry(
        key=item.key,
        source_kind="bibitem",
        source_file=source_file,
        source_sha256=sha,
        entry_type=None,
        fields=fields,
        field_origin=origin,
        identity_basis=basis,
        raw_text=raw,
    )


def parse_bibitem_file(path: Path) -> SourceRecord:
    """Parse the `\\bibitem` entries of one `.tex` or `.bbl` file.

    Args:
        path: Path of the file.

    Returns:
        A SourceRecord with one Entry per `\\bibitem`, in file order.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If the file has no `thebibliography` environment.
    """
    data = path.read_bytes()
    sha = sha256_of_bytes(data)
    text = data.decode("utf-8", errors="strict")
    record = SourceRecord(extraction_method="bibitem", parser_version=PARSER_VERSION)
    for item in find_bibitems(text):
        record.entries.append(parse_item(item, path.name, sha))
    return record
