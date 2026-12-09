# SPDX-License-Identifier: MIT
"""Tests for reporting every list entry a lookup matched (#1276)."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from aletheia_probe.backends.base import ConfiguredCachedBackend
from aletheia_probe.cache import DataSourceManager, JournalCache
from aletheia_probe.cache.schema import init_database
from aletheia_probe.cache_sync import AsyncDBWriter
from aletheia_probe.cli_logic import mass_eval
from aletheia_probe.enums import AssessmentType, EvidenceType
from aletheia_probe.fallback_chain import FallbackStrategy, QueryFallbackChain
from aletheia_probe.models import (
    AssessmentResult,
    BackendResult,
    BackendStatus,
    BibtexEntry,
    VenueType,
)
from aletheia_probe.normalizer import input_normalizer
from aletheia_probe.output_formatter import OutputFormatter, format_list_matches


def _write(db_path: Path, journals: list[dict[str, Any]]) -> None:
    for journal in journals:
        normalized = input_normalizer.normalize(journal["journal_name"])
        journal["normalized_name"] = normalized.normalized_venue.name
    with patch("aletheia_probe.cache_sync.db_writer.DataSourceManager") as dsm_class:
        dsm_class.return_value = DataSourceManager(db_path)
        AsyncDBWriter()._batch_write_journals("list_test", "predatory", journals)


def _backend(db_path: Path) -> ConfiguredCachedBackend:
    backend = ConfiguredCachedBackend(
        backend_name="list_test",
        list_type=AssessmentType.PREDATORY,
        evidence_type=EvidenceType.PREDATORY_LIST,
    )
    backend.journal_cache = JournalCache(db_path)
    return backend


@pytest.mark.asyncio
async def test_venue_key_match_reports_every_entry(tmp_path: Path) -> None:
    """Entries of different venues sharing a key are all candidates."""
    db_path = tmp_path / "cache.db"
    init_database(db_path)
    _write(
        db_path,
        [
            {
                "journal_name": "International Conference on Management of Data",
                "urls": ["https://a.example.org/"],
            },
            {
                "journal_name": "PODS '22: International Conference on Management "
                "of Data",
                "urls": ["https://b.example.org/"],
            },
        ],
    )

    result = await _backend(db_path).query(
        input_normalizer.normalize(
            "PODS '22: Proceedings of the International Conference on Management "
            "of Data"
        )
    )

    assert result.status == BackendStatus.FOUND
    candidates = result.data["candidates"]
    assert [entry["name"] for entry in candidates] == [
        "PODS '22: International Conference on Management of Data",
        "International Conference on Management of Data",
    ]
    assert candidates[0]["urls"] == ["https://b.example.org/"]
    assert result.data["source_data"]["display_name"] == candidates[0]["name"], (
        "the entry used for the assessment comes first"
    )


@pytest.mark.asyncio
async def test_issn_match_reports_every_entry(tmp_path: Path) -> None:
    """Two entries with the same ISSN are both candidates."""
    db_path = tmp_path / "cache.db"
    init_database(db_path)
    _write(
        db_path,
        [
            {"journal_name": "Journal of Testing", "issn": "1234-5679"},
            {"journal_name": "Testing Letters", "issn": "1234-5679"},
        ],
    )
    query = input_normalizer.normalize("Some Other Name")
    assert query.normalized_venue is not None
    query.normalized_venue.issn = "1234-5679"

    result = await _backend(db_path).query(query)

    assert result.status == BackendStatus.FOUND
    assert sorted(entry["name"] for entry in result.data["candidates"]) == [
        "Journal of Testing",
        "Testing Letters",
    ]
    assert all(entry["issn"] == "1234-5679" for entry in result.data["candidates"])


def _chain(strategy: FallbackStrategy) -> QueryFallbackChain:
    chain = QueryFallbackChain([strategy])
    chain.log_attempt(strategy, success=True)
    return chain


def _result(
    name: str,
    assessment: AssessmentType | None,
    evidence_type: str,
    data: dict[str, Any],
    status: BackendStatus = BackendStatus.FOUND,
) -> BackendResult:
    return BackendResult(
        backend_name=name,
        status=status,
        confidence=0.95,
        assessment=assessment,
        data=data,
        response_time=0.0,
        evidence_type=evidence_type,
        fallback_chain=_chain(FallbackStrategy.NORMALIZED_NAME),
    )


def _icml() -> AssessmentResult:
    return AssessmentResult(
        input_query="International Conference on Machine Learning",
        assessment=AssessmentType.LEGITIMATE,
        confidence=0.9,
        overall_score=0.9,
        backend_results=[
            _result(
                "dblp_test",
                AssessmentType.LEGITIMATE,
                EvidenceType.LEGITIMATE_LIST.value,
                {
                    "candidates": [
                        {
                            "name": "International Conference on Machine Learning",
                            "urls": ["https://dblp.org/db/conf/icml/"],
                        }
                    ]
                },
            ),
            _result(
                "conferences_test",
                AssessmentType.PREDATORY,
                EvidenceType.PREDATORY_LIST.value,
                {
                    "candidates": [
                        {
                            "name": "International Conference on Machine Learning",
                            "urls": ["https://machinelearning.example.com/"],
                        },
                        {
                            "name": "International Conference on Machine Learning",
                            "issn": "1234-5679",
                            "publisher": "Example Press",
                        },
                    ]
                },
            ),
            _result(
                "analyzer_test",
                AssessmentType.LEGITIMATE,
                EvidenceType.HEURISTIC.value,
                {},
            ),
            _result(
                "missing_test",
                None,
                EvidenceType.PREDATORY_LIST.value,
                {},
                status=BackendStatus.NOT_FOUND,
            ),
        ],
        processing_time=0.0,
    )


def test_list_matches_cover_found_list_results_only() -> None:
    """Heuristics and lists without a match are not list matches."""
    matches = _icml().list_matches

    assert [match.backend_name for match in matches] == [
        "dblp_test",
        "conferences_test",
    ]
    predatory = matches[1]
    assert predatory.list_type == AssessmentType.PREDATORY
    assert predatory.evidence_type == "predatory_list"
    assert predatory.strategy == "normalized_name"
    assert [entry.urls for entry in predatory.entries] == [
        ["https://machinelearning.example.com/"],
        [],
    ]


def test_list_match_without_candidates_uses_source_data() -> None:
    """A result without candidates reports the entry it used."""
    result = AssessmentResult(
        input_query="X",
        assessment=AssessmentType.PREDATORY,
        confidence=0.9,
        overall_score=0.9,
        backend_results=[
            _result(
                "list_test",
                AssessmentType.HIJACKED,
                EvidenceType.PREDATORY_LIST.value,
                {"source_data": {"display_name": "X", "issn": "1234-5679"}},
            )
        ],
        processing_time=0.0,
    )

    (match,) = result.list_matches
    assert match.list_type == AssessmentType.HIJACKED
    assert [(entry.name, entry.issn) for entry in match.entries] == [("X", "1234-5679")]


def test_list_matches_are_in_json_dump() -> None:
    """The JSON output of every command dumps the assessment result."""
    dumped = _icml().model_dump(mode="json")

    assert [match["backend_name"] for match in dumped["list_matches"]] == [
        "dblp_test",
        "conferences_test",
    ]
    assert dumped["list_matches"][1]["strategy"] == "normalized_name"


def test_text_output_shows_every_entry() -> None:
    """The text output names each entry with what identifies it."""
    lines = format_list_matches(_icml())

    assert lines == [
        "List Matches (2):",
        "  • dblp_test (legitimate, matched by normalized_name, confidence 0.95):",
        "      International Conference on Machine Learning "
        "(https://dblp.org/db/conf/icml/)",
        "  • conferences_test (predatory, matched by normalized_name, "
        "confidence 0.95, 2 entries):",
        "      International Conference on Machine Learning "
        "(https://machinelearning.example.com/)",
        "      International Conference on Machine Learning "
        "(ISSN 1234-5679, Example Press)",
    ]
    text = OutputFormatter().format_text_output(_icml(), "conference", False)
    assert "machinelearning.example.com" in text


def test_text_output_without_list_match_has_no_section() -> None:
    result = AssessmentResult(
        input_query="X",
        assessment=AssessmentType.UNKNOWN,
        confidence=0.0,
        overall_score=0.0,
        processing_time=0.0,
    )
    assert format_list_matches(result) == []


def test_mass_eval_record_has_list_matches(tmp_path: Path) -> None:
    entry = BibtexEntry(
        key="k",
        journal_name="International Conference on Machine Learning",
        entry_type="inproceedings",
        venue_type=VenueType.CONFERENCE,
    )

    record = mass_eval._build_assess_record(tmp_path / "a.bib", entry, 0, _icml(), None)

    assert [match["backend_name"] for match in record["list_matches"]] == [
        "dblp_test",
        "conferences_test",
    ]
    assert record["predatory_list_hits"] == ["conferences_test"]


@pytest.mark.parametrize(
    ("publisher", "name"),
    [("Test Pub", "Test Pub"), ({"name": "Test Pub", "country": "DE"}, "Test Pub")],
)
def test_doaj_publisher_name(publisher: Any, name: str) -> None:
    """DOAJ gives the publisher as a string or as an object with a name."""
    from aletheia_probe.backends.doaj import _publisher_name

    assert _publisher_name(publisher) == name
    assert _publisher_name(None) is None
