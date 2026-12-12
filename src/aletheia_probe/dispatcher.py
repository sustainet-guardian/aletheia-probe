# SPDX-License-Identifier: MIT
"""Query dispatcher for orchestrating backend assessment requests."""

import asyncio
import time
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from .acronym_resolution import AcronymResolution, AcronymResolver
from .backends.base import Backend, get_backend_registry
from .cache import JournalCache, custom_list_manager
from .cited_work import cited_work_reasons, mark_cited_work
from .confidence_utils import MatchQuality, calculate_base_confidence
from .config import get_config_manager
from .constants import (
    ACRONYM_CONFIDENCE_FACTOR,
    AGREEMENT_BONUS_AMOUNT,
    CONFIDENCE_THRESHOLD_HIGH,
    CONFIDENCE_THRESHOLD_LOW,
)
from .cross_validation import get_cross_validation_registry
from .enums import AssessmentType, EvidenceType, IssnOrigin
from .fallback_chain import FallbackStrategy, QueryFallbackChain
from .logging_config import get_detail_logger, get_status_logger
from .lookup import VenueLookupService
from .models import (
    AssessmentResult,
    BackendResult,
    BackendStatus,
    NormalizedVenueInput,
    QueryInput,
    VenueType,
)
from .normalizer import input_normalizer
from .openalex import create_openalex_client
from .quality_assessment import QualityAssessmentProcessor
from .validation import validate_issn
from .venue_type_check import mark_venue_type, venue_type_reasons


@dataclass
class EvidenceClassification:
    """Classification of evidence by type from backend results."""

    predatory_list: list[BackendResult]
    legitimate_list: list[BackendResult]
    heuristic: list[BackendResult]


def issn_origins(query_input: QueryInput) -> dict[str, IssnOrigin]:
    """The ISSNs of the query, each with its origin.

    An ISSN without a recorded origin (a query built without the dispatcher,
    e.g. in a test) counts as given in the citation.
    """
    venue = query_input.normalized_venue
    if venue is None:
        return {}
    return {
        value: venue.identifier_origins.get(value, IssnOrigin.CITATION)
        for value in (venue.issn, venue.eissn)
        if value
    }


def mark_name_issn_match(
    result: BackendResult, query_input: QueryInput
) -> BackendResult:
    """Report a match through an ISSN found by the venue name as such (#1281).

    A backend matches the ISSN slots of the query and reports ``issn`` or
    ``eissn``. If the ISSN it used was found through the venue name, the name
    is the only evidence: the strategy becomes ``name_issn`` and the confidence
    is at most that of a name match.
    """
    venue = query_input.normalized_venue
    if (
        venue is None
        or result.status != BackendStatus.FOUND
        or result.successful_strategy
        not in (FallbackStrategy.ISSN, FallbackStrategy.EISSN)
    ):
        return result
    # A backend without a value in the slot of its strategy uses the other one.
    used = (
        venue.issn or venue.eissn
        if result.successful_strategy == FallbackStrategy.ISSN
        else venue.eissn or venue.issn
    )
    if used is None or venue.identifier_origins.get(used) != IssnOrigin.NAME:
        return result
    # The strategy is read from the chain whenever a result is validated, so
    # the successful attempt itself is relabelled; what was tried is kept.
    chain = result.fallback_chain.model_copy(deep=True)
    for attempt in chain.attempts:
        if attempt.success:
            attempt.strategy = FallbackStrategy.NAME_ISSN
            break
    return result.model_copy(
        update={
            "fallback_chain": chain,
            "successful_strategy": FallbackStrategy.NAME_ISSN,
            "confidence": min(
                result.confidence, calculate_base_confidence(MatchQuality.EXACT_NAME)
            ),
        }
    )


class QueryDispatcher:
    """Orchestrates queries to multiple backends and aggregates results.

    The QueryDispatcher is the central component for journal assessment. It:
    - Coordinates queries across multiple data sources (backends)
    - Aggregates results using weighted voting
    - Applies heuristics and agreement bonuses
    - Returns a consolidated assessment with confidence scores

    Examples:
        Basic usage:
        >>> import asyncio
        >>> from aletheia_probe import query_dispatcher
        >>> from aletheia_probe.models import QueryInput
        >>>
        >>> async def assess():
        ...     query = QueryInput(
        ...         raw_input="Nature Communications",
        ...         normalized_venue=NormalizedVenueInput(
        ...             original_text="Nature Communications",
        ...             name="nature communications",
        ...             issn="2041-1723",
        ...             venue_type=VenueType.JOURNAL,
        ...         ),
        ...     )
        ...     result = await query_dispatcher.assess_journal(query)
        ...     print(f"Classification: {result.assessment}")
        ...     print(f"Confidence: {result.confidence:.0%}")
        ...     return result
        >>>
        >>> asyncio.run(assess())

        Processing the result:
        >>> result = await query_dispatcher.assess_journal(query)
        >>> if result.assessment == AssessmentType.PREDATORY:
        ...     print("Warning: This journal may be predatory")
        ...     for backend in result.backend_results:
        ...         print(f"  {backend.backend_name}: {backend.assessment}")
    """

    def __init__(self) -> None:
        """Initialize the QueryDispatcher.

        Loads configuration, initializes loggers, and sets up the central
        orchestration state.
        """
        self.config_manager = get_config_manager()
        self.config = self.config_manager.load_config()
        self.detail_logger = get_detail_logger()
        self.status_logger = get_status_logger()
        self.cross_validation_registry = get_cross_validation_registry()
        self.quality_processor = QualityAssessmentProcessor()
        self._cache_ttl_hours_override: int | None = None
        self._backend_cache: dict[str, Backend] = {}

    # The caches open (and create) the cache database. They are created on
    # first use, not with the module-level `query_dispatcher`, so that
    # importing aletheia_probe never touches the working directory.
    @cached_property
    def journal_cache(self) -> JournalCache:
        """The journal cache, opened on first use."""
        return JournalCache()

    @cached_property
    def lookup_service(self) -> VenueLookupService:
        """The venue lookup service, created on first use."""
        return VenueLookupService(journal_cache=self.journal_cache)

    def set_cache_ttl_hours_override(self, hours: int) -> None:
        """Override cache TTL for all backends.

        Intended for long-running batch jobs where the default 24h TTL would
        expire mid-run, forcing redundant re-queries of the same journals.

        Args:
            hours: TTL in hours to apply to all backends that support it
        """
        self._cache_ttl_hours_override = hours

    async def assess_journal(
        self,
        query_input: QueryInput,
        *,
        use_acronyms: bool = True,
    ) -> AssessmentResult:
        """Assess a journal using all enabled backends.

        Args:
            query_input: Normalized query input
            use_acronyms: Whether to retry with an expansion from the acronym
                table when the first result is not confident

        Returns:
            AssessmentResult with aggregated assessment from all backends
        """
        start_time = time.time()
        (
            normalized_venue,
            normalization_failure,
        ) = await self._normalize_for_dispatch(query_input)
        query_input = self._attach_normalization_to_query(query_input, normalized_venue)
        if normalization_failure:
            return self._build_normalization_blocked_result(
                query_input, normalization_failure, start_time
            )

        query_input = await self._enrich_query_identifiers(query_input)

        # Get enabled backends from registry
        enabled_backends = self._get_enabled_backends()

        self.detail_logger.info(
            f"Dispatcher: Found {len(enabled_backends)} enabled backends: {[b.get_name() for b in enabled_backends]}"
        )
        self.detail_logger.info(f"Dispatcher: Assessing query: {query_input.raw_input}")

        if not enabled_backends:
            self.status_logger.warning("No enabled backends found")
            return AssessmentResult(
                input_query=query_input.raw_input,
                assessment=AssessmentType.UNKNOWN,
                confidence=0.0,
                overall_score=0.0,
                backend_results=[],
                metadata=None,
                reasoning=["No backends available for assessment"],
                processing_time=time.time() - start_time,
                acronym_expanded_from=query_input.acronym_expanded_from,
                acronym_expansion_used=bool(query_input.acronym_expanded_from),
            )

        self.status_logger.info(
            f"Querying {len(enabled_backends)} backends for: {query_input.raw_input}"
        )

        # Query all backends concurrently
        backend_results = await self._query_backends(enabled_backends, query_input)

        # Calculate final assessment using simple heuristics
        assessment_result = self._calculate_assessment(
            query_input, backend_results, time.time() - start_time
        )

        # Acronym fallback: If initial query yields no confident results and input looks
        # like an acronym with a cached expansion, retry with the expanded name
        if not use_acronyms:
            return assessment_result
        return await self._try_acronym_fallback(
            assessment_result,
            query_input,
            enabled_backends,
            start_time,
        )

    async def _normalize_for_dispatch(
        self, query_input: QueryInput
    ) -> tuple[NormalizedVenueInput, str | None]:
        """Build minimal normalization payload and evaluate gating failures."""
        requested_venue_type = (
            query_input.venue_type
            if query_input.venue_type != VenueType.UNKNOWN
            else VenueType.JOURNAL
        )

        lookup_result = self.lookup_service.lookup(
            query_input.raw_input,
            venue_type=requested_venue_type,
        )
        query_identifiers = (
            dict(query_input.normalized_venue.input_identifiers)
            if query_input.normalized_venue
            else {}
        )
        primary_name = (lookup_result.normalized_name or "").strip() or None
        selected_issn = query_identifiers.get("issn") or (
            lookup_result.issns[0] if lookup_result.issns else None
        )
        selected_eissn = query_identifiers.get("eissn") or (
            lookup_result.eissns[0] if lookup_result.eissns else None
        )

        consistency_errors = list(lookup_result.consistency_errors)
        failure_reason: str | None = None
        if not primary_name and not (selected_issn or selected_eissn):
            failure_reason = "Normalization did not resolve a name or identifier"

        doi_venue = query_input.doi_venue
        doi_ids = set(doi_venue.issns) if doi_venue else set()
        # Identifiers the entry itself gives; those of its DOI are checked apart.
        input_ids = {value for value in query_identifiers.values() if value} - doi_ids
        doi_venue_conflict = False
        if primary_name and (input_ids or doi_ids):
            resolved_ids: set[str] = set()
            for candidate in lookup_result.candidates:
                if candidate.normalized_name != primary_name:
                    continue
                if candidate.issn:
                    resolved_ids.add(candidate.issn)
                if candidate.eissn:
                    resolved_ids.add(candidate.eissn)

            if resolved_ids and input_ids and input_ids.isdisjoint(resolved_ids):
                consistency_errors.append(
                    "Input mismatch: provided identifier(s) "
                    f"{sorted(input_ids)} do not match '{primary_name}' "
                    f"(resolved identifiers: {sorted(resolved_ids)})"
                )
            if doi_venue and resolved_ids and doi_ids.isdisjoint(resolved_ids):
                doi_venue_conflict = True
                consistency_errors.append(
                    "DOI venue mismatch: the cited DOI belongs to "
                    f"'{doi_venue.venue_name}' {sorted(doi_ids)}, not to "
                    f"'{primary_name}' (resolved identifiers: {sorted(resolved_ids)})"
                )

        if consistency_errors:
            failure_reason = "; ".join(sorted(set(consistency_errors)))

        # An ISSN the input does not give was resolved from the venue name.
        identifier_origins = (
            dict(query_input.normalized_venue.identifier_origins)
            if query_input.normalized_venue
            else {}
        )
        for value in (selected_issn, selected_eissn):
            if value and value not in query_identifiers.values():
                identifier_origins[value] = IssnOrigin.NAME
        normalized_venue = NormalizedVenueInput(
            original_text=lookup_result.raw_input,
            venue_type=requested_venue_type,
            name=primary_name,
            acronym=query_input.acronym_expanded_from,
            issn=selected_issn,
            eissn=selected_eissn,
            aliases=lookup_result.aliases,
            input_identifiers=query_identifiers,
            doi_venue_conflict=doi_venue_conflict,
            identifier_origins=identifier_origins,
        )
        return normalized_venue, failure_reason

    def _attach_normalization_to_query(
        self, query_input: QueryInput, normalized_venue: NormalizedVenueInput
    ) -> QueryInput:
        """Attach normalization payload to query input."""
        return query_input.model_copy(update={"normalized_venue": normalized_venue})

    def _build_normalization_blocked_result(
        self,
        query_input: QueryInput,
        failure_reason: str,
        start_time: float,
    ) -> AssessmentResult:
        """Build a no-assessment result when normalization gate is not OK."""
        reason = failure_reason or "Normalization failed; no assessment possible"
        self.status_logger.warning(f"Normalization blocked assessment: {reason}")
        return AssessmentResult(
            input_query=query_input.raw_input,
            assessment=AssessmentType.INSUFFICIENT_DATA,
            confidence=0.0,
            overall_score=0.0,
            backend_results=[],
            metadata=None,
            reasoning=[reason],
            processing_time=time.time() - start_time,
            acronym_expanded_from=query_input.acronym_expanded_from,
            acronym_expansion_used=bool(query_input.acronym_expanded_from),
            venue_type=query_input.venue_type,
            doi_venue_conflict=bool(
                query_input.normalized_venue
                and query_input.normalized_venue.doi_venue_conflict
            ),
            issn_origins=issn_origins(query_input),
        )

    async def _enrich_query_identifiers(self, query_input: QueryInput) -> QueryInput:
        """Enrich query identifiers with reliable ISSN/eISSN from cache/API."""
        normalization = query_input.normalized_venue
        if not normalization:
            return query_input

        if normalization.issn or normalization.eissn:
            return query_input

        normalized_name = (normalization.name or "").strip().lower()
        if not normalized_name:
            return query_input

        claims = self.journal_cache.get_identifier_claims_by_normalized_name(
            normalized_name
        )
        if claims.is_conflicting:
            # The name maps to more than one identity in the cache; resolving it
            # by name again (OpenAlex) cannot disambiguate, so do not enrich.
            # The conflict itself is already reported as a warning by the lookup
            # step in _normalize_for_dispatch, which always runs before this.
            self.detail_logger.info(
                f"Skipping identifier enrichment for '{query_input.raw_input}': "
                f"conflicting source claims ({claims.describe()})"
            )
            return query_input

        cache_ids = claims.to_identifiers()
        if cache_ids:
            self.detail_logger.debug(
                f"Using cached identifiers for '{normalized_name}': {cache_ids}"
            )
            return self._with_name_issns(query_input, cache_ids)

        resolved = await self._resolve_identifiers_from_openalex(query_input)
        if not resolved:
            return query_input

        identifiers_update: dict[str, str] = {}
        if resolved.get("issn"):
            identifiers_update["issn"] = str(resolved["issn"])
        if resolved.get("eissn"):
            identifiers_update["eissn"] = str(resolved["eissn"])

        if not identifiers_update:
            return query_input

        # Used for this query only: storing it would make later assessments
        # depend on which ones ran before on this machine
        self.status_logger.info(
            f"Resolved ISSN via OpenAlex for '{query_input.raw_input}': {identifiers_update}"
        )
        return self._with_name_issns(query_input, identifiers_update)

    @staticmethod
    def _with_name_issns(
        query_input: QueryInput, identifiers: dict[str, str]
    ) -> QueryInput:
        """The query with ISSNs found through the venue name in its empty slots."""
        normalization = query_input.normalized_venue
        if normalization is None:
            return query_input
        issn = normalization.issn or identifiers.get("issn")
        eissn = normalization.eissn or identifiers.get("eissn")
        origins = dict(normalization.identifier_origins)
        for value in (issn, eissn):
            if value and value not in origins:
                origins[value] = IssnOrigin.NAME
        return query_input.model_copy(
            update={
                "normalized_venue": normalization.model_copy(
                    update={
                        "issn": issn,
                        "eissn": eissn,
                        "identifier_origins": origins,
                    }
                )
            }
        )

    async def _resolve_identifiers_from_openalex(
        self, query_input: QueryInput
    ) -> dict[str, str] | None:
        """Resolve ISSN/eISSN by venue name from OpenAlex."""
        normalization = query_input.normalized_venue
        normalized_name = (
            ((normalization.name if normalization else "") or "").strip().lower()
        )
        if not normalized_name:
            return None

        try:
            async with create_openalex_client() as client:
                candidates: list[dict[str, Any]] = []
                get_sources_by_name = getattr(client, "get_sources_by_name", None)
                if callable(get_sources_by_name):
                    candidates = await get_sources_by_name(normalized_name)

                source = None
                if candidates:
                    source = self._select_exact_identifier_source(
                        normalized_name, candidates
                    )
                if not source:
                    source = await client.get_source_by_name(normalized_name)
        except Exception as e:
            self.detail_logger.warning(
                f"OpenAlex identifier resolution failed for '{normalized_name}': {e}"
            )
            return None

        if not isinstance(source, dict):
            return None

        display_name = str(source.get("display_name") or "").strip()
        if not self._is_reliable_name_match(normalized_name, display_name):
            return None

        resolved = self._extract_reliable_issn_pair(source)
        if not resolved:
            return None

        result: dict[str, str] = {}
        if resolved[0]:
            result["issn"] = resolved[0]
        if resolved[1]:
            result["eissn"] = resolved[1]
        return result

    def _select_exact_identifier_source(
        self, normalized_name: str, candidates: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Choose a unique exact-name OpenAlex candidate with reliable ISSN metadata."""
        exact_matches: list[dict[str, Any]] = []
        exact_match_pairs: set[tuple[str | None, str | None]] = set()

        for candidate in candidates:
            display_name = str(candidate.get("display_name") or "").strip()
            if not display_name:
                continue

            normalized_query = input_normalizer.normalize(display_name)
            normalized_display = (
                (
                    (normalized_query.normalized_venue.name or "")
                    if normalized_query.normalized_venue
                    else ""
                )
                .strip()
                .lower()
            )
            if normalized_display != normalized_name:
                continue

            issn_pair = self._extract_reliable_issn_pair(candidate)
            if not issn_pair:
                continue

            exact_matches.append(candidate)
            exact_match_pairs.add(issn_pair)

        if not exact_matches:
            return None

        if len(exact_match_pairs) != 1:
            return None

        return max(exact_matches, key=lambda source: int(source.get("works_count", 0)))

    def _is_reliable_name_match(self, query_name: str, display_name: str) -> bool:
        """Check if OpenAlex display name reliably matches the query name."""
        if not display_name:
            return False
        normalized_query = input_normalizer.normalize(display_name)
        normalized_display = (
            (
                (normalized_query.normalized_venue.name or "")
                if normalized_query.normalized_venue
                else ""
            )
            .strip()
            .lower()
        )
        if not normalized_display:
            return False
        if normalized_display == query_name:
            return True
        return normalized_display in query_name or query_name in normalized_display

    def _extract_reliable_issn_pair(
        self, source: dict[str, Any]
    ) -> tuple[str | None, str | None] | None:
        """Extract a reliable ISSN/eISSN pair from OpenAlex source payload."""
        issn_l_raw = source.get("issn_l")
        issn_l = str(issn_l_raw).strip() if issn_l_raw else None
        if issn_l and not validate_issn(issn_l):
            issn_l = None

        issn_values = source.get("issn", [])
        candidates = []
        if isinstance(issn_values, list):
            for value in issn_values:
                candidate = str(value).strip()
                if validate_issn(candidate):
                    candidates.append(candidate)

        deduped: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            if candidate not in seen:
                deduped.append(candidate)
                seen.add(candidate)
        candidates = deduped

        if issn_l and issn_l not in seen:
            candidates.insert(0, issn_l)

        if not candidates:
            return None

        if len(candidates) == 1:
            return candidates[0], None
        if issn_l:
            eissn = next((c for c in candidates if c != issn_l), None)
            return issn_l, eissn

        return None

    def _apply_cross_validation(
        self, backend_results: list[BackendResult], reasoning: list[str]
    ) -> list[BackendResult]:
        """Apply cross-validation to backend results and adjust confidence scores.

        Args:
            backend_results: List of backend results to cross-validate
            reasoning: List to append reasoning messages to

        Returns:
            List of backend results with confidence adjustments applied
        """
        successful_results = [
            r for r in backend_results if r.status == BackendStatus.FOUND
        ]

        if len(successful_results) < 2:
            self.detail_logger.debug("Insufficient results for cross-validation")
            return backend_results

        # Create result lookup by backend name for efficient access
        # Include ALL results (not just successful) for cross-validation
        result_map = {r.backend_name: r for r in backend_results}

        # Get all registered pairs from the cross-validation registry
        registered_pairs = self.cross_validation_registry.get_registered_pairs()

        cross_validation_applied = False
        adjusted_results = []
        max_total_adjustment = 0.25

        # Each pair is validated once per participating backend (A↔B and B↔A) so
        # that both backends receive their confidence adjustment. The reasoning
        # list is shared across backends, so a pair must only be described once.
        described_pairs: set[tuple[str, str]] = set()

        for result in backend_results:
            if result.status != BackendStatus.FOUND:
                # Keep non-successful results unchanged
                adjusted_results.append(result)
                continue

            # Check if this result can be cross-validated with any other result
            pair_adjustments: list[float] = []
            cross_validation_data_list: list[dict[str, Any]] = []
            backend_name = result.backend_name

            for backend1, backend2 in registered_pairs:
                if backend_name == backend1 and backend2 in result_map:
                    other_result = result_map[backend2]
                elif backend_name == backend2 and backend1 in result_map:
                    other_result = result_map[backend1]
                else:
                    continue

                # Cross-validation requires actual findings from both backends.
                if other_result.status != BackendStatus.FOUND:
                    continue

                # Apply cross-validation for this pair
                validation_result = self.cross_validation_registry.validate_pair(
                    backend_name, result, other_result.backend_name, other_result
                )

                if validation_result:
                    adjustment = float(
                        validation_result.get("confidence_adjustment", 0.0)
                    )
                    pair_adjustments.append(adjustment)
                    cross_validation_data_list.append(
                        {
                            **validation_result,
                            "paired_backend": other_result.backend_name,
                        }
                    )
                    cross_validation_applied = True

                    self.detail_logger.debug(
                        f"Cross-validation applied between {backend_name} and {other_result.backend_name}: "
                        f"adjustment={adjustment:+.3f}"
                    )

                    # Add cross-validation reasoning, once per backend pair.
                    # Validators normalize the argument order internally, so the
                    # reasoning is identical for both directions of a pair.
                    pair_key = (
                        min(backend_name, other_result.backend_name),
                        max(backend_name, other_result.backend_name),
                    )
                    if (
                        validation_result.get("reasoning")
                        and pair_key not in described_pairs
                    ):
                        described_pairs.add(pair_key)
                        reasoning.extend(
                            [f"Cross-validation ({pair_key[0]} ↔ {pair_key[1]}):"]
                            + [
                                f"  {reason}"
                                for reason in validation_result["reasoning"][:3]
                            ]
                        )
            confidence_adjustment = max(
                -max_total_adjustment,
                min(max_total_adjustment, sum(pair_adjustments)),
            )

            # Create adjusted result
            new_confidence = max(
                0.0, min(1.0, result.confidence + confidence_adjustment)
            )

            data_with_cross_validation = {**result.data}
            if cross_validation_data_list:
                data_with_cross_validation["cross_validations"] = (
                    cross_validation_data_list
                )
                if len(cross_validation_data_list) == 1:
                    # Backward compatibility with existing consumers/tests.
                    data_with_cross_validation["cross_validation"] = (
                        cross_validation_data_list[0]
                    )

            # Create new result with adjusted confidence and cross-validation data
            adjusted_result = BackendResult(
                backend_name=result.backend_name,
                status=result.status,
                confidence=new_confidence,
                assessment=result.assessment,
                data=data_with_cross_validation,
                sources=result.sources,
                error_message=result.error_message,
                response_time=result.response_time,
                cached=result.cached,
                execution_time_ms=result.execution_time_ms,
                evidence_type=result.evidence_type,
                fallback_chain=result.fallback_chain,
            )
            adjusted_results.append(adjusted_result)

        if cross_validation_applied:
            self.detail_logger.info(
                "Cross-validation adjustments applied to backend results"
            )

        return adjusted_results

    async def _try_acronym_fallback(
        self,
        assessment_result: AssessmentResult,
        query_input: QueryInput,
        enabled_backends: list[Backend],
        start_time: float,
    ) -> AssessmentResult:
        """Retry with a venue of the acronym dataset if the result is not confident.

        The input is resolved by ``AcronymResolver``, in this order:

        1. a bare acronym (e.g. "ICML"), only if one venue clearly dominates;
        2. another name of a venue, by its venue key;
        3. an ISSN of the query.

        The backends are then queried once more with the venue's name. An
        assessment reached from a bare acronym has its confidence lowered
        by ``ACRONYM_CONFIDENCE_FACTOR``; the reasoning says how the acronym
        was resolved, or why it was not.

        Args:
            assessment_result: The initial assessment result
            query_input: The original query input
            enabled_backends: List of enabled backends for re-querying
            start_time: Start time for processing time calculation

        Returns:
            Either the original assessment_result or improved result from expansion
        """
        if not self._should_try_acronym_fallback(assessment_result, query_input):
            return assessment_result

        resolver = AcronymResolver()
        venue_type = query_input.venue_type.value
        raw_input = query_input.raw_input.strip()
        notes: list[str] = []

        def resolutions() -> Iterator[AcronymResolution]:
            if input_normalizer._is_standalone_acronym(raw_input):
                yield resolver.resolve_acronym(raw_input, venue_type)
            yield resolver.resolve_name(raw_input, venue_type)
            issn = (
                query_input.normalized_venue.issn
                if query_input.normalized_venue
                else None
            )
            if issn:
                yield resolver.resolve_issn(issn)

        resolution = None
        for candidate in resolutions():
            if candidate.venue:
                resolution = candidate
                break
            if candidate.note:
                notes.append(candidate.note)

        if resolution is None or resolution.venue is None:
            if notes:
                return assessment_result.model_copy(
                    update={"reasoning": [*assessment_result.reasoning, *notes]}
                )
            return assessment_result

        expanded_name = resolution.venue.name
        self.status_logger.info(
            f"No confident results for '{query_input.raw_input}'. "
            f"Retrying with expanded name: '{expanded_name}'"
        )
        expanded_query = input_normalizer.normalize(expanded_name)
        expanded_query.venue_type = query_input.venue_type
        expanded_query.acronym_expanded_from = query_input.raw_input

        retry_results = await self._query_backends(enabled_backends, expanded_query)
        retry_assessment = self._calculate_assessment(
            expanded_query, retry_results, time.time() - start_time
        )
        confidence = retry_assessment.confidence
        if resolution.via == "acronym":
            confidence *= ACRONYM_CONFIDENCE_FACTOR
        if confidence <= assessment_result.confidence:
            return assessment_result

        return retry_assessment.model_copy(
            update={
                "confidence": confidence,
                "reasoning": [
                    *notes,
                    *([resolution.note] if resolution.note else []),
                    *retry_assessment.reasoning,
                ],
                "acronym_expanded_from": query_input.raw_input,
                "acronym_expansion_used": True,
            }
        )

    def _get_enabled_backends(self) -> list[Backend]:
        """Get list of enabled and configured backends."""
        custom_list_manager.auto_register_custom_lists()

        enabled_backends: list[Backend] = []
        enabled_names = self.config_manager.get_enabled_backends()
        backend_registry = get_backend_registry()

        # If no backends configured, use all available
        if not enabled_names:
            enabled_names = backend_registry.get_backend_names()
            self.status_logger.info(
                f"No backends configured, using all available: {enabled_names}"
            )

        for backend_name in enabled_names:
            try:
                # Get backend configuration
                backend_config = self.config_manager.get_backend_config(backend_name)

                # Build configuration parameters for backend creation
                config_params: dict[str, Any] = {}
                if backend_config:
                    if backend_config.email:
                        config_params["email"] = backend_config.email

                    # Add cache_ttl_hours if specified in config dict
                    if "cache_ttl_hours" in backend_config.config:
                        config_params["cache_ttl_hours"] = backend_config.config[
                            "cache_ttl_hours"
                        ]
                    if "api_key" in backend_config.config:
                        config_params["api_key"] = backend_config.config["api_key"]

                # Apply global TTL override (e.g. set by json for multi-day runs)
                if self._cache_ttl_hours_override is not None:
                    config_params["cache_ttl_hours"] = self._cache_ttl_hours_override

                # Create backend with configuration (custom config vs defaults)
                # Backends are cached to avoid recreating them on every call.
                if config_params:
                    cache_key = f"{backend_name}:{sorted(config_params.items())}"
                    if cache_key not in self._backend_cache:
                        self._backend_cache[cache_key] = (
                            backend_registry.create_backend(
                                backend_name, **config_params
                            )
                        )
                    backend = self._backend_cache[cache_key]
                else:
                    backend = backend_registry.get_backend(backend_name)

                enabled_backends.append(backend)

            except ValueError as e:
                self.status_logger.warning(
                    f"Failed to load backend '{backend_name}': {e}"
                )

        return enabled_backends

    async def _query_backends(
        self, backends: list[Backend], query_input: QueryInput
    ) -> list[BackendResult]:
        """Query all backends concurrently with timeout and error handling."""
        tasks = []

        for backend in backends:
            backend_name = backend.get_name()
            self.detail_logger.info(
                f"Dispatcher: Starting query for backend: {backend_name}"
            )

            # Get backend-specific configuration
            backend_config = self.config_manager.get_backend_config(backend_name)
            timeout = backend_config.timeout if backend_config else 15

            # Create task with timeout and timing wrapper
            task = asyncio.create_task(
                self._query_backend_with_timing(backend, query_input, timeout),
                name=f"backend_{backend_name}",
            )
            tasks.append((backend_name, task))

        # Wait for all tasks to complete
        backend_results = []
        completed_tasks = await asyncio.gather(
            *[task for _, task in tasks], return_exceptions=True
        )

        # Process results and handle exceptions
        for i, result in enumerate(completed_tasks):
            backend_name = tasks[i][0]

            if isinstance(result, Exception):
                self.status_logger.error(
                    f"Backend {backend_name} failed with exception: {result}"
                )
                self.detail_logger.error(
                    f"Dispatcher: Backend {backend_name} failed: {result}"
                )
                # Create error result
                error_result = BackendResult(
                    backend_name=backend_name,
                    status=BackendStatus.ERROR,
                    confidence=0.0,
                    assessment=None,
                    error_message=str(result),
                    response_time=0.0,
                    evidence_type="heuristic",  # Default for error cases
                    fallback_chain=QueryFallbackChain([]),
                )
                backend_results.append(error_result)
            elif isinstance(result, BackendResult):
                self.detail_logger.debug(
                    f"Backend {backend_name}: {result.status} (confidence: {result.confidence})"
                )
                self.detail_logger.info(
                    f"Dispatcher: Backend {backend_name} result: status={result.status}, assessment={result.assessment}, confidence={result.confidence}"
                )
                backend_results.append(result)
            else:
                # Handle unexpected result type
                self.status_logger.error(
                    f"Backend {backend_name} returned unexpected result type: {type(result)}"
                )
                error_result = BackendResult(
                    backend_name=backend_name,
                    status=BackendStatus.ERROR,
                    confidence=0.0,
                    assessment=None,
                    error_message=f"Unexpected result type: {type(result)}",
                    response_time=0.0,
                    evidence_type="heuristic",  # Default for error cases
                    fallback_chain=QueryFallbackChain([]),
                )
                backend_results.append(error_result)

        listed_types = {
            backend.get_name(): backend.listed_venue_type for backend in backends
        }
        return [
            mark_cited_work(
                mark_venue_type(
                    mark_name_issn_match(r, query_input),
                    query_input,
                    listed_types.get(r.backend_name),
                ),
                query_input,
            )
            for r in backend_results
        ]

    async def _query_backend_with_timing(
        self, backend: Backend, query_input: QueryInput, timeout: int
    ) -> BackendResult:
        """Query a backend and add execution timing information.

        Args:
            backend: The backend to query
            query_input: The query input
            timeout: Timeout in seconds

        Returns:
            BackendResult with execution_time_ms populated
        """
        result = await backend.query_with_timeout(query_input, timeout)

        # Convert response_time (seconds) to execution_time_ms (milliseconds)
        # response_time already contains the actual backend execution time
        result_dict = result.model_dump()
        result_dict["execution_time_ms"] = result.response_time * 1000
        result_dict["evidence_type"] = backend.get_evidence_type().value
        return BackendResult(**result_dict)

    def _should_try_acronym_fallback(
        self, assessment_result: AssessmentResult, query_input: QueryInput
    ) -> bool:
        """Determine if we should try acronym expansion fallback.

        Acronym fallback is attempted when:
        - Initial assessment is UNKNOWN or has low confidence
        - No backends returned FOUND status
        - Input hasn't already been expanded from an acronym

        Args:
            assessment_result: The initial assessment result
            query_input: The original query input

        Returns:
            True if acronym fallback should be attempted
        """
        # Don't retry if we already used acronym expansion
        if query_input.acronym_expanded_from:
            return False

        # Retry if assessment is UNKNOWN
        if assessment_result.assessment == AssessmentType.UNKNOWN:
            return True

        # Retry if confidence is very low
        if assessment_result.confidence < CONFIDENCE_THRESHOLD_LOW:
            return True

        # Retry if no backends found anything
        found_count = sum(
            1
            for r in assessment_result.backend_results
            if r.status == BackendStatus.FOUND
        )
        if found_count == 0:
            return True

        return False

    def _calculate_assessment(
        self,
        query_input: QueryInput,
        backend_results: list[BackendResult],
        processing_time: float,
    ) -> AssessmentResult:
        """Assess the backend results; the result names the ISSNs and their origin."""
        result = self._assess_backend_results(
            query_input, backend_results, processing_time
        )
        return result.model_copy(
            update={
                "issn_origins": issn_origins(query_input),
                "reasoning": venue_type_reasons(backend_results)
                + cited_work_reasons(backend_results)
                + result.reasoning,
            }
        )

    def _assess_backend_results(
        self,
        query_input: QueryInput,
        backend_results: list[BackendResult],
        processing_time: float,
    ) -> AssessmentResult:
        """Calculate final assessment from backend results using simple heuristics.

        This orchestrates the assessment process by:
        1. Extracting retraction data
        2. Calculating weighted scores from backend results
        3. Making the final assessment decision
        4. Applying confidence adjustments
        """
        successful_results = [
            r for r in backend_results if r.status == BackendStatus.FOUND
        ]
        reasoning: list[str] = []

        # Extract quality assessment information
        quality_info = self.quality_processor.extract_quality_data(
            backend_results, reasoning
        )

        # Handle case with no successful results
        if not successful_results:
            return self._handle_no_results(
                query_input, backend_results, reasoning, processing_time
            )

        # Apply cross-validation adjustments to backend results
        backend_results = self._apply_cross_validation(backend_results, reasoning)

        # Refresh successful results after cross-validation adjustments
        successful_results = [
            r for r in backend_results if r.status == BackendStatus.FOUND
        ]

        # Calculate weighted scores from backend results
        score_data = self._calculate_backend_scores(successful_results, reasoning)

        # Make final assessment decision
        return self._make_final_assessment(
            query_input,
            backend_results,
            successful_results,
            score_data,
            quality_info,
            reasoning,
            processing_time,
        )

    def _handle_no_results(
        self,
        query_input: QueryInput,
        backend_results: list[BackendResult],
        reasoning: list[str],
        processing_time: float,
    ) -> AssessmentResult:
        """Handle the case where no backends found the journal."""
        error_count = len(
            [r for r in backend_results if r.status == BackendStatus.ERROR]
        )
        not_found_count = len(
            [r for r in backend_results if r.status == BackendStatus.NOT_FOUND]
        )

        if error_count > 0:
            reasoning.append(f"{error_count} backend(s) encountered errors")
        if not_found_count > 0:
            reasoning.append(f"Not found in {not_found_count} backend(s)")

        return AssessmentResult(
            input_query=query_input.raw_input,
            assessment=AssessmentType.UNKNOWN,
            confidence=0.2 if not_found_count > 0 else 0.0,
            overall_score=0.0,
            backend_results=backend_results,
            metadata=None,
            reasoning=reasoning,
            processing_time=processing_time,
            acronym_expanded_from=query_input.acronym_expanded_from,
            acronym_expansion_used=bool(query_input.acronym_expanded_from),
        )

    def _calculate_backend_scores(
        self, successful_results: list[BackendResult], reasoning: list[str]
    ) -> dict[str, Any]:
        """Calculate weighted scores from backend results.

        Returns:
            Dictionary containing predatory_weight, legitimate_weight,
            total_weight, predatory_count, and legitimate_count.
        """
        predatory_results = [
            r for r in successful_results if r.assessment == AssessmentType.PREDATORY
        ]
        legitimate_results = [
            r for r in successful_results if r.assessment == AssessmentType.LEGITIMATE
        ]

        total_predatory_weight = 0.0
        total_legitimate_weight = 0.0
        total_weight = 0.0

        for result in successful_results:
            # Skip quality indicators in binary classification
            if result.evidence_type == EvidenceType.QUALITY_INDICATOR.value:
                continue

            backend_config = self.config_manager.get_backend_config(result.backend_name)
            weight = backend_config.weight if backend_config else 1.0
            confidence_weighted = result.confidence * weight

            total_weight += weight

            if result.assessment == AssessmentType.PREDATORY:
                total_predatory_weight += confidence_weighted
                reasoning.append(
                    f"{result.backend_name}: predatory (confidence: {result.confidence:.2f})"
                )
            elif result.assessment == AssessmentType.LEGITIMATE:
                total_legitimate_weight += confidence_weighted
                reasoning.append(
                    f"{result.backend_name}: legitimate (confidence: {result.confidence:.2f})"
                )

        return {
            "predatory_weight": total_predatory_weight,
            "legitimate_weight": total_legitimate_weight,
            "total_weight": total_weight,
            "predatory_count": len(predatory_results),
            "legitimate_count": len(legitimate_results),
        }

    def _classify_evidence_by_type(
        self, successful_results: list[BackendResult]
    ) -> EvidenceClassification:
        """Extract and categorize evidence types from backend results.

        Args:
            successful_results: List of successful backend results

        Returns:
            EvidenceClassification containing categorized evidence
        """
        predatory_list_evidence = []
        legitimate_list_evidence = []
        heuristic_evidence = []

        for result in successful_results:
            if (
                result.evidence_type == EvidenceType.PREDATORY_LIST.value
                and result.assessment == AssessmentType.PREDATORY
            ):
                predatory_list_evidence.append(result)
            elif (
                result.evidence_type == EvidenceType.LEGITIMATE_LIST.value
                and result.assessment == AssessmentType.LEGITIMATE
            ):
                legitimate_list_evidence.append(result)
            elif result.evidence_type == EvidenceType.HEURISTIC.value:
                heuristic_evidence.append(result)

        return EvidenceClassification(
            predatory_list=predatory_list_evidence,
            legitimate_list=legitimate_list_evidence,
            heuristic=heuristic_evidence,
        )

    def _assess_from_predatory_evidence(
        self,
        evidence: EvidenceClassification,
        total_predatory_weight: float,
        total_legitimate_weight: float,
        total_weight: float,
        quality_risk_level: str | None,
        reasoning: list[str],
    ) -> tuple[str, float, float]:
        """Determine assessment when predatory list evidence exists.

        Compares predatory vs legitimate weights to make final determination.

        Returns:
            Tuple of (assessment, confidence, overall_score)
        """
        # Compare weights to determine if predatory or legitimate
        if total_predatory_weight > total_legitimate_weight:
            assessment = AssessmentType.PREDATORY
            confidence = min(0.95, total_predatory_weight / total_weight)
            overall_score = total_predatory_weight / total_weight
            reasoning.insert(
                0,
                f"Classified as predatory based on {len(evidence.predatory_list)} predatory list(s)",
            )

            # Cross-validate with quality assessment data
            if quality_risk_level in ["critical", "high"]:
                confidence = min(
                    CONFIDENCE_THRESHOLD_HIGH, confidence + AGREEMENT_BONUS_AMOUNT
                )
                reasoning.append(
                    "⚠️ High retraction rate corroborates predatory classification"
                )
        elif total_predatory_weight == total_legitimate_weight:
            # Conflicting evidence of equal weight is no evidence for either
            # side: the venue needs a closer look
            assessment = AssessmentType.SUSPICIOUS
            confidence = min(0.9, total_predatory_weight / total_weight)
            overall_score = total_predatory_weight / total_weight
            reasoning.insert(
                0,
                "Classified as suspicious: predatory and legitimate evidence "
                "of equal weight",
            )
        else:
            # Predatory list evidence exists but legitimate evidence is stronger
            assessment = AssessmentType.LEGITIMATE
            confidence = min(0.9, total_legitimate_weight / total_weight)
            overall_score = total_legitimate_weight / total_weight
            reasoning.insert(
                0,
                "Classified as legitimate despite predatory list match - stronger legitimate evidence",
            )

        return (assessment, confidence, overall_score)

    def _assess_from_legitimate_evidence(
        self,
        total_legitimate_weight: float,
        total_weight: float,
        legitimate_count: int,
        quality_risk_level: str | None,
        reasoning: list[str],
    ) -> tuple[str, float, float]:
        """Determine assessment when only legitimate evidence exists.

        Args:
            total_legitimate_weight: Weighted legitimate score
            total_weight: Total weight from all backends
            legitimate_count: Number of legitimate sources
            quality_risk_level: Risk level from quality assessment data
            reasoning: List to append reasoning messages to

        Returns:
            Tuple of (assessment, confidence, overall_score)
        """
        assessment = AssessmentType.LEGITIMATE
        confidence = min(0.9, total_legitimate_weight / total_weight)
        overall_score = total_legitimate_weight / total_weight
        reasoning.insert(
            0,
            f"Classified as legitimate based on {legitimate_count} source(s)",
        )

        # Flag if legitimate journal has concerning quality patterns
        if quality_risk_level in ["critical", "high"]:
            reasoning.append(
                "⚠️ WARNING: High retraction rate despite legitimate classification"
            )
        elif quality_risk_level == "moderate":
            reasoning.append(
                "⚠️ NOTE: Moderate retraction rate - quality concerns exist"
            )

        return (assessment, confidence, overall_score)

    def _assess_from_heuristic_evidence(
        self,
        total_predatory_weight: float,
        total_weight: float,
        predatory_count: int,
        quality_risk_level: str | None,
        reasoning: list[str],
    ) -> tuple[str, float, float]:
        """Determine assessment when only heuristic evidence exists.

        Args:
            total_predatory_weight: Weighted predatory score
            total_weight: Total weight from all backends
            predatory_count: Number of predatory sources
            quality_risk_level: Risk level from quality assessment data
            reasoning: List to append reasoning messages to

        Returns:
            Tuple of (assessment, confidence, overall_score)
        """
        assessment = AssessmentType.SUSPICIOUS
        confidence = min(
            0.85, total_predatory_weight / total_weight
        )  # Lower confidence for heuristic-only
        overall_score = total_predatory_weight / total_weight
        reasoning.insert(
            0,
            f"Classified as suspicious based on heuristic analysis only ({predatory_count} source(s))",
        )

        # Quality assessment data supports suspicious classification
        if quality_risk_level in ["critical", "high"]:
            confidence = min(0.95, confidence + AGREEMENT_BONUS_AMOUNT)
            reasoning.append(
                "⚠️ High retraction rate supports suspicious classification"
            )

        return (assessment, confidence, overall_score)

    def _apply_agreement_bonus(
        self,
        assessment: str,
        confidence: float,
        successful_results: list[BackendResult],
        score_data: dict[str, Any],
        reasoning: list[str],
    ) -> float:
        """Apply confidence bonus when multiple backends agree.

        Only applies bonus if all sources agree on the same assessment (no disagreement).

        Returns:
            Updated confidence score
        """
        # Exclude retraction_watch from agreement calculation
        non_retraction_results = [
            r for r in successful_results if r.backend_name != "retraction_watch"
        ]

        if len(non_retraction_results) <= 1:
            return confidence

        predatory_sources = score_data["predatory_count"]
        legitimate_sources = score_data["legitimate_count"]

        # Only boost if sources agree (no contradiction)
        if predatory_sources > 0 and legitimate_sources == 0:
            # All sources agree it's predatory
            agreement_bonus = min(0.1, predatory_sources * 0.05)
            confidence = min(1.0, confidence + agreement_bonus)
            reasoning.append("Confidence boosted by agreement across multiple backends")
        elif legitimate_sources > 0 and predatory_sources == 0:
            # All sources agree it's legitimate
            agreement_bonus = min(0.1, legitimate_sources * 0.05)
            confidence = min(1.0, confidence + agreement_bonus)
            reasoning.append("Confidence boosted by agreement across multiple backends")
        elif predatory_sources > 0 and legitimate_sources > 0:
            # Sources disagree - note the disagreement
            reasoning.append(
                f"⚠️ NOTE: Sources disagree ({predatory_sources} predatory, "
                f"{legitimate_sources} legitimate) - review carefully"
            )

        return confidence

    def _determine_assessment_from_evidence(
        self,
        evidence: EvidenceClassification,
        score_data: dict[str, Any],
        quality_risk_level: str | None,
        reasoning: list[str],
    ) -> tuple[str, float, float]:
        """Determine assessment classification from evidence.

        Decision logic based on issue #65 requirements:
        - Predatory list evidence takes precedence
        - Legitimate evidence is second priority
        - Heuristic-only evidence results in SUSPICIOUS
        - No evidence results in UNKNOWN

        Args:
            evidence: Classified evidence by type
            score_data: Dictionary with weights and counts
            quality_risk_level: Risk level from quality assessment data
            reasoning: List to append reasoning messages to

        Returns:
            Tuple of (assessment, confidence, overall_score)
        """
        total_predatory_weight = score_data["predatory_weight"]
        total_legitimate_weight = score_data["legitimate_weight"]
        total_weight = score_data["total_weight"]

        if total_weight == 0:
            reasoning.insert(0, "No assessment data available")
            return (AssessmentType.UNKNOWN, 0.1, 0.0)

        if len(evidence.predatory_list) > 0:
            # Rule: If ANY predatory list evidence exists, can be PREDATORY
            return self._assess_from_predatory_evidence(
                evidence,
                total_predatory_weight,
                total_legitimate_weight,
                total_weight,
                quality_risk_level,
                reasoning,
            )

        if total_legitimate_weight > 0:
            # Only legitimate evidence (list or heuristic)
            return self._assess_from_legitimate_evidence(
                total_legitimate_weight,
                total_weight,
                score_data["legitimate_count"],
                quality_risk_level,
                reasoning,
            )

        if total_predatory_weight > 0:
            # Rule: Predatory assessment based ONLY on heuristics = SUSPICIOUS
            return self._assess_from_heuristic_evidence(
                total_predatory_weight,
                total_weight,
                score_data["predatory_count"],
                quality_risk_level,
                reasoning,
            )

        # Unknown case - use quality data as warning flag
        reasoning.insert(0, "Found in databases but assessment unclear")
        if quality_risk_level in ["critical", "high"]:
            reasoning.insert(
                0, "⚠️ WARNING: High retraction rate detected - proceed with caution"
            )
        return (AssessmentType.UNKNOWN, CONFIDENCE_THRESHOLD_LOW, 0.0)

    def _make_final_assessment(
        self,
        query_input: QueryInput,
        backend_results: list[BackendResult],
        successful_results: list[BackendResult],
        score_data: dict[str, Any],
        quality_info: dict[str, Any],
        reasoning: list[str],
        processing_time: float,
    ) -> AssessmentResult:
        """Make the final assessment decision based on all available data.

        This method orchestrates the final assessment by:
        1. Classifying evidence by type
        2. Determining base assessment from evidence
        3. Applying agreement bonuses
        4. Building final result
        """
        # Classify evidence by type
        evidence = self._classify_evidence_by_type(successful_results)

        # Determine base assessment from evidence
        assessment, confidence, overall_score = (
            self._determine_assessment_from_evidence(
                evidence, score_data, quality_info.get("risk_level"), reasoning
            )
        )

        # Apply agreement bonuses
        confidence = self._apply_agreement_bonus(
            assessment, confidence, successful_results, score_data, reasoning
        )

        return AssessmentResult(
            input_query=query_input.raw_input,
            assessment=assessment,
            confidence=confidence,
            overall_score=overall_score,
            backend_results=backend_results,
            metadata=None,
            reasoning=reasoning,
            processing_time=processing_time,
            acronym_expanded_from=query_input.acronym_expanded_from,
            acronym_expansion_used=bool(query_input.acronym_expanded_from),
        )


# Global dispatcher instance
query_dispatcher = QueryDispatcher()
