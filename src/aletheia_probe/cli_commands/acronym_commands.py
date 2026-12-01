# SPDX-License-Identifier: MIT
"""Acronym dataset management commands."""

import json
from pathlib import Path
from typing import Any

import aiohttp
import click

from ..cache.acronym_cache import validate_dataset
from ..constants import DEFAULT_ACRONYM_DATASET_REPO
from ..logging_config import get_status_logger
from .context import CoreCommandContext


def _import(acronym_cache: Any, data: Any, dataset: str, merge: bool) -> None:
    """Validate and import a dataset, optionally replacing the stored one."""
    status_logger = get_status_logger()
    entries = validate_dataset(data)
    status_logger.info(f"Loaded {len(entries):,} acronyms from {dataset}")
    if not merge:
        click.confirm(
            "This will clear existing data before importing. Continue?", abort=True
        )
        acronym_cache.clear_acronym_database()
    count = acronym_cache.import_dataset(data, dataset=dataset)
    status_logger.info(f"Successfully imported {count:,} acronym venues")


def register_acronym_commands(main: click.Group, context: CoreCommandContext) -> None:
    """Register acronym command group."""

    @main.group(name="acronym")
    def acronym() -> None:
        """Manage the venue acronym database (journals, conferences, etc.)."""
        pass

    @acronym.command(name="status")
    @context.handle_cli_errors
    def acronym_status() -> None:
        """Show venue acronym database status (counts by entity type)."""
        status_logger = get_status_logger()

        acronym_cache = context.create_acronym_cache()
        stats = acronym_cache.get_full_stats()

        status_logger.info("Venue Acronym Database Status")
        status_logger.info("=" * 44)

        if stats["total_acronyms"] == 0:
            status_logger.info(
                "Database is empty — run 'acronym import' or 'acronym sync' to load data"
            )
            return

        status_logger.info(f"Acronyms  : {stats['total_acronyms']:>8,}")
        status_logger.info(f"Venues    : {stats['total_venues']:>8,}")
        status_logger.info(f"Ambiguous : {stats['ambiguous_acronyms']:>8,}")
        status_logger.info(f"Name keys : {stats['total_keys']:>8,}")
        status_logger.info(f"ISSNs     : {stats['total_issns']:>8,}")
        if stats["datasets"]:
            status_logger.info(f"Datasets  : {', '.join(stats['datasets'])}")

        if stats["by_entity_type"]:
            status_logger.info("")
            status_logger.info(f"{'Venue type':<16}  {'Acronyms':>9}  {'Venues':>9}")
            status_logger.info("-" * 38)
            for row in stats["by_entity_type"]:
                status_logger.info(
                    f"{row['entity_type']:<16}  {row['acronyms']:>9,}"
                    f"  {row['venues']:>9,}"
                )

    @acronym.command(name="import")
    @click.argument("input_file", type=click.Path(exists=True))
    @click.option(
        "--merge/--no-merge",
        default=True,
        help="Merge with existing data (default) or replace",
    )
    @click.option(
        "--source",
        default=None,
        help="Dataset label stored with each venue (default: the file name)",
    )
    @context.handle_cli_errors
    def import_acronyms(input_file: str, merge: bool, source: str | None) -> None:
        """Import an acronym dataset built with ap-acronym."""
        status_logger = get_status_logger()
        acronym_cache = context.create_acronym_cache()

        try:
            with open(input_file, encoding="utf-8") as f:
                data = json.load(f)
            _import(acronym_cache, data, source or Path(input_file).name, merge)

        except Exception as e:
            status_logger.error(f"Failed to import dataset: {e}")
            raise click.ClickException(str(e)) from e

    @acronym.command(name="sync")
    @click.option(
        "--repo",
        default=DEFAULT_ACRONYM_DATASET_REPO,
        show_default=True,
        help="GitHub repository (owner/name) whose latest release holds the dataset",
    )
    @click.option(
        "--merge/--no-merge",
        default=True,
        help="Merge with existing data (default) or replace",
    )
    @click.option(
        "--source",
        default=None,
        help="Dataset label stored with each venue (default: the asset name)",
    )
    @context.handle_cli_errors
    def sync_acronyms(repo: str, merge: bool, source: str | None) -> None:
        """Download the acronym dataset of a GitHub release and import it."""
        status_logger = get_status_logger()
        acronym_cache = context.create_acronym_cache()

        try:
            dataset_url, asset_name = context.get_latest_acronym_dataset_url(repo)
            status_logger.info(f"Downloading dataset from {dataset_url}")

            payload_data: dict[str, Any] | list[Any] = context.run_async(
                context.fetch_https_json(
                    dataset_url,
                    context.github_http_timeout_seconds,
                    context.github_allowed_hosts,
                )
            )

            _import(acronym_cache, payload_data, source or asset_name, merge)

        except aiohttp.ClientError as e:
            status_logger.error(f"Failed to download dataset: {e}")
            raise click.ClickException(str(e)) from e
        except Exception as e:
            status_logger.error(f"Failed to sync acronym dataset: {e}")
            raise click.ClickException(str(e)) from e

    @acronym.command()
    @click.option("--confirm", is_flag=True, help="Skip confirmation prompt")
    @context.handle_cli_errors
    def clear(confirm: bool) -> None:
        """Clear all entries from the acronym database."""
        status_logger = get_status_logger()

        if not confirm:
            click.confirm("This will delete all acronym venues. Continue?", abort=True)

        acronym_cache = context.create_acronym_cache()
        count = acronym_cache.clear_acronym_database()

        if count == 0:
            status_logger.info("Acronym database is already empty.")
        else:
            status_logger.info(f"Cleared {count:,} acronym venue(s).")


__all__ = ["register_acronym_commands"]
