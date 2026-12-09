# SPDX-License-Identifier: MIT
"""DOAJ (Directory of Open Access Journals) backend for legitimate journal verification."""

import os
from typing import Any, cast
from urllib.parse import quote

import aiohttp

from ..backend_exceptions import BackendError, RateLimitError
from ..confidence_utils import MatchQuality, calculate_base_confidence
from ..enums import AssessmentType, EvidenceType
from ..fallback_chain import FallbackStrategy, QueryFallbackChain
from ..fallback_executor import automatic_fallback
from ..logging_config import get_detail_logger, get_status_logger
from ..models import BackendResult, BackendStatus, ListMatchEntry, QueryInput
from ..normalizer import venue_key
from ..retry_utils import async_retry_with_backoff
from ..updater.sources.doaj import DOAJSource
from ..utils.dead_code import code_is_used
from .base import ApiBackendWithCache, ConfiguredCachedBackend, get_backend_registry
from .fallback_mixin import FallbackStrategyMixin


detail_logger = get_detail_logger()
status_logger = get_status_logger()


# DOAJ title search results considered per query
DOAJ_SEARCH_PAGE_SIZE = 10


def _publisher_name(publisher: Any) -> str | None:
    """Publisher name of a DOAJ record: a string or an object with a name."""
    if isinstance(publisher, dict):
        name = publisher.get("name")
        return str(name) if name else None
    return str(publisher) if publisher else None


class DOAJBackend(ApiBackendWithCache, FallbackStrategyMixin):
    """Backend that checks DOAJ for legitimate open access journals."""

    def __init__(self, cache_ttl_hours: int = 24) -> None:
        """Initialize the DOAJ backend.

        Args:
            cache_ttl_hours: Time-to-live for cached results in hours. Defaults to 24.
        """
        super().__init__(cache_ttl_hours=cache_ttl_hours)
        self.base_url = "https://doaj.org/api/search/journals"

    def get_name(self) -> str:
        """Return the human-readable name of this backend.

        Returns:
            Backend identifier string ("doaj").
        """
        return "doaj"

    def get_evidence_type(self) -> EvidenceType:
        """Return the type of evidence this backend provides.

        Returns:
            EvidenceType.LEGITIMATE_LIST as DOAJ is a whitelist.
        """
        return EvidenceType.LEGITIMATE_LIST

    @code_is_used  # Called by ApiBackendWithCache.query()
    @automatic_fallback(
        [
            FallbackStrategy.ISSN,
            FallbackStrategy.NORMALIZED_NAME,
            FallbackStrategy.VENUE_KEY,
            FallbackStrategy.ALIASES,
        ]
    )
    async def _query_api(self, query_input: QueryInput) -> BackendResult:
        """Query DOAJ API with automatic fallback chain execution.

        Strategies executed in order:
        1. ISSN - primary ISSN identifier lookup
        2. NORMALIZED_NAME - exact journal name matching
        3. VENUE_KEY - a title with the same edition-independent key
        4. ALIASES - try alternative journal names

        The @automatic_fallback decorator handles all execution logic and
        calls the appropriate strategy handler methods automatically.

        Args:
            query_input: Normalized query input containing journal information

        Returns:
            BackendResult with assessment findings and fallback chain
        """
        # This method body is replaced by @automatic_fallback decorator
        # The NotImplementedError is never reached but satisfies mypy type checking
        raise NotImplementedError(
            "This method is handled by @automatic_fallback decorator"
        )

    @async_retry_with_backoff(
        max_retries=3,
        initial_delay=1.0,
        max_delay=30.0,
        exponential_base=2.0,
        exceptions=(RateLimitError, aiohttp.ClientError),
    )
    async def _fetch_from_doaj_api(
        self, url: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Fetch data from DOAJ API with retry logic for rate limits and network errors.

        Args:
            url: The API endpoint URL
            params: Query parameters

        Returns:
            JSON response data

        Raises:
            RateLimitError: When API rate limit is hit
            aiohttp.ClientError: For network-related errors
            Exception: For other HTTP errors
        """
        async with aiohttp.ClientSession(trust_env=True) as session:
            async with session.get(url, params=params, timeout=30) as response:
                self._check_rate_limit_response(response)

                if response.status == 200:
                    result: dict[str, Any] = await response.json()
                    return result
                else:
                    # For other HTTP errors, don't retry
                    error_text = await response.text()
                    raise BackendError(
                        f"DOAJ API error: HTTP {response.status}. Response: {error_text[:200]}",
                        backend_name=self.get_name(),
                    )

    def _calculate_match_confidence(
        self, query_input: QueryInput, bibjson: dict[str, Any]
    ) -> float:
        """Confidence of a DOAJ record as the queried venue.

        The same matches as the cached backends count: the ISSN, the exact
        title, an exact alias, or the same ``venue_key``. A title that only
        contains the query, or is contained in it ("JHEP" in "JHEP
        Reports"), is no match.

        Args:
            query_input: Normalized query input
            bibjson: DOAJ API result record

        Returns:
            Confidence score between 0.0 and 1.0 (0.0: not this venue)
        """
        normalization = query_input.normalized_venue
        issn = normalization.issn if normalization else None
        normalized_name = normalization.name if normalization else None
        aliases = normalization.aliases if normalization else []

        if issn and issn in {bibjson.get("pissn"), bibjson.get("eissn")}:
            return calculate_base_confidence(MatchQuality.EXACT_ISSN)

        title = str(bibjson.get("title") or "")
        doaj_title = title.lower().strip()
        if normalized_name and doaj_title == normalized_name.lower().strip():
            return calculate_base_confidence(MatchQuality.EXACT_NAME)
        if any(doaj_title == alias.lower().strip() for alias in aliases):
            return calculate_base_confidence(MatchQuality.EXACT_ALIAS)

        title_key = venue_key(title).key
        names = [self._original_text(query_input), normalized_name, *aliases]
        if title_key and any(
            name and venue_key(name).key == title_key for name in names
        ):
            return calculate_base_confidence(MatchQuality.VENUE_KEY)
        return 0.0

    # Strategy handler implementations for automatic fallback framework
    async def _search_by_issn(self, issn: str) -> dict[str, Any] | None:
        """Search DOAJ by ISSN/eISSN identifier.

        Args:
            issn: ISSN or eISSN identifier to search for

        Returns:
            First DOAJ result if found, None if no match
        """
        search_query = f"issn:{issn}"
        url = f"{self.base_url}/{quote(search_query, safe='')}"
        params = {"pageSize": 10}

        data = await self._fetch_from_doaj_api(url, params)
        results = data.get("results", [])
        result: dict[str, Any] | None = results[0] if results else None
        return result

    async def _search_titles(self, text: str) -> list[dict[str, Any]]:
        """DOAJ records whose title matches `text` in DOAJ's title search."""
        search_query = f'title:"{text}"'
        url = f"{self.base_url}/{quote(search_query, safe='')}"
        data = await self._fetch_from_doaj_api(url, {"pageSize": DOAJ_SEARCH_PAGE_SIZE})
        results: list[dict[str, Any]] = data.get("results", [])
        return results

    async def _search_by_name(
        self, name: str, exact: bool = True
    ) -> dict[str, Any] | None:
        """Search DOAJ for a journal with exactly this title.

        Args:
            name: Journal name to search for
            exact: Ignored; only exact titles match (see `_search_by_venue_key`)

        Returns:
            The DOAJ record with this title, None if there is none
        """
        name_lower = name.lower().strip()
        for result in await self._search_titles(name):
            if str(result.get("bibjson", {}).get("title") or "").lower() == name_lower:
                return result
        return None

    async def _search_by_venue_key(self, key: str, name: str) -> dict[str, Any] | None:
        """Search DOAJ for a journal whose title has the venue key `key`.

        Args:
            key: Lookup key as returned by ``normalizer.venue_key``
            name: The original name the key was computed from

        Returns:
            The first DOAJ record with this key, None if there is none
        """
        for result in await self._search_titles(key):
            title = str(result.get("bibjson", {}).get("title") or "")
            if venue_key(title).key == key:
                return result
        return None

    def _build_success_result_with_chain(
        self,
        data: dict[str, Any],
        query_input: QueryInput,
        chain: QueryFallbackChain,
        response_time: float,
    ) -> BackendResult:
        """Build success result with populated fallback chain.

        Args:
            data: Raw DOAJ result data
            query_input: Original query input
            chain: Populated fallback chain
            response_time: Total response time

        Returns:
            BackendResult indicating successful match
        """
        bibjson = data.get("bibjson", {})
        confidence = self._calculate_match_confidence(query_input, bibjson)

        return BackendResult(
            backend_name=self.get_name(),
            status=BackendStatus.FOUND,
            confidence=confidence,
            assessment=AssessmentType.LEGITIMATE,
            data={
                "doaj_title": bibjson.get("title"),
                "doaj_issn": bibjson.get("pissn"),
                "doaj_eissn": bibjson.get("eissn"),
                "doaj_publisher": bibjson.get("publisher"),
                "doaj_subjects": [s.get("term") for s in bibjson.get("subject", [])],
                "doaj_url": bibjson.get("ref", {}).get("journal"),
                "match_confidence": confidence,
                "candidates": [
                    ListMatchEntry(
                        name=str(bibjson.get("title") or ""),
                        issn=bibjson.get("pissn"),
                        eissn=bibjson.get("eissn"),
                        publisher=_publisher_name(bibjson.get("publisher")),
                        urls=[url]
                        if (url := bibjson.get("ref", {}).get("journal"))
                        else [],
                    ).model_dump(mode="json")
                ],
            },
            sources=["https://doaj.org"],
            error_message=None,
            response_time=response_time,
            fallback_chain=chain,
        )

    def _build_not_found_result_with_chain(
        self,
        query_input: QueryInput,
        chain: QueryFallbackChain,
        response_time: float,
    ) -> BackendResult:
        """Build not found result with populated fallback chain.

        Args:
            query_input: Original query input
            chain: Populated fallback chain
            response_time: Total response time

        Returns:
            BackendResult indicating no match found
        """
        return BackendResult(
            backend_name=self.get_name(),
            status=BackendStatus.NOT_FOUND,
            confidence=0.0,
            assessment=None,
            data={"query_params": "searched DOAJ database"},
            sources=["https://doaj.org"],
            error_message=None,
            response_time=response_time,
            fallback_chain=chain,
        )


class DOAJLocalBackend(ConfiguredCachedBackend):
    """DOAJ backend registered in the backend registry.

    Always registered so that ``aletheia-probe sync doaj`` works regardless of
    ``DOAJ_MODE``.  At query time the mode is checked:

    - ``DOAJ_MODE=local``   → query the local SQLite cache (populated by sync)
    - ``DOAJ_MODE=remote`` (default) → delegate to :class:`DOAJBackend` (HTTP API)

    The CSV file for local mode must be placed in ``doaj/`` of the data
    directory (``paths.data_dir()``) and imported via ``aletheia-probe sync doaj``.
    """

    def __init__(self, remote_cache_ttl_hours: int = 24) -> None:
        super().__init__(
            backend_name="doaj",
            list_type=AssessmentType.LEGITIMATE,
            evidence_type=EvidenceType.LEGITIMATE_LIST,
            cache_ttl_hours=24 * 30,  # Monthly cache for static file
            data_source_factory=lambda: DOAJSource(),
        )
        self._remote_cache_ttl_hours = remote_cache_ttl_hours
        self._remote_backend: DOAJBackend | None = None

    def _get_remote_backend(self) -> DOAJBackend:
        if self._remote_backend is None:
            self._remote_backend = DOAJBackend(
                cache_ttl_hours=self._remote_cache_ttl_hours
            )
        return self._remote_backend

    async def query(self, query_input: QueryInput) -> BackendResult:
        """Query local cache when DOAJ_MODE=local, otherwise use HTTP API."""
        mode = os.environ.get("DOAJ_MODE", "remote").strip().lower()
        if mode == "local":
            return cast(BackendResult, await super().query(query_input))
        return await self._get_remote_backend().query(query_input)


# Register the backend with factory for configuration support
get_backend_registry().register_factory(
    "doaj",
    lambda cache_ttl_hours=24: DOAJLocalBackend(remote_cache_ttl_hours=cache_ttl_hours),
    default_config={"cache_ttl_hours": 24},
)
