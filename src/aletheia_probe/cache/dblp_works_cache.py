# SPDX-License-Identifier: MIT
"""Cache table of the publications of the DBLP dump (#1309, #1311).

The dblp source writes the table while it parses the dump; the cited-work
check reads it. It is a table of the cache like the others, on the configured
cache backend (SQLite or PostgreSQL).
"""

from collections.abc import Iterable
from typing import Any

from .base import CacheBase


_COLUMNS = "key, venue_key, year, doi"


class DblpWorksCache(CacheBase):
    """Reads and writes the ``dblp_works`` table."""

    def clear(self) -> None:
        """Remove all publications."""
        with self.get_connection() as conn:
            conn.execute("DELETE FROM dblp_works")

    def insert(self, rows: Iterable[tuple[Any, ...]]) -> None:
        """Insert rows (key, venue_key, year, title_hash, title, author_key, doi)."""
        with self.get_connection() as conn:
            conn.executemany(
                "INSERT INTO dblp_works "
                "(key, venue_key, year, title_hash, title, author_key, doi) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                list(rows),
            )

    def has_works(self) -> bool:
        """Whether the table holds any publication."""
        with self.get_connection() as conn:
            row = conn.execute("SELECT 1 FROM dblp_works LIMIT 1").fetchone()
        return row is not None

    def by_title(self, title_hash: int, title: str) -> list[tuple[Any, ...]]:
        """(key, venue_key, year, doi, author_key) of the works with this title."""
        with self.get_connection() as conn:
            return [
                tuple(row)
                for row in conn.execute(
                    f"SELECT {_COLUMNS}, author_key FROM dblp_works "  # nosec B608
                    "WHERE title_hash = ? AND title = ?",
                    (title_hash, title),
                ).fetchall()
            ]

    def by_author(
        self, author_key: str, first_year: int, last_year: int
    ) -> list[tuple[Any, ...]]:
        """(key, venue_key, year, doi, title) of the works of a first author."""
        with self.get_connection() as conn:
            return [
                tuple(row)
                for row in conn.execute(
                    f"SELECT {_COLUMNS}, title FROM dblp_works "  # nosec B608
                    "WHERE author_key = ? AND year BETWEEN ? AND ?",
                    (author_key, first_year, last_year),
                ).fetchall()
            ]
