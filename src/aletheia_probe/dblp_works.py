# SPDX-License-Identifier: MIT
"""Index of the publications in the dblp dump, to find a cited work (#1309).

A venue name on a negative list can also be the name of another, legitimate
venue. Whether a citation means the listed venue is decided by the cited
work itself: if dblp holds it (outside CoRR, the arXiv mirror), it was
published in a venue that dblp indexes.

The publications are the cache table ``dblp_works``, on the configured cache
backend; the dblp source writes it while it parses the dump. A work is found by its
normalized title, confirmed by the surname of its first author when both are
known; without an exact title, by first author, year (±1) and a similar
title.

Titles and author names are normalized as in ``title_key.py`` of the
OpenAlex platform (table ``openalex_work_title``), so both sources give the
same keys for one citation.
"""

from __future__ import annotations

import codecs
import difflib
import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import latexcodec  # noqa: F401  (registers the "ulatex" codec)

from .cache.dblp_works_cache import DblpWorksCache


# Record types of the dump that are publications
WORK_TAGS = frozenset(
    {
        "article",
        "inproceedings",
        "proceedings",
        "book",
        "incollection",
        "phdthesis",
        "mastersthesis",
    }
)
# CoRR mirrors arXiv: a work there says nothing about where it was published.
EXCLUDED_VENUE_KEYS = frozenset({"journals/corr"})
SIMILAR_TITLE_RATIO = 0.9
YEAR_TOLERANCE = 1
_BATCH_ROWS = 100_000

_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9:-]*(?:\s[^<>]{0,200})?/?>")
_NON_WORD = re.compile(r"[\W_]+")
_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})
# dblp numbers homonymous authors: "Wei Wang 0001"
_DBLP_HOMONYM = re.compile(r"\s+\d{4}$")
_LATEX_COMMAND = re.compile(r"\\[A-Za-z]+")
_LATEX_GROUPING = re.compile(r"[{}$]")
_AUTHOR_SEPARATOR = re.compile(r"\s+and\s+|;\s*")
_DOI_IN_URL = re.compile(r"doi\.org/(10\.\S+)", re.IGNORECASE)


def normalize_title(title: str | None) -> str:
    """Normalized title ('' for none), as in the OpenAlex platform.

    Tags removed, HTML entities unescaped, NFKD without combining marks,
    casefolded, every run of non-word characters (and "_") one space.
    """
    if not title:
        return ""
    text = html.unescape(_TAG.sub("", title))
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return _NON_WORD.sub(" ", text.casefold()).strip()


def title_hash(title_norm: str) -> int:
    """Signed 64-bit integer of the first 8 bytes of MD5 of a normalized title."""
    digest = hashlib.md5(title_norm.encode("utf-8"), usedforsecurity=False).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def author_key(name: str | None) -> str:
    """Normalized surname of one author name ('' if none).

    "Last, First" gives the part before the comma, otherwise the whole name;
    generational suffixes are dropped; the last token is the key.
    """
    if not name:
        return ""
    part = name.split(",", 1)[0] if "," in name else name
    tokens = normalize_title(part).split()
    while tokens and tokens[-1] in _SUFFIXES:
        tokens.pop()
    return tokens[-1] if tokens else ""


def strip_latex(text: str | None) -> str:
    """BibTeX text as plain text ("{B}ayes" -> "Bayes", "Doll\\'{a}r" -> "Dollár").

    LaTeX accents and special letters become Unicode (as dblp writes names);
    other commands, braces and "$" are removed.
    """
    if not text:
        return ""
    try:
        # the stubs of codecs.decode know only the codecs of the standard library
        text = codecs.decode(text, "ulatex")  # type: ignore[call-overload]
    except ValueError:
        pass
    return _LATEX_GROUPING.sub("", _LATEX_COMMAND.sub(" ", text))


def first_author(authors: str | None) -> str | None:
    """The first name of an author list.

    BibTeX joins names with " and " ("A and B and C"); ``BibtexEntry.authors``
    joins them with "; " ("A; B; C").
    """
    if not authors:
        return None
    return strip_latex(_AUTHOR_SEPARATOR.split(authors, maxsplit=1)[0])


@dataclass(frozen=True)
class DblpWork:
    """A publication of the dump that matches a cited work."""

    key: str
    venue_key: str
    year: int | None
    doi: str | None


def work_row(tag: str, elem: Any) -> tuple[Any, ...] | None:
    """The index row of one record of the dump, None if it is not indexed."""
    if tag not in WORK_TAGS:
        return None
    key = elem.attrib.get("key", "")
    venue = key.rsplit("/", 1)[0]
    if not key or venue in EXCLUDED_VENUE_KEYS:
        return None
    title_elem = elem.find("title")
    title = normalize_title(
        "".join(title_elem.itertext()) if title_elem is not None else ""
    )
    if not title:
        return None
    year_text = (elem.findtext("year") or "").strip()
    authors = elem.findall("author") or elem.findall("editor")
    first = authors[0].text if authors else None
    doi = None
    for ee in elem.findall("ee"):
        match = _DOI_IN_URL.search(ee.text or "")
        if match:
            doi = match.group(1).lower()
            break
    return (
        key,
        venue,
        int(year_text) if year_text.isdigit() else None,
        title_hash(title),
        title,
        author_key(_DBLP_HOMONYM.sub("", first or "")),
        doi,
    )


class DblpWorksWriter:
    """Replaces the publications in the cache while the dump is read.

    Rows are written in batches, each in its own short transaction, so that
    other sources can write to the cache meanwhile. If the dump cannot be read
    to the end, the table is emptied (``abort``): it holds either all
    publications of a dump or none.
    """

    def __init__(self, cache: DblpWorksCache) -> None:
        self.cache = cache
        self.count = 0
        self._rows: list[tuple[Any, ...]] = []
        cache.clear()

    def add(self, tag: str, elem: Any) -> None:
        """Add one record of the dump, if it is an indexed publication."""
        row = work_row(tag, elem)
        if row is None:
            return
        self._rows.append(row)
        if len(self._rows) >= _BATCH_ROWS:
            self._flush()

    def _flush(self) -> None:
        if self._rows:
            self.cache.insert(self._rows)
            self.count += len(self._rows)
            self._rows.clear()

    def finish(self) -> None:
        """Write the remaining rows."""
        self._flush()

    def abort(self) -> None:
        """Remove what was written."""
        self._rows.clear()
        self.cache.clear()


class DblpWorksIndex:
    """Looks up cited works in the cache table of DBLP publications."""

    def __init__(self, cache: DblpWorksCache | None = None) -> None:
        self.cache = cache or DblpWorksCache()

    def exists(self) -> bool:
        """Whether the table holds publications (dblp_venues was synced)."""
        return self.cache.has_works()

    def find(
        self, title: str | None, authors: str | None, year: str | int | None
    ) -> list[DblpWork]:
        """The publications that match a cited work, given as in BibTeX.

        The exact normalized title is confirmed by the first author's surname
        when both sides know it; no year filter, as years of preprints and
        proceedings differ. Without an exact title, works of the same first
        author within ±1 year whose title is similar count.
        """
        title_norm = normalize_title(strip_latex(title))
        if not title_norm:
            return []
        author = author_key(first_author(authors))
        works = [
            DblpWork(key, venue, work_year, doi)
            for key, venue, work_year, doi, work_author in self.cache.by_title(
                title_hash(title_norm), title_norm
            )
            if not author or not work_author or author == work_author
        ]
        year_value = _year(year)
        if works or not author or year_value is None:
            return works
        return [
            DblpWork(key, venue, work_year, doi)
            for key, venue, work_year, doi, work_title in self.cache.by_author(
                author, year_value - YEAR_TOLERANCE, year_value + YEAR_TOLERANCE
            )
            if difflib.SequenceMatcher(None, title_norm, work_title).ratio()
            >= SIMILAR_TITLE_RATIO
        ]


def _year(value: str | int | None) -> int | None:
    if isinstance(value, int):
        return value
    text = (value or "").strip()
    return int(text) if text.isdigit() else None
