# SPDX-License-Identifier: MIT
"""Guards for resolving acronyms against the acronym dataset (#1138, #1139)."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from aletheia_probe.acronym_resolution import AcronymResolver
from aletheia_probe.cache import AcronymCache, JournalCache
from aletheia_probe.normalizer import venue_key
from tests.conftest import register_test_source


def venue(
    name: str, entity_type: str, evidence: dict[str, int], **extra: Any
) -> dict[str, Any]:
    return {
        "name": name,
        "entity_types": {entity_type: sum(evidence.values())},
        "evidence": {
            source: {"records": 1, "count": count} for source, count in evidence.items()
        },
        **extra,
    }


def dataset(acronyms: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "format": "aletheia-acronyms",
        "schema_version": 1,
        "acronyms": [
            {"acronym": acronym, "venues": venues}
            for acronym, venues in acronyms.items()
        ],
    }


DATASET = dataset(
    {
        # Dominant venue with records from two sources
        "ICML": [
            venue(
                "International Conference on Machine Learning",
                "conference",
                {"dblp": 40, "openalex": 1},
            ),
            venue(
                "Irish Conference on Machine Learning", "conference", {"openalex": 1}
            ),
        ],
        # Two venues with similar evidence
        "CCS": [
            venue(
                "ACM Conference on Computer and Communications Security",
                "conference",
                {"dblp": 20, "openalex": 2},
            ),
            venue(
                "International Symposium on Community-centric Systems",
                "conference",
                {"dblp": 3, "openalex": 1},
            ),
        ],
        # Only one source
        "ICLR": [
            venue(
                "International Conference on Learning Representations",
                "conference",
                {"dblp": 5},
            )
        ],
        # Typed `journal` only: still the venue for a conference query
        "AAAI": [
            venue(
                "AAAI Conference on Artificial Intelligence",
                "journal",
                {"dblp": 7, "openalex": 1},
            )
        ],
        # A predatory list uses this acronym for another venue
        "AAAS": [
            venue(
                "American Association for the Advancement of Science",
                "journal",
                {"dblp": 3, "openalex": 3},
            )
        ],
        # Same name under two acronyms
        "CVPR": [
            venue(
                "IEEE Conference on Computer Vision and Pattern Recognition",
                "conference",
                {"dblp": 17, "openalex": 1},
                issns=["1063-6919"],
            )
        ],
        "CCVPR": [
            venue(
                "IEEE Conference on Computer Vision and Pattern Recognition",
                "conference",
                {"openalex": 1},
            )
        ],
    }
)


def add_listing(db_path: Path, source: str, name: str, assessment: str) -> None:
    key = venue_key(name)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        source_id = register_test_source(cursor, source, "predatory")
        cursor.execute(
            "INSERT INTO journals (normalized_name, source_id, display_name, "
            "venue_key, venue_acronym) VALUES (?, ?, ?, ?, ?)",
            (name.lower(), source_id, name, key.key, key.acronym),
        )
        cursor.execute(
            "INSERT INTO source_assessments (journal_id, source_id, assessment) "
            "VALUES (?, ?, ?)",
            (cursor.lastrowid, source_id, assessment),
        )


@pytest.fixture
def resolver(isolated_test_cache: Path) -> AcronymResolver:
    AcronymCache(isolated_test_cache).import_dataset(DATASET)
    add_listing(
        isolated_test_cache,
        "predatoryjournals",
        "Acta Advances in Agricultural Sciences (AAAS)",
        "predatory",
    )
    # Same venue as the dataset's: no conflict
    add_listing(
        isolated_test_cache,
        "predatoryjournals",
        "International Conference on Machine Learning (ICML)",
        "predatory",
    )
    return AcronymResolver(
        AcronymCache(isolated_test_cache), JournalCache(isolated_test_cache)
    )


def test_dominant_venue_with_two_sources_is_resolved(
    resolver: AcronymResolver,
) -> None:
    resolution = resolver.resolve_acronym("icml", "conference")
    assert resolution.venue is not None
    assert resolution.venue.name == "International Conference on Machine Learning"
    assert resolution.share == pytest.approx(41 / 42)
    assert resolution.note == (
        "Acronym 'icml' resolved to 'International Conference on Machine "
        "Learning' (dblp, openalex; 98%) of the acronym dataset"
    )


def test_ambiguous_acronym_is_not_resolved(resolver: AcronymResolver) -> None:
    resolution = resolver.resolve_acronym("CCS", "conference")
    assert resolution.venue is None
    assert resolution.note == (
        "Acronym 'CCS' is ambiguous: 'ACM Conference on Computer and "
        "Communications Security' (dblp, openalex; 85%); 'International "
        "Symposium on Community-centric Systems' (dblp, openalex; 15%)"
    )


def test_venue_from_one_source_is_not_resolved(resolver: AcronymResolver) -> None:
    resolution = resolver.resolve_acronym("ICLR", "conference")
    assert resolution.venue is None
    assert resolution.note is not None
    assert "fewer than 2 sources" in resolution.note


def test_venue_type_is_a_preference_not_a_filter(resolver: AcronymResolver) -> None:
    resolution = resolver.resolve_acronym("AAAI", "conference")
    assert resolution.venue is not None
    assert resolution.venue.entity_type == "journal"


def test_acronym_of_a_predatory_listing_is_not_resolved(
    resolver: AcronymResolver,
) -> None:
    resolution = resolver.resolve_acronym("AAAS", "journal")
    assert resolution.venue is None
    assert resolution.note == (
        "Acronym 'AAAS' not resolved: predatory lists use it for another venue: "
        "'Acta Advances in Agricultural Sciences (AAAS)' (predatoryjournals)"
    )


def test_unknown_acronym(resolver: AcronymResolver) -> None:
    resolution = resolver.resolve_acronym("NOPE", "conference")
    assert resolution.venue is None
    assert resolution.note is None


def test_name_picks_the_acronym_with_most_evidence(resolver: AcronymResolver) -> None:
    resolution = resolver.resolve_name(
        "Proceedings of the IEEE Conference on Computer Vision and Pattern "
        "Recognition 2023",
        "conference",
    )
    assert resolution.venue is not None
    assert resolution.venue.acronym == "CVPR"
    assert resolution.note is not None
    assert "as 'CVPR' (also: CCVPR)" in resolution.note


def test_issn(resolver: AcronymResolver) -> None:
    resolution = resolver.resolve_issn("1063-6919")
    assert resolution.venue is not None
    assert resolution.venue.acronym == "CVPR"
    assert resolver.resolve_issn("0000-0000").venue is None
