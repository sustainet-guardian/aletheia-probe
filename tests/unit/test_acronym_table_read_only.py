# SPDX-License-Identifier: MIT
"""An assessment must not change the acronym table (#1159)."""

import sqlite3
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from aletheia_probe.acronym_resolution import AcronymResolver
from aletheia_probe.cache import AcronymCache, JournalCache
from aletheia_probe.dispatcher import query_dispatcher
from aletheia_probe.enums import AssessmentType
from aletheia_probe.models import AssessmentResult, VenueType
from aletheia_probe.normalizer import input_normalizer


def _rows(db_path: Path) -> list[tuple]:
    with sqlite3.connect(db_path) as conn:
        return conn.execute(
            "SELECT acronym, entity_type, name FROM acronym_venues ORDER BY 1, 3"
        ).fetchall()


@pytest.mark.asyncio
async def test_acronym_fallback_does_not_write_mappings(
    isolated_test_cache: Path,
) -> None:
    cache = AcronymCache(db_path=isolated_test_cache)
    # The expansion contains another acronym in parentheses ("FBC"), which
    # the dispatcher used to store as a new mapping.
    cache.import_dataset(
        {
            "format": "aletheia-acronyms",
            "schema_version": 1,
            "acronyms": [
                {
                    "acronym": "XYZC",
                    "venues": [
                        {
                            "name": "foo bar conference (FBC)",
                            "entity_types": {"conference": 1},
                            "evidence": {
                                "dblp": {"records": 1, "count": 1},
                                "openalex": {"records": 1, "count": 1},
                            },
                        }
                    ],
                }
            ],
        }
    )
    before = _rows(isolated_test_cache)

    query = input_normalizer.normalize("XYZC")
    query.venue_type = VenueType.CONFERENCE
    unknown = AssessmentResult(
        input_query="XYZC",
        assessment=AssessmentType.UNKNOWN,
        confidence=0.0,
        overall_score=0.0,
        backend_results=[],
        metadata=None,
        reasoning=[],
        processing_time=0.0,
    )

    with (
        patch(
            "aletheia_probe.dispatcher.AcronymResolver",
            return_value=AcronymResolver(cache, JournalCache(isolated_test_cache)),
        ),
        patch.object(
            query_dispatcher, "_query_backends", AsyncMock(return_value=[])
        ) as query_backends,
    ):
        await query_dispatcher._try_acronym_fallback(unknown, query, [], time.time())

    # The expansion was tried ...
    expanded_query = query_backends.call_args.args[1]
    assert expanded_query.raw_input == "foo bar conference (FBC)"
    # ... but nothing was written.
    assert _rows(isolated_test_cache) == before


def test_acronym_cache_has_no_runtime_write_method() -> None:
    assert not hasattr(AcronymCache, "store_acronym_mapping")
