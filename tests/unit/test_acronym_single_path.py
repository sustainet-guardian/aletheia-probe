# SPDX-License-Identifier: MIT
"""Acronym expansion runs on one dispatcher path for CLI and BibTeX (#1160)."""

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from aletheia_probe.cache import AcronymCache
from aletheia_probe.dispatcher import query_dispatcher
from aletheia_probe.enums import AssessmentType
from aletheia_probe.models import AssessmentResult, VenueType
from aletheia_probe.normalizer import input_normalizer


def _unknown(name: str) -> AssessmentResult:
    return AssessmentResult(
        input_query=name,
        assessment=AssessmentType.UNKNOWN,
        confidence=0.0,
        overall_score=0.0,
        backend_results=[],
        metadata=None,
        reasoning=[],
        processing_time=0.0,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("use_acronyms", [True, False])
async def test_use_acronyms_gates_the_fallback(use_acronyms: bool) -> None:
    """Without acronyms, an unknown result is returned without expansion."""
    query = input_normalizer.normalize("XYZC")
    query.venue_type = VenueType.CONFERENCE

    with (
        patch.object(
            query_dispatcher,
            "_normalize_for_dispatch",
            AsyncMock(return_value=(query.normalized_venue, None)),
        ),
        patch.object(
            query_dispatcher,
            "_enrich_query_identifiers",
            AsyncMock(side_effect=lambda q: q),
        ),
        patch.object(
            query_dispatcher, "_get_enabled_backends", return_value=[MagicMock()]
        ),
        patch.object(query_dispatcher, "_query_backends", AsyncMock(return_value=[])),
        patch.object(
            query_dispatcher,
            "_try_acronym_fallback",
            AsyncMock(return_value=_unknown("XYZC")),
        ) as fallback,
    ):
        await query_dispatcher.assess_journal(
            query, use_acronyms=use_acronyms, acronym_confidence_min=0.5
        )

    if use_acronyms:
        fallback.assert_awaited_once()
        assert fallback.await_args.args[4] == 0.5
    else:
        fallback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("min_confidence", "expanded"),
    [(0.5, "foo bar conference"), (0.8, None)],
)
async def test_fallback_uses_the_given_confidence(
    isolated_test_cache: Path, min_confidence: float, expanded: str | None
) -> None:
    """The acronym dataset threshold is the one passed by the caller."""
    cache = AcronymCache(db_path=isolated_test_cache)
    cache.import_acronyms(
        [
            {
                "acronym": "XYZC",
                "entity_type": "conference",
                "canonical": "foo bar conference",
                "confidence_score": 0.6,
                "issn": [],
                "variants": [],
            }
        ]
    )
    query = input_normalizer.normalize("XYZC")
    query.venue_type = VenueType.CONFERENCE

    with (
        patch("aletheia_probe.dispatcher.AcronymCache", return_value=cache),
        patch.object(
            query_dispatcher, "_query_backends", AsyncMock(return_value=[])
        ) as query_backends,
    ):
        await query_dispatcher._try_acronym_fallback(
            _unknown("XYZC"), query, [], time.time(), min_confidence
        )

    if expanded:
        assert query_backends.call_args.args[1].raw_input == expanded
    else:
        query_backends.assert_not_called()
