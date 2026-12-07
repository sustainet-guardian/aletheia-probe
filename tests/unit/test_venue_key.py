# SPDX-License-Identifier: MIT
"""Tests for the edition-independent venue key (#1136, #1148)."""

from pathlib import Path
from unittest.mock import patch

import pytest

from aletheia_probe.backends.base import ConfiguredCachedBackend
from aletheia_probe.cache import DataSourceManager, JournalCache
from aletheia_probe.cache.connection_utils import get_configured_connection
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
    ("title", "other"),
    [
        ("Proceedings of Science", "Science"),
        ("Proceedings of the IEEE", "IEEE"),
        ("Proc. Interspeech 2023", "Interspeech"),
    ],
)
def test_proceedings_of_one_word_keeps_the_prefix(title: str, other: str) -> None:
    """A title "Proceedings of X" does not get the key of the venue "X" (#1187)."""
    assert venue_key(title).key == "proceedings of " + other.lower()
    assert venue_key(title).key != venue_key(other).key


def test_proceedings_of_one_word_has_one_spelling() -> None:
    """Abbreviated and "of the" forms of a one-word title share the key."""
    keys = {
        venue_key(name).key
        for name in (
            "Proceedings of the IEEE",
            "Proc. IEEE",
            "Proc. of the IEEE",
            "In Proceedings of the IEEE",
        )
    }
    assert keys == {"proceedings of ieee"}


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
        # Compound spelled ordinals
        (
            "Thirty-Eighth AAAI Conference on Artificial Intelligence",
            "aaai conference on artificial intelligence",
            None,
        ),
        (
            "Twenty First International Conference on Machine Learning",
            "international conference on machine learning",
            None,
        ),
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


@pytest.mark.asyncio
async def test_key_match_picks_the_closest_edition(tmp_path: Path) -> None:
    """Of several editions sharing a key, the one named like the input wins."""
    db_path = tmp_path / "cache.db"
    init_database(db_path)
    names = [
        "Proceedings of the 20th International Workshop on Semantic Evaluation (2026)",
        "Proceedings of the 10th International Workshop on Semantic Evaluation "
        "(SemEval-2016)",
        "Proceedings of the 11th International Workshop on Semantic Evaluation "
        "(SemEval-2017)",
    ]
    journals = [
        {
            "journal_name": name,
            "normalized_name": input_normalizer.normalize(name).normalized_venue.name,
        }
        for name in names
    ]
    with patch("aletheia_probe.cache_sync.db_writer.DataSourceManager") as dsm_class:
        dsm_class.return_value = DataSourceManager(db_path)
        AsyncDBWriter()._batch_write_journals("core_test", "legitimate", journals)

    query = input_normalizer.normalize(
        "10th International Workshop on Semantic Evaluation (SemEval-2016)"
    )
    result = await _backend(db_path).query(query)

    assert result.status == BackendStatus.FOUND
    assert result.data["source_data"]["journal_name"] == names[1]


@pytest.fixture
def abbreviated_db(tmp_path: Path) -> Path:
    """A cache with one journal and its abbreviated titles (#1169)."""
    db_path = tmp_path / "cache.db"
    init_database(db_path)
    name = "Physical review letters"
    journals = [
        {
            "journal_name": name,
            "normalized_name": input_normalizer.normalize(name).normalized_venue.name,
            "abbreviations": ["Phys Rev Lett", "Phys. Rev. Lett."],
        }
    ]
    with patch("aletheia_probe.cache_sync.db_writer.DataSourceManager") as dsm_class:
        dsm = DataSourceManager(db_path)
        dsm_class.return_value = dsm
        AsyncDBWriter()._batch_write_journals("core_test", "legitimate", journals)
    return db_path


def test_sync_stores_abbreviations_with_their_key(abbreviated_db: Path) -> None:
    """Abbreviated titles are names of the journal, with their venue key."""
    with get_configured_connection(abbreviated_db) as conn:
        rows = conn.execute(
            "SELECT name, name_type, venue_key FROM journal_names ORDER BY name"
        ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("Phys Rev Lett", "abbreviation", "phys rev lett"),
        ("Phys. Rev. Lett.", "abbreviation", "phys rev lett"),
        ("Physical review letters", "canonical", "physical review letters"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("cited", ["Phys. Rev. Lett.", "Phys Rev Lett"])
async def test_backend_finds_journal_by_abbreviation(
    abbreviated_db: Path, cited: str
) -> None:
    """A citation with the abbreviated title finds the journal by key."""
    result = await _backend(abbreviated_db).query(input_normalizer.normalize(cited))

    assert result.status == BackendStatus.FOUND
    assert result.confidence == pytest.approx(0.85)
    assert result.data["source_data"]["display_name"] == "Physical review letters"


def test_sync_stores_aliases_with_their_key(tmp_path: Path) -> None:
    """Aliases are names of the entry, with their venue key (#1168)."""
    db_path = tmp_path / "cache.db"
    init_database(db_path)
    name = "Proceedings of the 61st Annual Meeting of the ACL (Volume 1: Long Papers)"
    journals = [
        {
            "journal_name": name,
            "normalized_name": input_normalizer.normalize(name).normalized_venue.name,
            "aliases": [
                "Proceedings of the 61st Annual Meeting of the ACL "
                "(Volume 2: Short Papers)",
                name,
            ],
        }
    ]
    with patch("aletheia_probe.cache_sync.db_writer.DataSourceManager") as dsm_class:
        dsm_class.return_value = DataSourceManager(db_path)
        AsyncDBWriter()._batch_write_journals("acl_test", "legitimate", journals)

    with get_configured_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT name, name_type FROM journal_names ORDER BY name"
        ).fetchall()
    assert [tuple(row) for row in rows] == [
        (name, "canonical"),
        (
            "Proceedings of the 61st Annual Meeting of the ACL (Volume 2: Short Papers)",
            "alias",
        ),
    ]


def test_has_venue_key_covers_names_and_other_names(abbreviated_db: Path) -> None:
    """Known keys are those of journal names and of their other names."""
    cache = JournalCache(abbreviated_db)
    assert cache.has_venue_key("physical review letters")
    assert cache.has_venue_key("phys rev lett")
    assert not cache.has_venue_key("physical review")
    assert not cache.has_venue_key("")


def test_found_journal_lists_its_names_and_keys_sorted(abbreviated_db: Path) -> None:
    """all_names and name_keys are sorted, independent of the query plan (#1268)."""
    rows = JournalCache(abbreviated_db).search_journals_by_venue_key(
        "phys rev lett", source_name="core_test", assessment="legitimate"
    )
    assert len(rows) == 1
    assert rows[0]["all_names"] == (
        "Phys Rev Lett,Phys. Rev. Lett.,Physical review letters"
    )
    assert rows[0]["name_keys"] == "phys rev lett,physical review letters"
