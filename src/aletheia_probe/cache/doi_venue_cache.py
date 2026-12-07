# SPDX-License-Identifier: MIT
"""Cache of the venue of a cited work, looked up by its DOI."""

import json
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from ..models import DoiVenue
from .base import CacheBase


# Lookups by DOI give the same answer for a long time; a DOI that no source
# knows may be registered later, so that answer expires sooner.
DOI_VENUE_TTL_HOURS = 24 * 180
DOI_NOT_FOUND_TTL_HOURS = 24 * 30
# SQLite limits the number of parameters of one statement.
_QUERY_CHUNK = 500


class DoiVenueCache(CacheBase):
    """Stores, per DOI, the venue a source gives for it or that none knows it."""

    def get_many(self, dois: Iterable[str]) -> dict[str, DoiVenue | None]:
        """Cached answers for the given (normalized) DOIs.

        Returns:
            For each DOI with an unexpired answer: its venue, or None if no
            source knows the DOI. DOIs without an answer are left out.
        """
        wanted = sorted(set(dois))
        answers: dict[str, DoiVenue | None] = {}
        with self.get_connection_with_row_factory() as conn:
            cursor = conn.cursor()
            for start in range(0, len(wanted), _QUERY_CHUNK):
                chunk = wanted[start : start + _QUERY_CHUNK]
                placeholders = ",".join("?" * len(chunk))
                cursor.execute(
                    "SELECT doi, found, venue_name, issns, source FROM doi_venues "  # nosec B608
                    f"WHERE doi IN ({placeholders}) "
                    "AND expires_at > CURRENT_TIMESTAMP",
                    chunk,
                )
                for row in cursor.fetchall():
                    if not row["found"]:
                        answers[row["doi"]] = None
                        continue
                    answers[row["doi"]] = DoiVenue(
                        doi=row["doi"],
                        venue_name=row["venue_name"],
                        issns=json.loads(row["issns"] or "[]"),
                        source=row["source"],
                    )
        return answers

    def put_many(
        self, venues: Iterable[DoiVenue], not_found: Iterable[str] = ()
    ) -> None:
        """Store found venues and DOIs that no source knows."""
        now = datetime.now(timezone.utc)
        found_expiry = (now + timedelta(hours=DOI_VENUE_TTL_HOURS)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        missing_expiry = (now + timedelta(hours=DOI_NOT_FOUND_TTL_HOURS)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        rows: list[tuple[str, bool, str | None, str | None, str | None, str]] = [
            (
                venue.doi,
                True,
                venue.venue_name,
                json.dumps(venue.issns),
                venue.source,
                found_expiry,
            )
            for venue in venues
        ]
        rows += [(doi, False, None, None, None, missing_expiry) for doi in not_found]
        if not rows:
            return
        with self.get_connection() as conn:
            conn.executemany(
                """
                INSERT INTO doi_venues
                (doi, found, venue_name, issns, source, checked_at, expires_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?)
                ON CONFLICT(doi) DO UPDATE SET
                    found = excluded.found,
                    venue_name = excluded.venue_name,
                    issns = excluded.issns,
                    source = excluded.source,
                    checked_at = excluded.checked_at,
                    expires_at = excluded.expires_at
                """,
                rows,
            )
            conn.commit()
