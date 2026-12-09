# SPDX-License-Identifier: MIT
"""Tests for DOAJ backend."""

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientError

from aletheia_probe.backend_exceptions import BackendError, RateLimitError
from aletheia_probe.backends.doaj import DOAJBackend
from aletheia_probe.models import (
    BackendResult,
    BackendStatus,
    NormalizedVenueInput,
    QueryInput,
    VenueType,
)


class TestDOAJBackend:
    """Test cases for DOAJBackend."""

    @pytest.fixture
    def backend(self):
        """Create backend instance with mocked cache."""
        backend = DOAJBackend()
        backend.assessment_cache = MagicMock()
        backend.assessment_cache.get_cached_assessment.return_value = None
        return backend

    @pytest.fixture
    def query_input(self):
        """Create sample query input."""
        return QueryInput(
            raw_input="Journal of Testing",
            aliases=[],
            normalized_venue=NormalizedVenueInput(
                original_text="Journal of Testing",
                name="journal of testing",
                acronym=None,
                issn="1234-5678",
                eissn=None,
                venue_type=VenueType.JOURNAL,
                aliases=[],
                input_identifiers={"issn": "1234-5678"},
            ),
        )

    @pytest.mark.asyncio
    async def test_query_success_issn(self, backend, query_input):
        """Test successful query by ISSN."""
        mock_response_data = {
            "results": [
                {
                    "bibjson": {
                        "title": "Journal of Testing",
                        "pissn": "1234-5678",
                        "eissn": "8765-4321",
                        "publisher": "Test Pub",
                    }
                }
            ]
        }

        with patch("aiohttp.ClientSession.get") as mock_get:
            mock_response = AsyncMock()
            mock_response.status = 200
            mock_response.json = AsyncMock(return_value=mock_response_data)
            mock_get.return_value.__aenter__.return_value = mock_response

            result = await backend.query(query_input)

            assert result.status == BackendStatus.FOUND
            assert result.confidence == 1.0  # Exact ISSN match
            assert result.data["doaj_title"] == "Journal of Testing"
            assert result.data["doaj_issn"] == "1234-5678"
            assert result.data["candidates"] == [
                {
                    "name": "Journal of Testing",
                    "issn": "1234-5678",
                    "eissn": "8765-4321",
                    "publisher": "Test Pub",
                    "urls": [],
                }
            ]

    @pytest.mark.asyncio
    async def test_query_success_title_exact(self, backend):
        """Test successful query by exact title."""
        query_input = QueryInput(
            raw_input="Journal of Testing",
            aliases=[],
            normalized_venue=NormalizedVenueInput(
                original_text="Journal of Testing",
                name="journal of testing",
                acronym=None,
                issn=None,
                eissn=None,
                venue_type=VenueType.JOURNAL,
                aliases=[],
                input_identifiers={},
            ),
        )
        mock_response_data = {
            "results": [
                {
                    "bibjson": {
                        "title": "Journal of Testing",
                        "pissn": "1234-5678",
                    }
                }
            ]
        }

        with patch("aiohttp.ClientSession.get") as mock_get:
            mock_response = AsyncMock()
            mock_response.status = 200
            mock_response.json = AsyncMock(return_value=mock_response_data)
            mock_get.return_value.__aenter__.return_value = mock_response

            result = await backend.query(query_input)

            assert result.status == BackendStatus.FOUND
            assert result.confidence == 0.95  # Exact name match base confidence

    @pytest.mark.asyncio
    async def test_query_not_found(self, backend, query_input):
        """Test query with no results."""
        mock_response_data = {"results": []}

        with patch("aiohttp.ClientSession.get") as mock_get:
            mock_response = AsyncMock()
            mock_response.status = 200
            mock_response.json = AsyncMock(return_value=mock_response_data)
            mock_get.return_value.__aenter__.return_value = mock_response

            result = await backend.query(query_input)

            assert result.status == BackendStatus.NOT_FOUND
            assert result.confidence == 0.0

    @pytest.mark.asyncio
    async def test_rate_limit_handling(self, backend, query_input):
        """Test handling of rate limit responses."""
        with patch("aiohttp.ClientSession.get") as mock_get:
            mock_response = AsyncMock()
            mock_response.status = 429
            mock_response.headers = {"Retry-After": "10"}
            mock_get.return_value.__aenter__.return_value = mock_response

            # The _query_api catches exceptions and returns error result
            # But here we want to verify RateLimitError is raised internally
            # or handled correctly by the retry logic.
            # Since we mock the session, the retry logic in _fetch_from_doaj_api
            # will see RateLimitError raised by _check_rate_limit_response
            # and retry. We need to exhaust retries or mock success after retry.

            # Let's mock it raising RateLimitError constantly to see it fail eventually
            # wait, _query_api catches Exception.

            result = await backend.query(query_input)

            # Should eventually return RATE_LIMITED status
            assert result.status == BackendStatus.RATE_LIMITED
            assert "Rate limit exceeded" in result.error_message

    @pytest.mark.asyncio
    async def test_http_error_handling(self, backend, query_input):
        """Test handling of generic HTTP errors."""
        with patch("aiohttp.ClientSession.get") as mock_get:
            mock_response = AsyncMock()
            mock_response.status = 500
            mock_response.text = AsyncMock(return_value="Server Error")
            mock_get.return_value.__aenter__.return_value = mock_response

            result = await backend.query(query_input)

            assert result.status == BackendStatus.ERROR
            assert "DOAJ API error: HTTP 500" in result.error_message

    @staticmethod
    def _query(name: str) -> QueryInput:
        return QueryInput(
            raw_input=name,
            normalized_venue=NormalizedVenueInput(
                original_text=name,
                name=name.lower(),
                acronym=None,
                issn=None,
                eissn=None,
                venue_type=VenueType.JOURNAL,
                aliases=[],
                input_identifiers={},
            ),
        )

    @staticmethod
    def _search_returns(titles: list[str]):
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.json = AsyncMock(
            return_value={
                "results": [
                    {"bibjson": {"title": title, "eissn": f"0000-000{i}"}}
                    for i, title in enumerate(titles)
                ]
            }
        )
        patcher = patch("aiohttp.ClientSession.get")
        mock_get = patcher.start()
        mock_get.return_value.__aenter__.return_value = mock_response
        return patcher

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("query", "titles"),
        [
            # A title containing the query is another journal (#1178)
            ("JHEP", ["JHEP Reports"]),
            ("Nature", ["Nature-Nurture Journal of Psychology"]),
            ("Physical Review", ["Physical Review X"]),
            # A query containing the title as well
            ("Journal of Computations in Biology", ["Journal of Computations"]),
            # Similar words are no match either
            ("Journal of Computations", ["Journal of Computation"]),
        ],
    )
    async def test_title_that_only_resembles_the_query_is_not_found(
        self, backend, query: str, titles: list[str]
    ):
        patcher = self._search_returns(titles)
        try:
            result = await backend.query(self._query(query))
        finally:
            patcher.stop()
        assert result.status == BackendStatus.NOT_FOUND

    @pytest.mark.asyncio
    async def test_title_with_the_same_venue_key_is_found(self, backend):
        patcher = self._search_returns(
            ["Proceedings of the Society for Testing", "The Society for Testing"]
        )
        try:
            result = await backend.query(self._query("Society for Testing"))
        finally:
            patcher.stop()
        assert result.status == BackendStatus.FOUND
        assert result.data["doaj_title"] == "Proceedings of the Society for Testing"
        assert result.confidence == 0.85

    def test_issn_matches_print_or_electronic(self, backend):
        query = self._query("Anything")
        query.normalized_venue.issn = "2589-5559"
        bibjson = {"title": "Other", "pissn": "1111-1111", "eissn": "2589-5559"}
        assert backend._calculate_match_confidence(query, bibjson) == 1.0
