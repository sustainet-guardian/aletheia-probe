# SPDX-License-Identifier: MIT
"""Evidence from the ACL Anthology (CC BY 4.0, research datasets only).

The anthology's venue list (`venues.json`) gives each venue series its
acronym and full name ("ACL", "Annual Meeting of the Association for
Computational Linguistics"). Its BibTeX export (`anthology.bib.gz`) assigns
every volume to a venue through the anthology id: "2023.acl-long" (new
style, venue "acl") or "P17-1" (old style, letter "P" of venue "acl").

Per venue, the evidence is counted in volumes, like DBLP's. The volume
titles ("Proceedings of the 61st Annual Meeting of the ...") and journal
names are further names of the venue (count 0): they only link their keys.

The anthology is licensed CC BY 4.0, so this evidence belongs in research
datasets, not in the public CC0 dataset (`build --license CC0-1.0` leaves
it out). Both files are the ones aletheia-probe's `acl_anthology` backend
syncs:

    https://aclanthology.org/anthology.bib.gz
    https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/json/venues.json
"""

from __future__ import annotations

import gzip
import json
import re
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from aletheia_probe.bibtex_parser import BibtexParser
from aletheia_probe.venue_names import is_acronym, is_name

from ..evidence import Evidence


SOURCE = "acl"
LICENSE = "CC-BY-4.0"

BIBTEX_FILE = "anthology.bib.gz"
VENUES_FILE = "venues.json"

# The anthology's catch-all venue for workshops without a venue of their
# own (old-style letter "W"); its volumes are many different venues.
CATCH_ALL_VENUE = "ws"

_ENTRY_START = re.compile(r"^@(\w+)\{", re.MULTILINE)
_VENUE_FIELD_BY_ENTRY_TYPE = {
    "proceedings": "title",
    "inproceedings": "booktitle",
    "article": "journal",
}
# Volume id in an anthology URL: "2023.acl-long", "2023.tacl-1", "P17-1"
_NEW_STYLE_ID = re.compile(r"aclanthology\.org/(\d{4})\.([a-z0-9]+)-([a-z0-9]+)")
_OLD_STYLE_ID = re.compile(r"aclanthology\.org/([A-Z])(\d{2})-(\d)")


_FIELD = {
    name: re.compile(rf'^\s*{name}\s*=\s*"(.*?)",?\s*$', re.M | re.S | re.I)
    for name in ("url", *_VENUE_FIELD_BY_ENTRY_TYPE.values())
}


def _raw_field(entry: str, name: str) -> str | None:
    match = _FIELD[name].search(entry)
    return " ".join(match.group(1).split()) if match else None


def _clean(value: str) -> str:
    return BibtexParser._remove_nested_braces(value)


def volume_of(url: str, letters: dict[str, str]) -> tuple[str, str] | None:
    """The (venue slug, volume id) of an anthology URL, or None.

    Args:
        url: The `url` field of a BibTeX entry.
        letters: Old-style letter -> venue slug.
    """
    match = _NEW_STYLE_ID.search(url)
    if match:
        year, slug, volume = match.groups()
        return slug, f"{year}.{slug}-{volume}"
    match = _OLD_STYLE_ID.search(url)
    if match and match.group(1) in letters:
        letter, year, volume = match.groups()
        return letters[letter], f"{letter}{year}-{volume}"
    return None


def _entries(bibtex_text: str) -> Iterator[tuple[str, str]]:
    starts = [m.start() for m in _ENTRY_START.finditer(bibtex_text)]
    for begin, end in zip(starts, [*starts[1:], len(bibtex_text)], strict=True):
        entry = bibtex_text[begin:end]
        yield entry[1 : entry.index("{")].lower(), entry


def evidence_for_venues(venues: dict[str, Any], bibtex_text: str) -> list[Evidence]:
    """The acronym evidence of the anthology's venues and volumes."""
    letters = {
        str(venue["oldstyle_letter"]): slug
        for slug, venue in venues.items()
        if isinstance(venue, dict) and venue.get("oldstyle_letter")
    }
    volumes: dict[str, set[str]] = defaultdict(set)
    raw_titles: dict[str, dict[str, None]] = defaultdict(dict)  # ordered set
    for entry_type, entry in _entries(bibtex_text):
        field = _VENUE_FIELD_BY_ENTRY_TYPE.get(entry_type)
        url = _raw_field(entry, "url") if field else None
        located = volume_of(url, letters) if url else None
        if not field or not located:
            continue
        slug, volume = located
        volumes[slug].add(volume)
        raw_title = _raw_field(entry, field)
        if raw_title:
            raw_titles[slug][raw_title] = None

    # Many papers share a volume title: clean each distinct one once.
    titles: dict[str, dict[str, None]] = defaultdict(dict)
    for slug, raws in raw_titles.items():
        for raw in raws:
            title = _clean(raw)
            if title and is_name(title):
                titles[slug][title] = None

    evidence: list[Evidence] = []
    for slug, venue in sorted(venues.items()):
        if slug == CATCH_ALL_VENUE or not isinstance(venue, dict):
            continue
        acronym = str(venue.get("acronym") or "").strip()
        name = " ".join(str(venue.get("name") or "").split())
        if not is_acronym(acronym) or not is_name(name):
            continue
        entity_type = "journal" if venue.get("type") == "journal" else "conference"
        names = [(name, max(1, len(volumes[slug])))]
        names += [(title, 0) for title in titles[slug] if title != name]
        evidence.extend(
            Evidence(
                acronym=acronym,
                name=venue_name,
                entity_type=entity_type,
                source=SOURCE,
                license=LICENSE,
                record=f"acl:{slug}",
                count=count,
            )
            for venue_name, count in names
        )
    return evidence


def extract(input_dir: Path) -> Iterator[Evidence]:
    """Yield the acronym evidence of the anthology.

    Args:
        input_dir: Directory holding `anthology.bib.gz` and `venues.json`.
    """
    venues = json.loads((input_dir / VENUES_FILE).read_text(encoding="utf-8"))
    with gzip.open(input_dir / BIBTEX_FILE, "rt", encoding="utf-8") as f:
        bibtex_text = f.read()
    if not isinstance(venues, dict):
        raise ValueError(f"{input_dir / VENUES_FILE}: expected a JSON object")
    yield from evidence_for_venues(venues, bibtex_text)
