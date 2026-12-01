# SPDX-License-Identifier: MIT
"""Tests for AcronymCache: venues of an acronym from an ap-acronym dataset."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from aletheia_probe.cache import AcronymCache
from aletheia_probe.cache.acronym_cache import validate_dataset
from aletheia_probe.cache.schema import init_database


def dataset(*entries: dict[str, Any]) -> dict[str, Any]:
    """A dataset in the format ap-acronym writes."""
    return {
        "format": "aletheia-acronyms",
        "schema_version": 1,
        "licenses": ["CC0-1.0"],
        "sources": {"dblp": {"license": "CC0-1.0", "evidence": 1}},
        "acronyms": list(entries),
    }


def venue(
    name: str,
    entity_type: str,
    count: int,
    *,
    keys: list[str] | None = None,
    issns: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "keys": keys or [],
        "names": [name],
        "entity_types": {entity_type: count},
        "issns": issns or [],
        "evidence": {"dblp": {"records": 1, "count": count}},
    }


DATASET = dataset(
    {
        "acronym": "CCS",
        "venues": [
            venue(
                "ACM Conference on Computer and Communications Security",
                "conference",
                20,
                keys=["acm sigsac conference on computer and communications security"],
            ),
            venue("Cell Communication and Signaling", "journal", 1),
            venue(
                "International Symposium on Community-centric Systems", "conference", 1
            ),
        ],
    },
    {
        "acronym": "TOSN",
        "venues": [
            venue(
                "ACM Transactions on Sensor Networks",
                "journal",
                3,
                keys=["acm trans sens networks"],
                issns=["1550-4859", "1550-4867"],
            )
        ],
    },
)


@pytest.fixture
def cache(tmp_path: Path) -> AcronymCache:
    db_path = tmp_path / "cache.db"
    init_database(db_path)
    return AcronymCache(db_path)


@pytest.fixture
def loaded(cache: AcronymCache) -> AcronymCache:
    assert cache.import_dataset(DATASET, dataset="test.json") == 4
    return cache


class TestImport:
    @pytest.mark.parametrize(
        "data",
        [
            [],
            {"acronyms": []},
            {"format": "aletheia-acronyms", "schema_version": 2, "acronyms": []},
            {"format": "aletheia-acronyms", "schema_version": 1},
        ],
    )
    def test_rejects_other_formats(self, cache: AcronymCache, data: Any) -> None:
        with pytest.raises(ValueError):
            cache.import_dataset(data)

    def test_validate_returns_entries(self) -> None:
        assert len(validate_dataset(DATASET)) == 2

    def test_skips_incomplete_venues(self, cache: AcronymCache) -> None:
        data = dataset({"acronym": "X", "venues": [{"name": "Only a name"}]})
        assert cache.import_dataset(data) == 0

    def test_reimport_replaces_venue_with_its_keys(self, loaded: AcronymCache) -> None:
        assert loaded.import_dataset(DATASET) == 4
        stats = loaded.get_full_stats()
        assert stats["total_venues"] == 4
        # name key + extra key for CCS/ACM and TOSN, name key for the others
        assert stats["total_keys"] == 6
        assert stats["total_issns"] == 2


class TestLookup:
    def test_all_venues_of_an_acronym_most_evidence_first(
        self, loaded: AcronymCache
    ) -> None:
        venues = loaded.venues_for_acronym("ccs")
        assert [v.name for v in venues] == [
            "ACM Conference on Computer and Communications Security",
            "Cell Communication and Signaling",
            "International Symposium on Community-centric Systems",
        ]
        assert venues[0].evidence == {"dblp": {"records": 1, "count": 20}}
        assert venues[0].entity_types == {"conference": 20}

    def test_full_name_for_acronym_of_a_type(self, loaded: AcronymCache) -> None:
        assert loaded.get_full_name_for_acronym("CCS", "journal") == (
            "Cell Communication and Signaling"
        )
        assert loaded.get_full_name_for_acronym("CCS", "conference") == (
            "ACM Conference on Computer and Communications Security"
        )
        assert loaded.get_full_name_for_acronym("NOPE", "conference") is None

    @pytest.mark.parametrize(
        "name",
        [
            # An edition of the venue
            "Proceedings of the 2023 ACM SIGSAC Conference on Computer and "
            "Communications Security",
            # The stored name itself, in another case
            "acm conference on computer and communications security",
        ],
    )
    def test_name_found_by_venue_key(self, loaded: AcronymCache, name: str) -> None:
        assert loaded.get_variant_match(name, "conference") == {
            "canonical": "ACM Conference on Computer and Communications Security",
            "acronym": "CCS",
        }

    def test_abbreviated_name_found_by_its_key(self, loaded: AcronymCache) -> None:
        assert loaded.get_canonical_for_variant(
            "ACM Trans. Sens. Networks", "journal"
        ) == ("ACM Transactions on Sensor Networks")

    def test_name_of_other_type_or_bare_acronym_not_found(
        self, loaded: AcronymCache
    ) -> None:
        assert (
            loaded.get_canonical_for_variant(
                "ACM Transactions on Sensor Networks", "conference"
            )
            is None
        )
        assert loaded.venues_for_name("TOSN") == []

    def test_issns(self, loaded: AcronymCache) -> None:
        assert loaded.get_issns("TOSN", "journal") == ["1550-4859", "1550-4867"]
        assert loaded.get_issns("CCS", "conference") == []
        assert loaded.get_canonical_for_issn(" 1550-4867 ") == (
            "ACM Transactions on Sensor Networks"
        )
        assert loaded.get_issn_match("0000-0000") is None


class TestStats:
    def test_full_stats(self, loaded: AcronymCache) -> None:
        stats = loaded.get_full_stats()
        assert stats["total_acronyms"] == 2
        assert stats["total_venues"] == 4
        assert stats["ambiguous_acronyms"] == 1
        assert stats["datasets"] == ["test.json"]
        assert {
            row["entity_type"]: row["venues"] for row in stats["by_entity_type"]
        } == {
            "conference": 2,
            "journal": 2,
        }

    def test_empty(self, cache: AcronymCache) -> None:
        stats = cache.get_full_stats()
        assert stats["total_acronyms"] == 0
        assert stats["by_entity_type"] == []

    def test_clear_removes_keys_and_issns(
        self, loaded: AcronymCache, tmp_path: Path
    ) -> None:
        assert loaded.clear_acronym_database() == 4
        with sqlite3.connect(tmp_path / "cache.db") as conn:
            for table in (
                "acronym_venues",
                "acronym_venue_keys",
                "acronym_venue_issns",
            ):
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
