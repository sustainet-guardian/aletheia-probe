# SPDX-License-Identifier: MIT
"""Tests for the query dispatcher module."""

import asyncio
import time
from unittest.mock import AsyncMock, Mock, patch

import pytest

from aletheia_probe.cache import IdentifierClaims
from aletheia_probe.dispatcher import QueryDispatcher
from aletheia_probe.enums import AssessmentType, EvidenceType, IssnOrigin
from aletheia_probe.fallback_chain import FallbackStrategy, QueryFallbackChain
from aletheia_probe.models import (
    AssessmentResult,
    BackendResult,
    BackendStatus,
    NormalizedVenueInput,
    QueryInput,
    VenueType,
)


def _make_backend_result(
    backend_name: str,
    confidence: float,
    status: BackendStatus = BackendStatus.FOUND,
    assessment: AssessmentType | None = AssessmentType.LEGITIMATE,
) -> BackendResult:
    """Create a minimal BackendResult for dispatcher cross-validation tests."""
    return BackendResult(
        fallback_chain=QueryFallbackChain([]),
        backend_name=backend_name,
        status=status,
        confidence=confidence,
        assessment=assessment,
        data={},
        sources=[backend_name],
        response_time=0.1,
        evidence_type=EvidenceType.HEURISTIC.value,
    )


@pytest.fixture
def dispatcher():
    """Create a QueryDispatcher instance for testing."""
    with (
        patch(
            "aletheia_probe.dispatcher.get_config_manager"
        ) as mock_get_config_manager,
        patch("aletheia_probe.dispatcher.get_detail_logger"),
        patch("aletheia_probe.dispatcher.JournalCache") as mock_journal_cache_cls,
    ):
        # Configure the mock to return proper backend config
        mock_backend_config = Mock()
        mock_backend_config.weight = 1.0
        mock_backend_config.timeout = 10
        mock_backend_config.email = None
        mock_backend_config.config = {}
        mock_config_manager = Mock()
        mock_config_manager.get_backend_config.return_value = mock_backend_config
        mock_get_config_manager.return_value = mock_config_manager
        mock_journal_cache = Mock()
        mock_journal_cache.get_identifier_claims_by_normalized_name.return_value = (
            IdentifierClaims(normalized_name="")
        )
        mock_journal_cache_cls.return_value = mock_journal_cache
        dispatcher = QueryDispatcher()
        dispatcher.journal_cache = mock_journal_cache
        return dispatcher


@pytest.fixture
def mock_backend():
    """Create a mock backend for testing."""
    backend = Mock()
    backend.get_name.return_value = "test_backend"
    backend.get_evidence_type.return_value = EvidenceType.PREDATORY_LIST
    backend.query_with_timeout = AsyncMock(
        return_value=BackendResult(
            fallback_chain=QueryFallbackChain([]),
            backend_name="test_backend",
            status=BackendStatus.FOUND,
            confidence=0.8,
            assessment=AssessmentType.PREDATORY,
            data={"test": "data"},
            sources=["test_source"],
            response_time=0.1,
            evidence_type=EvidenceType.PREDATORY_LIST.value,
        )
    )
    return backend


class TestQueryDispatcher:
    """Test cases for QueryDispatcher."""

    @pytest.mark.asyncio
    async def test_assess_journal_basic_flow(
        self, dispatcher, sample_query_input, mock_backend
    ):
        """Test basic journal assessment flow."""
        with (
            patch.object(
                dispatcher, "_get_enabled_backends", return_value=[mock_backend]
            ),
            patch.object(
                dispatcher,
                "_normalize_for_dispatch",
                AsyncMock(
                    return_value=(
                        NormalizedVenueInput(
                            original_text=sample_query_input.raw_input,
                            venue_type=VenueType.JOURNAL,
                            name="journal of advanced computer science",
                            issn="1234-5679",
                            input_identifiers={"issn": "1234-5679"},
                        ),
                        None,
                    )
                ),
            ),
        ):
            result = await dispatcher.assess_journal(sample_query_input)

            assert isinstance(result, AssessmentResult)
            assert result.input_query == sample_query_input.raw_input
            assert result.assessment == AssessmentType.PREDATORY
            assert result.confidence == 0.8
            assert result.processing_time > 0
            assert len(result.backend_results) == 1

    @pytest.mark.asyncio
    async def test_assess_journal_blocks_on_normalization_conflict(
        self, dispatcher, sample_query_input, mock_backend
    ):
        """Do not query backends when normalization status is conflict."""
        conflict_result = NormalizedVenueInput(
            original_text=sample_query_input.raw_input,
            venue_type=VenueType.JOURNAL,
            name="journal of advanced computer science",
            issn="1234-5679",
            input_identifiers={"issn": "1234-5679"},
        )

        with (
            patch.object(
                dispatcher, "_get_enabled_backends", return_value=[mock_backend]
            ),
            patch.object(
                dispatcher,
                "_normalize_for_dispatch",
                AsyncMock(return_value=(conflict_result, "identifier mismatch")),
            ),
        ):
            result = await dispatcher.assess_journal(sample_query_input)

        assert result.assessment == AssessmentType.INSUFFICIENT_DATA
        assert result.backend_results == []
        assert any("identifier mismatch" in reason for reason in result.reasoning)
        mock_backend.query_with_timeout.assert_not_called()

    @pytest.mark.asyncio
    async def test_assess_journal_no_backends(self, dispatcher, sample_query_input):
        """Test assessment with no enabled backends."""
        with patch.object(dispatcher, "_get_enabled_backends", return_value=[]):
            result = await dispatcher.assess_journal(sample_query_input)

            assert result.assessment == AssessmentType.UNKNOWN
            assert result.confidence == 0.0
            assert result.overall_score == 0.0
            assert len(result.backend_results) == 0
            assert "No backends available for assessment" in result.reasoning

    @pytest.mark.asyncio
    async def test_assess_journal_backend_error(self, dispatcher, sample_query_input):
        """Test assessment when backend raises an error."""
        error_backend = Mock()
        error_backend.get_name.return_value = "error_backend"
        error_backend.query_with_timeout = AsyncMock(
            side_effect=Exception("Test error")
        )

        with patch.object(
            dispatcher, "_get_enabled_backends", return_value=[error_backend]
        ):
            result = await dispatcher.assess_journal(sample_query_input)

            assert len(result.backend_results) == 1
            backend_result = result.backend_results[0]
            assert backend_result.status == BackendStatus.ERROR
            assert "Test error" in backend_result.error_message

    @pytest.mark.asyncio
    async def test_assess_journal_multiple_backends(
        self, dispatcher, sample_query_input
    ):
        """Test assessment with multiple backends."""
        predatory_backend = Mock()
        predatory_backend.get_name.return_value = "predatory_backend"
        predatory_backend.get_evidence_type.return_value = EvidenceType.PREDATORY_LIST
        predatory_backend.query_with_timeout = AsyncMock(
            return_value=BackendResult(
                fallback_chain=QueryFallbackChain([]),
                backend_name="predatory_backend",
                status=BackendStatus.FOUND,
                confidence=0.9,
                assessment=AssessmentType.PREDATORY,
                data={},
                sources=["source1"],
                response_time=0.1,
                evidence_type=EvidenceType.PREDATORY_LIST.value,
            )
        )

        legitimate_backend = Mock()
        legitimate_backend.get_name.return_value = "legitimate_backend"
        legitimate_backend.get_evidence_type.return_value = EvidenceType.LEGITIMATE_LIST
        legitimate_backend.query_with_timeout = AsyncMock(
            return_value=BackendResult(
                fallback_chain=QueryFallbackChain([]),
                backend_name="legitimate_backend",
                status=BackendStatus.FOUND,
                confidence=0.7,
                assessment=AssessmentType.LEGITIMATE,
                data={},
                sources=["source2"],
                response_time=0.1,
                evidence_type=EvidenceType.LEGITIMATE_LIST.value,
            )
        )

        backends = [predatory_backend, legitimate_backend]

        with (
            patch.object(dispatcher, "_get_enabled_backends", return_value=backends),
            patch.object(
                dispatcher.config_manager,
                "get_backend_config",
                return_value=Mock(weight=1.0),
            ),
        ):
            result = await dispatcher.assess_journal(sample_query_input)

            assert len(result.backend_results) == 2
            assert result.assessment == AssessmentType.PREDATORY
            assert result.confidence == 0.45

    @pytest.mark.asyncio
    async def test_assess_journal_with_retraction_data(
        self, dispatcher, sample_query_input
    ):
        """Test assessment with retraction watch data."""
        retraction_backend = Mock()
        retraction_backend.get_name.return_value = "retraction_watch"
        retraction_backend.get_evidence_type.return_value = (
            EvidenceType.QUALITY_INDICATOR
        )
        retraction_backend.query_with_timeout = AsyncMock(
            return_value=BackendResult(
                fallback_chain=QueryFallbackChain([]),
                backend_name="retraction_watch",
                status=BackendStatus.FOUND,
                confidence=0.8,
                assessment=AssessmentType.LEGITIMATE,
                data={
                    "risk_level": "high",
                    "total_retractions": 15,
                    "recent_retractions": 5,
                    "has_publication_data": True,
                    "retraction_rate": 2.5,
                    "total_publications": 600,
                },
                sources=["retraction_watch"],
                response_time=0.1,
                evidence_type=EvidenceType.QUALITY_INDICATOR.value,
            )
        )

        with (
            patch.object(
                dispatcher, "_get_enabled_backends", return_value=[retraction_backend]
            ),
            patch.object(
                dispatcher.config_manager,
                "get_backend_config",
                return_value=Mock(weight=1.0),
            ),
        ):
            result = await dispatcher.assess_journal(sample_query_input)

            # Check that retraction information appears in reasoning
            reasoning_text = " ".join(result.reasoning)
            assert "retraction" in reasoning_text.lower()
            assert "HIGH" in reasoning_text or "high" in reasoning_text

    def test_get_enabled_backends(self, dispatcher):
        """Test getting enabled backends."""
        with (
            patch.object(
                dispatcher.config_manager,
                "get_enabled_backends",
                return_value=["backend1", "backend2"],
            ),
            patch(
                "aletheia_probe.dispatcher.get_backend_registry"
            ) as mock_get_registry,
        ):
            mock_backend1 = Mock()
            mock_backend2 = Mock()
            mock_registry = Mock()
            mock_registry.get_backend.side_effect = [mock_backend1, mock_backend2]
            mock_get_registry.return_value = mock_registry

            backends = dispatcher._get_enabled_backends()

            assert len(backends) == 2
            assert mock_backend1 in backends
            assert mock_backend2 in backends

    def test_get_enabled_backends_with_missing_backend(self, dispatcher):
        """Test getting enabled backends when one is not registered."""
        with (
            patch.object(
                dispatcher.config_manager,
                "get_enabled_backends",
                return_value=["backend1", "missing_backend"],
            ),
            patch(
                "aletheia_probe.dispatcher.get_backend_registry"
            ) as mock_get_registry,
        ):
            mock_backend1 = Mock()
            mock_registry = Mock()
            mock_registry.get_backend.side_effect = [
                mock_backend1,
                ValueError("Backend not found"),
            ]
            mock_get_registry.return_value = mock_registry

            backends = dispatcher._get_enabled_backends()

            assert len(backends) == 1
            assert mock_backend1 in backends

    def test_get_enabled_backends_no_config(self, dispatcher):
        """Test getting backends when none are configured."""
        with (
            patch.object(
                dispatcher.config_manager, "get_enabled_backends", return_value=[]
            ),
            patch(
                "aletheia_probe.dispatcher.get_backend_registry"
            ) as mock_get_registry,
        ):
            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["default1", "default2"]
            mock_backend1 = Mock()
            mock_backend2 = Mock()
            mock_registry.get_backend.side_effect = [mock_backend1, mock_backend2]
            mock_get_registry.return_value = mock_registry

            backends = dispatcher._get_enabled_backends()

            assert len(backends) == 2

    @pytest.mark.asyncio
    async def test_query_backends_timeout(self, dispatcher, sample_query_input):
        """Test backend querying with timeout."""
        slow_backend = Mock()
        slow_backend.get_name.return_value = "slow_backend"
        slow_backend.get_evidence_type.return_value = EvidenceType.HEURISTIC
        slow_backend.query_with_timeout = AsyncMock(
            return_value=BackendResult(
                fallback_chain=QueryFallbackChain([]),
                backend_name="slow_backend",
                status=BackendStatus.TIMEOUT,
                confidence=0.0,
                assessment=None,
                data={},
                sources=[],
                error_message="Timeout",
                response_time=10.0,
                evidence_type=EvidenceType.HEURISTIC.value,
            )
        )

        with patch.object(
            dispatcher.config_manager,
            "get_backend_config",
            return_value=Mock(timeout=5),
        ):
            results = await dispatcher._query_backends(
                [slow_backend], sample_query_input
            )

            assert len(results) == 1
            assert results[0].status == BackendStatus.TIMEOUT

    @pytest.mark.asyncio
    async def test_query_backends_discards_a_conference_hit_on_a_journal(
        self, dispatcher
    ):
        """A conference list's name hit on a cited journal is discarded (#1314)."""
        chain = QueryFallbackChain([])
        chain.log_attempt(FallbackStrategy.NORMALIZED_NAME, True)
        backend = Mock()
        backend.get_name.return_value = "kscien_predatory_conferences"
        backend.get_evidence_type.return_value = EvidenceType.PREDATORY_LIST
        backend.listed_venue_type = VenueType.CONFERENCE
        backend.query_with_timeout = AsyncMock(
            return_value=BackendResult(
                fallback_chain=chain,
                backend_name="kscien_predatory_conferences",
                status=BackendStatus.FOUND,
                confidence=0.9,
                assessment=AssessmentType.PREDATORY,
                data={},
                sources=[],
                response_time=0.0,
                evidence_type=EvidenceType.PREDATORY_LIST.value,
            )
        )
        query = QueryInput(raw_input="Radiology", venue_type=VenueType.JOURNAL)

        with patch.object(
            dispatcher.config_manager,
            "get_backend_config",
            return_value=Mock(timeout=5),
        ):
            results = await dispatcher._query_backends([backend], query)

        assert results[0].status == BackendStatus.NOT_FOUND
        assert results[0].data["venue_type_mismatch"] == {
            "listed": "conference",
            "cited": "journal",
        }
        assessment = dispatcher._calculate_assessment(query, results, 0.0)
        assert assessment.reasoning[0].startswith(
            "kscien_predatory_conferences: name match discarded, the list holds"
        )

    def test_calculate_assessment_predatory_classification(
        self, dispatcher, sample_query_input
    ):
        """Test assessment calculation for predatory classification."""
        predatory_result = BackendResult(
            fallback_chain=QueryFallbackChain([]),
            backend_name="test_backend",
            status=BackendStatus.FOUND,
            confidence=0.9,
            assessment=AssessmentType.PREDATORY,
            data={},
            sources=[],
            response_time=0.1,
            evidence_type=EvidenceType.HEURISTIC.value,
        )

        with patch.object(
            dispatcher.config_manager,
            "get_backend_config",
            return_value=Mock(weight=1.0),
        ):
            result = dispatcher._calculate_assessment(
                sample_query_input, [predatory_result], 1.0
            )

            assert result.assessment == AssessmentType.SUSPICIOUS
            assert result.confidence > 0.8
            assert "suspicious" in " ".join(result.reasoning).lower()

    def test_calculate_assessment_legitimate_classification(
        self, dispatcher, sample_query_input
    ):
        """Test assessment calculation for legitimate classification."""
        legitimate_result = BackendResult(
            fallback_chain=QueryFallbackChain([]),
            backend_name="test_backend",
            status=BackendStatus.FOUND,
            confidence=0.85,
            assessment=AssessmentType.LEGITIMATE,
            data={},
            sources=[],
            response_time=0.1,
            evidence_type=EvidenceType.LEGITIMATE_LIST.value,
        )

        with patch.object(
            dispatcher.config_manager,
            "get_backend_config",
            return_value=Mock(weight=1.0),
        ):
            result = dispatcher._calculate_assessment(
                sample_query_input, [legitimate_result], 1.0
            )

            assert result.assessment == AssessmentType.LEGITIMATE
            assert result.confidence > 0.7
            assert "legitimate" in " ".join(result.reasoning).lower()

    @staticmethod
    def _list_result(
        name: str, assessment: AssessmentType, evidence: EvidenceType, confidence: float
    ) -> BackendResult:
        return BackendResult(
            fallback_chain=QueryFallbackChain([]),
            backend_name=name,
            status=BackendStatus.FOUND,
            confidence=confidence,
            assessment=assessment,
            data={},
            sources=[],
            response_time=0.1,
            evidence_type=evidence.value,
        )

    @pytest.mark.parametrize(
        ("predatory_confidence", "expected"),
        [
            (0.95, AssessmentType.SUSPICIOUS),
            (0.96, AssessmentType.PREDATORY),
            (0.94, AssessmentType.LEGITIMATE),
        ],
    )
    def test_calculate_assessment_predatory_and_legitimate_list(
        self, dispatcher, sample_query_input, predatory_confidence, expected
    ):
        """Equal predatory and legitimate list weight is suspicious (#1161)."""
        results = [
            self._list_result(
                "core_conferences",
                AssessmentType.LEGITIMATE,
                EvidenceType.LEGITIMATE_LIST,
                0.95,
            ),
            self._list_result(
                "kscien_predatory_conferences",
                AssessmentType.PREDATORY,
                EvidenceType.PREDATORY_LIST,
                predatory_confidence,
            ),
        ]

        with patch.object(
            dispatcher.config_manager,
            "get_backend_config",
            return_value=Mock(weight=1.0),
        ):
            result = dispatcher._calculate_assessment(sample_query_input, results, 1.0)

        assert result.assessment == expected
        reasoning = " ".join(result.reasoning)
        if expected == AssessmentType.SUSPICIOUS:
            assert "equal weight" in reasoning
            assert result.confidence == pytest.approx(0.475)
        assert ("stronger legitimate evidence" in reasoning) == (
            expected == AssessmentType.LEGITIMATE
        )

    def test_calculate_assessment_insufficient_data(
        self, dispatcher, sample_query_input
    ):
        """Test assessment calculation when no successful results."""
        error_result = BackendResult(
            fallback_chain=QueryFallbackChain([]),
            backend_name="test_backend",
            status=BackendStatus.ERROR,
            confidence=0.0,
            assessment=None,
            data={},
            sources=[],
            error_message="Test error",
            response_time=0.1,
            evidence_type=EvidenceType.HEURISTIC.value,
        )

        result = dispatcher._calculate_assessment(
            sample_query_input, [error_result], 1.0
        )

        assert result.assessment == AssessmentType.UNKNOWN
        assert result.confidence <= 0.2
        assert "error" in " ".join(result.reasoning).lower()

    @pytest.mark.asyncio
    async def test_cache_sync_error_handling(
        self, dispatcher, sample_query_input, mock_backend
    ):
        """Test assessment with backend."""
        with patch.object(
            dispatcher, "_get_enabled_backends", return_value=[mock_backend]
        ):
            # Should not raise exception
            result = await dispatcher.assess_journal(sample_query_input)

            assert isinstance(result, AssessmentResult)
            assert len(result.backend_results) == 1

    def test_get_enabled_backends_with_email_config(self, dispatcher):
        """Test getting enabled backends with email configuration."""
        with (
            patch.object(
                dispatcher.config_manager,
                "get_enabled_backends",
                return_value=["crossref_analyzer"],
            ),
            patch.object(
                dispatcher.config_manager, "get_backend_config"
            ) as mock_get_backend_config,
            patch(
                "aletheia_probe.dispatcher.get_backend_registry"
            ) as mock_get_registry,
        ):
            # Configure mock backend config with email
            mock_backend_config = Mock()
            mock_backend_config.email = "test@example.com"
            mock_backend_config.config = {}
            mock_get_backend_config.return_value = mock_backend_config

            # Configure mock registry to support factory creation
            mock_backend = Mock()
            mock_backend.get_name.return_value = "crossref_analyzer"
            mock_registry = Mock()
            mock_registry.create_backend.return_value = mock_backend
            mock_get_registry.return_value = mock_registry

            backends = dispatcher._get_enabled_backends()

            assert len(backends) == 1
            assert mock_backend in backends
            # Verify that create_backend was called with email config
            mock_registry.create_backend.assert_called_once_with(
                "crossref_analyzer", email="test@example.com"
            )

    def test_get_enabled_backends_with_openalex_api_key_config(self, dispatcher):
        """Test getting OpenAlex backend with API key configuration."""
        with (
            patch.object(
                dispatcher.config_manager,
                "get_enabled_backends",
                return_value=["openalex_analyzer"],
            ),
            patch.object(
                dispatcher.config_manager, "get_backend_config"
            ) as mock_get_backend_config,
            patch(
                "aletheia_probe.dispatcher.get_backend_registry"
            ) as mock_get_registry,
        ):
            mock_backend_config = Mock()
            mock_backend_config.email = "test@example.com"
            mock_backend_config.config = {"api_key": "openalex-api-key"}
            mock_get_backend_config.return_value = mock_backend_config

            mock_backend = Mock()
            mock_backend.get_name.return_value = "openalex_analyzer"
            mock_registry = Mock()
            mock_registry.create_backend.return_value = mock_backend
            mock_get_registry.return_value = mock_registry

            backends = dispatcher._get_enabled_backends()

            assert len(backends) == 1
            assert mock_backend in backends
            mock_registry.create_backend.assert_called_once_with(
                "openalex_analyzer",
                email="test@example.com",
                api_key="openalex-api-key",
            )

    def test_get_enabled_backends_without_email_config(self, dispatcher):
        """Test getting enabled backends without email configuration."""
        with (
            patch.object(
                dispatcher.config_manager,
                "get_enabled_backends",
                return_value=["doaj"],
            ),
            patch.object(
                dispatcher.config_manager, "get_backend_config"
            ) as mock_get_backend_config,
            patch(
                "aletheia_probe.dispatcher.get_backend_registry"
            ) as mock_get_registry,
        ):
            # Configure mock backend config without email
            mock_backend_config = Mock()
            mock_backend_config.email = None
            mock_backend_config.config = {}
            mock_get_backend_config.return_value = mock_backend_config

            # Configure mock registry
            mock_backend = Mock()
            mock_backend.get_name.return_value = "doaj"
            mock_registry = Mock()
            mock_registry.get_backend.return_value = mock_backend
            mock_get_registry.return_value = mock_registry

            backends = dispatcher._get_enabled_backends()

            assert len(backends) == 1
            assert mock_backend in backends
            # Verify that get_backend was called (not create_backend)
            mock_registry.get_backend.assert_called_once_with("doaj")
            mock_registry.create_backend.assert_not_called()

    def test_apply_cross_validation_aggregates_multiple_pairs(self, dispatcher):
        """Test that cross-validation aggregates adjustments from all matching pairs."""
        backend_results = [
            _make_backend_result("backend_a", confidence=0.5),
            _make_backend_result("backend_b", confidence=0.6),
            _make_backend_result("backend_c", confidence=0.7),
        ]
        reasoning: list[str] = []

        with (
            patch.object(
                dispatcher.cross_validation_registry,
                "get_registered_pairs",
                return_value=[("backend_a", "backend_b"), ("backend_a", "backend_c")],
            ),
            patch.object(
                dispatcher.cross_validation_registry, "validate_pair"
            ) as mock_validate_pair,
        ):
            mock_validate_pair.side_effect = [
                {"confidence_adjustment": 0.10, "reasoning": ["AB agreement"]},
                {"confidence_adjustment": 0.08, "reasoning": ["AC agreement"]},
                None,
                None,
            ]

            adjusted_results = dispatcher._apply_cross_validation(
                backend_results, reasoning
            )

        adjusted_a = next(r for r in adjusted_results if r.backend_name == "backend_a")
        assert adjusted_a.confidence == pytest.approx(0.68)
        assert "cross_validations" in adjusted_a.data
        assert len(adjusted_a.data["cross_validations"]) == 2
        assert "AB agreement" in " ".join(reasoning)
        assert "AC agreement" in " ".join(reasoning)

    def test_apply_cross_validation_describes_each_pair_once(self, dispatcher):
        """Test that a pair is described once although both directions validate."""
        backend_results = [
            _make_backend_result("backend_a", confidence=0.5),
            _make_backend_result("backend_b", confidence=0.6),
        ]
        reasoning: list[str] = []

        with (
            patch.object(
                dispatcher.cross_validation_registry,
                "get_registered_pairs",
                return_value=[("backend_a", "backend_b")],
            ),
            patch.object(
                dispatcher.cross_validation_registry,
                "validate_pair",
                return_value={
                    "confidence_adjustment": 0.10,
                    "reasoning": ["AB agreement"],
                },
            ),
        ):
            adjusted_results = dispatcher._apply_cross_validation(
                backend_results, reasoning
            )

        # Both backends still receive their own confidence adjustment.
        for name, expected in (("backend_a", 0.6), ("backend_b", 0.7)):
            adjusted = next(r for r in adjusted_results if r.backend_name == name)
            assert adjusted.confidence == pytest.approx(expected)

        # ... but the shared reasoning describes the pair only once.
        headers = [line for line in reasoning if line.startswith("Cross-validation (")]
        assert headers == ["Cross-validation (backend_a ↔ backend_b):"]
        assert reasoning.count("  AB agreement") == 1

    def test_apply_cross_validation_caps_total_adjustment(self, dispatcher):
        """Test that aggregated cross-validation adjustment is capped."""
        backend_results = [
            _make_backend_result("backend_a", confidence=0.5),
            _make_backend_result("backend_b", confidence=0.6),
            _make_backend_result("backend_c", confidence=0.7),
        ]
        reasoning: list[str] = []

        with (
            patch.object(
                dispatcher.cross_validation_registry,
                "get_registered_pairs",
                return_value=[("backend_a", "backend_b"), ("backend_a", "backend_c")],
            ),
            patch.object(
                dispatcher.cross_validation_registry, "validate_pair"
            ) as mock_validate_pair,
        ):
            mock_validate_pair.side_effect = [
                {"confidence_adjustment": 0.20, "reasoning": ["AB agreement"]},
                {"confidence_adjustment": 0.20, "reasoning": ["AC agreement"]},
                None,
                None,
            ]

            adjusted_results = dispatcher._apply_cross_validation(
                backend_results, reasoning
            )

        adjusted_a = next(r for r in adjusted_results if r.backend_name == "backend_a")
        # Capped at +0.25 total adjustment for a single backend.
        assert adjusted_a.confidence == pytest.approx(0.75)

    def test_apply_cross_validation_skips_pairs_without_found_match(self, dispatcher):
        """Test cross-validation is not applied when paired backend is not FOUND."""
        backend_results = [
            _make_backend_result(
                "backend_a", confidence=0.5, status=BackendStatus.FOUND
            ),
            _make_backend_result(
                "backend_b",
                confidence=0.0,
                status=BackendStatus.NOT_FOUND,
                assessment=None,
            ),
        ]
        reasoning: list[str] = []

        with (
            patch.object(
                dispatcher.cross_validation_registry,
                "get_registered_pairs",
                return_value=[("backend_a", "backend_b")],
            ),
            patch.object(
                dispatcher.cross_validation_registry, "validate_pair"
            ) as mock_validate_pair,
        ):
            adjusted_results = dispatcher._apply_cross_validation(
                backend_results, reasoning
            )

        adjusted_a = next(r for r in adjusted_results if r.backend_name == "backend_a")
        assert adjusted_a.confidence == pytest.approx(0.5)
        assert "cross_validations" not in adjusted_a.data
        mock_validate_pair.assert_not_called()

    @pytest.mark.asyncio
    async def test_enrich_query_identifiers_uses_cache_first(self, dispatcher):
        """Use cached ISSN/eISSN mapping when available."""
        query_input = QueryInput(
            raw_input="Nature",
            normalized_venue=NormalizedVenueInput(
                original_text="Nature",
                venue_type=VenueType.JOURNAL,
                name="nature",
                aliases=[],
                input_identifiers={},
            ),
        )
        dispatcher.journal_cache.get_identifier_claims_by_normalized_name.return_value = IdentifierClaims(
            normalized_name="nature",
            issns={"0028-0836": ["doaj"]},
            eissns={"1476-4687": ["doaj"]},
            source_count=1,
        )

        enriched = await dispatcher._enrich_query_identifiers(query_input)

        assert enriched.normalized_venue is not None
        assert enriched.normalized_venue.issn == "0028-0836"
        assert enriched.normalized_venue.eissn == "1476-4687"
        assert enriched.normalized_venue.identifier_origins == {
            "0028-0836": IssnOrigin.NAME,
            "1476-4687": IssnOrigin.NAME,
        }

    @pytest.mark.asyncio
    async def test_enrich_query_identifiers_resolves_and_persists(self, dispatcher):
        """Resolve identifiers via OpenAlex when cache misses and persist them."""
        query_input = QueryInput(
            raw_input="Nature",
            normalized_venue=NormalizedVenueInput(
                original_text="Nature",
                venue_type=VenueType.JOURNAL,
                name="nature",
                aliases=[],
                input_identifiers={},
            ),
        )
        dispatcher.journal_cache.get_identifier_claims_by_normalized_name.return_value = IdentifierClaims(
            normalized_name="nature"
        )
        with patch.object(
            dispatcher,
            "_resolve_identifiers_from_openalex",
            new=AsyncMock(
                return_value={
                    "issn": "0028-0836",
                    "eissn": "1476-4687",
                    "display_name": "Nature",
                    "publisher": "Springer Nature",
                }
            ),
        ):
            enriched = await dispatcher._enrich_query_identifiers(query_input)

        assert enriched.normalized_venue is not None
        assert enriched.normalized_venue.issn == "0028-0836"
        assert enriched.normalized_venue.eissn == "1476-4687"
        assert set(enriched.normalized_venue.identifier_origins.values()) == {
            IssnOrigin.NAME
        }

    @pytest.mark.asyncio
    async def test_enrich_query_identifiers_skips_conflicting_claims(self, dispatcher):
        """Conflicting source claims are neither used nor re-resolved by name."""
        query_input = QueryInput(
            raw_input="Shared Name",
            normalized_venue=NormalizedVenueInput(
                original_text="Shared Name",
                venue_type=VenueType.JOURNAL,
                name="shared name",
                aliases=[],
                input_identifiers={},
            ),
        )
        dispatcher.journal_cache.get_identifier_claims_by_normalized_name.return_value = IdentifierClaims(
            normalized_name="shared name",
            issns={"0028-0836": ["legit_list"], "1234-5679": ["predatory_list"]},
            source_count=2,
        )
        resolver = AsyncMock()
        with patch.object(
            dispatcher, "_resolve_identifiers_from_openalex", new=resolver
        ):
            enriched = await dispatcher._enrich_query_identifiers(query_input)

        assert enriched.normalized_venue is not None
        assert enriched.normalized_venue.issn is None
        assert enriched.normalized_venue.eissn is None
        resolver.assert_not_called()

    @pytest.mark.asyncio
    async def test_resolve_identifiers_with_client_missing_bulk_name_search(
        self, dispatcher
    ):
        """Support local adapters that expose get_source_by_name but not get_sources_by_name."""

        class _AdapterOnlySingleSearch:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return None

            async def get_source_by_name(self, name: str):
                assert name == "nature"
                return {
                    "display_name": "Nature",
                    "issn_l": "0028-0836",
                    "issn": ["0028-0836", "1476-4687"],
                    "host_organization_name": "Springer Nature",
                }

        query_input = QueryInput(
            raw_input="Nature",
            normalized_venue=NormalizedVenueInput(
                original_text="Nature",
                venue_type=VenueType.JOURNAL,
                name="nature",
                aliases=[],
                input_identifiers={},
            ),
        )

        with patch(
            "aletheia_probe.dispatcher.create_openalex_client",
            return_value=_AdapterOnlySingleSearch(),
        ):
            resolved = await dispatcher._resolve_identifiers_from_openalex(query_input)

        assert resolved is not None
        assert resolved["issn"] == "0028-0836"
        assert resolved["eissn"] == "1476-4687"

    def test_select_exact_identifier_source_ambiguous(self, dispatcher):
        """Return None when exact name has conflicting ISSN footprints."""
        candidates = [
            {
                "display_name": "Nature",
                "issn_l": "0028-0836",
                "issn": ["0028-0836", "1476-4687"],
                "works_count": 10,
            },
            {
                "display_name": "Nature",
                "issn_l": "1234-5679",
                "issn": ["1234-5679", "8765-4326"],
                "works_count": 100,
            },
        ]

        selected = dispatcher._select_exact_identifier_source("nature", candidates)

        assert selected is None

    def test_select_exact_identifier_source_prefers_highest_works(self, dispatcher):
        """Choose highest works_count when exact-name ISSN footprint is unique."""
        candidates = [
            {
                "display_name": "Nature",
                "issn_l": "0028-0836",
                "issn": ["0028-0836", "1476-4687"],
                "works_count": 50,
            },
            {
                "display_name": "Nature",
                "issn_l": "0028-0836",
                "issn": ["0028-0836", "1476-4687"],
                "works_count": 200,
            },
            {
                "display_name": "Nature Reviews Immunology",
                "issn_l": "1474-1733",
                "issn": ["1474-1733", "1474-1741"],
                "works_count": 500,
            },
        ]

        selected = dispatcher._select_exact_identifier_source("nature", candidates)

        assert selected is not None
        assert selected["works_count"] == 200
