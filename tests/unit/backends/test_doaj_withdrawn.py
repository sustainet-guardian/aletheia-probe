# SPDX-License-Identifier: MIT
"""Unit tests for the DOAJ withdrawn-journals backend."""

from unittest.mock import patch

import pytest

from aletheia_probe.backends.base import get_backend_registry
from aletheia_probe.backends.doaj_withdrawn import DoajWithdrawnBackend
from aletheia_probe.enums import AssessmentType, EvidenceType
from aletheia_probe.models import (
    BackendStatus,
    NormalizedVenueInput,
    QueryInput,
    VenueType,
)
from aletheia_probe.updater.sources.doaj_withdrawn import DoajWithdrawnSource


def _query(name: str, issn: str | None) -> QueryInput:
    return QueryInput(
        raw_input=name,
        normalized_venue=NormalizedVenueInput(
            original_text=name,
            name=name,
            acronym=None,
            issn=issn,
            eissn=None,
            venue_type=VenueType.JOURNAL,
            aliases=[],
            input_identifiers={"issn": issn} if issn else {},
        ),
    )


def test_backend_is_a_non_voting_quality_indicator():
    backend = DoajWithdrawnBackend()
    assert backend.get_name() == "doaj_withdrawn"
    assert backend.source_name == "doaj_withdrawn"
    assert backend.list_type == AssessmentType.QUALITY_INDICATOR
    assert backend.get_evidence_type() == EvidenceType.QUALITY_INDICATOR
    assert isinstance(backend.get_data_source(), DoajWithdrawnSource)


def test_backend_registration():
    backend = get_backend_registry().create_backend("doaj_withdrawn")
    assert isinstance(backend, DoajWithdrawnBackend)


@pytest.mark.asyncio
async def test_matches_by_issn():
    backend = DoajWithdrawnBackend()
    row = {"normalized_name": "Some Journal", "issn": "2149-4428"}
    with patch.object(backend.journal_cache, "search_journals", return_value=[row]):
        result = await backend.query(_query("Some Journal", "2149-4428"))

    assert result.status == BackendStatus.FOUND


@pytest.mark.asyncio
async def test_does_not_match_by_name_alone():
    """A journal that only shares the title of a withdrawn one is not flagged."""
    backend = DoajWithdrawnBackend()
    row = {"normalized_name": "Some Journal", "issn": "2149-4428"}
    with (
        patch.object(backend.journal_cache, "search_journals", return_value=[row]),
        patch.object(
            backend.journal_cache, "search_journals_by_name", return_value=[row]
        ) as by_name,
    ):
        result = await backend.query(_query("Some Journal", None))

    assert result.status == BackendStatus.NOT_FOUND
    by_name.assert_not_called()
