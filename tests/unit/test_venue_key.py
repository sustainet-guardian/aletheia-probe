# SPDX-License-Identifier: MIT
"""Tests for the edition-independent venue key (#1136, #1148)."""

from pathlib import Path
from unittest.mock import patch

import pytest

from aletheia_probe.backends.base import ConfiguredCachedBackend
from aletheia_probe.cache import DataSourceManager, JournalCache
from aletheia_probe.cache.schema import init_database
from aletheia_probe.cache_sync import AsyncDBWriter
from aletheia_probe.enums import AssessmentType, EvidenceType
from aletheia_probe.fallback_chain import FallbackStrategy
from aletheia_probe.models import BackendStatus
from aletheia_probe.normalizer import input_normalizer, venue_key


CCS_KEY = "acm conference on computer and communications security"


@pytest.mark.parametrize(
    "name",
    [
        # The input forms of #1136, all for the same CORE entry
        "ACM Conference on Computer and Communications Security",
        "Proceedings of the ACM Conference on Computer and Communications Security",
        "Proceedings of the 2023 ACM Conference on Computer and Communications "
        "Security",
        "CCS '23: Proceedings of the 2023 ACM Conference on Computer and "
        "Communications Security",
        "2023 ACM Conference on Computer and Communications Security (CCS)",
        "{ACM} Conference on Computer {\\&} Communications Security",
    ],
)
def test_citation_forms_share_one_key(name: str) -> None:
    """Edition, "Proceedings of the" and acronym prefix do not change the key."""
    assert venue_key(name).key == CCS_KEY


@pytest.mark.parametrize(
    ("name", "key", "acronym"),
    [
        (
            "CCS '23: Proceedings of the 2023 ACM Conference on Computer and "
            "Communications Security",
            CCS_KEY,
            "CCS",
        ),
        (
            "International Conference on Recent Advances in Natural Language "
            "Processing (RANLP 2019)",
            "international conference on recent advances in natural language "
            "processing",
            "RANLP",
        ),
        (
            "61st Annual Meeting of the Association for Computational Linguistics "
            "(Volume 1: Long Papers)",
            "annual meeting of the association for computational linguistics",
            None,
        ),
        ("The Annals of Statistics", "annals of statistics", None),
        (
            "Fourth Conference on Machine Translation",
            "conference on machine translation",
            None,
        ),
        (
            "Lecture Notes in Computer Science – Part II",
            "lecture notes in computer science",
            None,
        ),
        ("Revista de Educação", "revista de educacao", None),
        # A colon inside a title is not an acronym prefix
        (
            "Machine Learning: Science and Technology",
            "machine learning science and technology",
            None,
        ),
    ],
)
def test_venue_key(name: str, key: str, acronym: str | None) -> None:
    """Key and separated acronym for typical venue names."""
    assert venue_key(name) == (key, acronym)


@pytest.mark.parametrize("name", ["NAT", "NeurIPS", "ICML", "IEEE-TIT"])
def test_bare_acronym_has_empty_key(name: str) -> None:
    """A bare acronym is not a name and is never matched by key."""
    assert venue_key(name) == ("", name)


@pytest.fixture
def synced_db(tmp_path: Path) -> Path:
    """A cache with one CORE-like entry written by the real sync writer."""
    db_path = tmp_path / "cache.db"
    init_database(db_path)
    name = "ACM Conference on Computer and Communications Security"
    journals = [
        {
            "journal_name": name,
            "normalized_name": input_normalizer.normalize(name).normalized_venue.name,
        }
    ]
    with patch("aletheia_probe.cache_sync.db_writer.DataSourceManager") as dsm_class:
        dsm = DataSourceManager(db_path)
        dsm_class.return_value = dsm
        AsyncDBWriter()._batch_write_journals("core_test", "legitimate", journals)
    return db_path


def _backend(db_path: Path) -> ConfiguredCachedBackend:
    backend = ConfiguredCachedBackend(
        backend_name="core_test",
        list_type=AssessmentType.LEGITIMATE,
        evidence_type=EvidenceType.LEGITIMATE_LIST,
    )
    backend.journal_cache = JournalCache(db_path)
    return backend


def test_sync_stores_venue_key(synced_db: Path) -> None:
    """The writer stores the key of the source name with the row."""
    rows = JournalCache(synced_db).search_journals_by_venue_key(
        CCS_KEY, "core_test", "legitimate"
    )
    assert [row["display_name"] for row in rows] == [
        "ACM Conference on Computer and Communications Security"
    ]
    assert (
        JournalCache(synced_db).search_journals_by_venue_key(
            "", "core_test", "legitimate"
        )
        == []
    )


@pytest.mark.asyncio
async def test_backend_finds_edition_by_key(synced_db: Path) -> None:
    """An edition-specific BibTeX/CLI name matches via the key, below exact."""
    query = input_normalizer.normalize(
        "CCS '23: Proceedings of the 2023 ACM Conference on Computer and "
        "Communications Security"
    )
    result = await _backend(synced_db).query(query)

    assert result.status == BackendStatus.FOUND
    assert result.confidence == pytest.approx(0.85)
    assert result.fallback_chain.get_successful_strategy() == (
        FallbackStrategy.VENUE_KEY
    )


@pytest.mark.asyncio
async def test_exact_name_keeps_priority(synced_db: Path) -> None:
    """The exact name still matches first, with the higher confidence."""
    query = input_normalizer.normalize(
        "ACM Conference on Computer and Communications Security"
    )
    result = await _backend(synced_db).query(query)

    assert result.status == BackendStatus.FOUND
    assert result.confidence == pytest.approx(0.95)


@pytest.mark.asyncio
async def test_bare_acronym_is_not_matched_by_key(synced_db: Path) -> None:
    """A bare acronym does not reach the key search."""
    result = await _backend(synced_db).query(input_normalizer.normalize("CCS"))
    assert result.status == BackendStatus.NOT_FOUND
