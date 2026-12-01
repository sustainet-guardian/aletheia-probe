# SPDX-License-Identifier: MIT
"""Acronym expansion runs on one dispatcher path for CLI and BibTeX (#1160)."""

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from aletheia_probe.acronym_resolution import AcronymResolver
from aletheia_probe.cache import AcronymCache, JournalCache
from aletheia_probe.constants import ACRONYM_CONFIDENCE_FACTOR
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
        await query_dispatcher.assess_journal(query, use_acronyms=use_acronyms)

    if use_acronyms:
        fallback.assert_awaited_once()
    else:
        fallback.assert_not_awaited()


@pytest.mark.asyncio
async def test_fallback_expands_to_the_venue_of_the_queried_type(
    isolated_test_cache: Path,
) -> None:
    """The retry uses the venue of the queried type with the most evidence."""
    cache = AcronymCache(db_path=isolated_test_cache)
    cache.import_dataset(
        {
            "format": "aletheia-acronyms",
            "schema_version": 1,
            "acronyms": [
                {
                    "acronym": "XYZC",
                    "venues": [
                        {
                            "name": "Journal of Foo Bar",
                            "entity_types": {"journal": 9},
                            "evidence": {"openalex": {"records": 9, "count": 9}},
                        },
                        {
                            "name": "Foo Bar Conference",
                            "entity_types": {"conference": 2},
                            "evidence": {
                                "dblp": {"records": 1, "count": 1},
                                "openalex": {"records": 1, "count": 1},
                            },
                        },
                    ],
                }
            ],
        }
    )
    query = input_normalizer.normalize("XYZC")
    query.venue_type = VenueType.CONFERENCE

    with (
        patch(
            "aletheia_probe.dispatcher.AcronymResolver",
            return_value=AcronymResolver(cache, JournalCache(isolated_test_cache)),
        ),
        patch.object(
            query_dispatcher, "_query_backends", AsyncMock(return_value=[])
        ) as query_backends,
    ):
        await query_dispatcher._try_acronym_fallback(
            _unknown("XYZC"), query, [], time.time()
        )

    assert query_backends.call_args.args[1].raw_input == "Foo Bar Conference"


def _two_venues(conference_count: int) -> dict[str, object]:
    def venue(name: str, count: int) -> dict[str, object]:
        return {
            "name": name,
            "entity_types": {"conference": count},
            "evidence": {
                "dblp": {"records": 1, "count": count},
                "openalex": {"records": 1, "count": 1},
            },
        }

    return {
        "format": "aletheia-acronyms",
        "schema_version": 1,
        "acronyms": [
            {
                "acronym": "XYZC",
                "venues": [
                    venue("Foo Bar Conference", conference_count),
                    venue("Bar Baz Symposium", 1),
                ],
            }
        ],
    }


@pytest.mark.asyncio
async def test_ambiguous_acronym_is_not_retried_and_noted(
    isolated_test_cache: Path,
) -> None:
    """An acronym without a dominant venue stays unknown, with the reason."""
    cache = AcronymCache(db_path=isolated_test_cache)
    cache.import_dataset(_two_venues(2))
    query = input_normalizer.normalize("XYZC")
    query.venue_type = VenueType.CONFERENCE

    with (
        patch(
            "aletheia_probe.dispatcher.AcronymResolver",
            return_value=AcronymResolver(cache, JournalCache(isolated_test_cache)),
        ),
        patch.object(
            query_dispatcher, "_query_backends", AsyncMock(return_value=[])
        ) as query_backends,
    ):
        result = await query_dispatcher._try_acronym_fallback(
            _unknown("XYZC"), query, [], time.time()
        )

    query_backends.assert_not_awaited()
    assert result.assessment == AssessmentType.UNKNOWN
    assert result.reasoning == [
        "Acronym 'XYZC' is ambiguous: 'Foo Bar Conference' (dblp, openalex; 60%); "
        "'Bar Baz Symposium' (dblp, openalex; 40%)"
    ]


@pytest.mark.asyncio
async def test_resolved_acronym_lowers_confidence_and_says_so(
    isolated_test_cache: Path,
) -> None:
    """A result reached from a bare acronym is a little less confident."""
    cache = AcronymCache(db_path=isolated_test_cache)
    cache.import_dataset(_two_venues(98))
    query = input_normalizer.normalize("XYZC")
    query.venue_type = VenueType.CONFERENCE
    legitimate = _unknown("Foo Bar Conference").model_copy(
        update={
            "assessment": AssessmentType.LEGITIMATE,
            "confidence": 0.8,
            "reasoning": ["Found in a list"],
        }
    )

    with (
        patch(
            "aletheia_probe.dispatcher.AcronymResolver",
            return_value=AcronymResolver(cache, JournalCache(isolated_test_cache)),
        ),
        patch.object(query_dispatcher, "_query_backends", AsyncMock(return_value=[])),
        patch.object(
            query_dispatcher, "_calculate_assessment", return_value=legitimate
        ),
    ):
        result = await query_dispatcher._try_acronym_fallback(
            _unknown("XYZC"), query, [], time.time()
        )

    assert result.assessment == AssessmentType.LEGITIMATE
    assert result.confidence == pytest.approx(0.8 * ACRONYM_CONFIDENCE_FACTOR)
    assert result.acronym_expanded_from == "XYZC"
    assert result.reasoning[0].startswith(
        "Acronym 'XYZC' resolved to 'Foo Bar Conference'"
    )
    assert result.reasoning[1:] == ["Found in a list"]
