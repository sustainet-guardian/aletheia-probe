# SPDX-License-Identifier: MIT
"""Tests for the CacheSyncManager class."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest

from aletheia_probe.backends.base import ApiBackendWithCache, CachedBackend
from aletheia_probe.cache_sync import CacheSyncManager
from aletheia_probe.fallback_chain import QueryFallbackChain


class MockCachedBackend(CachedBackend):
    """Mock cached backend for testing."""

    def __init__(self, name: str, source_name: str):
        super().__init__(source_name, "predatory")
        self._name = name

    def get_name(self) -> str:
        return self._name

    def get_evidence_type(self):
        from aletheia_probe.enums import EvidenceType

        return EvidenceType.PREDATORY_LIST


class MockApiBackendWithCache(ApiBackendWithCache):
    """Mock hybrid backend for testing."""

    def __init__(self, name: str):
        super().__init__()
        self._name = name

    async def _query_api(self, query_input):
        """Implementation of abstract method."""
        from aletheia_probe.models import BackendResult, BackendStatus

        return BackendResult(
            fallback_chain=QueryFallbackChain([]),
            backend_name=self._name,
            status=BackendStatus.NOT_FOUND,
            confidence=0.0,
            assessment=None,
            response_time=0.0,
        )

    def get_name(self) -> str:
        return self._name

    def get_evidence_type(self):
        from aletheia_probe.enums import EvidenceType

        return EvidenceType.HEURISTIC


@pytest.fixture
def sync_manager():
    """Create cache sync manager for testing."""
    return CacheSyncManager()


@pytest.fixture
def mock_config():
    """Create mock configuration."""
    config = Mock()
    config.cache = Mock()
    config.cache.auto_sync = True
    config.cache.cleanup_disabled = True
    config.cache.update_threshold_days = 7
    return config


@pytest.fixture(autouse=True)
def mock_all_caches():
    """Auto-mock all cache classes to avoid database path issues in tests."""
    with (
        patch("aletheia_probe.backends.base.JournalCache") as mock_journal,
        patch(
            "aletheia_probe.backends.base.AssessmentCache"
        ) as mock_backend_assessment,
        patch(
            "aletheia_probe.cache_sync.sync_manager.AssessmentCache"
        ) as mock_assessment,
        patch(
            "aletheia_probe.cache_sync.sync_manager.RetractionCache"
        ) as mock_retraction,
        patch("aletheia_probe.cache_sync.sync_manager.OpenAlexCache") as mock_openalex,
    ):
        # Set up return values for cleanup methods
        mock_assessment.return_value.cleanup_expired_cache.return_value = 0
        mock_retraction.return_value.cleanup_expired_article_retractions.return_value = 0
        mock_openalex.return_value.cleanup_expired_entries.return_value = 0
        yield {
            "journal": mock_journal,
            "backend_assessment": mock_backend_assessment,
            "assessment": mock_assessment,
            "retraction": mock_retraction,
            "openalex": mock_openalex,
        }


class TestCacheSyncManager:
    """Test cases for CacheSyncManager."""

    @pytest.mark.asyncio
    async def test_sync_cache_with_config_auto_sync_disabled(
        self, sync_manager, mock_config
    ):
        """Test sync when auto sync is disabled."""
        mock_config.cache.auto_sync = False

        with patch(
            "aletheia_probe.cache_sync.sync_manager.get_config_manager"
        ) as mock_get_config_manager:
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_get_config_manager.return_value = mock_config_manager

            result = await sync_manager.sync_cache_with_config(force=False)

            assert result["status"] == "skipped"
            assert result["reason"] == "auto_sync_disabled"

    @pytest.mark.asyncio
    async def test_sync_cache_with_config_force_override(
        self, sync_manager, mock_config
    ):
        """Test sync with force override when auto sync is disabled."""
        mock_config.cache.auto_sync = False

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = []
            mock_get_registry.return_value = mock_registry

            result = await sync_manager.sync_cache_with_config(force=True)

            assert "status" not in result or result.get("status") != "skipped"

    @pytest.mark.asyncio
    async def test_sync_cache_with_config_sync_in_progress(
        self, sync_manager, mock_config
    ):
        """Test sync when sync is already in progress."""
        sync_manager.sync_in_progress = True

        result = await sync_manager.sync_cache_with_config()

        assert result["status"] == "skipped"
        assert result["reason"] == "sync_in_progress"

    @pytest.mark.asyncio
    async def test_sync_cache_enabled_backend(self, sync_manager, mock_config):
        """Test sync for enabled backend."""
        backend = MockCachedBackend("test_backend", "test_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
            patch.object(
                sync_manager, "_ensure_backend_data_available", new_callable=AsyncMock
            ) as mock_ensure,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = ["test_backend"]
            mock_get_config_manager.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["test_backend"]
            mock_registry.get_backend.return_value = backend
            mock_get_registry.return_value = mock_registry
            mock_ensure.return_value = {"status": "success", "records_updated": 100}

            result = await sync_manager.sync_cache_with_config()

            assert "test_backend" in result
            assert result["test_backend"]["status"] == "success"
            mock_ensure.assert_called_once_with(backend, False, True)

    @pytest.mark.asyncio
    async def test_sync_cache_disabled_backend(self, sync_manager, mock_config):
        """Test sync for disabled backend."""
        backend = MockCachedBackend("disabled_backend", "disabled_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
            patch.object(
                sync_manager, "_cleanup_disabled_backend_data", new_callable=AsyncMock
            ) as mock_cleanup,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["disabled_backend"]
            mock_registry.get_backend.return_value = backend
            mock_get_registry.return_value = mock_registry
            mock_cleanup.return_value = {"status": "cleaned", "records_removed": 50}

            result = await sync_manager.sync_cache_with_config()

            assert "disabled_backend" in result
            assert result["disabled_backend"]["status"] == "cleaned"
            mock_cleanup.assert_called_once_with(backend, True)

    @pytest.mark.asyncio
    async def test_sync_cache_cleanup_disabled(self, sync_manager, mock_config):
        """Test sync when cleanup is disabled."""
        mock_config.cache.cleanup_disabled = False
        backend = MockCachedBackend("disabled_backend", "disabled_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["disabled_backend"]
            mock_registry.get_backend.return_value = backend
            mock_get_registry.return_value = mock_registry

            result = await sync_manager.sync_cache_with_config()

            assert result["disabled_backend"]["status"] == "skipped"
            assert result["disabled_backend"]["reason"] == "cleanup_disabled"

    @pytest.mark.asyncio
    async def test_sync_cache_backend_error(self, sync_manager, mock_config):
        """Test sync when backend raises an error."""
        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = ["error_backend"]
            mock_get_config_manager.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["error_backend"]
            mock_registry.get_backend.side_effect = RuntimeError("Backend error")
            mock_get_registry.return_value = mock_registry

            result = await sync_manager.sync_cache_with_config()

            assert "error_backend" in result
            assert result["error_backend"]["status"] == "error"
            assert "Backend error" in result["error_backend"]["error"]

    @pytest.mark.asyncio
    async def test_ensure_backend_data_available_no_data(self, sync_manager):
        """Test ensuring data is available when none exists."""
        backend = MockCachedBackend("test_backend", "test_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
            patch.object(
                sync_manager, "_fetch_backend_data", new_callable=AsyncMock
            ) as mock_fetch,
        ):
            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.has_source_data.return_value = False
            mock_fetch.return_value = {"status": "success", "records_updated": 100}

            result = await sync_manager._ensure_backend_data_available(backend)

            assert result["status"] == "success"
            # Verify call was made with correct parameters
            mock_fetch.assert_called_once()
            assert mock_fetch.call_args[0][0] is backend
            assert mock_fetch.call_args[0][1] is sync_manager.db_writer

    @pytest.mark.asyncio
    async def test_ensure_backend_data_available_stale_data(self, sync_manager):
        """Test ensuring data is available when data is stale."""
        backend = MockCachedBackend("test_backend", "test_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
            patch.object(sync_manager, "_should_update_source", return_value=True),
            patch.object(
                sync_manager, "_fetch_backend_data", new_callable=AsyncMock
            ) as mock_fetch,
        ):
            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.has_source_data.return_value = True
            mock_fetch.return_value = {"status": "success", "records_updated": 50}

            result = await sync_manager._ensure_backend_data_available(backend)

            assert result["status"] == "success"
            # Verify call was made with correct parameters
            mock_fetch.assert_called_once()
            assert mock_fetch.call_args[0][0] is backend
            assert mock_fetch.call_args[0][1] is sync_manager.db_writer

    @pytest.mark.asyncio
    async def test_ensure_backend_data_available_fresh_data(self, sync_manager):
        """Test ensuring data is available when data is fresh."""
        backend = MockCachedBackend("test_backend", "test_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
            patch.object(sync_manager, "_should_update_source", return_value=False),
        ):
            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.has_source_data.return_value = True

            result = await sync_manager._ensure_backend_data_available(backend)

            assert result["status"] == "current"
            assert result["reason"] == "data_fresh"

    @pytest.mark.asyncio
    async def test_ensure_backend_data_not_cached_backend(self, sync_manager):
        """Test ensuring data for non-cached backend."""
        backend = MockApiBackendWithCache("api_backend")

        result = await sync_manager._ensure_backend_data_available(backend)

        assert result["status"] == "skipped"
        assert result["reason"] == "no_sync_capability"

    @pytest.mark.asyncio
    async def test_cleanup_disabled_backend_data(self, sync_manager):
        """Test cleanup of disabled backend data."""
        backend = MockCachedBackend("disabled_backend", "disabled_source")

        with patch(
            "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
        ) as mock_data_source_manager:
            mock_cache_manager = Mock()
            mock_data_source_manager.return_value = mock_cache_manager
            mock_cache_manager.has_source_data.return_value = True
            mock_cache_manager.remove_source_data.return_value = 25
            mock_cache_manager.log_update = Mock()

            # Cleanup writes through the DB writer, the only writer of a sync (#1302).
            await sync_manager.db_writer.start_writer()
            try:
                result = await sync_manager._cleanup_disabled_backend_data(backend)
            finally:
                await sync_manager.db_writer.stop_writer()

            assert result["status"] == "cleaned"
            assert result["records_removed"] == 25
            mock_cache_manager.remove_source_data.assert_called_once_with(
                "disabled_source"
            )

    @pytest.mark.asyncio
    async def test_cleanup_disabled_backend_no_data(self, sync_manager):
        """Test cleanup when no data exists."""
        backend = MockCachedBackend("disabled_backend", "disabled_source")

        with patch(
            "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
        ) as mock_data_source_manager:
            mock_cache_manager = Mock()
            mock_data_source_manager.return_value = mock_cache_manager
            mock_cache_manager.remove_source_data.return_value = 0
            mock_cache_manager.log_update = Mock()

            # Cleanup writes through the DB writer, the only writer of a sync (#1302).
            await sync_manager.db_writer.start_writer()
            try:
                result = await sync_manager._cleanup_disabled_backend_data(backend)
            finally:
                await sync_manager.db_writer.stop_writer()

            assert result["status"] == "cleaned"
            assert result["records_removed"] == 0
            mock_cache_manager.remove_source_data.assert_called_once_with(
                "disabled_source"
            )

    @pytest.mark.asyncio
    async def test_cleanup_disabled_backend_error(self, sync_manager):
        """Test cleanup with error."""
        import sqlite3

        backend = MockCachedBackend("disabled_backend", "disabled_source")

        with patch(
            "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
        ) as mock_data_source_manager:
            mock_cache_manager = Mock()
            mock_data_source_manager.return_value = mock_cache_manager
            mock_cache_manager.has_source_data.return_value = True
            mock_cache_manager.remove_source_data.side_effect = sqlite3.Error(
                "Cleanup failed"
            )
            mock_cache_manager.log_update = Mock()

            # Cleanup writes through the DB writer, the only writer of a sync (#1302).
            await sync_manager.db_writer.start_writer()
            try:
                result = await sync_manager._cleanup_disabled_backend_data(backend)
            finally:
                await sync_manager.db_writer.stop_writer()

            assert result["status"] == "error"
            assert "Cleanup failed" in result["error"]

    @pytest.mark.asyncio
    async def test_fetch_backend_data(self, sync_manager):
        """Test fetching backend data."""
        mock_backend = MockCachedBackend("test_backend", "test_source")

        mock_data_source = Mock()
        mock_data_source.get_name.return_value = "test_source"

        with patch.object(
            mock_backend, "get_data_source", return_value=mock_data_source
        ):
            with patch(
                "aletheia_probe.updater.sync_utils.update_source_data",
                new_callable=AsyncMock,
            ) as mock_update:
                mock_update.return_value = {"status": "success", "records_updated": 100}

                result = await sync_manager._fetch_backend_data(
                    mock_backend, sync_manager.db_writer
                )

                assert result["status"] == "success"
                assert result["records_updated"] == 100
                mock_update.assert_called_once_with(
                    mock_data_source, db_writer=sync_manager.db_writer, force=False
                )

    @pytest.mark.asyncio
    async def test_fetch_backend_data_source_not_found(self, sync_manager):
        """Test fetching data when backend has no data source."""
        mock_backend = MockCachedBackend("test_backend", "test_source")

        with patch.object(mock_backend, "get_data_source", return_value=None):
            result = await sync_manager._fetch_backend_data(
                mock_backend, sync_manager.db_writer
            )

            assert result["status"] == "error"
            assert (
                "No data source available for backend test_backend" in result["error"]
            )

    @pytest.mark.asyncio
    async def test_fetch_backend_data_update_error(self, sync_manager):
        """Test fetching data with update error."""
        mock_backend = MockCachedBackend("test_backend", "test_source")

        mock_data_source = Mock()
        mock_data_source.get_name.return_value = "test_source"

        with patch.object(
            mock_backend, "get_data_source", return_value=mock_data_source
        ):
            with patch(
                "aletheia_probe.updater.sync_utils.update_source_data",
                new_callable=AsyncMock,
            ) as mock_update:
                mock_update.side_effect = ValueError("Update failed")

                result = await sync_manager._fetch_backend_data(
                    mock_backend, sync_manager.db_writer
                )

                assert result["status"] == "error"
                assert "Update failed" in result["error"]

    def test_should_update_source_never_updated(self, sync_manager):
        """Test should update for source that was never updated."""
        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.get_source_last_updated.return_value = None

            should_update = sync_manager._should_update_source("test_source")

            assert should_update is True

    def test_should_update_source_old_data(self, sync_manager, mock_config):
        """Test should update for old data."""
        old_date = datetime.now() - timedelta(days=10)

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.get_source_last_updated.return_value = old_date

            should_update = sync_manager._should_update_source("test_source")

            assert should_update is True

    def test_should_update_source_fresh_data(self, sync_manager, mock_config):
        """Test should update for fresh data."""
        recent_date = datetime.now() - timedelta(days=3)

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.get_source_last_updated.return_value = recent_date

            should_update = sync_manager._should_update_source("test_source")

            assert should_update is False

    def test_get_sync_status(self, sync_manager):
        """Test getting sync status."""
        cached_backend = MockCachedBackend("cached_backend", "cached_source")
        api_backend = MockApiBackendWithCache("api_backend")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager_func,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
        ):
            mock_config_manager = Mock()
            mock_config_manager.get_enabled_backends.return_value = ["cached_backend"]
            mock_get_config_manager_func.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = [
                "cached_backend",
                "api_backend",
            ]
            mock_registry.get_backend.side_effect = lambda name: (
                cached_backend if name == "cached_backend" else api_backend
            )
            mock_get_registry.return_value = mock_registry
            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.get_source_last_updated.return_value = datetime.now()
            mock_cache_manager.get_source_statistics.return_value = {
                "cached_source": {"total": 100}
            }

            status = sync_manager.get_sync_status()

            assert status["sync_in_progress"] is False
            assert "cached_backend" in status["backends"]
            assert "api_backend" in status["backends"]

            cached_status = status["backends"]["cached_backend"]
            api_status = status["backends"]["api_backend"]

            assert cached_status["enabled"] is True
            assert cached_status["type"] == "cached"
            assert cached_status["has_data"] is True
            assert cached_status["entry_count"] == 100

            assert api_status["enabled"] is False
            assert api_status["type"] == "api_cached"

    def test_get_sync_status_requires_cached_entries(self, sync_manager):
        """Test that registered sources without entries are not reported as data."""
        cached_backend = MockCachedBackend("cached_backend", "cached_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager_func,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
        ):
            mock_config_manager = Mock()
            mock_config_manager.get_enabled_backends.return_value = ["cached_backend"]
            mock_get_config_manager_func.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["cached_backend"]
            mock_registry.get_backend.return_value = cached_backend
            mock_get_registry.return_value = mock_registry

            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.get_source_last_updated.return_value = None
            mock_cache_manager.get_source_statistics.return_value = {}

            status = sync_manager.get_sync_status()
            cached_status = status["backends"]["cached_backend"]

            assert cached_status["has_data"] is False
            assert cached_status["entry_count"] == 0

    def test_get_sync_status_backend_error(self, sync_manager):
        """Test getting sync status with backend error."""
        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager_func,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
            patch(
                "aletheia_probe.cache_sync.sync_manager.DataSourceManager"
            ) as mock_get_cache_manager,
        ):
            mock_config_manager = Mock()
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager_func.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["error_backend"]
            mock_registry.get_backend.side_effect = RuntimeError("Backend error")
            mock_get_registry.return_value = mock_registry
            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.get_source_statistics.return_value = {}

            status = sync_manager.get_sync_status()

            assert "error_backend" in status["backends"]
            assert "error" in status["backends"]["error_backend"]
            assert "Backend error" in status["backends"]["error_backend"]["error"]

    @pytest.mark.asyncio
    async def test_sync_cache_calls_cleanup_methods(
        self, sync_manager, mock_config, mock_all_caches
    ):
        """Verify sync calls cleanup for all TTL-based caches."""
        # Set custom return values for cleanup methods to verify they're called
        mock_all_caches[
            "assessment"
        ].return_value.cleanup_expired_cache.return_value = 2
        mock_all_caches[
            "retraction"
        ].return_value.cleanup_expired_article_retractions.return_value = 1
        mock_all_caches[
            "openalex"
        ].return_value.cleanup_expired_entries.return_value = 3

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
            patch.object(
                sync_manager, "_ensure_backend_data_available", new_callable=AsyncMock
            ) as mock_ensure,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            # Setup mock backend registry
            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["test_backend"]
            mock_backend = MockCachedBackend("test_backend", "test_source")
            mock_registry.get_backend.return_value = mock_backend
            mock_get_registry.return_value = mock_registry
            mock_ensure.return_value = {"status": "success"}

            await sync_manager.sync_cache_with_config()

            # Verify all cleanup methods were called
            mock_all_caches[
                "assessment"
            ].return_value.cleanup_expired_cache.assert_called_once()
            mock_all_caches[
                "retraction"
            ].return_value.cleanup_expired_article_retractions.assert_called_once()
            mock_all_caches[
                "openalex"
            ].return_value.cleanup_expired_entries.assert_called_once()

    @pytest.mark.asyncio
    async def test_max_concurrent_sources_constant_is_used(self, mock_config):
        """Test that MAX_CONCURRENT_SOURCES constant is actually used instead of hardcoded value."""
        # Create sync manager with custom MAX_CONCURRENT_SOURCES value
        sync_manager = CacheSyncManager()
        sync_manager.MAX_CONCURRENT_SOURCES = 42  # Custom test value

        backend = MockCachedBackend("test_backend", "test_source")

        with (
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_config_manager"
            ) as mock_get_config_manager,
            patch(
                "aletheia_probe.cache_sync.sync_manager.get_backend_registry"
            ) as mock_get_registry,
            patch("asyncio.Semaphore") as mock_semaphore_class,
            patch.object(
                sync_manager, "_ensure_backend_data_available", new_callable=AsyncMock
            ) as mock_ensure,
        ):
            mock_config_manager = Mock()
            mock_config_manager.load_config.return_value = mock_config
            mock_config_manager.get_enabled_backends.return_value = []
            mock_get_config_manager.return_value = mock_config_manager

            mock_registry = Mock()
            mock_registry.get_backend_names.return_value = ["test_backend"]
            mock_registry.get_backend.return_value = backend
            mock_get_registry.return_value = mock_registry
            mock_ensure.return_value = {"status": "success", "records_updated": 100}

            # Mock semaphore instance
            mock_semaphore = AsyncMock()
            mock_semaphore_class.return_value = mock_semaphore

            await sync_manager.sync_cache_with_config()

            # Verify Semaphore was created with the constant value, not hardcoded 5
            mock_semaphore_class.assert_called_once_with(42)

    def test_filter_backends_to_sync_with_filter(self, sync_manager):
        """Test filtering backends with specific filter."""
        all_backends = ["backend1", "backend2", "backend3"]
        backend_filter = ["backend1", "backend3"]

        result = sync_manager._filter_backends_to_sync(
            all_backends, backend_filter, show_progress=True
        )

        assert result == ["backend1", "backend3"]

    def test_filter_backends_to_sync_without_filter(self, sync_manager):
        """Test filtering backends without filter (returns all)."""
        all_backends = ["backend1", "backend2", "backend3"]

        result = sync_manager._filter_backends_to_sync(
            all_backends, None, show_progress=True
        )

        assert result == all_backends

    def test_filter_backends_to_sync_no_matches(self, sync_manager):
        """Test filtering backends with no matches."""
        all_backends = ["backend1", "backend2"]
        backend_filter = ["backend3", "backend4"]

        result = sync_manager._filter_backends_to_sync(
            all_backends, backend_filter, show_progress=True
        )

        assert result == []

    def test_filter_backends_to_sync_empty_filter(self, sync_manager):
        """Test filtering backends with empty filter list (returns all backends)."""
        all_backends = ["backend1", "backend2"]
        backend_filter = []

        result = sync_manager._filter_backends_to_sync(
            all_backends, backend_filter, show_progress=True
        )

        # Empty list is falsy, so it's treated same as None (no filter)
        assert result == all_backends
