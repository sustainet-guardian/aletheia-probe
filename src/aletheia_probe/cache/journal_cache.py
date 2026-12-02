# SPDX-License-Identifier: MIT
"""Journal data caching for the cache system."""

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from ..enums import AssessmentType, NameType
from ..logging_config import get_detail_logger, get_status_logger
from ..normalizer import venue_key
from ..validation import normalize_issn
from .base import CacheBase


detail_logger = get_detail_logger()
status_logger = get_status_logger()

# Data source owning identifier rows resolved at query time via OpenAlex.
OPENALEX_IDENTIFIER_SOURCE = "identifier_enrichment_openalex"


def _format_identifier_claims(claims: dict[str, list[str]]) -> str:
    """Format identifier claims as 'value (source, source); value (source)'."""
    if not claims:
        return "none"
    return "; ".join(
        f"{value} ({', '.join(sources)})" for value, sources in sorted(claims.items())
    )


@dataclass
class IdentifierClaims:
    """ISSN/eISSN claims made by the data sources for one normalized name.

    Attributes:
        normalized_name: The normalized venue name the claims belong to
        issns: Mapping of claimed ISSN to the sources claiming it
        eissns: Mapping of claimed eISSN to the sources claiming it
        source_count: Number of source rows carrying any identifier
    """

    normalized_name: str
    issns: dict[str, list[str]] = field(default_factory=dict)
    eissns: dict[str, list[str]] = field(default_factory=dict)
    source_count: int = 0

    @property
    def is_conflicting(self) -> bool:
        """True if the sources claim more than one distinct ISSN or eISSN."""
        return len(self.issns) > 1 or len(self.eissns) > 1

    def describe(self) -> str:
        """Human-readable summary of all claims and their sources."""
        return (
            f"ISSN: {_format_identifier_claims(self.issns)}; "
            f"eISSN: {_format_identifier_claims(self.eissns)}"
        )

    def to_identifiers(self) -> dict[str, str] | None:
        """Return the agreed identifiers, or None if absent or conflicting."""
        if self.is_conflicting:
            return None
        identifiers: dict[str, str] = {}
        if self.issns:
            identifiers["issn"] = next(iter(self.issns))
        if self.eissns:
            identifiers["eissn"] = next(iter(self.eissns))
        return identifiers or None


class JournalCache(CacheBase):
    """Manages journal data caching and queries."""

    def _batch_fetch_urls(
        self, conn: sqlite3.Connection, journal_ids: list[int]
    ) -> dict[int, list[str]]:
        """Batch fetch URLs for multiple journals.

        Args:
            conn: Database connection
            journal_ids: List of journal IDs

        Returns:
            Dictionary mapping journal_id to list of URLs
        """
        if not journal_ids:
            return {}

        placeholders = ",".join("?" * len(journal_ids))
        url_cursor = conn.execute(
            f"""
            SELECT journal_id, url FROM journal_urls
            WHERE journal_id IN ({placeholders}) AND is_active = TRUE
            ORDER BY journal_id, first_seen_at
        """,  # nosec B608
            journal_ids,
        )

        urls_by_journal: dict[int, list[str]] = {}
        for journal_id, url in url_cursor.fetchall():
            urls_by_journal.setdefault(journal_id, []).append(url)

        return urls_by_journal

    def search_journals_by_name(
        self,
        name: str,
        source_name: str,
        assessment: str,
    ) -> list[dict[str, Any]]:
        """Search for journals by exact normalized name match.

        Uses SQL WHERE clause for efficient lookup with indexed columns.

        Args:
            name: Journal name to search (will be normalized to lowercase)
            source_name: Data source name to filter by
            assessment: Assessment type to filter by

        Returns:
            List of matching journal records
        """
        name_lower = name.lower().strip()
        detail_logger.debug(
            f"Searching journals by name: '{name}' (normalized: '{name_lower}'), "
            f"source: {source_name}, assessment: {assessment}"
        )
        results = self._search_journals_where(
            "(LOWER(j.normalized_name) = ? OR LOWER(j.display_name) = ?)",
            (name_lower, name_lower),
            source_name,
            assessment,
        )
        detail_logger.debug(
            f"Search by name returned {len(results)} result(s) for '{name}'"
        )
        return results

    def search_journals_by_venue_key(
        self,
        key: str,
        source_name: str,
        assessment: str,
    ) -> list[dict[str, Any]]:
        """Search for journals whose venue key, or that of one of their
        names (e.g. an abbreviated title), equals ``key``.

        Args:
            key: Lookup key as returned by ``normalizer.venue_key``
            source_name: Data source name to filter by
            assessment: Assessment type to filter by

        Returns:
            List of matching journal records (empty for an empty key)
        """
        if not key:
            return []
        results = self._search_journals_where(
            "(j.venue_key = ? OR j.id IN "
            "(SELECT journal_id FROM journal_names WHERE venue_key = ?))",
            (key, key),
            source_name,
            assessment,
        )
        detail_logger.debug(
            f"Search by venue key returned {len(results)} result(s) for '{key}'"
        )
        return results

    def has_venue_key(self, key: str) -> bool:
        """True if a journal of any source has ``key`` as the venue key of
        its name or of one of its other names."""
        if not key:
            return False
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM journals WHERE venue_key = ? "
                "UNION ALL SELECT 1 FROM journal_names WHERE venue_key = ? LIMIT 1",
                (key, key),
            ).fetchone()
        return row is not None

    def venues_with_acronym(
        self, acronym: str, assessment: str
    ) -> list[dict[str, str]]:
        """Venues of any source with this assessment whose name carries `acronym`.

        The acronym is the one ``normalizer.venue_key`` separated from the
        venue name at sync time ("... Sciences (AAAS)", "CCS '23: ...").

        Args:
            acronym: Acronym to look for (case-insensitive)
            assessment: Assessment type of the listing (e.g. "predatory")

        Returns:
            One dict per listing with ``source``, ``name`` and ``venue_key``
        """
        acronym = acronym.strip()
        if not acronym:
            return []
        with self.get_connection_with_row_factory() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT ds.name AS source, j.display_name AS name,
                       COALESCE(j.venue_key, '') AS venue_key
                FROM journals j
                JOIN source_assessments sa ON j.id = sa.journal_id
                JOIN data_sources ds ON sa.source_id = ds.id
                WHERE j.venue_acronym = ? COLLATE NOCASE AND sa.assessment = ?
                ORDER BY ds.name, j.display_name
                """,
                (acronym, assessment),
            ).fetchall()
        return [dict(row) for row in rows]

    def _search_journals_where(
        self,
        condition: str,
        params: tuple[str, ...],
        source_name: str,
        assessment: str,
    ) -> list[dict[str, Any]]:
        """Return the journals of one source and assessment matching ``condition``."""
        with self.get_connection_with_row_factory() as conn:
            # condition is one of the fixed SQL fragments above, never user input
            query = f"""
                SELECT DISTINCT j.*,
                       sa.assessment as list_type,
                       sa.confidence as assessment_confidence,
                       GROUP_CONCAT(DISTINCT jn.name) as all_names,
                       GROUP_CONCAT(DISTINCT jn.venue_key) as name_keys
                FROM journals j
                JOIN source_assessments sa ON j.id = sa.journal_id
                JOIN data_sources ds ON sa.source_id = ds.id
                LEFT JOIN journal_names jn ON j.id = jn.journal_id
                WHERE ds.name = ?
                  AND sa.assessment = ?
                  AND {condition}
                GROUP BY j.id
            """  # nosec B608

            cursor = conn.execute(query, (source_name, assessment, *params))
            rows = cursor.fetchall()

            journal_ids = [dict(row)["id"] for row in rows] if rows else []
            urls_by_journal = self._batch_fetch_urls(conn, journal_ids)

            results = []
            for row in rows:
                journal_dict = dict(row)
                journal_id = journal_dict["id"]
                journal_dict["urls"] = urls_by_journal.get(journal_id, [])
                journal_dict["journal_name"] = journal_dict["display_name"]
                results.append(journal_dict)
            return results

    def _build_search_query(
        self,
        normalized_name: str | None,
        journal_name: str | None,
        issn: str | None,
        source_name: str | None,
        assessment: str | None,
    ) -> tuple[str, list[Any]]:
        """Build dynamic search query with filters.

        Args:
            normalized_name: Normalized journal name to search
            journal_name: Display journal name to search
            issn: ISSN to search
            source_name: Data source name to filter by
            assessment: Assessment type to filter by

        Returns:
            Tuple of (query string, query parameters)
        """
        query_parts = [
            """
            SELECT DISTINCT j.*,
                   GROUP_CONCAT(sa.assessment || ':' || ds.name) as source_assessments,
                   GROUP_CONCAT(DISTINCT jn.name) as all_names
            FROM journals j
            LEFT JOIN source_assessments sa ON j.id = sa.journal_id
            LEFT JOIN data_sources ds ON sa.source_id = ds.id
            LEFT JOIN journal_names jn ON j.id = jn.journal_id
            WHERE 1=1
        """
        ]
        params: list[Any] = []

        if normalized_name:
            query_parts.append("AND j.normalized_name LIKE ?")
            params.append(f"%{normalized_name}%")

        if journal_name:
            query_parts.append(
                "AND j.id IN (SELECT journal_id FROM journal_names WHERE name LIKE ?)"
            )
            params.append(f"%{journal_name}%")

        if issn:
            query_parts.append("AND (j.issn = ? OR j.eissn = ?)")
            params.extend([issn, issn])

        if source_name:
            query_parts.append(
                "AND sa.source_id = (SELECT id FROM data_sources WHERE name = ?)"
            )
            params.append(source_name)

        if assessment:
            query_parts.append("AND sa.assessment = ?")
            params.append(assessment)

        query_parts.append("GROUP BY j.id")
        return " ".join(query_parts), params

    def _enrich_search_result(
        self,
        journal_dict: dict[str, Any],
        urls_by_journal: dict[int, list[str]],
        conn: sqlite3.Connection,
        source_name: str | None,
    ) -> dict[str, Any]:
        """Enrich search result with URLs and source-specific data.

        Args:
            journal_dict: Base journal dictionary
            urls_by_journal: Pre-fetched URLs by journal ID
            conn: Database connection
            source_name: Data source name (optional)

        Returns:
            Enriched journal dictionary
        """
        journal_id = journal_dict["id"]
        journal_dict["urls"] = urls_by_journal.get(journal_id, [])

        if source_name:
            source_cursor = conn.execute(
                """
                SELECT sa.assessment, sa.confidence
                FROM source_assessments sa
                JOIN data_sources ds ON sa.source_id = ds.id
                WHERE sa.journal_id = ? AND ds.name = ?
            """,
                (journal_id, source_name),
            )

            source_data = source_cursor.fetchone()
            if source_data:
                journal_dict["journal_name"] = journal_dict["display_name"]
                journal_dict["list_type"] = source_data[0]
                journal_dict["assessment_confidence"] = source_data[1]

        return journal_dict

    def search_journals(
        self,
        normalized_name: str | None = None,
        journal_name: str | None = None,
        issn: str | None = None,
        source_name: str | None = None,
        assessment: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search for journals with normalized results.

        Args:
            normalized_name: Normalized journal name to search
            journal_name: Display journal name to search
            issn: ISSN to search
            source_name: Data source name to filter by
            assessment: Assessment type to filter by

        Returns:
            List of matching journal records
        """
        detail_logger.debug(
            f"Searching journals with filters: normalized_name={normalized_name}, "
            f"journal_name={journal_name}, issn={issn}, source_name={source_name}, "
            f"assessment={assessment}"
        )

        with self.get_connection_with_row_factory() as conn:
            query, params = self._build_search_query(
                normalized_name, journal_name, issn, source_name, assessment
            )
            cursor = conn.execute(query, params)
            rows = cursor.fetchall()

            journal_ids = [dict(row)["id"] for row in rows] if rows else []
            urls_by_journal = self._batch_fetch_urls(conn, journal_ids)

            results = [
                self._enrich_search_result(
                    dict(row), urls_by_journal, conn, source_name
                )
                for row in rows
            ]

            detail_logger.debug(f"Search returned {len(results)} result(s)")
            return results

    def get_identifier_claims_by_normalized_name(
        self, normalized_name: str
    ) -> IdentifierClaims:
        """Collect every source's ISSN/eISSN claim for a normalized name.

        Every data source keeps its own row per normalized name, so several
        sources may claim identifiers for the same name. Whenever more than
        one source has identifiers, all claims are written to the detail log.
        Callers must check ``is_conflicting`` before using the identifiers,
        because a conflicting name may denote different real-world venues.

        Args:
            normalized_name: Exact normalized venue name

        Returns:
            The collected claims (empty if no source has identifiers).
        """
        target = normalized_name.strip().lower()
        claims = IdentifierClaims(normalized_name=target)
        if not target:
            return claims

        with self.get_connection_with_row_factory() as conn:
            cursor = conn.execute(
                """
                SELECT j.issn, j.eissn, ds.name AS source_name
                FROM journals j
                JOIN data_sources ds ON j.source_id = ds.id
                WHERE LOWER(j.normalized_name) = ?
                  AND (COALESCE(j.issn, '') != '' OR COALESCE(j.eissn, '') != '')
                ORDER BY ds.name
                """,
                (target,),
            )
            rows = cursor.fetchall()

        claims.source_count = len(rows)
        for row in rows:
            source = str(row["source_name"])
            for column, claimed in (("issn", claims.issns), ("eissn", claims.eissns)):
                raw_value = row[column]
                if raw_value:
                    value = normalize_issn(raw_value) or str(raw_value).strip()
                    claimed.setdefault(value, []).append(source)

        if claims.source_count > 1:
            consistency = "CONFLICTING" if claims.is_conflicting else "consistent"
            detail_logger.info(
                f"Found {claims.source_count} sources with identifiers for "
                f"'{target}' ({consistency}) - {claims.describe()}"
            )
        return claims

    def upsert_journal_identifiers(
        self,
        normalized_name: str,
        display_name: str,
        issn: str | None = None,
        eissn: str | None = None,
        publisher: str | None = None,
    ) -> None:
        """Insert or update journal ISSN/eISSN metadata for future lookups.

        The row is owned by the dedicated ``OPENALEX_IDENTIFIER_SOURCE`` data
        source, so resolved identifiers never overwrite or get attributed to
        the claims of any synced list.

        Args:
            normalized_name: Exact normalized venue name
            display_name: Human-readable venue title
            issn: Print ISSN, if available
            eissn: Electronic ISSN, if available
            publisher: Publisher/org name, if available
        """
        normalized = normalized_name.strip().lower()
        if not normalized:
            return

        display = display_name.strip() or normalized_name.strip()
        if not display:
            return

        with self.get_connection() as conn:
            source_id = self._ensure_openalex_identifier_source(conn)
            conn.execute(
                """
                INSERT INTO journals (
                    normalized_name, source_id, display_name, issn, eissn,
                    publisher, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(normalized_name, source_id) DO UPDATE SET
                    display_name = COALESCE(NULLIF(excluded.display_name, ''), journals.display_name),
                    issn = COALESCE(NULLIF(excluded.issn, ''), journals.issn),
                    eissn = COALESCE(NULLIF(excluded.eissn, ''), journals.eissn),
                    publisher = COALESCE(NULLIF(excluded.publisher, ''), journals.publisher),
                    updated_at = CURRENT_TIMESTAMP
                """,
                (normalized, source_id, display, issn, eissn, publisher),
            )

            # Preserve exact display name as an alias for future matching.
            journal_id_cursor = conn.execute(
                "SELECT id FROM journals WHERE normalized_name = ? AND source_id = ?",
                (normalized, source_id),
            )
            journal_row = journal_id_cursor.fetchone()
            if journal_row:
                journal_id = int(journal_row[0])
                conn.execute(
                    """
                    INSERT OR IGNORE INTO journal_names
                    (journal_id, name, name_type, venue_key, source_name)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        journal_id,
                        display,
                        NameType.ALIAS.value,
                        venue_key(display).key,
                        OPENALEX_IDENTIFIER_SOURCE,
                    ),
                )

    def _ensure_openalex_identifier_source(self, conn: sqlite3.Connection) -> int:
        """Register the OpenAlex identifier source if needed and return its ID.

        Args:
            conn: Open database connection

        Returns:
            Database ID of the OpenAlex identifier data source
        """
        conn.execute(
            """
            INSERT INTO data_sources (name, display_name, source_type)
            VALUES (?, ?, ?)
            ON CONFLICT(name) DO NOTHING
            """,
            (
                OPENALEX_IDENTIFIER_SOURCE,
                "OpenAlex identifier enrichment",
                AssessmentType.UNKNOWN.value,
            ),
        )
        row = conn.execute(
            "SELECT id FROM data_sources WHERE name = ?",
            (OPENALEX_IDENTIFIER_SOURCE,),
        ).fetchone()
        return int(row[0])
