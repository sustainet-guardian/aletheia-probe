# SPDX-License-Identifier: MIT
"""Tests for the AsyncDBWriter class."""

import asyncio
import sqlite3
import time
from unittest.mock import Mock, patch

import pytest

from aletheia_probe.cache import DataSourceManager
from aletheia_probe.cache.connection_utils import get_configured_connection
from aletheia_probe.cache.schema import init_database
from aletheia_probe.cache_sync import AsyncDBWriter
from aletheia_probe.data_models import JournalDataDict


class TestAsyncDBWriter:
    """Test cases for AsyncDBWriter."""

    @pytest.fixture
    def memory_db(self, tmp_path):
        """Create a temporary database file with initialized schema.

        Using a file-based database instead of :memory: because SQLite's
        :memory: databases are not shared between connections, which causes
        issues when testing database operations that open new connections.
        """
        db_path = tmp_path / "test_db.sqlite"
        init_database(db_path)
        return db_path

    @pytest.fixture
    def db_writer(self):
        """Create AsyncDBWriter instance for testing."""
        return AsyncDBWriter()

    @pytest.mark.asyncio
    async def test_start_writer(self, db_writer):
        """Test starting the database writer task."""
        assert db_writer.writer_task is None

        await db_writer.start_writer()

        assert db_writer.writer_task is not None
        assert not db_writer.writer_task.done()

        # Clean up
        await db_writer.stop_writer()

    @pytest.mark.asyncio
    async def test_start_writer_already_started(self, db_writer):
        """Test starting writer when already started."""
        await db_writer.start_writer()
        first_task = db_writer.writer_task

        # Start again - should not create a new task
        await db_writer.start_writer()
        second_task = db_writer.writer_task

        assert first_task is second_task

        # Clean up
        await db_writer.stop_writer()

    @pytest.mark.asyncio
    async def test_stop_writer(self, db_writer):
        """Test stopping the database writer task."""
        await db_writer.start_writer()
        assert db_writer.writer_task is not None

        await db_writer.stop_writer()

        assert db_writer.writer_task is None

    @pytest.mark.asyncio
    async def test_stop_writer_not_started(self, db_writer):
        """Test stopping writer when not started."""
        assert db_writer.writer_task is None

        # Should not raise an error
        await db_writer.stop_writer()

        assert db_writer.writer_task is None

    @pytest.mark.asyncio
    async def test_queue_write(self, db_writer):
        """Test queuing data for writing."""
        test_journals: list[JournalDataDict] = [
            {"journal_name": "Test Journal", "normalized_name": "test_journal"}
        ]

        # Start the writer
        await db_writer.start_writer()

        # Queue some data
        await db_writer.queue_write("test_source", "predatory", test_journals)

        # Verify data was queued
        assert not db_writer.write_queue.empty()

        # Clean up
        await db_writer.stop_writer()

    @pytest.mark.asyncio
    async def test_db_writer_loop_with_mock_data(self, db_writer):
        """Test the database writer loop with mocked data."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal 1",
                "normalized_name": "test_journal_1",
                "issn": "1234-5679",
                "eissn": "1234-5679",
                "publisher": "Test Publisher",
            }
        ]

        with (
            patch.object(
                db_writer,
                "_batch_write_journals",
                return_value={
                    "total_records": 1,
                    "unique_journals": 1,
                    "duplicates": 0,
                },
            ) as mock_batch_write,
            patch(
                "aletheia_probe.cache_sync.db_writer.DataSourceManager"
            ) as mock_get_cache_manager,
            patch.object(db_writer, "_update_planner_statistics") as mock_analyze,
        ):
            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.log_update = Mock()

            # Start writer
            await db_writer.start_writer()

            # Queue data
            await db_writer.queue_write("test_source", "predatory", test_journals)

            # Give the loop a moment to process
            await asyncio.sleep(0.1)

            # Stop writer (this processes the queue)
            await db_writer.stop_writer()

            # Verify batch write was called
            mock_batch_write.assert_called_once_with(
                "test_source", "predatory", test_journals
            )
            mock_cache_manager.log_update.assert_called_once()
            mock_analyze.assert_called_once()

    @pytest.mark.asyncio
    async def test_writer_updates_planner_statistics_after_writing(
        self, db_writer, memory_db
    ):
        """After the last write the name lookup uses an index (#1231)."""
        journals: list[JournalDataDict] = [
            {"journal_name": f"Journal {i}", "normalized_name": f"journal {i}"}
            for i in range(50)
        ]
        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            dsm = DataSourceManager(memory_db)
            mock_dsm_class.return_value = dsm
            await db_writer.start_writer()
            await db_writer.queue_write("test_source", "predatory", journals)
            await db_writer.stop_writer()

        with get_configured_connection(memory_db) as conn:
            stats = conn.execute(
                "SELECT COUNT(*) FROM sqlite_stat1 WHERE tbl = 'journals'"
            ).fetchone()[0]
            plan = " ".join(
                row[3]
                for row in conn.execute(
                    "EXPLAIN QUERY PLAN SELECT j.id FROM journals j "
                    "JOIN source_assessments sa ON j.id = sa.journal_id "
                    "JOIN data_sources ds ON sa.source_id = ds.id "
                    "WHERE ds.name = ? AND sa.assessment = ? "
                    "AND (LOWER(j.normalized_name) = ? OR LOWER(j.display_name) = ?)",
                    ("test_source", "predatory", "journal 1", "journal 1"),
                )
            )
        assert stats > 0
        assert "idx_journals_normalized_name_lower" in plan

    @pytest.mark.asyncio
    async def test_writer_without_writes_does_not_analyze(self, db_writer):
        """A sync that wrote nothing leaves the statistics alone."""
        with patch.object(db_writer, "_update_planner_statistics") as mock_analyze:
            await db_writer.start_writer()
            await db_writer.stop_writer()
        mock_analyze.assert_not_called()

    @pytest.mark.asyncio
    async def test_event_loop_runs_while_a_source_is_written(self, db_writer):
        """A long write does not block the downloads of other sources (#1237)."""

        def slow_write(*_args: object) -> dict[str, int]:
            time.sleep(1.0)
            return {"total_records": 1, "unique_journals": 1, "duplicates": 0}

        ticks = 0

        async def other_download() -> None:
            nonlocal ticks
            for _ in range(20):
                await asyncio.sleep(0.02)
                ticks += 1

        with (
            patch.object(db_writer, "_batch_write_journals", side_effect=slow_write),
            patch("aletheia_probe.cache_sync.db_writer.DataSourceManager"),
            patch.object(db_writer, "_update_planner_statistics"),
        ):
            download = asyncio.create_task(other_download())
            await db_writer.start_writer()
            await db_writer.queue_write("big_source", "legitimate", [])
            # The download has to finish within 0.8 s while the write takes 1 s
            await asyncio.wait_for(download, timeout=0.8)
            await db_writer.stop_writer()

        assert ticks == 20

    @pytest.mark.asyncio
    async def test_db_writer_loop_database_error(self, db_writer):
        """Test database writer loop with database error."""
        test_journals: list[JournalDataDict] = [
            {"journal_name": "Test", "normalized_name": "test"}
        ]

        with patch.object(
            db_writer,
            "_batch_write_journals",
            side_effect=sqlite3.Error("Database error"),
        ):
            # Start writer
            await db_writer.start_writer()

            # Queue data that will cause an error
            await db_writer.queue_write("error_source", "predatory", test_journals)

            # Give the loop a moment to process
            await asyncio.sleep(0.1)

            # Stop writer
            await db_writer.stop_writer()

            # The error should be handled gracefully (not crash the test)

    @pytest.mark.asyncio
    async def test_write_raises_the_write_error_and_logs_the_failure(self, db_writer):
        """A failed write reaches the caller and the update log (#1303)."""
        test_journals: list[JournalDataDict] = [
            {"journal_name": "Test", "normalized_name": "test"}
        ]
        with (
            patch.object(
                db_writer,
                "_batch_write_journals",
                side_effect=sqlite3.OperationalError("database is locked"),
            ),
            patch(
                "aletheia_probe.cache_sync.db_writer.DataSourceManager"
            ) as mock_manager_class,
        ):
            await db_writer.start_writer()
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    await db_writer.write("error_source", "predatory", test_journals)
            finally:
                await db_writer.stop_writer()

        mock_manager_class.return_value.log_update.assert_called_once()
        args, kwargs = mock_manager_class.return_value.log_update.call_args
        assert args[0] == "error_source"
        assert args[2] == "failed"
        assert "database is locked" in kwargs["error_message"]

    @pytest.mark.asyncio
    async def test_queued_calls_run_in_order_with_the_writes(self, db_writer):
        """Other writes of a sync run in the writer's sequence (#1302)."""
        order: list[str] = []

        def slow_write(source_name, list_type, journals):
            time.sleep(0.05)
            order.append(f"write {source_name}")
            return {"total_records": 1, "unique_journals": 1, "duplicates": 0}

        def log_call(name: str) -> str:
            order.append(f"call {name}")
            return name

        with patch.object(db_writer, "_write_and_log", side_effect=slow_write):
            await db_writer.start_writer()
            try:
                started = await db_writer.queue_call(log_call, "first")
                written = await db_writer.queue_write("a", "predatory", [])
                result = await db_writer.run(log_call, "after")
            finally:
                await db_writer.stop_writer()

        assert result == "after"
        assert started.result() == "first"
        assert written.result()["total_records"] == 1
        assert order == ["call first", "write a", "call after"]

    @pytest.mark.asyncio
    async def test_run_without_running_writer_raises(self, db_writer):
        """Waiting for a writer that does not run would never end."""
        with pytest.raises(RuntimeError, match="not running"):
            await db_writer.run(lambda: None)

    @pytest.mark.asyncio
    async def test_batch_write_journals(self, db_writer, memory_db):
        """Test batch writing of journals."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal 1",
                "normalized_name": "test_journal_1",
                "issn": "1234-5679",
                "eissn": "1234-5679",
                "publisher": "Test Publisher",
            },
            {
                "journal_name": "Test Journal 2",
                "normalized_name": "test_journal_2",
                "issn": "2345-6789",
                "publisher": "Another Publisher",
            },
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            result = db_writer._batch_write_journals(
                "test_source", "predatory", test_journals
            )

            assert result["total_records"] == 2
            assert result["unique_journals"] == 2
            assert result["duplicates"] == 0

        # Verify data was actually written to database
        with get_configured_connection(memory_db) as conn:
            cursor = conn.cursor()

            # Check journals were created
            cursor.execute("SELECT COUNT(*) FROM journals")
            assert cursor.fetchone()[0] == 2

            # Check source was created
            cursor.execute(
                "SELECT COUNT(*) FROM data_sources WHERE name = ?", ("test_source",)
            )
            assert cursor.fetchone()[0] == 1

            # Check assessments were created
            cursor.execute("SELECT COUNT(*) FROM source_assessments")
            assert cursor.fetchone()[0] == 2

    @pytest.mark.asyncio
    async def test_batch_write_journals_stores_venue_key_and_acronym(
        self, db_writer, memory_db
    ):
        """The acronym that venue_key separates from the name is stored."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Acta Advances in Agricultural Sciences (AAAS)",
                "normalized_name": "acta advances in agricultural sciences (aaas)",
            },
            {"journal_name": "Plain Journal", "normalized_name": "plain journal"},
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm
            db_writer._batch_write_journals("test_source", "predatory", test_journals)

        with get_configured_connection(memory_db) as conn:
            rows = conn.execute(
                "SELECT display_name, venue_key, venue_acronym FROM journals "
                "ORDER BY display_name"
            ).fetchall()
        assert [tuple(row) for row in rows] == [
            (
                "Acta Advances in Agricultural Sciences (AAAS)",
                "acta advances in agricultural sciences",
                "AAAS",
            ),
            ("Plain Journal", "plain journal", None),
        ]

    @pytest.mark.asyncio
    async def test_batch_write_journals_new_source(self, db_writer, memory_db):
        """Test batch writing with new source that needs registration."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal",
                "normalized_name": "test_journal",
                "issn": "1234-5679",
            }
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            result = db_writer._batch_write_journals(
                "new_source", "predatory", test_journals
            )

            assert result["total_records"] == 1
            assert result["unique_journals"] == 1

        # Verify source was registered in the database
        with get_configured_connection(memory_db) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name, source_type FROM data_sources WHERE name = ?",
                ("new_source",),
            )
            row = cursor.fetchone()
            assert row is not None
            assert row[0] == "new_source"
            assert row[1] == "predatory"

    @pytest.mark.asyncio
    async def test_batch_write_journals_with_duplicates(self, db_writer, memory_db):
        """Test batch writing with duplicate journals."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal",
                "normalized_name": "test_journal",
                "issn": "1234-5679",
            },
            {
                "journal_name": "Test Journal Same",  # Different name but same normalized
                "normalized_name": "test_journal",  # Same normalized name
                "issn": "1234-5679",
            },
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            result = db_writer._batch_write_journals(
                "test_source", "predatory", test_journals
            )

            # Should have 2 total records but only 1 unique journal
            assert result["total_records"] == 2
            assert result["unique_journals"] == 1
            assert result["duplicates"] == 1

        # Verify only one journal entry in database (deduplication worked)
        with get_configured_connection(memory_db) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM journals WHERE normalized_name = ?",
                ("test_journal",),
            )
            assert cursor.fetchone()[0] == 1

    @pytest.mark.asyncio
    async def test_batch_write_journals_skip_invalid_entries(
        self, db_writer, memory_db
    ):
        """Test batch writing skips entries without normalized_name."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Valid Journal",
                "normalized_name": "valid_journal",
                "issn": "1234-5679",
            },
            {
                "journal_name": "Invalid Journal",
                # Missing normalized_name
                "issn": "2345-6789",
            },  # type: ignore[typeddict-item]
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            result = db_writer._batch_write_journals(
                "test_source", "predatory", test_journals
            )

            # Should only process the valid journal
            assert result["total_records"] == 1
            assert result["unique_journals"] == 1

        # Verify only valid journal was written
        with get_configured_connection(memory_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT normalized_name FROM journals")
            journals = cursor.fetchall()
            assert len(journals) == 1
            assert journals[0][0] == "valid_journal"

    @pytest.mark.asyncio
    async def test_cascade_delete_behavior(self, db_writer, memory_db):
        """Test that cascade deletes work correctly with real database."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal",
                "normalized_name": "test_journal",
                "issn": "1234-5679",
            }
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            db_writer._batch_write_journals("test_source", "predatory", test_journals)

        # Verify data was written
        with get_configured_connection(memory_db) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            cursor = conn.cursor()

            # Get journal_id
            cursor.execute(
                "SELECT id FROM journals WHERE normalized_name = ?", ("test_journal",)
            )
            journal_id = cursor.fetchone()[0]

            # Verify related records exist
            cursor.execute(
                "SELECT COUNT(*) FROM journal_names WHERE journal_id = ?", (journal_id,)
            )
            assert cursor.fetchone()[0] > 0

            cursor.execute(
                "SELECT COUNT(*) FROM source_assessments WHERE journal_id = ?",
                (journal_id,),
            )
            assert cursor.fetchone()[0] > 0

            # Delete journal and verify cascade
            cursor.execute("DELETE FROM journals WHERE id = ?", (journal_id,))
            conn.commit()

            # Verify cascade delete worked
            cursor.execute(
                "SELECT COUNT(*) FROM journal_names WHERE journal_id = ?", (journal_id,)
            )
            assert cursor.fetchone()[0] == 0

            cursor.execute(
                "SELECT COUNT(*) FROM source_assessments WHERE journal_id = ?",
                (journal_id,),
            )
            assert cursor.fetchone()[0] == 0

    @pytest.mark.asyncio
    async def test_unique_constraint_enforcement(self, db_writer, memory_db):
        """Test that unique constraints prevent duplicate normalized names."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal",
                "normalized_name": "test_journal",
                "issn": "1234-5679",
            }
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            db_writer._batch_write_journals("test_source", "predatory", test_journals)

        # Verify only one journal exists
        with get_configured_connection(memory_db) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM journals WHERE normalized_name = ?",
                ("test_journal",),
            )
            assert cursor.fetchone()[0] == 1

            cursor.execute("SELECT id FROM data_sources WHERE name = 'test_source'")
            source_id = cursor.fetchone()[0]

            # Try to manually insert a duplicate for the same source (should fail)
            with pytest.raises(sqlite3.IntegrityError):
                cursor.execute(
                    "INSERT INTO journals (normalized_name, source_id, display_name) "
                    "VALUES (?, ?, ?)",
                    ("test_journal", source_id, "Duplicate Journal"),
                )

    @pytest.mark.asyncio
    async def test_same_name_from_different_sources_keeps_separate_claims(
        self, db_writer, memory_db
    ):
        """Sources sharing a normalized name never overwrite each other's ISSN.

        Regression test for #1101: a name-only watchlist must not inherit the
        ISSN written by another source for the same normalized name.
        """
        legitimate: list[JournalDataDict] = [
            {
                "journal_name": "Shared Name Journal",
                "normalized_name": "shared name journal",
                "issn": "1234-5679",
                "publisher": "Legit Publisher",
            }
        ]
        watchlist: list[JournalDataDict] = [
            {
                "journal_name": "Shared Name Journal",
                "normalized_name": "shared name journal",
            }
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            db_writer._batch_write_journals("legit_source", "legitimate", legitimate)
            db_writer._batch_write_journals("watch_source", "predatory", watchlist)
            # Re-sync of the legitimate source must not touch the watchlist row
            db_writer._batch_write_journals("legit_source", "legitimate", legitimate)

        with get_configured_connection(memory_db) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT ds.name, j.issn, j.publisher, sa.assessment
                FROM journals j
                JOIN data_sources ds ON j.source_id = ds.id
                JOIN source_assessments sa
                  ON sa.journal_id = j.id AND sa.source_id = j.source_id
                WHERE j.normalized_name = ?
                ORDER BY ds.name
                """,
                ("shared name journal",),
            )
            rows = cursor.fetchall()

        assert rows == [
            ("legit_source", "1234-5679", "Legit Publisher", "legitimate"),
            ("watch_source", None, None, "predatory"),
        ]

    @pytest.mark.asyncio
    async def test_db_writer_loop_with_duplicates_reporting(self, db_writer):
        """Test the database writer loop reports duplicates correctly."""
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal 1",
                "normalized_name": "test_journal_1",
                "issn": "1234-5679",
            }
        ]

        with (
            patch.object(
                db_writer,
                "_batch_write_journals",
                return_value={
                    "total_records": 5,
                    "unique_journals": 3,
                    "duplicates": 2,  # This will trigger the duplicates > 0 branch
                },
            ) as mock_batch_write,
            patch(
                "aletheia_probe.cache_sync.db_writer.DataSourceManager"
            ) as mock_get_cache_manager,
        ):
            mock_cache_manager = Mock()
            mock_get_cache_manager.return_value = mock_cache_manager
            mock_cache_manager.log_update = Mock()

            # Start writer
            await db_writer.start_writer()

            # Queue data
            await db_writer.queue_write("test_source", "predatory", test_journals)

            # Give the loop a moment to process
            await asyncio.sleep(0.1)

            # Stop writer
            await db_writer.stop_writer()

            # Verify the duplicates branch was covered
            mock_batch_write.assert_called_once()
            mock_cache_manager.log_update.assert_called_once()

    @pytest.mark.asyncio
    async def test_sql_injection_protection_in_get_journal_ids(
        self, db_writer, memory_db
    ):
        """Test that SQL injection attempts are safely handled via parameterization."""
        # Create some legitimate test data
        test_journals: list[JournalDataDict] = [
            {
                "journal_name": "Test Journal",
                "normalized_name": "test_journal",
                "issn": "1234-5679",
            }
        ]

        with patch(
            "aletheia_probe.cache_sync.db_writer.DataSourceManager"
        ) as mock_dsm_class:
            mock_dsm = DataSourceManager()
            mock_dsm.db_path = memory_db
            mock_dsm_class.return_value = mock_dsm

            db_writer._batch_write_journals("test_source", "predatory", test_journals)

        # Now attempt to query with malicious input patterns
        malicious_inputs = [
            "test_journal'; DROP TABLE journals; --",
            "test_journal' OR '1'='1",
            "test_journal'; DELETE FROM journals WHERE '1'='1",
        ]

        with get_configured_connection(memory_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM data_sources WHERE name = 'test_source'")
            source_id = cursor.fetchone()[0]

            # Verify that malicious inputs are safely handled as literal strings
            for malicious_name in malicious_inputs:
                # This should simply fail to find a match, not execute any malicious SQL
                journal_ids = db_writer._get_journal_ids(
                    cursor, [malicious_name], source_id
                )
                assert len(journal_ids) == 0

            # Verify the database is still intact after all attempts
            cursor.execute("SELECT COUNT(*) FROM journals")
            journal_count = cursor.fetchone()[0]
            assert journal_count == 1  # Original journal should still exist

            cursor.execute("SELECT normalized_name FROM journals")
            result = cursor.fetchone()
            assert result[0] == "test_journal"  # Original data unchanged
