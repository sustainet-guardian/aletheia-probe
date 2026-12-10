# SPDX-License-Identifier: MIT
"""Asynchronous database writer for cache synchronization."""

import asyncio
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

from ..cache import DataSourceManager, RetractionCache
from ..cache.connection_utils import get_configured_connection
from ..data_models import JournalDataDict
from ..enums import NameType, UpdateStatus, UpdateType
from ..logging_config import get_detail_logger, get_status_logger
from ..normalizer import venue_key


_T = TypeVar("_T")

# (normalized_name, source_id, display_name, venue_key, venue_acronym,
#  issn, eissn, publisher)
JournalUpsertRow = tuple[
    str, int, str, str, str | None, str | None, str | None, str | None
]

# Tables whose rows belong to one journal row. The schema declares
# ON DELETE CASCADE, but SQLite only enforces it with PRAGMA foreign_keys,
# which the cache connections do not set; the rows are deleted explicitly.
_JOURNAL_CHILD_TABLES = (
    "journal_names",
    "journal_urls",
    "source_assessments",
    "retraction_statistics",
)
# A fetch that delivers fewer than this share of a source's current rows is
# more likely incomplete (e.g. a failed page of a paginated list) than a
# list that shrank; its missing rows are then kept.
MIN_SHARE_FOR_STALE_REMOVAL = 0.5


class AsyncDBWriter:
    """Handles database writes asynchronously to prevent blocking.

    During a sync the writer is the only one that writes to the cache: the
    records of the sources and every other write of the sync (source
    registration, update log, cleanup) run one after another in its queue.
    SQLite allows one writer at a time; writes from elsewhere collided with
    the writer's transactions and failed with "database is locked" (#1302).
    """

    def __init__(self) -> None:
        """Initialize the database writer with an empty queue and loggers."""
        self.write_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.writer_task: asyncio.Task[None] | None = None
        self.detail_logger = get_detail_logger()
        self.status_logger = get_status_logger()

    async def start_writer(self) -> None:
        """Start the database writer task.

        Creates an asynchronous task that processes the write queue. Does nothing
        if the writer task is already running.
        """
        if self.writer_task is None:
            self.status_logger.info("    DBWriter: Starting database writer task...")
            self.detail_logger.debug("Creating async task for database writer loop")
            self.writer_task = asyncio.create_task(self._db_writer_loop())

    async def stop_writer(self) -> None:
        """Stop the database writer task.

        Sends a shutdown signal to the writer loop and waits for it to complete.
        Does nothing if the writer task is not running.
        """
        if self.writer_task:
            self.status_logger.info("    DBWriter: Stopping database writer task...")
            self.detail_logger.debug("Sending shutdown signal (None) to write queue")
            await self.write_queue.put(None)  # Signal to stop
            self.detail_logger.debug("Waiting for writer task to complete")
            await self.writer_task
            self.writer_task = None
            self.status_logger.info("    DBWriter: Database writer task stopped")

    async def queue_write(
        self, source_name: str, list_type: str, journals: list[JournalDataDict]
    ) -> "asyncio.Future[dict[str, int]]":
        """Queue data for database writing.

        Args:
            source_name: Name of the data source
            list_type: Type of list (e.g., "predatory", "legitimate")
            journals: List of journal data dictionaries conforming to JournalDataDict structure

        Returns:
            A future that gets the write result (``total_records``,
            ``unique_journals``, ``duplicates``) once the records are written,
            or the error of the write.
        """
        future: asyncio.Future[dict[str, int]] = (
            asyncio.get_running_loop().create_future()
        )
        self.status_logger.info(
            f"    DBWriter: Received {len(journals)} records from {source_name} for queuing"
        )
        self.detail_logger.debug(
            f"Queueing write operation: source={source_name}, list_type={list_type}, "
            f"record_count={len(journals)}, current_queue_size={self.write_queue.qsize()}"
        )
        await self.write_queue.put(
            {
                "source_name": source_name,
                "list_type": list_type,
                "journals": journals,
                "future": future,
            }
        )
        self.status_logger.info(
            f"    DBWriter: Queued {len(journals)} records from {source_name}"
        )
        return future

    async def write(
        self, source_name: str, list_type: str, journals: list[JournalDataDict]
    ) -> dict[str, int]:
        """Queue data for database writing and wait until it is written.

        Args:
            source_name: Name of the data source
            list_type: Type of list (e.g., "predatory", "legitimate")
            journals: List of journal data dictionaries

        Returns:
            The write result (``total_records``, ``unique_journals``,
            ``duplicates``).

        Raises:
            sqlite3.Error, KeyError, ValueError, TypeError: The error of the
                write; the source keeps its previous data (#1303).
            RuntimeError: The writer task is not running.
        """
        self._require_running()
        return await (await self.queue_write(source_name, list_type, journals))

    async def queue_call(
        self, func: Callable[..., _T], *args: Any
    ) -> "asyncio.Future[_T]":
        """Queue a blocking database call to run in the writer's sequence.

        The call runs in a worker thread after the writes queued before it.

        Args:
            func: The blocking function that writes to the cache.
            *args: Its arguments.

        Returns:
            A future that gets the function's result or its error.
        """
        future: asyncio.Future[_T] = asyncio.get_running_loop().create_future()
        await self.write_queue.put({"call": func, "args": args, "future": future})
        return future

    async def run(self, func: Callable[..., _T], *args: Any) -> _T:
        """Run a blocking database call in the writer's sequence and wait for it.

        Args:
            func: The blocking function that writes to the cache.
            *args: Its arguments.

        Returns:
            The function's result.

        Raises:
            RuntimeError: The writer task is not running.
        """
        self._require_running()
        return await (await self.queue_call(func, *args))

    def _require_running(self) -> None:
        """Raise instead of waiting forever for a writer that is not running."""
        if self.writer_task is None:
            raise RuntimeError("The database writer task is not running")

    async def _db_writer_loop(self) -> None:
        """Main database writer loop - processes write queue sequentially.

        Continuously processes items from the write queue until a shutdown signal
        (None) is received. Handles database errors gracefully and logs them.
        """
        self.detail_logger.debug("Database writer loop started")
        wrote = False
        while True:
            source_name = ""
            future: asyncio.Future[dict[str, int]] | None = None
            try:
                self.detail_logger.debug("Waiting for next item from write queue")
                write_data = await self.write_queue.get()

                # None signals shutdown
                if write_data is None:
                    self.detail_logger.debug(
                        "Received shutdown signal, exiting writer loop"
                    )
                    if wrote:
                        await asyncio.to_thread(self._update_planner_statistics)
                    break

                if "call" in write_data:
                    await self._run_call(write_data)
                    continue

                source_name = write_data["source_name"]
                list_type = write_data["list_type"]
                journals = write_data["journals"]
                future = write_data.get("future")

                self.status_logger.info(
                    f"    DBWriter: Processing {source_name} - Writing {len(journals)} records to database..."
                )
                self.detail_logger.debug(
                    f"Dequeued write operation: source={source_name}, list_type={list_type}, "
                    f"record_count={len(journals)}"
                )

                # The write runs in a worker thread, so that the downloads of
                # the other sources go on meanwhile (#1237). The loop still
                # awaits each write: writes stay sequential.
                write_result = await asyncio.to_thread(
                    self._write_and_log, source_name, list_type, journals
                )

                wrote = True
                if future is not None and not future.done():
                    future.set_result(write_result)
                total_records = write_result["total_records"]
                unique_journals = write_result["unique_journals"]
                duplicates = write_result["duplicates"]

                self.detail_logger.debug(
                    f"Batch write completed: total_records={total_records}, "
                    f"unique_journals={unique_journals}, duplicates={duplicates}"
                )

                if duplicates > 0:
                    self.status_logger.info(
                        f"    DBWriter: Completed {source_name} - {total_records} records → "
                        f"{unique_journals} unique journals ({duplicates} duplicates merged)"
                    )
                else:
                    self.status_logger.info(
                        f"    DBWriter: Completed {source_name} - {unique_journals} unique journals"
                    )

            except (sqlite3.Error, KeyError, ValueError, TypeError) as e:
                self.status_logger.error(f"Database write error: {e}")
                self.detail_logger.exception(
                    f"Detailed database write error for {source_name}"
                )
                if source_name:
                    await asyncio.to_thread(self._log_failed_write, source_name, e)
                if future is not None and not future.done():
                    future.set_exception(e)

    async def _run_call(self, call_data: dict[str, Any]) -> None:
        """Run one queued database call in a worker thread and settle its future."""
        future = call_data["future"]
        try:
            result = await asyncio.to_thread(call_data["call"], *call_data["args"])
        # The caller gets any error of its own function through the future.
        except Exception as e:  # noqa: BLE001
            self.detail_logger.exception(
                f"Queued database call {call_data['call'].__name__} failed"
            )
            if not future.done():
                future.set_exception(e)
            return
        if not future.done():
            future.set_result(result)

    def _log_failed_write(self, source_name: str, error: Exception) -> None:
        """Record a failed write in the update log (blocking; run in a thread).

        Without it the source kept its ``in_progress`` entry (#1303).
        """
        try:
            DataSourceManager().log_update(
                source_name,
                UpdateType.FULL.value,
                UpdateStatus.FAILED.value,
                error_message=f"Database write error: {error}",
            )
        except sqlite3.Error:
            self.detail_logger.exception(
                f"Could not record the failed write of {source_name}"
            )

    def _write_and_log(
        self, source_name: str, list_type: str, journals: list[JournalDataDict]
    ) -> dict[str, int]:
        """Write one source and record the update (blocking; run in a thread)."""
        write_result = self._batch_write_journals(source_name, list_type, journals)
        DataSourceManager().log_update(
            source_name,
            UpdateType.FULL.value,
            UpdateStatus.SUCCESS.value,
            records_updated=write_result["total_records"],
        )
        return write_result

    def _update_planner_statistics(self) -> None:
        """Run ANALYZE so that SQLite uses the name and key indexes.

        Without statistics the planner answers a name lookup of one source by
        reading all journals of that source (#1231).
        """
        try:
            with get_configured_connection(DataSourceManager().db_path) as conn:
                conn.execute("ANALYZE")
            self.detail_logger.debug("Updated query planner statistics (ANALYZE)")
        except sqlite3.Error as e:
            self.status_logger.warning(f"Could not update query statistics: {e}")
            self.detail_logger.exception("ANALYZE failed")

    def _setup_db_connection(self, conn: sqlite3.Connection) -> None:
        """Configure SQLite performance optimizations for batch operations.

        Args:
            conn: SQLite database connection to configure
        """
        self.detail_logger.debug(
            "Configuring SQLite PRAGMA settings for batch operations"
        )
        conn.execute("PRAGMA journal_mode = WAL")
        self.detail_logger.debug("Set PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        self.detail_logger.debug("Set PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA cache_size = 10000")
        self.detail_logger.debug("Set PRAGMA cache_size = 10000")
        conn.execute("PRAGMA temp_store = MEMORY")
        self.detail_logger.debug("Set PRAGMA temp_store = MEMORY")

    def _ensure_source_registered(
        self,
        data_source_manager: DataSourceManager,
        source_name: str,
        list_type: str,
    ) -> int:
        """Ensure data source is registered and return its ID.

        Args:
            data_source_manager: Manager for data source registration
            source_name: Name of the data source to register
            list_type: Type of list (e.g., "predatory", "legitimate")

        Returns:
            Database ID of the registered data source
        """
        self.detail_logger.debug(f"Ensuring data source is registered: {source_name}")
        source_id = data_source_manager.register_data_source(
            source_name, source_name, list_type
        )
        self.detail_logger.debug(f"Data source ID for {source_name}: {source_id}")
        return source_id

    def _prepare_journal_batch_data(
        self, journals: list[JournalDataDict], source_id: int
    ) -> tuple[
        list[str],
        set[str],
        list[JournalUpsertRow],
        int,
    ]:
        """Prepare journal data for batch upsert.

        Args:
            journals: List of journal data dictionaries to process
            source_id: Database ID of the data source owning these rows

        Returns:
            Tuple of (normalized_names, unique_names, upsert_records, total_records)
        """
        normalized_names = []
        unique_normalized_names = set()
        journal_upserts = []
        total_input_records = 0

        for journal in journals:
            normalized_name = journal.get("normalized_name")
            if not normalized_name:
                continue

            total_input_records += 1
            unique_normalized_names.add(normalized_name)
            normalized_names.append(normalized_name)

            key = venue_key(journal["journal_name"])
            journal_upserts.append(
                (
                    normalized_name,
                    source_id,
                    journal["journal_name"],
                    key.key,
                    key.acronym,
                    journal.get("issn"),
                    journal.get("eissn"),
                    journal.get("publisher"),
                )
            )

        return (
            normalized_names,
            unique_normalized_names,
            journal_upserts,
            total_input_records,
        )

    def _upsert_journals_batch(
        self,
        cursor: sqlite3.Cursor,
        journal_upserts: list[JournalUpsertRow],
    ) -> None:
        """Execute batch upsert of journals to database.

        Rows are keyed by (normalized_name, source_id), so a source only ever
        updates its own row and never overwrites another source's ISSN,
        eISSN or publisher claim for the same normalized name.

        Args:
            cursor: Database cursor for executing queries
            journal_upserts: List of journal tuples to upsert
        """
        if journal_upserts:
            cursor.executemany(
                """INSERT INTO journals
                       (normalized_name, source_id, display_name, venue_key,
                        venue_acronym, issn, eissn, publisher)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(normalized_name, source_id) DO UPDATE SET
                       display_name = excluded.display_name,
                       venue_key = excluded.venue_key,
                       venue_acronym = excluded.venue_acronym,
                       issn = excluded.issn,
                       eissn = excluded.eissn,
                       publisher = excluded.publisher""",
                journal_upserts,
            )

    def _prepare_and_upsert_journals(
        self,
        cursor: sqlite3.Cursor,
        journals: list[JournalDataDict],
        source_id: int,
    ) -> tuple[list[str], int, int]:
        """Prepare journal data and upsert to database.

        Args:
            cursor: Database cursor for executing queries
            journals: List of journal data dictionaries to upsert
            source_id: Database ID of the data source owning these rows

        Returns:
            Tuple containing (normalized_names, unique_journals, total_input_records)
        """
        self.detail_logger.debug(
            f"Preparing journal upserts for {len(journals)} records"
        )

        normalized_names, unique_names, journal_upserts, total_input = (
            self._prepare_journal_batch_data(journals, source_id)
        )

        self.detail_logger.debug(
            f"Executing journal upserts: {len(journal_upserts)} records, "
            f"{len(unique_names)} unique journals"
        )
        self._upsert_journals_batch(cursor, journal_upserts)

        unique_journals = len(unique_names)
        self.detail_logger.debug(
            f"Journal upserts completed: total_input={total_input}, unique={unique_journals}"
        )
        return normalized_names, unique_journals, total_input

    def _remove_stale_journals(
        self,
        cursor: sqlite3.Cursor,
        source_id: int,
        source_name: str,
        current_names: set[str],
        previous_count: int,
    ) -> int:
        """Delete this source's journal rows that its latest fetch no longer has.

        Every sync is a full fetch of the source, so a row missing from it was
        removed from the upstream list; keeping it would keep its vote.

        Args:
            cursor: Database cursor inside the write transaction
            source_id: Database ID of the data source owning the rows
            source_name: Name of the data source (for logging)
            current_names: Normalized names delivered by the latest fetch
            previous_count: Number of this source's rows before the write

        Returns:
            Number of journal rows removed
        """
        if len(current_names) < previous_count * MIN_SHARE_FOR_STALE_REMOVAL:
            self.status_logger.warning(
                f"    DBWriter: {source_name} delivered {len(current_names)} "
                f"entries, less than half of the {previous_count} cached; "
                "keeping entries missing from this fetch"
            )
            return 0

        cursor.execute(
            "CREATE TEMP TABLE IF NOT EXISTS current_names (name TEXT PRIMARY KEY)"
        )
        cursor.execute("DELETE FROM current_names")
        cursor.executemany(
            "INSERT INTO current_names (name) VALUES (?) ON CONFLICT DO NOTHING",
            [(name,) for name in current_names],
        )
        stale_ids = (
            "SELECT id FROM journals WHERE source_id = ? "
            "AND normalized_name NOT IN (SELECT name FROM current_names)"
        )
        for table in _JOURNAL_CHILD_TABLES:
            cursor.execute(
                f"DELETE FROM {table} WHERE journal_id IN ({stale_ids})",  # nosec B608 - table names are constants
                (source_id,),
            )
        cursor.execute(f"DELETE FROM journals WHERE id IN ({stale_ids})", (source_id,))  # nosec B608 - constant query
        removed: int = cursor.rowcount
        cursor.execute("DELETE FROM current_names")

        if removed:
            self.status_logger.info(
                f"    DBWriter: {source_name} - removed {removed} entries no "
                "longer in the source"
            )
        return removed

    def _get_journal_ids(
        self, cursor: sqlite3.Cursor, normalized_names: list[str], source_id: int
    ) -> dict[str, int]:
        """Retrieve this source's journal IDs for the given normalized names.

        Args:
            cursor: Database cursor for executing queries
            normalized_names: List of normalized journal names to look up
            source_id: Database ID of the data source owning the rows

        Returns:
            Dictionary mapping normalized names to their database IDs
        """
        if not normalized_names:
            self.detail_logger.debug("No normalized names to retrieve journal IDs for")
            return {}

        self.detail_logger.debug(
            f"Retrieving journal IDs for {len(normalized_names)} normalized names"
        )
        # Dynamic query construction with parameterized placeholders
        # SAFETY: placeholders contains only "?" characters (SQLite parameter markers)
        # The actual normalized_names values are passed separately to cursor.execute()
        # and are safely bound by SQLite, preventing SQL injection.
        # This pattern is verified by test_sql_injection_protection_in_get_journal_ids
        placeholders = ",".join("?" * len(normalized_names))
        cursor.execute(
            f"SELECT id, normalized_name FROM journals WHERE source_id = ? AND normalized_name IN ({placeholders})",  # nosec B608
            [source_id, *normalized_names],
        )
        journal_ids = {row[1]: row[0] for row in cursor.fetchall()}
        self.detail_logger.debug(
            f"Retrieved {len(journal_ids)} journal IDs from database"
        )
        return journal_ids

    def _collect_urls_from_value(self, value: Any, url_set: set[str]) -> None:
        """Collect valid URLs from a value and add them to a set.

        Handles both single URL strings and lists of URLs. Validates that
        URLs are non-empty strings and strips whitespace before adding.

        Args:
            value: Single URL string or list of URL strings
            url_set: Set to add validated URLs to
        """
        if isinstance(value, list):
            for url in value:
                if url and isinstance(url, str) and url.strip():
                    url_set.add(url.strip())
        elif isinstance(value, str) and value.strip():
            url_set.add(value.strip())

    def _extract_urls_from_journal(self, journal: JournalDataDict) -> set[str]:
        """Extract and deduplicate URLs from journal data.

        Args:
            journal: Journal data dictionary with potential URLs

        Returns:
            Set of unique, non-empty URL strings
        """
        urls_to_insert: set[str] = set()

        if journal.get("urls"):
            self._collect_urls_from_value(journal["urls"], urls_to_insert)

        metadata = journal.get("metadata")
        if metadata:
            for field in ("urls", "website_url", "source_url"):
                if field in metadata and metadata[field]:
                    self._collect_urls_from_value(metadata[field], urls_to_insert)

        return urls_to_insert

    def _prepare_related_data(
        self,
        journals: list[JournalDataDict],
        existing_journals: dict[str, int],
        source_id: int,
        source_name: str,
        list_type: str,
    ) -> tuple[
        list[tuple[int, str, str, str, str]],
        list[tuple[int, int, str, float]],
        list[tuple[int, str]],
    ]:
        """Prepare batch data for related tables.

        Args:
            journals: List of journal data dictionaries
            existing_journals: Mapping of normalized names to journal IDs
            source_id: Database ID of the data source
            source_name: Name of the data source
            list_type: Type of list (e.g., "predatory", "legitimate")

        Returns:
            Tuple of (name_inserts, assessment_inserts, url_inserts)
        """
        self.detail_logger.debug(
            f"Preparing related data for {len(journals)} journals, "
            f"{len(existing_journals)} existing journal IDs"
        )
        name_inserts = []
        assessment_inserts = []
        url_inserts = []

        for journal in journals:
            normalized_name = journal.get("normalized_name")
            if not normalized_name or normalized_name not in existing_journals:
                continue

            journal_id = existing_journals[normalized_name]

            name_inserts.append(
                (
                    journal_id,
                    journal["journal_name"],
                    NameType.CANONICAL.value,
                    venue_key(journal["journal_name"]).key,
                    source_name,
                )
            )
            name_inserts.extend(
                (
                    journal_id,
                    abbreviation,
                    NameType.ABBREVIATION.value,
                    venue_key(abbreviation).key,
                    source_name,
                )
                for abbreviation in journal.get("abbreviations", [])
                if abbreviation != journal["journal_name"]
            )
            name_inserts.extend(
                (
                    journal_id,
                    alias,
                    NameType.ALIAS.value,
                    venue_key(alias).key,
                    source_name,
                )
                for alias in journal.get("aliases", [])
                if alias != journal["journal_name"]
            )
            assessment_inserts.append(
                (
                    journal_id,
                    source_id,
                    list_type,
                    journal.get("assessment_confidence", 1.0),
                )
            )
            url_inserts.extend(
                [(journal_id, url) for url in self._extract_urls_from_journal(journal)]
            )

        self.detail_logger.debug(
            f"Related data prepared: {len(name_inserts)} names, {len(assessment_inserts)} assessments, "
            f"{len(url_inserts)} URLs"
        )
        return name_inserts, assessment_inserts, url_inserts

    def _insert_journal_names(
        self, cursor: sqlite3.Cursor, name_inserts: list[tuple[int, str, str, str, str]]
    ) -> None:
        """Insert journal names into database.

        Args:
            cursor: Database cursor for executing queries
            name_inserts: List of journal name records to insert
        """
        if name_inserts:
            self.detail_logger.debug(f"Inserting {len(name_inserts)} journal names")
            cursor.executemany(
                """INSERT INTO journal_names
                   (journal_id, name, name_type, venue_key, source_name)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT DO NOTHING""",
                name_inserts,
            )

    def _insert_assessments(
        self,
        cursor: sqlite3.Cursor,
        assessment_inserts: list[tuple[int, int, str, float]],
    ) -> None:
        """Insert source assessments into database.

        Args:
            cursor: Database cursor for executing queries
            assessment_inserts: List of source assessment records to insert
        """
        if assessment_inserts:
            self.detail_logger.debug(
                f"Inserting {len(assessment_inserts)} source assessments"
            )
            cursor.executemany(
                """INSERT INTO source_assessments
                   (journal_id, source_id, assessment, confidence, last_confirmed_at)
                   VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                   ON CONFLICT(journal_id, source_id) DO UPDATE SET
                       assessment = excluded.assessment,
                       confidence = excluded.confidence,
                       first_listed_at = NULL,
                       last_confirmed_at = excluded.last_confirmed_at,
                       status = 'active'""",
                assessment_inserts,
            )

    def _insert_article_retractions(
        self,
        source_name: str,
        journals: list[JournalDataDict],
    ) -> None:
        """Insert article retractions for RetractionWatch.

        Args:
            source_name: Name of the data source
            journals: List of journal data dictionaries
        """
        if source_name != "retraction_watch":
            return

        # Extract article retractions from metadata (stored in first journal)
        article_retractions = []
        if journals:
            metadata: dict[str, Any] = journals[0].get("metadata", {})
            article_retractions = metadata.get("_article_retractions", [])

        if not article_retractions:
            return

        retraction_cache = RetractionCache()

        # Batch insert article retractions
        with retraction_cache.get_connection() as conn:
            cursor = conn.cursor()
            records = [
                (
                    article["doi"],
                    article["is_retracted"],
                    article["retraction_type"],
                    article["retraction_date"],
                    article["retraction_doi"],
                    article["retraction_reason"],
                    article["source"],
                    article["expires_at"],
                )
                for article in article_retractions
            ]

            cursor.executemany(
                """
                INSERT INTO article_retractions
                (doi, is_retracted, retraction_type, retraction_date, retraction_doi,
                 retraction_reason, source, checked_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?)
                ON CONFLICT(doi) DO UPDATE SET
                    is_retracted = excluded.is_retracted,
                    retraction_type = excluded.retraction_type,
                    retraction_date = excluded.retraction_date,
                    retraction_doi = excluded.retraction_doi,
                    retraction_reason = excluded.retraction_reason,
                    source = excluded.source,
                    checked_at = excluded.checked_at,
                    expires_at = excluded.expires_at
                """,
                records,
            )
            conn.commit()

        self.detail_logger.debug(
            f"Inserted {len(article_retractions)} article retraction records"
        )
        self.status_logger.info(
            f"    DBWriter: Inserted {len(article_retractions):,} article retraction records"
        )

    def _insert_retraction_statistics(
        self,
        source_name: str,
        journals: list[JournalDataDict],
        existing_journals: dict[str, int],
    ) -> None:
        """Insert retraction statistics for RetractionWatch journals.

        Args:
            source_name: Name of the data source
            journals: List of journal data dictionaries
            existing_journals: Mapping of normalized names to journal IDs
        """
        if source_name != "retraction_watch":
            return

        retraction_cache = RetractionCache()
        stats_count = 0

        for journal in journals:
            normalized_name = journal.get("normalized_name")
            if not normalized_name or normalized_name not in existing_journals:
                continue

            journal_id = existing_journals[normalized_name]
            metadata: dict[str, Any] = journal.get("metadata", {})

            if metadata:
                retraction_cache.upsert_retraction_statistics(
                    journal_id=journal_id,
                    total_retractions=metadata.get("total_retractions", 0),
                    recent_retractions=metadata.get("recent_retractions", 0),
                    very_recent_retractions=metadata.get("very_recent_retractions", 0),
                    retraction_types=metadata.get("retraction_types"),
                    top_reasons=metadata.get("top_reasons"),
                    publishers=metadata.get("publishers"),
                    first_retraction_date=metadata.get("first_retraction_date"),
                    last_retraction_date=metadata.get("last_retraction_date"),
                )
                stats_count += 1

        if stats_count > 0:
            self.detail_logger.debug(
                f"Inserted {stats_count} retraction statistics records"
            )

    def _handle_retraction_operations_post_transaction(
        self,
        source_name: str,
        journals: list[JournalDataDict],
        existing_journals: dict[str, int],
    ) -> None:
        """Handle retraction cache operations outside the main database transaction.

        This method is called after the main database transaction completes to avoid
        deadlock conflicts between the main database and retraction cache database.

        Args:
            source_name: Name of the data source
            journals: List of journal data dictionaries
            existing_journals: Mapping of normalized names to journal IDs
        """
        if source_name != "retraction_watch":
            return

        try:
            # Insert article retractions (moved from within transaction)
            self._insert_article_retractions(source_name, journals)

            # Insert retraction statistics (moved from within transaction)
            self._insert_retraction_statistics(source_name, journals, existing_journals)

        except Exception as e:
            # Log error but don't fail the entire operation since main data is already committed
            self.status_logger.error(f"Error handling retraction cache operations: {e}")
            self.detail_logger.exception(
                f"Failed to process retraction cache operations for {source_name}"
            )

    def _insert_urls(
        self, cursor: sqlite3.Cursor, url_inserts: list[tuple[int, str]]
    ) -> None:
        """Insert journal URLs into database.

        Args:
            cursor: Database cursor for executing queries
            url_inserts: List of journal URL records to insert
        """
        if url_inserts:
            self.detail_logger.debug(f"Inserting {len(url_inserts)} journal URLs")
            cursor.executemany(
                """INSERT INTO journal_urls
                   (journal_id, url, last_seen_at)
                   VALUES (?, ?, CURRENT_TIMESTAMP)
                   ON CONFLICT(journal_id, url) DO UPDATE SET
                       url_type = 'website',
                       is_active = 1,
                       first_seen_at = CURRENT_TIMESTAMP,
                       last_seen_at = excluded.last_seen_at""",
                url_inserts,
            )

    def _execute_batch_inserts(
        self,
        cursor: sqlite3.Cursor,
        name_inserts: list[tuple[int, str, str, str, str]],
        assessment_inserts: list[tuple[int, int, str, float]],
        url_inserts: list[tuple[int, str]],
    ) -> None:
        """Execute all batch insert operations.

        Args:
            cursor: Database cursor for executing queries
            name_inserts: List of journal name records to insert
            assessment_inserts: List of source assessment records to insert
            url_inserts: List of journal URL records to insert
        """
        self.detail_logger.debug("Executing batch inserts for related tables")
        self._insert_journal_names(cursor, name_inserts)
        self._insert_assessments(cursor, assessment_inserts)
        self._insert_urls(cursor, url_inserts)
        self.detail_logger.debug("Batch inserts completed")

    def _execute_transaction(
        self,
        cursor: sqlite3.Cursor,
        conn: sqlite3.Connection,
        journals: list[JournalDataDict],
        source_id: int,
        source_name: str,
        list_type: str,
    ) -> tuple[int, int, dict[str, int]]:
        """Execute database transaction for journal batch write.

        Args:
            cursor: Database cursor for executing queries
            conn: Database connection for transaction control
            journals: List of journal data dictionaries to write
            source_id: Database ID of the data source
            source_name: Name of the data source
            list_type: Type of list (e.g., "predatory", "legitimate")

        Returns:
            Tuple of (unique_journals, total_input_records)
        """
        cursor.execute(
            "SELECT COUNT(*) FROM journals WHERE source_id = ?", (source_id,)
        )
        row = cursor.fetchone()
        previous_count = int(row[0]) if row else 0

        normalized_names, unique_journals, total_input_records = (
            self._prepare_and_upsert_journals(cursor, journals, source_id)
        )

        self._remove_stale_journals(
            cursor, source_id, source_name, set(normalized_names), previous_count
        )

        existing_journals = self._get_journal_ids(cursor, normalized_names, source_id)

        name_inserts, assessment_inserts, url_inserts = self._prepare_related_data(
            journals, existing_journals, source_id, source_name, list_type
        )

        self._execute_batch_inserts(
            cursor, name_inserts, assessment_inserts, url_inserts
        )

        # Note: Retraction cache operations moved outside transaction to avoid deadlocks
        # See _handle_retraction_operations_post_transaction method

        return unique_journals, total_input_records, existing_journals

    @contextmanager
    def _database_transaction(
        self, conn: sqlite3.Connection
    ) -> Iterator[sqlite3.Connection]:
        """Context manager for database transaction with automatic commit/rollback.

        Args:
            conn: SQLite database connection

        Yields:
            The database connection with an active transaction

        Raises:
            sqlite3.Error: Database operation errors
            KeyError: Missing required keys in data
            ValueError: Invalid data values
            TypeError: Incorrect data types
        """
        self.detail_logger.debug("Beginning database transaction")
        conn.execute("BEGIN TRANSACTION")

        try:
            yield conn
            self.detail_logger.debug("Committing database transaction")
            conn.execute("COMMIT")
            self.detail_logger.debug("Transaction committed successfully")
        except (sqlite3.Error, KeyError, ValueError, TypeError) as e:
            self.detail_logger.debug("Rolling back database transaction due to error")
            conn.execute("ROLLBACK")
            self.status_logger.error(f"Transaction error: {e}")
            self.detail_logger.exception("Detailed transaction error")
            raise

    def _batch_write_journals(
        self, source_name: str, list_type: str, journals: list[JournalDataDict]
    ) -> dict[str, int]:
        """Optimized batch writing of journals to database using SQLite performance tuning.

        Args:
            source_name: Name of the data source
            list_type: Type of list (e.g., "predatory", "legitimate")
            journals: List of journal data dictionaries to write

        Returns:
            Dictionary with keys: total_records, unique_journals, duplicates

        Raises:
            sqlite3.Error: Database operation errors
            KeyError: Missing required keys in journal data
            ValueError: Invalid data values
            TypeError: Incorrect data types
        """
        self.detail_logger.debug(
            f"Starting batch write: source={source_name}, list_type={list_type}, "
            f"journal_count={len(journals)}"
        )
        data_source_manager = DataSourceManager()

        with get_configured_connection(data_source_manager.db_path) as conn:
            self._setup_db_connection(conn)
            cursor = conn.cursor()

            source_id = self._ensure_source_registered(
                data_source_manager, source_name, list_type
            )

            with self._database_transaction(conn):
                unique_journals, total_input_records, existing_journals = (
                    self._execute_transaction(
                        cursor, conn, journals, source_id, source_name, list_type
                    )
                )

            # Handle retraction cache operations OUTSIDE the main transaction to avoid deadlocks
            self._handle_retraction_operations_post_transaction(
                source_name, journals, existing_journals
            )

            return {
                "total_records": total_input_records,
                "unique_journals": unique_journals,
                "duplicates": total_input_records - unique_journals,
            }
