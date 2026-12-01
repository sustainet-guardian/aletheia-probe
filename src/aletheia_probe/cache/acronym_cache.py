# SPDX-License-Identifier: MIT
"""Venue acronym cache: the venues of each acronym from an `ap-acronym` dataset.

Three tables back this module:

* ``acronym_venues``      — one row per (acronym, venue) with its evidence.
* ``acronym_venue_keys``  — the ``venue_key`` of every name of a venue.
* ``acronym_venue_issns`` — ISSNs of a venue.

An acronym may stand for several venues; all of them are stored. The
dataset is built with `ap-acronym` (see docs/acronym-dataset-builder.md);
this module only stores and retrieves it.
"""

import json
from dataclasses import dataclass
from typing import Any

from ..logging_config import get_detail_logger
from ..normalizer import venue_key
from .base import CacheBase


detail_logger = get_detail_logger()

DATASET_FORMAT = "aletheia-acronyms"
DATASET_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class AcronymVenue:
    """One venue an acronym stands for, with its evidence."""

    acronym: str
    name: str
    entity_type: str
    entity_types: dict[str, int]
    evidence: dict[str, dict[str, int]]
    weight: int
    issns: tuple[str, ...]


def validate_dataset(data: Any) -> list[dict[str, Any]]:
    """Return the acronym entries of a dataset, or raise ValueError.

    Args:
        data: The parsed JSON of a dataset file.
    """
    if not isinstance(data, dict) or data.get("format") != DATASET_FORMAT:
        raise ValueError(
            f"Not an acronym dataset: expected format '{DATASET_FORMAT}' "
            "(built with ap-acronym)"
        )
    if data.get("schema_version") != DATASET_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported acronym dataset schema_version "
            f"{data.get('schema_version')!r}; expected {DATASET_SCHEMA_VERSION}"
        )
    entries = data.get("acronyms")
    if not isinstance(entries, list):
        raise ValueError("Acronym dataset has no 'acronyms' list")
    return entries


class AcronymCache(CacheBase):
    """Read/write access to the acronym venue tables."""

    _VENUE_COLUMNS = (
        "v.id, v.acronym, v.name, v.entity_type, v.entity_types, v.evidence, v.weight"
    )

    # ------------------------------------------------------------------ lookup

    def _venues(self, where: str, params: tuple[Any, ...]) -> list[AcronymVenue]:
        with self.get_connection_with_row_factory() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT DISTINCT {self._VENUE_COLUMNS} FROM acronym_venues v "
                f"{where} ORDER BY v.weight DESC, v.name, v.acronym",  # nosec B608
                # `where` is one of the fixed clauses below; values are bound.
                params,
            )
            rows = cursor.fetchall()
            venues = []
            for row in rows:
                cursor.execute(
                    "SELECT issn FROM acronym_venue_issns WHERE venue_id = ? "
                    "ORDER BY issn",
                    (row["id"],),
                )
                venues.append(
                    AcronymVenue(
                        acronym=str(row["acronym"]),
                        name=str(row["name"]),
                        entity_type=str(row["entity_type"]),
                        entity_types=json.loads(row["entity_types"]),
                        evidence=json.loads(row["evidence"]),
                        weight=int(row["weight"]),
                        issns=tuple(str(r["issn"]) for r in cursor.fetchall()),
                    )
                )
            return venues

    def venues_for_acronym(self, acronym: str) -> list[AcronymVenue]:
        """All venues of an acronym, most evidence first."""
        return self._venues("WHERE v.acronym = ? COLLATE NOCASE", (acronym.strip(),))

    def venues_for_name(self, name: str) -> list[AcronymVenue]:
        """All acronym venues one of whose names has the venue key of `name`."""
        key = venue_key(name).key
        if not key:
            return []
        return self._venues(
            "JOIN acronym_venue_keys k ON k.venue_id = v.id WHERE k.key = ?", (key,)
        )

    def venues_for_issn(self, issn: str) -> list[AcronymVenue]:
        """All acronym venues with this ISSN."""
        return self._venues(
            "JOIN acronym_venue_issns i ON i.venue_id = v.id WHERE i.issn = ?",
            (issn.strip(),),
        )

    @staticmethod
    def _first_of_type(
        venues: list[AcronymVenue], entity_type: str
    ) -> AcronymVenue | None:
        for venue in venues:
            if venue.entity_type == entity_type:
                return venue
        return None

    def get_full_name_for_acronym(self, acronym: str, entity_type: str) -> str | None:
        """Name of the venue of this type with the most evidence for an acronym."""
        venue = self._first_of_type(self.venues_for_acronym(acronym), entity_type)
        if venue:
            detail_logger.debug(f"Found venue for '{acronym}' -> '{venue.name}'")
            return venue.name
        return None

    def get_variant_match(
        self, variant: str, entity_type: str
    ) -> dict[str, str] | None:
        """Venue name and acronym for a venue name of this type, or None."""
        venue = self._first_of_type(self.venues_for_name(variant), entity_type)
        if venue:
            detail_logger.debug(
                f"Found venue for name '{variant}' "
                f"(acronym: '{venue.acronym}') -> '{venue.name}'"
            )
            return {"canonical": venue.name, "acronym": venue.acronym}
        return None

    def get_canonical_for_variant(self, variant: str, entity_type: str) -> str | None:
        """Venue name for another name of the venue, or None."""
        match = self.get_variant_match(variant, entity_type)
        return match["canonical"] if match else None

    def get_issns(self, acronym: str, entity_type: str) -> list[str]:
        """ISSNs of the venue of this type with the most evidence."""
        venue = self._first_of_type(self.venues_for_acronym(acronym), entity_type)
        return list(venue.issns) if venue else []

    def get_issn_match(self, issn: str) -> dict[str, str] | None:
        """Venue name and acronym for an ISSN, or None."""
        venues = self.venues_for_issn(issn)
        if venues:
            return {"canonical": venues[0].name, "acronym": venues[0].acronym}
        return None

    def get_canonical_for_issn(self, issn: str) -> str | None:
        """Venue name for an ISSN, or None."""
        match = self.get_issn_match(issn)
        return match["canonical"] if match else None

    # ------------------------------------------------------------------ import

    @staticmethod
    def _delete_venue_rows(cursor: Any, venue_id: int) -> None:
        # The connection does not enforce foreign keys; delete children first.
        cursor.execute("DELETE FROM acronym_venue_keys WHERE venue_id = ?", (venue_id,))
        cursor.execute(
            "DELETE FROM acronym_venue_issns WHERE venue_id = ?", (venue_id,)
        )
        cursor.execute("DELETE FROM acronym_venues WHERE id = ?", (venue_id,))

    def import_dataset(self, data: Any, dataset: str | None = None) -> int:
        """Import an `ap-acronym` dataset.

        A venue already stored for the same acronym and name is replaced.

        Args:
            data: The parsed JSON of the dataset file.
            dataset: Label stored with each venue (e.g. the file name).

        Returns:
            Number of venues imported.

        Raises:
            ValueError: If the data is not a dataset of the supported format.
        """
        entries = validate_dataset(data)
        count = 0
        with self.get_connection_with_row_factory() as conn:
            cursor = conn.cursor()
            for entry in entries:
                acronym = str(entry.get("acronym") or "").strip()
                for venue in entry.get("venues") or []:
                    name = str(venue.get("name") or "").strip()
                    entity_types: dict[str, int] = venue.get("entity_types") or {}
                    if not acronym or not name or not entity_types:
                        detail_logger.warning(
                            f"Skipping incomplete acronym venue: {acronym!r} {venue}"
                        )
                        continue
                    evidence: dict[str, dict[str, int]] = venue.get("evidence") or {}
                    entity_type = sorted(
                        entity_types.items(), key=lambda item: (-item[1], item[0])
                    )[0][0]
                    weight = sum(int(e.get("count", 0)) for e in evidence.values())
                    cursor.execute(
                        "SELECT id FROM acronym_venues "
                        "WHERE acronym = ? COLLATE NOCASE AND name = ?",
                        (acronym, name),
                    )
                    for (old_id,) in cursor.fetchall():
                        self._delete_venue_rows(cursor, old_id)
                    cursor.execute(
                        """
                        INSERT INTO acronym_venues (acronym, name, entity_type,
                            entity_types, evidence, weight, dataset)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            acronym,
                            name,
                            entity_type,
                            json.dumps(entity_types, sort_keys=True),
                            json.dumps(evidence, sort_keys=True),
                            weight,
                            dataset,
                        ),
                    )
                    venue_id = cursor.lastrowid
                    keys = {venue_key(name).key, *(venue.get("keys") or [])}
                    cursor.executemany(
                        "INSERT OR IGNORE INTO acronym_venue_keys (venue_id, key) "
                        "VALUES (?, ?)",
                        [(venue_id, key) for key in sorted(keys) if key],
                    )
                    cursor.executemany(
                        "INSERT OR IGNORE INTO acronym_venue_issns (venue_id, issn) "
                        "VALUES (?, ?)",
                        [(venue_id, issn) for issn in venue.get("issns") or [] if issn],
                    )
                    count += 1
            conn.commit()
        detail_logger.info(f"Imported {count} acronym venues from {dataset}")
        return count

    # ------------------------------------------------------------------ stats / maintenance

    def get_full_stats(self) -> dict[str, Any]:
        """Counts of acronyms, venues, keys and ISSNs, also per venue type."""
        with self.get_connection_with_row_factory() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(DISTINCT acronym COLLATE NOCASE) AS acronyms, "
                "COUNT(*) AS venues FROM acronym_venues"
            )
            totals = cursor.fetchone()
            cursor.execute("SELECT COUNT(*) AS c FROM acronym_venue_keys")
            total_keys: int = cursor.fetchone()["c"]
            cursor.execute("SELECT COUNT(*) AS c FROM acronym_venue_issns")
            total_issns: int = cursor.fetchone()["c"]
            cursor.execute(
                """
                SELECT entity_type,
                       COUNT(DISTINCT acronym COLLATE NOCASE) AS acronyms,
                       COUNT(*) AS venues
                FROM acronym_venues
                GROUP BY entity_type
                ORDER BY venues DESC
                """
            )
            by_type = [dict(row) for row in cursor.fetchall()]
            cursor.execute(
                "SELECT COUNT(*) AS c FROM (SELECT acronym FROM acronym_venues "
                "GROUP BY acronym COLLATE NOCASE HAVING COUNT(*) > 1)"
            )
            ambiguous: int = cursor.fetchone()["c"]
            cursor.execute(
                "SELECT DISTINCT dataset FROM acronym_venues "
                "WHERE dataset IS NOT NULL ORDER BY dataset"
            )
            datasets = [str(row["dataset"]) for row in cursor.fetchall()]

        return {
            "total_acronyms": int(totals["acronyms"]),
            "total_venues": int(totals["venues"]),
            "ambiguous_acronyms": ambiguous,
            "total_keys": total_keys,
            "total_issns": total_issns,
            "by_entity_type": by_type,
            "datasets": datasets,
        }

    def clear_acronym_database(self) -> int:
        """Delete all acronym venues with their keys and ISSNs.

        Returns:
            Number of venues deleted.
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM acronym_venues")
            count = int(cursor.fetchone()[0])
            cursor.execute("DELETE FROM acronym_venue_keys")
            cursor.execute("DELETE FROM acronym_venue_issns")
            cursor.execute("DELETE FROM acronym_venues")
            conn.commit()
            detail_logger.debug(f"Deleted all {count} acronym venues")
            return count
