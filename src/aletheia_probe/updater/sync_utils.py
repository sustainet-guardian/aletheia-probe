# SPDX-License-Identifier: MIT
"""Standalone utility functions for data source synchronization."""

import asyncio
import sqlite3
from datetime import datetime
from typing import Any, cast

from ..cache import DataSourceManager
from ..cache_sync.db_writer import AsyncDBWriter
from ..data_models import JournalDataDict
from ..enums import UpdateStatus, UpdateType
from ..logging_config import describe_exception, get_detail_logger, get_status_logger
from .core import DataSource


def _fetch_on_own_loop(source: DataSource) -> list[dict[str, Any]]:
    """Run ``source.fetch_data()`` on an event loop of its own.

    Called in a worker thread. Sources parse their download synchronously
    inside ``fetch_data``; on the event loop of the sync this stopped the
    downloads of all other sources until they ran into their timeouts (#1240).
    On a loop of its own, a source blocks only itself.

    Args:
        source: The data source to fetch.

    Returns:
        The records returned by ``fetch_data``.
    """
    return asyncio.run(source.fetch_data())


def _log_update_started(source_name: str, list_type: str) -> None:
    """Register the source and log the start of its update (blocking)."""
    data_source_manager = DataSourceManager()
    data_source_manager.register_data_source(
        name=source_name, display_name=source_name, source_type=list_type
    )
    data_source_manager.log_update(
        source_name, UpdateType.FULL.value, UpdateStatus.IN_PROGRESS.value
    )


def _log_update_failed(source_name: str, error_message: str) -> None:
    """Log a failed update of the source (blocking)."""
    DataSourceManager().log_update(
        source_name,
        UpdateType.FULL.value,
        UpdateStatus.FAILED.value,
        error_message=error_message,
    )


async def update_source_data(
    source: DataSource,
    db_writer: AsyncDBWriter,
    force: bool = False,
) -> dict[str, Any]:
    """Update database from a data source.

    Standalone utility function for syncing data from any DataSource
    to the cache database via AsyncDBWriter. Every write goes through the
    writer, which is the only writer of a sync (#1302), and the result is
    reported after the records are written (#1303).

    Args:
        source: DataSource instance to fetch data from
        db_writer: AsyncDBWriter that writes to the cache
        force: Force update even if source.should_update() returns False

    Returns:
        Dictionary with operation result:
        - status: "success", "skipped", or "failed"
        - records_updated: Number of records written (on success)
        - processing_time: Time taken in seconds (on success)
        - error: Error message (on failure)
        - reason: Skip reason (when skipped)
    """
    source_name = source.get_name()
    status_logger = get_status_logger()
    detail_logger = get_detail_logger()
    detail_logger.info(f"Updating source: {source_name}")

    if not force and not source.should_update():
        # Allow source to provide a specific reason for skipping
        reason = getattr(source, "skip_reason", "no_update_needed")
        detail_logger.info(f"Source {source_name} does not need updating: {reason}")
        return {"status": "skipped", "reason": reason}

    start_time = datetime.now()
    list_type = source.get_list_type()

    # Not awaited here: the download need not wait for the writes queued
    # before; the queue keeps the order, so the entry precedes the result.
    started = await db_writer.queue_call(
        _log_update_started, source_name, list_type.value
    )
    try:
        status_logger.info(f"    {source_name}: Downloading...")
        try:
            journals = await asyncio.to_thread(_fetch_on_own_loop, source)
        except (ValueError, OSError, KeyError) as e:
            detail_logger.error(
                f"Failed to update source {source_name}: {describe_exception(e)}"
            )
            status_logger.error(f"    {source_name}: Error - {describe_exception(e)}")
            await db_writer.run(_log_update_failed, source_name, str(e))
            return {"status": "failed", "error": str(e)}

        if not journals:
            detail_logger.warning(f"No data received from source {source_name}")
            status_logger.warning(f"    {source_name}: No data received")
            await db_writer.run(_log_update_failed, source_name, "No data received")
            return {"status": "failed", "error": "No data received"}

        # Data sources return dicts that conform to JournalDataDict
        try:
            write_result = await db_writer.write(
                source_name, list_type, cast(list[JournalDataDict], journals)
            )
        except (sqlite3.Error, KeyError, ValueError, TypeError) as e:
            # The writer has logged the failed update.
            status_logger.error(
                f"    {source_name}: Database write error - {describe_exception(e)}"
            )
            return {"status": "failed", "error": str(e)}

        records_updated = write_result["total_records"]
        detail_logger.info(
            f"Successfully updated {source_name}: {records_updated} records"
        )
        return {
            "status": "success",
            "records_updated": records_updated,
            "processing_time": (datetime.now() - start_time).total_seconds(),
        }
    finally:
        start_error = (
            started.exception() if started.done() and not started.cancelled() else None
        )
        if start_error is not None:
            detail_logger.warning(
                f"Could not log the start of the update of {source_name}: "
                f"{describe_exception(start_error)}"
            )
