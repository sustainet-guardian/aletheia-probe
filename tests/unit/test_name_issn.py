# SPDX-License-Identifier: MIT
"""An ISSN found through the venue name is reported as a name match (#1281)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from aletheia_probe.batch_assessor import BibtexBatchAssessor
from aletheia_probe.cli_logic import mass_eval
from aletheia_probe.dispatcher import (
    QueryDispatcher,
    issn_origins,
    mark_name_issn_match,
)
from aletheia_probe.doi_venues import apply_doi_venue
from aletheia_probe.enums import AssessmentType, IssnOrigin
from aletheia_probe.fallback_chain import FallbackStrategy, QueryFallbackChain
from aletheia_probe.models import (
    AssessmentResult,
    BackendResult,
    BackendStatus,
    BibtexEntry,
    DoiVenue,
    NormalizedVenueInput,
    QueryInput,
    VenueType,
)
from aletheia_probe.normalizer import input_normalizer


NAME_ISSN = "0885-7474"
CITED_ISSN = "1573-7691"


def _query(
    issn: str | None, eissn: str | None, origins: dict[str, IssnOrigin]
) -> QueryInput:
    return QueryInput(
        raw_input="Journal of Scientific Computing",
        venue_type=VenueType.JOURNAL,
        normalized_venue=NormalizedVenueInput(
            original_text="Journal of Scientific Computing",
            name="journal of scientific computing",
            venue_type=VenueType.JOURNAL,
            issn=issn,
            eissn=eissn,
            identifier_origins=origins,
        ),
    )


def _found(strategy: FallbackStrategy | None, confidence: float = 1.0) -> BackendResult:
    chain = QueryFallbackChain([])
    if strategy is not None:
        chain.log_attempt(strategy, True)
    return BackendResult(
        backend_name="scopus",
        status=BackendStatus.FOUND,
        confidence=confidence,
        assessment=AssessmentType.LEGITIMATE,
        response_time=0.0,
        evidence_type="legitimate_list",
        fallback_chain=chain,
        data={"candidates": [{"name": "Journal of Scientific Computing"}]},
    )


def test_issn_match_through_name_issn_is_a_name_match() -> None:
    query = _query(NAME_ISSN, None, {NAME_ISSN: IssnOrigin.NAME})

    result = mark_name_issn_match(_found(FallbackStrategy.ISSN), query)

    assert result.successful_strategy == FallbackStrategy.NAME_ISSN
    assert result.confidence == pytest.approx(0.95)


def test_confidence_below_a_name_match_is_kept() -> None:
    query = _query(NAME_ISSN, None, {NAME_ISSN: IssnOrigin.NAME})

    result = mark_name_issn_match(_found(FallbackStrategy.ISSN, 0.65), query)

    assert result.successful_strategy == FallbackStrategy.NAME_ISSN
    assert result.confidence == pytest.approx(0.65)


@pytest.mark.parametrize("origin", [IssnOrigin.CITATION, IssnOrigin.DOI])
def test_issn_of_citation_or_doi_stays_an_issn_match(origin: IssnOrigin) -> None:
    query = _query(CITED_ISSN, None, {CITED_ISSN: origin})

    result = mark_name_issn_match(_found(FallbackStrategy.ISSN), query)

    assert result.successful_strategy == FallbackStrategy.ISSN
    assert result.confidence == 1.0


def test_eissn_strategy_uses_the_eissn_slot() -> None:
    query = _query(
        CITED_ISSN,
        NAME_ISSN,
        {CITED_ISSN: IssnOrigin.CITATION, NAME_ISSN: IssnOrigin.NAME},
    )

    issn_result = mark_name_issn_match(_found(FallbackStrategy.ISSN), query)
    eissn_result = mark_name_issn_match(_found(FallbackStrategy.EISSN), query)

    assert issn_result.successful_strategy == FallbackStrategy.ISSN
    assert eissn_result.successful_strategy == FallbackStrategy.NAME_ISSN


def test_name_strategies_and_misses_are_unchanged() -> None:
    query = _query(NAME_ISSN, None, {NAME_ISSN: IssnOrigin.NAME})
    by_name = _found(FallbackStrategy.NORMALIZED_NAME, 0.95)
    missed = _found(FallbackStrategy.ISSN).model_copy(
        update={"status": BackendStatus.NOT_FOUND}
    )

    assert mark_name_issn_match(by_name, query) is by_name
    assert mark_name_issn_match(missed, query) is missed


def test_list_match_reports_name_issn() -> None:
    query = _query(NAME_ISSN, None, {NAME_ISSN: IssnOrigin.NAME})
    result = mark_name_issn_match(_found(FallbackStrategy.ISSN), query)

    assessment = AssessmentResult(
        input_query="Journal of Scientific Computing",
        assessment=AssessmentType.LEGITIMATE,
        confidence=0.9,
        overall_score=0.9,
        backend_results=[result],
        processing_time=0.0,
    )

    (match,) = assessment.list_matches
    assert match.strategy == "name_issn"
    assert match.confidence == pytest.approx(0.95)


def test_citation_and_doi_issns_get_their_origin() -> None:
    entry = BibtexEntry(
        key="k",
        journal_name="Journal of Scientific Computing",
        entry_type="article",
        venue_type=VenueType.JOURNAL,
        issn=CITED_ISSN,
    )
    query = input_normalizer.normalize(entry.journal_name)
    query.venue_type = VenueType.JOURNAL
    BibtexBatchAssessor.add_entry_identifiers(query, entry)
    apply_doi_venue(
        query,
        DoiVenue(
            doi="10.1/x",
            venue_name="Journal of Scientific Computing",
            issns=[CITED_ISSN, NAME_ISSN],
            source="crossref",
        ),
    )

    assert issn_origins(query) == {
        CITED_ISSN: IssnOrigin.CITATION,
        NAME_ISSN: IssnOrigin.DOI,
    }


def test_issn_in_the_input_text_is_from_the_citation() -> None:
    query = input_normalizer.normalize(f"Some Journal (ISSN {CITED_ISSN})")

    assert issn_origins(query) == {CITED_ISSN: IssnOrigin.CITATION}


@pytest.mark.asyncio
async def test_issn_resolved_by_the_lookup_is_from_the_name() -> None:
    lookup_result = SimpleNamespace(
        raw_input="Journal of Scientific Computing",
        normalized_name="journal of scientific computing",
        issns=[NAME_ISSN],
        eissns=[],
        consistency_errors=[],
        candidates=[],
        aliases=[],
    )
    with (
        patch("aletheia_probe.dispatcher.get_config_manager"),
        patch("aletheia_probe.dispatcher.JournalCache"),
    ):
        dispatcher = QueryDispatcher()
    lookup_service = Mock()
    lookup_service.lookup.return_value = lookup_result
    query = input_normalizer.normalize("Journal of Scientific Computing")

    with patch.object(
        QueryDispatcher, "lookup_service", new=property(lambda _self: lookup_service)
    ):
        venue, failure = await dispatcher._normalize_for_dispatch(query)

    assert failure is None
    assert venue.issn == NAME_ISSN
    assert venue.identifier_origins == {NAME_ISSN: IssnOrigin.NAME}


def test_record_keeps_the_entry_issn_and_lists_the_query_issns(
    tmp_path: Path,
) -> None:
    entry = BibtexEntry(
        key="k",
        journal_name="Journal of Scientific Computing",
        entry_type="article",
        venue_type=VenueType.JOURNAL,
    )
    query = _query(NAME_ISSN, None, {NAME_ISSN: IssnOrigin.NAME})
    assessment = AssessmentResult(
        input_query=entry.journal_name,
        assessment=AssessmentType.LEGITIMATE,
        confidence=0.9,
        overall_score=0.9,
        backend_results=[],
        processing_time=0.0,
        issn_origins=issn_origins(query),
    )

    record = mass_eval._build_assess_record(tmp_path / "a", entry, 0, assessment)

    assert record["issn"] is None
    assert record["eissn"] is None
    assert record["issn_origins"] == {NAME_ISSN: "name"}


def test_name_issn_survives_validation_and_json_round_trip() -> None:
    query = _query(NAME_ISSN, None, {NAME_ISSN: IssnOrigin.NAME})
    result = mark_name_issn_match(_found(FallbackStrategy.ISSN), query)

    again = BackendResult(**result.model_dump())
    from_json = BackendResult.model_validate_json(result.model_dump_json())

    assert again.successful_strategy == FallbackStrategy.NAME_ISSN
    assert from_json.successful_strategy == FallbackStrategy.NAME_ISSN
    assert result.fallback_chain.get_attempt_summary() == "name_issn(success)"
