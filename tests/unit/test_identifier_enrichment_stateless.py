# SPDX-License-Identifier: MIT
"""OpenAlex identifier enrichment leaves no trace in the cache (#1165)."""

import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from aletheia_probe.cache import JournalCache
from aletheia_probe.dispatcher import QueryDispatcher
from aletheia_probe.models import NormalizedVenueInput, QueryInput, VenueType


def _query() -> QueryInput:
    return QueryInput(
        raw_input="Some Journal",
        normalized_venue=NormalizedVenueInput(
            original_text="Some Journal",
            venue_type=VenueType.JOURNAL,
            name="some journal",
            aliases=[],
            input_identifiers={},
        ),
    )


def _rows(db_path: Path) -> tuple[int, int]:
    with sqlite3.connect(db_path) as conn:
        journals = conn.execute("SELECT COUNT(*) FROM journals").fetchone()[0]
        sources = conn.execute("SELECT COUNT(*) FROM data_sources").fetchone()[0]
    return journals, sources


@pytest.mark.asyncio
async def test_resolved_identifiers_are_used_but_not_stored(
    isolated_test_cache: Path,
) -> None:
    dispatcher = QueryDispatcher()
    dispatcher.journal_cache = JournalCache(isolated_test_cache)
    before = _rows(isolated_test_cache)

    resolved = {"issn": "1234-5679", "display_name": "Some Journal"}
    with patch.object(
        dispatcher,
        "_resolve_identifiers_from_openalex",
        new=AsyncMock(return_value=resolved),
    ):
        enriched = await dispatcher._enrich_query_identifiers(_query())
    assert enriched.normalized_venue is not None
    assert enriched.normalized_venue.issn == "1234-5679"
    assert _rows(isolated_test_cache) == before

    # A later assessment without OpenAlex gets nothing from the earlier one
    with patch.object(
        dispatcher,
        "_resolve_identifiers_from_openalex",
        new=AsyncMock(return_value=None),
    ):
        later = await dispatcher._enrich_query_identifiers(_query())
    assert later.normalized_venue is not None
    assert later.normalized_venue.issn is None
