# SPDX-License-Identifier: MIT
"""Read the `\\bibitem` entries of a `thebibliography` environment.

A `\\bibitem` has no fields. Identifiers (DOI, arXiv identifier, ISSN) and the
year are found with fixed regular expressions. The venue name is found by
fixed rules, tried in this order, and the first rule that matches is used:

1. italic LaTeX markup (`\\emph{}`, `\\textit{}`, `{\\em }`, `{\\it }`, `{\\sl }`);
2. the text before a bold volume (`{\\bf 12}`, `\\textbf{12}`);
3. the text before a comma and a page or volume number;
4. the text after the title (the first sentence).

Rules 2 to 4 are heuristics. Every value records how it was found in
`field_origin`, and the raw text is kept in every entry. The parser states
facts only (which identifiers are present). Whether an entry is assessed is
decided by the assessment step, not here.

The rules are fixed and versioned by PARSER_VERSION. No language model is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .identity import identity_basis
from .record import Entry, SourceRecord, sha256_of_bytes


PARSER_VERSION = "0.4.2"

_ENV_RE = re.compile(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", re.S)
_ITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\]\s*)?\{([^}]+)\}")
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>{}]+")
# New-style identifiers, also as a macro argument: "\mn@eprint {arXiv} {1509.08473}".
_ARXIV_RE = re.compile(
    r"(?:arXiv:\s*|arxiv\.org/abs/|arXiv\}\s*\{\s*)(\d{4}\.\d{4,5})(?:v\d+)?",
    re.IGNORECASE,
)
# Old-style identifiers such as hep-th/0403127. The archive name must be a known
# arXiv archive and the number has seven digits, so no marker is needed. This also
# catches misspelt markers such as "Arxive: gr-qc/0012104".
_ARXIV_ARCHIVES = (
    "astro-ph|cond-mat|gr-qc|hep-ex|hep-lat|hep-ph|hep-th|math-ph|nlin|nucl-ex|"
    "nucl-th|physics|quant-ph|q-bio|q-fin|stat|math|cs"
)
_ARXIV_OLD_RE = re.compile(
    rf"(?<![A-Za-z0-9.-])((?:{_ARXIV_ARCHIVES})(?:\.[A-Za-z]{{2}})?/\d{{7}})(?!\d)",
    re.IGNORECASE,
)
_ISSN_RE = re.compile(r"(?<![\d-])(\d{4})-(\d{3}[\dXx])(?![\d-])")
_YEAR_RE = re.compile(r"(?<![\d.])((?:19|20)\d{2})[a-z]?(?![\d])")
_URL_RE = re.compile(r"https?://[^\s}\"<>]+")
_ITALIC_RE = re.compile(
    r"\\(?:emph|textit|textsl)\{([^{}]+)\}|\{\\(?:em|it|sl)\s+([^{}]+?)\}"
)
_BOLD_VOLUME_RE = re.compile(r"\{\\bf\b|\\textbf\{")
_COMMA_VOLUME_RE = re.compile(r",\s*([A-Za-z][^,(){}]*?)\s+\d+[A-Za-z]?\s*,")
_TRAILING = ".,;:)]}'\""
_COMMENT_RE = re.compile(r"(?<!\\)%.*$", re.MULTILINE)
_ASTRO_RE = re.compile(r"\b(?:19|20)\d{2}[a-z]?,\s*([A-Za-z][^,]*?),\s*\d")
_COLOR_RE = re.compile(r"\\color\{[^}]*\}")
_MAX_VENUE_WORDS = 6
_BIBINFO_JOURNAL_RE = re.compile(r"\\bibinfo\{journal\}\{([^{}]+)\}")
_VOLUME_AFTER_RE = re.compile(r"\s*,?\s*(?:\{\\bf\b|\\textbf\{|\d|\()")
# Journal macros of common class files (AASTeX, A&A, MNRAS, Physical Review).
# A fixed table, so the result does not depend on the machine.
_JOURNAL_MACROS = {
    "aap": "A&A",
    "aj": "AJ",
    "apj": "ApJ",
    "apjl": "ApJL",
    "apjs": "ApJS",
    "mnras": "MNRAS",
    "nat": "Nature",
    "physrep": "Phys. Rep.",
    "prd": "Phys. Rev. D",
    "pra": "Phys. Rev. A",
    "prl": "Phys. Rev. Lett.",
}
_MACRO_RE = re.compile(r"\\([a-z]+)(?![a-zA-Z])")


@dataclass
class BibitemItem:
    """One `\\bibitem` as found in the source text."""

    key: str
    raw_text: str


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
        raise ValueError(
            "no complete thebibliography environment (missing \\begin or \\end)"
        )
    body = _strip_comments(env.group(0))
    matches = list(_ITEM_RE.finditer(body))
    items: list[BibitemItem] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        raw = body[match.end() : end]
        raw = raw.replace("\\end{thebibliography}", "").strip()
        items.append(BibitemItem(key=match.group(1), raw_text=raw))
    return items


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


def _italic_text(match: re.Match[str]) -> str:
    return match.group(1) or match.group(2) or ""


def _plain(raw: str) -> str:
    """Remove markup that does not change the words, keep the words."""
    text = _COLOR_RE.sub("", raw)
    text = _ITALIC_RE.sub(_italic_text, text)
    text = text.replace("\\/", "").replace("\\ ", " ")
    text = text.replace("~", " ").replace("{", "").replace("}", "")
    text = re.sub(r"\\newblock\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _clean_venue(value: str) -> str | None:
    """Turn a raw venue fragment into a name, or None if it does not look like one.

    A venue name has at most a few words. A longer fragment is a title or a
    piece of an author list, and a fragment with a LaTeX command is macro
    output we do not decode. Both give None.
    """
    name = _plain(value)
    name = re.sub(r"arXiv:?\s*\S+", "", name, flags=re.IGNORECASE)
    name = name.strip(" ,;:")
    if len(name) < 3 or "\\" in name or not re.search(r"[A-Za-z]{3}", name):
        return None
    if len(name.split()) > _MAX_VENUE_WORDS:
        return None
    return name


def _journal_from_italic(raw: str) -> str | None:
    """An italic name is a journal only if a volume follows it (not a title)."""
    for match in _ITALIC_RE.finditer(raw):
        if not _VOLUME_AFTER_RE.match(raw, match.end()):
            continue
        candidate = _clean_venue(_italic_text(match))
        if candidate is not None:
            return candidate
    return None


def _journal_from_bibinfo(raw: str) -> str | None:
    match = _BIBINFO_JOURNAL_RE.search(raw)
    if match is None:
        return None
    return _clean_venue(match.group(1))


def _journal_from_macro(raw: str) -> str | None:
    for match in _MACRO_RE.finditer(raw):
        name = _JOURNAL_MACROS.get(match.group(1))
        if name is not None:
            return name
    return None


def _journal_from_bold_volume(masked: str) -> str | None:
    match = _BOLD_VOLUME_RE.search(masked)
    if match is None:
        return None
    before = masked[: match.start()]
    fragment = re.split(r"''|,\s*", before)[-1]
    return _clean_venue(fragment)


def _journal_from_comma_volume(masked: str) -> str | None:
    match = _COMMA_VOLUME_RE.search(_plain(masked))
    if match is None:
        return None
    return _clean_venue(match.group(1))


def _journal_astro(masked: str) -> str | None:
    """Astronomy style: 'Author, 1996, ApJ, 473, 651' (journal after the year)."""
    match = _ASTRO_RE.search(_plain(masked))
    if match is None:
        return None
    return _clean_venue(match.group(1))


def _journal_after_title(after_year: str) -> str | None:
    """The journal runs up to the first comma followed by a digit or a parenthesis."""
    parts = after_year.split(". ", 1)
    if len(parts) < 2:
        return None
    rest = parts[1]
    candidate = re.split(r",\s*(?=\d|\(|pp?\.|vol)", rest, maxsplit=1)[0]
    return _clean_venue(candidate)


def _journal(raw: str, masked: str, year_end: int | None) -> tuple[str | None, str]:
    """Return the venue name and how it was found (see the module docstring)."""
    italic = _journal_from_italic(raw)
    if italic is not None:
        return italic, "markup"
    bibinfo = _journal_from_bibinfo(raw)
    if bibinfo is not None:
        return bibinfo, "markup"
    macro = _journal_from_macro(raw)
    if macro is not None:
        return macro, "macro"
    for rule in (_journal_from_bold_volume, _journal_from_comma_volume, _journal_astro):
        found = rule(masked)
        if found is not None:
            return found, "heuristic"
    if year_end is not None:
        after = _plain(masked[year_end:]).lstrip(" .)")
        title_based = _journal_after_title(after)
        if title_based is not None:
            return title_based, "heuristic"
    return None, "absent"


def _strip_trailing(value: str) -> str:
    return value.rstrip(_TRAILING)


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

    # Identifiers first, so that their digits do not count as a year.
    doi_match = _DOI_RE.search(raw)
    doi = _strip_trailing(doi_match.group(0)) if doi_match else None
    arxiv_match = _ARXIV_RE.search(raw) or _ARXIV_OLD_RE.search(raw)
    arxiv_id = arxiv_match.group(1) if arxiv_match else None
    issn = _find_issn(raw)
    url_match = _URL_RE.search(raw)
    url = _strip_trailing(url_match.group(0)) if url_match else None

    spans: list[tuple[int, int]] = []
    for pattern in (_DOI_RE, _ARXIV_RE, _ARXIV_OLD_RE, _URL_RE):
        spans.extend(m.span() for m in pattern.finditer(raw))
    masked_chars = list(raw)
    for start, end in spans:
        for i in range(start, end):
            masked_chars[i] = " "
    masked = "".join(masked_chars)
    year_match = _YEAR_RE.search(masked)
    year = year_match.group(1) if year_match else None

    journal, journal_origin = _journal(
        raw, masked, year_match.end() if year_match else None
    )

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


def _decode(data: bytes) -> str:
    """Decode UTF-8; fall back to Latin-1, which never fails.

    Older TeX sources are often Latin-1. The fallback is fixed, so the result
    does not depend on the machine.
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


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
    text = _decode(data)
    record = SourceRecord(extraction_method="bibitem", parser_version=PARSER_VERSION)
    for item in find_bibitems(text):
        record.entries.append(parse_item(item, path.name, sha))
    return record
