# SPDX-License-Identifier: MIT
"""Tests for the cache thread and the per-thread connections of CacheBase (#1269)."""

import asyncio
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from aletheia_probe.cache import io_thread
from aletheia_probe.cache.base import CacheBase
from aletheia_probe.cache.io_thread import run_cache_call


class TestRunCacheCall:
    """Tests for run_cache_call."""

    @pytest.mark.asyncio
    async def test_runs_off_the_event_loop_thread(self) -> None:
        """The call runs in the cache thread and its result is returned."""
        loop_thread = threading.get_ident()

        def call(a: int, *, b: int) -> tuple[int, int]:
            return a + b, threading.get_ident()

        total, call_thread = await run_cache_call(call, 1, b=2)

        assert total == 3
        assert call_thread != loop_thread

    @pytest.mark.asyncio
    async def test_one_cache_thread_per_process(self) -> None:
        """All calls of a process run in the same thread."""
        threads = {await run_cache_call(threading.get_ident) for _ in range(5)}

        assert len(threads) == 1

    @pytest.mark.asyncio
    async def test_exception_is_raised_to_the_caller(self) -> None:
        """An exception of the call reaches the awaiting coroutine."""

        def failing() -> None:
            raise ValueError("database locked")

        with pytest.raises(ValueError, match="database locked"):
            await run_cache_call(failing)

    @pytest.mark.asyncio
    async def test_new_thread_after_fork(self) -> None:
        """A process with another id gets its own cache thread."""
        first = await run_cache_call(threading.get_ident)
        with patch.object(io_thread.os, "getpid", return_value=-1):
            second = await run_cache_call(threading.get_ident)

        assert first != second

    @pytest.mark.asyncio
    async def test_postgresql_cache_calls_directly(self) -> None:
        """With the PostgreSQL cache the call runs in the event-loop thread."""
        with (
            patch.object(io_thread.os, "getpid", return_value=-2),
            patch.object(io_thread, "postgresql_enabled", return_value=True),
        ):
            call_thread = await run_cache_call(threading.get_ident)

        assert call_thread == threading.get_ident()


class TestCacheBaseConnectionPerThread:
    """Tests for the per-thread SQLite connections of CacheBase."""

    def test_same_thread_reuses_its_connection(self, tmp_path: Path) -> None:
        """Two uses in one thread share one connection."""
        cache = CacheBase(db_path=tmp_path / "cache.db")

        with cache.get_connection() as first, cache.get_connection() as second:
            assert first is second

    def test_other_thread_gets_its_own_connection(self, tmp_path: Path) -> None:
        """A connection opened in one thread is not used in another one."""
        cache = CacheBase(db_path=tmp_path / "cache.db")
        with cache.get_connection() as main_conn:
            main_conn.execute("SELECT 1")

        def use_in_thread() -> object:
            with cache.get_connection() as conn:
                conn.execute("SELECT 1")
                return conn

        other_conn = asyncio.run(run_cache_call(use_in_thread))

        assert other_conn is not main_conn
