# SPDX-License-Identifier: MIT
"""Tests for the check of a negative-list hit against the venue type (#1314)."""

from __future__ import annotations

import pytest

from aletheia_probe.backends.kscien_predatory_conferences import (
    KscienPredatoryConferencesBackend,
)
from aletheia_probe.enums import AssessmentType
from aletheia_probe.fallback_chain import FallbackStrategy, QueryFallbackChain
from aletheia_probe.models import BackendResult, BackendStatus, QueryInput, VenueType
from aletheia_probe.venue_type_check import (
    VENUE_TYPE_KEY,
    mark_venue_type,
    venue_type_reasons,
)


def _hit(
    strategy: FallbackStrategy, evidence_type: str = "predatory_list"
) -> BackendResult:
    chain = QueryFallbackChain([])
    chain.log_attempt(strategy, True)
    return BackendResult(
        backend_name="kscien_predatory_conferences",
        status=BackendStatus.FOUND,
        confidence=0.9,
        assessment=AssessmentType.PREDATORY,
        response_time=0.0,
        evidence_type=evidence_type,
        fallback_chain=chain,
        data={"candidates": [{"name": "Radiology (PULSUS)"}]},
    )


def _query(venue_type: VenueType) -> QueryInput:
    return QueryInput(raw_input="Radiology", venue_type=venue_type)


def test_conference_list_hit_on_a_journal_is_discarded() -> None:
    result = mark_venue_type(
        _hit(FallbackStrategy.NORMALIZED_NAME),
        _query(VenueType.JOURNAL),
        VenueType.CONFERENCE,
    )

    assert result.status == BackendStatus.NOT_FOUND
    assert result.assessment is None
    assert result.confidence == 0.0
    assert result.data[VENUE_TYPE_KEY] == {"listed": "conference", "cited": "journal"}
    assert result.data["candidates"] == [{"name": "Radiology (PULSUS)"}]
    assert venue_type_reasons([result]) == [
        "kscien_predatory_conferences: name match discarded, the list holds "
        "conferences and the cited venue is a journal"
    ]


@pytest.mark.parametrize(
    "hit, venue_type, listed",
    [
        (
            _hit(FallbackStrategy.NORMALIZED_NAME),
            VenueType.CONFERENCE,
            VenueType.CONFERENCE,
        ),
        (
            _hit(FallbackStrategy.NORMALIZED_NAME),
            VenueType.UNKNOWN,
            VenueType.CONFERENCE,
        ),
        (_hit(FallbackStrategy.NORMALIZED_NAME), VenueType.JOURNAL, None),
        (
            _hit(FallbackStrategy.NORMALIZED_NAME),
            VenueType.CONFERENCE,
            VenueType.JOURNAL,
        ),
        (_hit(FallbackStrategy.ISSN), VenueType.JOURNAL, VenueType.CONFERENCE),
        (
            _hit(FallbackStrategy.NORMALIZED_NAME, "legitimate_list"),
            VenueType.JOURNAL,
            VenueType.CONFERENCE,
        ),
    ],
)
def test_other_results_are_left_alone(
    hit: BackendResult, venue_type: VenueType, listed: VenueType | None
) -> None:
    assert mark_venue_type(hit, _query(venue_type), listed) is hit
    assert venue_type_reasons([hit]) == []


def test_the_kscien_conference_list_holds_conferences() -> None:
    assert KscienPredatoryConferencesBackend.listed_venue_type == VenueType.CONFERENCE
