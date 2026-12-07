# SPDX-License-Identifier: MIT
"""OpenAlex caching for publication statistics."""

import json
from datetime import datetime, timedelta
from typing import Any

from ..logging_config import get_detail_logger, get_status_logger
from .base import CacheBase


# Maximum TTL in hours (365 days)
MAX_TTL_HOURS = 8760

detail_logger = get_detail_logger()
status_logger = get_status_logger()


class OpenAlexCache(CacheBase):
    """Manages caching of OpenAlex publication statistics with structured schema."""

    def set_openalex_data(
        self,
        issn: str | None,
        journal_name: str | None,
        openalex_data: dict[str, Any],
        ttl_hours: int = 720,  # 30 days default
    ) -> None:
        """Store OpenAlex publication data in cache.

        Args:
            issn: ISSN for lookup (optional)
            journal_name: Normalized journal name for lookup (optional)
            openalex_data: Dictionary with OpenAlex publication statistics
            ttl_hours: Time-to-live in hours (default: 720 = 30 days)

        Raises:
            ValueError: If both issn and journal_name are None, or TTL is invalid
        """
        # Validate inputs
        if not issn and not journal_name:
            raise ValueError("Either issn or journal_name must be provided")

        if ttl_hours <= 0:
            raise ValueError("TTL must be positive")
        if ttl_hours > MAX_TTL_HOURS:
            raise ValueError(f"TTL exceeds maximum allowed ({MAX_TTL_HOURS} hours)")

        expires_at = datetime.now() + timedelta(hours=ttl_hours)

        # Extract structured fields from openalex_data
        openalex_id = openalex_data.get("openalex_id")
        openalex_url = openalex_data.get("openalex_url")
        display_name = openalex_data.get("display_name")
        source_type = openalex_data.get("source_type")
        issn_l = openalex_data.get("issn_l")
        issns = json.dumps(openalex_data.get("issns", []))
        total_publications = openalex_data.get("total_publications", 0)
        recent_publications = openalex_data.get("recent_publications", 0)
        recent_publications_by_year = json.dumps(
            openalex_data.get("recent_publications_by_year", {})
        )
        publisher = openalex_data.get("publisher")
        first_publication_year = openalex_data.get("first_publication_year")
        last_publication_year = openalex_data.get("last_publication_year")
        cited_by_count = openalex_data.get("cited_by_count", 0)
        is_in_doaj = openalex_data.get("is_in_doaj", False)
        fetched_at_str = openalex_data.get("fetched_at")

        # Parse fetched_at timestamp
        if fetched_at_str:
            try:
                fetched_at = datetime.fromisoformat(fetched_at_str)
                detail_logger.debug(
                    f"Successfully parsed fetched_at timestamp: {fetched_at_str}"
                )
            except (ValueError, TypeError) as e:
                # Log the parsing failure with details for debugging
                detail_logger.warning(
                    f"Failed to parse fetched_at timestamp '{fetched_at_str}': {type(e).__name__}: {e}. "
                    f"Using current timestamp as fallback."
                )
                status_logger.warning(
                    f"Invalid timestamp format in OpenAlex data. "
                    f"Check data integrity for ISSN={issn}, journal={journal_name}"
                )
                fetched_at = datetime.now()
        else:
            fetched_at = datetime.now()
            detail_logger.debug(
                "No fetched_at timestamp provided, using current timestamp"
            )

        detail_logger.debug(
            f"Storing OpenAlex cache entry: issn={issn}, journal_name={journal_name}"
        )

        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO openalex_cache (
                    issn, normalized_journal_name,
                    openalex_id, openalex_url, display_name, source_type,
                    issn_l, issns,
                    total_publications, recent_publications, recent_publications_by_year,
                    publisher, first_publication_year, last_publication_year,
                    cited_by_count, is_in_doaj,
                    fetched_at, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(issn, normalized_journal_name) DO UPDATE SET
                    openalex_id = excluded.openalex_id,
                    openalex_url = excluded.openalex_url,
                    display_name = excluded.display_name,
                    source_type = excluded.source_type,
                    issn_l = excluded.issn_l,
                    issns = excluded.issns,
                    total_publications = excluded.total_publications,
                    recent_publications = excluded.recent_publications,
                    recent_publications_by_year = excluded.recent_publications_by_year,
                    publisher = excluded.publisher,
                    first_publication_year = excluded.first_publication_year,
                    last_publication_year = excluded.last_publication_year,
                    cited_by_count = excluded.cited_by_count,
                    is_in_doaj = excluded.is_in_doaj,
                    fetched_at = excluded.fetched_at,
                    expires_at = excluded.expires_at,
                    created_at = CURRENT_TIMESTAMP
                """,
                (
                    issn,
                    journal_name,
                    openalex_id,
                    openalex_url,
                    display_name,
                    source_type,
                    issn_l,
                    issns,
                    total_publications,
                    recent_publications,
                    recent_publications_by_year,
                    publisher,
                    first_publication_year,
                    last_publication_year,
                    cited_by_count,
                    is_in_doaj,
                    fetched_at.isoformat(),
                    expires_at.isoformat(),
                ),
            )
            conn.commit()
            detail_logger.debug(
                f"Successfully stored OpenAlex cache entry for issn={issn}, journal_name={journal_name}"
            )

    def get_openalex_data(
        self, issn: str | None = None, journal_name: str | None = None
    ) -> dict[str, Any] | None:
        """Get cached OpenAlex data by ISSN or journal name.

        Args:
            issn: ISSN to search for
            journal_name: Normalized journal name to search for

        Returns:
            Dictionary with OpenAlex publication statistics or None if not found/expired

        Raises:
            ValueError: If both issn and journal_name are None
        """
        if not issn and not journal_name:
            raise ValueError("Either issn or journal_name must be provided")

        detail_logger.debug(
            f"Looking up OpenAlex cache entry for issn={issn}, journal_name={journal_name}"
        )

        with self.get_connection_with_row_factory() as conn:
            # Build query based on available parameters
            params: tuple[str, ...] | tuple[str | None, ...]
            if issn and journal_name:
                query = """
                    SELECT * FROM openalex_cache
                    WHERE (issn = ? OR normalized_journal_name = ?)
                    AND expires_at > ?
                    ORDER BY created_at DESC
                    LIMIT 1
                """
                params = (issn, journal_name, datetime.now().isoformat())
            elif issn:
                query = """
                    SELECT * FROM openalex_cache
                    WHERE issn = ? AND expires_at > ?
                    ORDER BY created_at DESC
                    LIMIT 1
                """
                params = (issn, datetime.now().isoformat())
            else:  # journal_name only
                query = """
                    SELECT * FROM openalex_cache
                    WHERE normalized_journal_name = ? AND expires_at > ?
                    ORDER BY created_at DESC
                    LIMIT 1
                """
                params = (journal_name, datetime.now().isoformat())

            cursor = conn.execute(query, params)
            row = cursor.fetchone()

            if not row:
                detail_logger.debug(
                    f"Cache miss for issn={issn}, journal_name={journal_name}"
                )
                return None

            detail_logger.debug(
                f"Cache hit for issn={issn}, journal_name={journal_name}"
            )

            # Reconstruct the openalex_data dictionary
            # Convert year keys from strings to integers (JSON serialization converts int keys to strings)
            recent_pubs_by_year = {}
            if row["recent_publications_by_year"]:
                year_data = json.loads(row["recent_publications_by_year"])
                recent_pubs_by_year = {
                    int(year): count for year, count in year_data.items()
                }

            return {
                "openalex_id": row["openalex_id"],
                "openalex_url": row["openalex_url"],
                "display_name": row["display_name"],
                "source_type": row["source_type"],
                "issn_l": row["issn_l"],
                "issns": json.loads(row["issns"]) if row["issns"] else [],
                "total_publications": row["total_publications"],
                "recent_publications": row["recent_publications"],
                "recent_publications_by_year": recent_pubs_by_year,
                "publisher": row["publisher"],
                "first_publication_year": row["first_publication_year"],
                "last_publication_year": row["last_publication_year"],
                "cited_by_count": row["cited_by_count"],
                "is_in_doaj": bool(row["is_in_doaj"]),
                "fetched_at": row["fetched_at"],
            }

    def cleanup_expired_entries(self) -> int:
        """Remove expired cache entries.

        Returns:
            Number of entries removed
        """
        detail_logger.debug("Starting cleanup of expired OpenAlex cache entries")

        with self.get_connection() as conn:
            cursor = conn.execute(
                "DELETE FROM openalex_cache WHERE expires_at <= ?",
                (datetime.now().isoformat(),),
            )
            removed_count: int = cursor.rowcount
            conn.commit()

            detail_logger.debug(
                f"Cleanup completed: removed {removed_count} expired OpenAlex entries"
            )

            return removed_count

    def clear_openalex_cache(self) -> int:
        """Clear all OpenAlex cache entries.

        Returns:
            Number of entries removed
        """
        detail_logger.debug("Starting to clear all OpenAlex cache entries")

        with self.get_connection() as conn:
            cursor = conn.execute("DELETE FROM openalex_cache")
            conn.commit()
            removed_count: int = cursor.rowcount
            detail_logger.debug(
                f"OpenAlex cache cleared: {removed_count} entries removed"
            )
            return removed_count

    def get_openalex_cache_count(self) -> int:
        """Get count of OpenAlex cache entries."""
        with self.get_connection() as conn:
            cursor = conn.execute("SELECT COUNT(*) FROM openalex_cache")
            row = cursor.fetchone()
            return int(row[0]) if row else 0
