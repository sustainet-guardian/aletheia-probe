# SPDX-License-Identifier: MIT
"""Build a dataset from evidence: all venues of each acronym, with evidence.

Within one acronym, names are grouped into venues:

- names with the same `venue_key` are one venue (editions fall together);
- names that one source record gives together (a DBLP series, an OpenAlex
  source) are one venue, even if their keys differ.

Nothing is selected or discarded. An acronym with several venues keeps all
of them, each with its evidence per source.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable
from typing import Any

from aletheia_probe.normalizer import venue_key
from aletheia_probe.venue_names import MIN_KEY_LENGTH, is_acronym, words_removed

from .evidence import Evidence


DATASET_FORMAT = "aletheia-acronyms"
DATASET_SCHEMA_VERSION = 1
MAX_NAMES_PER_VENUE = 10


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, item: str) -> str:
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: str, right: str) -> None:
        left_root, right_root = self.find(left), self.find(right)
        if left_root != right_root:
            self.parent[max(left_root, right_root)] = min(left_root, right_root)


def _display_name(group: list[tuple[Evidence, str]]) -> list[str]:
    """Names of a venue, best first.

    The best name has the key with the most evidence; among the names with
    that key, the one `venue_key` changes least (no year or ordinal), then
    the most frequent.
    """
    key_weight: Counter[str] = Counter()
    names: Counter[str] = Counter()
    key_of: dict[str, str] = {}
    for item, key in group:
        key_weight[key] += item.count
        names[item.name] += item.count
        key_of[item.name] = key

    def rank(name: str) -> tuple[int, int, int, int, str]:
        return (
            -key_weight[key_of[name]],
            words_removed(name),
            -names[name],
            len(name),
            name,
        )

    return sorted(names, key=rank)


def _venues(items: list[tuple[Evidence, str]]) -> list[dict[str, Any]]:
    """Group the (evidence, key) pairs of one acronym into venues."""
    groups = _UnionFind()
    first_key_of_record: dict[tuple[str, str], str] = {}
    for item, key in items:
        groups.find(key)
        record = (item.source, item.record)
        if record in first_key_of_record:
            groups.union(first_key_of_record[record], key)
        else:
            first_key_of_record[record] = key

    members: dict[str, list[tuple[Evidence, str]]] = defaultdict(list)
    for item, key in items:
        members[groups.find(key)].append((item, key))

    venues = []
    for group in members.values():
        entity_types: Counter[str] = Counter()
        records: dict[str, set[str]] = defaultdict(set)
        counts: Counter[str] = Counter()
        issns: set[str] = set()
        for item, _key in group:
            issns.update(item.issns)
            entity_types[item.entity_type] += item.count
            records[item.source].add(item.record)
            counts[item.source] += item.count
        names = _display_name(group)
        venues.append(
            {
                "name": names[0],
                "keys": sorted({key for _item, key in group}),
                "names": names[:MAX_NAMES_PER_VENUE],
                "entity_types": dict(sorted(entity_types.items())),
                "issns": sorted(issns),
                "evidence": {
                    source: {"records": len(records[source]), "count": counts[source]}
                    for source in sorted(records)
                },
            }
        )
    venues.sort(key=lambda venue: (-_weight(venue), venue["name"]))
    return venues


def _weight(venue: dict[str, Any]) -> int:
    return sum(item["count"] for item in venue["evidence"].values())


def build_dataset(
    evidence: Iterable[Evidence], licenses: Collection[str] | None = None
) -> dict[str, Any]:
    """Build the dataset from evidence.

    Args:
        evidence: Evidence from one or more sources.
        licenses: SPDX identifiers to include; None includes all.

    Returns:
        The dataset as a JSON-serializable dict.
    """
    by_acronym: dict[str, list[tuple[Evidence, str]]] = defaultdict(list)
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    sources: dict[str, dict[str, Any]] = {}
    for item in evidence:
        if licenses is not None and item.license not in licenses:
            continue
        key = venue_key(item.name).key
        if len(key) < MIN_KEY_LENGTH or not is_acronym(item.acronym):
            continue
        folded = item.acronym.casefold()
        by_acronym[folded].append((item, key))
        spellings[folded][item.acronym] += item.count
        source = sources.setdefault(
            item.source, {"license": item.license, "evidence": 0}
        )
        source["evidence"] += 1

    acronyms = []
    for folded in sorted(by_acronym):
        spelling = sorted(spellings[folded].items(), key=lambda s: (-s[1], s[0]))[0]
        acronyms.append({"acronym": spelling[0], "venues": _venues(by_acronym[folded])})

    return {
        "format": DATASET_FORMAT,
        "schema_version": DATASET_SCHEMA_VERSION,
        "licenses": sorted({source["license"] for source in sources.values()}),
        "sources": dict(sorted(sources.items())),
        "acronyms": acronyms,
    }
