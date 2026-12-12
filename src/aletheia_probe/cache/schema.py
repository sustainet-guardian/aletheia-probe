# SPDX-License-Identifier: MIT
"""Database schema initialization for the cache system."""

import os
import re
from pathlib import Path
from typing import Any

from ..enums import AssessmentType, NameType, UpdateStatus, UpdateType
from ..models import VenueType
from .connection_utils import get_configured_connection
from .postgresql import PG_NOW_TEXT, postgresql_enabled


# Schema version constants
SCHEMA_VERSION = 10  # Current schema version
MIN_COMPATIBLE_VERSION = 8  # Minimum version this code can work with
_SCHEMA_DESCRIPTION = "Schema v10: dblp_works (publications of the DBLP dump)"


class SchemaVersionError(Exception):
    """Raised when database schema version is incompatible."""

    pass


def get_schema_version(db_path: Path) -> int | None:
    """Get current schema version from database.

    Args:
        db_path: Path to the SQLite database file

    Returns:
        Version number if found, None if schema_version table doesn't exist
    """
    with get_configured_connection(db_path) as conn:
        cursor = conn.cursor()
        if not _table_exists(cursor, "schema_version"):
            return None

        cursor.execute("SELECT version FROM schema_version LIMIT 1")
        row = cursor.fetchone()
        return row[0] if row else None


def set_schema_version(db_path: Path, version: int, description: str) -> None:
    """Set schema version in database.

    This replaces any existing version entries to ensure only one version is stored.

    Args:
        db_path: Path to the SQLite database file
        version: Version number to set
        description: Description of this schema version
    """
    with get_configured_connection(db_path) as conn:
        _write_schema_version(conn, version, description)
        conn.commit()


def _write_schema_version(conn: Any, version: int, description: str) -> None:
    """Replace the stored schema version on an open connection."""
    # Delete all existing versions first (we only want one version at a time)
    conn.execute("DELETE FROM schema_version")
    conn.execute(
        """
        INSERT INTO schema_version (version, applied_at, description)
        VALUES (?, CURRENT_TIMESTAMP, ?)
        """,
        (version, description),
    )


def validate_schema_version(db_path: Path) -> None:
    """Validate that database schema version is compatible with current code.

    This is a convenience wrapper around check_schema_compatibility that can be
    called to validate the schema before performing operations on the database.

    Args:
        db_path: Path to the SQLite database file

    Raises:
        SchemaVersionError: If schema version is incompatible
    """
    if not postgresql_enabled() and not db_path.exists():
        # Database doesn't exist yet, nothing to validate
        return

    check_schema_compatibility(db_path)


def check_schema_compatibility(db_path: Path) -> bool:
    """Check if database schema is compatible with current code.

    Args:
        db_path: Path to the SQLite database file

    Returns:
        True if compatible

    Raises:
        SchemaVersionError: If schema version is incompatible
    """
    current_version = get_schema_version(db_path)

    if current_version is None:
        # Legacy database without versioning
        raise SchemaVersionError(
            f"Database schema is from an old version of aletheia-probe (pre-1.0) "
            f"and cannot be used with this version (requires schema {SCHEMA_VERSION}).\n\n"
            f"Please delete the database and run sync again:\n"
            f"  rm {db_path}\n"
            f"  aletheia-probe sync"
        )

    if current_version < MIN_COMPATIBLE_VERSION:
        raise SchemaVersionError(
            f"Database schema version ({current_version}) is too old "
            f"(requires {SCHEMA_VERSION}).\n\n"
            f"Please delete the database and run sync again:\n"
            f"  rm {db_path}\n"
            f"  aletheia-probe sync"
        )

    if current_version > SCHEMA_VERSION:
        raise SchemaVersionError(
            f"Database was created with a newer version of aletheia-probe.\n"
            f"Database schema version: {current_version}\n"
            f"This code supports up to: {SCHEMA_VERSION}\n\n"
            f"Please upgrade aletheia-probe:\n"
            f"  pip install --upgrade aletheia-probe"
        )

    return True


def _table_exists(cursor: Any, name: str) -> bool:
    """Return whether the cache database has a table ``name``."""
    if postgresql_enabled():
        cursor.execute(
            "SELECT 1 FROM pg_tables "
            "WHERE schemaname = current_schema() AND tablename = ?",
            (name,),
        )
        return cursor.fetchone() is not None
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    )
    return cursor.fetchone() is not None


def _any_table_exists(cursor: Any) -> bool:
    """Return whether the cache database has any table."""
    if postgresql_enabled():
        cursor.execute(
            "SELECT 1 FROM pg_tables WHERE schemaname = current_schema() LIMIT 1"
        )
    else:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' LIMIT 1")
    return cursor.fetchone() is not None


def _sqlite_schema_script() -> str:
    """Return the SQL script that creates the cache schema in SQLite."""
    # Generate CHECK constraint strings from enums
    source_type_values = ", ".join(f"'{t.value}'" for t in AssessmentType)
    entity_type_values = ", ".join(f"'{t.value}'" for t in VenueType)
    update_status_values = ", ".join(f"'{s.value}'" for s in UpdateStatus)
    update_type_values = ", ".join(f"'{t.value}'" for t in UpdateType)
    name_type_values = ", ".join(f"'{t.value}'" for t in NameType)

    return f"""
    -- Schema version tracking table
    CREATE TABLE IF NOT EXISTS schema_version (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL,
        description TEXT NOT NULL
    );

    -- Data sources registry
    CREATE TABLE IF NOT EXISTS data_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        display_name TEXT NOT NULL,
        source_type TEXT NOT NULL,
        authority_level INTEGER DEFAULT 5,
        base_url TEXT,
        description TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CHECK (source_type IN ({source_type_values}))
    );

    -- Core journals table: one entry per (normalized name, data source).
    -- Each source keeps its own ISSN/eISSN/publisher claim; entries from
    -- different sources sharing a normalized name are never merged.
    CREATE TABLE IF NOT EXISTS journals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        normalized_name TEXT NOT NULL,
        source_id INTEGER NOT NULL,
        display_name TEXT NOT NULL,
        -- Edition-independent lookup key of display_name
        -- (normalizer.venue_key); empty for a bare acronym
        venue_key TEXT,
        -- Acronym that venue_key separated from display_name, if any
        venue_acronym TEXT COLLATE NOCASE,
        issn TEXT,
        eissn TEXT,
        publisher TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (source_id) REFERENCES data_sources(id) ON DELETE CASCADE,
        UNIQUE(normalized_name, source_id)
    );

    -- Journal name variants and aliases
    CREATE TABLE IF NOT EXISTS journal_names (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        journal_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        name_type TEXT DEFAULT 'alias',
        -- Edition-independent lookup key of name (normalizer.venue_key)
        venue_key TEXT,
        source_name TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (journal_id) REFERENCES journals(id) ON DELETE CASCADE,
        UNIQUE(journal_id, name),
        CHECK (name_type IN ({name_type_values}))
    );

    -- Journal URLs (one-to-many with journals)
    CREATE TABLE IF NOT EXISTS journal_urls (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        journal_id INTEGER NOT NULL,
        url TEXT NOT NULL,
        url_type TEXT DEFAULT 'website',
        is_active BOOLEAN DEFAULT TRUE,
        first_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (journal_id) REFERENCES journals(id) ON DELETE CASCADE,
        UNIQUE(journal_id, url),
        CHECK (url_type IN ('website'))
    );

    -- Source assessments (many-to-many: journals <-> sources)
    CREATE TABLE IF NOT EXISTS source_assessments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        journal_id INTEGER NOT NULL,
        source_id INTEGER NOT NULL,
        assessment TEXT NOT NULL,
        confidence REAL DEFAULT 1.0,
        first_listed_at TIMESTAMP,
        last_confirmed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        status TEXT DEFAULT 'active',
        FOREIGN KEY (journal_id) REFERENCES journals(id) ON DELETE CASCADE,
        FOREIGN KEY (source_id) REFERENCES data_sources(id) ON DELETE CASCADE,
        UNIQUE(journal_id, source_id)
    );

    -- Acronym venues: every venue an acronym stands for, as imported
    -- from an `ap-acronym` dataset. One acronym may have many rows.
    -- entity_type is the type with the most evidence; entity_types
    -- and evidence (per source) are JSON; weight is the total
    -- evidence count used for ordering.
    CREATE TABLE IF NOT EXISTS acronym_venues (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        acronym TEXT NOT NULL COLLATE NOCASE,
        name TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        entity_types TEXT NOT NULL,
        evidence TEXT NOT NULL,
        weight INTEGER NOT NULL DEFAULT 0,
        dataset TEXT,
        imported_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(acronym, name),
        CHECK (entity_type IN ({entity_type_values}))
    );
    CREATE INDEX IF NOT EXISTS idx_acronym_venues_acronym
        ON acronym_venues(acronym);

    -- venue_key values of all names of an acronym venue
    CREATE TABLE IF NOT EXISTS acronym_venue_keys (
        venue_id INTEGER NOT NULL,
        key TEXT NOT NULL,
        FOREIGN KEY (venue_id)
            REFERENCES acronym_venues(id) ON DELETE CASCADE,
        UNIQUE(venue_id, key)
    );
    CREATE INDEX IF NOT EXISTS idx_acronym_venue_keys_key
        ON acronym_venue_keys(key);

    -- ISSNs of an acronym venue
    CREATE TABLE IF NOT EXISTS acronym_venue_issns (
        venue_id INTEGER NOT NULL,
        issn TEXT NOT NULL,
        FOREIGN KEY (venue_id)
            REFERENCES acronym_venues(id) ON DELETE CASCADE,
        UNIQUE(venue_id, issn)
    );
    CREATE INDEX IF NOT EXISTS idx_acronym_venue_issns_issn
        ON acronym_venue_issns(issn);

    -- Retraction statistics (purpose-built for RetractionWatch data)
    CREATE TABLE IF NOT EXISTS retraction_statistics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        journal_id INTEGER NOT NULL,
        total_retractions INTEGER NOT NULL DEFAULT 0,
        recent_retractions INTEGER NOT NULL DEFAULT 0,
        very_recent_retractions INTEGER NOT NULL DEFAULT 0,
        retraction_types TEXT,
        top_reasons TEXT,
        publishers TEXT,
        first_retraction_date TEXT,
        last_retraction_date TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (journal_id) REFERENCES journals(id) ON DELETE CASCADE,
        UNIQUE(journal_id)
    );

    -- Source updates tracking
    CREATE TABLE IF NOT EXISTS source_updates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id INTEGER NOT NULL,
        update_type TEXT NOT NULL,
        status TEXT NOT NULL,
        records_added INTEGER DEFAULT 0,
        records_updated INTEGER DEFAULT 0,
        records_removed INTEGER DEFAULT 0,
        error_message TEXT,
        started_at TIMESTAMP,
        completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (source_id) REFERENCES data_sources(id),
        CHECK (update_type IN ({update_type_values})),
        CHECK (status IN ({update_status_values}))
    );

    -- Assessment result cache
    -- Purpose: Domain-specific caching for structured journal/conference assessment results
    -- Stores AssessmentResult objects as JSON with associated query metadata
    -- Key structure: MD5 hash (32 hex chars) of normalized query parameters
    -- Use this for: Caching complete assessment operations and their results
    CREATE TABLE IF NOT EXISTS assessment_cache (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        query_hash TEXT UNIQUE NOT NULL,
        query_input TEXT NOT NULL,
        assessment_result TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expires_at TIMESTAMP NOT NULL
    );

    -- Article retraction cache (for DOI-level retraction checking)
    CREATE TABLE IF NOT EXISTS article_retractions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        doi TEXT UNIQUE NOT NULL,
        is_retracted BOOLEAN NOT NULL DEFAULT FALSE,
        retraction_type TEXT,
        retraction_date TEXT,
        retraction_doi TEXT,
        retraction_reason TEXT,
        source TEXT NOT NULL,
        checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expires_at TIMESTAMP NOT NULL
    );

    -- Venue of a cited work, looked up by its DOI (OpenAlex, Crossref).
    -- found = 0 records that no source knows the DOI.
    CREATE TABLE IF NOT EXISTS doi_venues (
        doi TEXT PRIMARY KEY,
        found BOOLEAN NOT NULL,
        venue_name TEXT,
        issns TEXT,
        source TEXT,
        checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expires_at TIMESTAMP NOT NULL
    );

    -- Publications of the DBLP dump (outside CoRR), to find a cited work by
    -- title and first author (#1309). Written as a whole by the dblp source.
    CREATE TABLE IF NOT EXISTS dblp_works (
        key TEXT NOT NULL,
        venue_key TEXT NOT NULL,
        year INTEGER,
        title_hash INTEGER NOT NULL,
        title TEXT NOT NULL,
        author_key TEXT NOT NULL,
        doi TEXT
    );

    -- OpenAlex publication statistics cache
    -- Purpose: Structured caching for OpenAlex API responses with publication metrics
    -- Replaces generic key_value_cache usage for OpenAlex data
    -- Provides queryable columns instead of JSON strings
    CREATE TABLE IF NOT EXISTS openalex_cache (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        issn TEXT,
        normalized_journal_name TEXT,
        openalex_id TEXT,
        openalex_url TEXT,
        display_name TEXT,
        source_type TEXT,
        issn_l TEXT,
        issns TEXT,
        total_publications INTEGER DEFAULT 0,
        recent_publications INTEGER DEFAULT 0,
        recent_publications_by_year TEXT,
        publisher TEXT,
        first_publication_year INTEGER,
        last_publication_year INTEGER,
        cited_by_count INTEGER DEFAULT 0,
        is_in_doaj BOOLEAN DEFAULT FALSE,
        fetched_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expires_at TIMESTAMP NOT NULL,
        CHECK (issn IS NOT NULL OR normalized_journal_name IS NOT NULL),
        UNIQUE(issn, normalized_journal_name)
    );

    -- Custom journal lists (user-provided CSV/JSON files)
    -- Purpose: Persistent storage for custom list registrations
    -- Stores metadata about user-added journal lists to survive process restarts
    CREATE TABLE IF NOT EXISTS custom_lists (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        list_name TEXT UNIQUE NOT NULL,
        file_path TEXT NOT NULL,
        list_type TEXT NOT NULL,
        enabled BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CHECK (list_type IN ({source_type_values}))
    );

    -- Indexes for performance
    CREATE INDEX IF NOT EXISTS idx_journals_display_name ON journals(display_name);
    CREATE INDEX IF NOT EXISTS idx_journals_normalized_name_lower ON journals(LOWER(normalized_name));
    CREATE INDEX IF NOT EXISTS idx_journals_display_name_lower ON journals(LOWER(display_name));
    CREATE INDEX IF NOT EXISTS idx_journals_venue_key ON journals(venue_key);
    CREATE INDEX IF NOT EXISTS idx_journals_venue_acronym ON journals(venue_acronym);
    CREATE INDEX IF NOT EXISTS idx_journals_issn ON journals(issn);
    CREATE INDEX IF NOT EXISTS idx_journals_eissn ON journals(eissn);
    CREATE INDEX IF NOT EXISTS idx_journals_source_id ON journals(source_id);
    CREATE INDEX IF NOT EXISTS idx_journal_names_name ON journal_names(name);
    CREATE INDEX IF NOT EXISTS idx_journal_names_venue_key ON journal_names(venue_key);
    CREATE INDEX IF NOT EXISTS idx_journal_names_journal_id ON journal_names(journal_id);
    CREATE INDEX IF NOT EXISTS idx_journal_urls_journal_id ON journal_urls(journal_id);
    CREATE INDEX IF NOT EXISTS idx_journal_urls_url ON journal_urls(url);
    CREATE INDEX IF NOT EXISTS idx_source_assessments_journal_id ON source_assessments(journal_id);
    CREATE INDEX IF NOT EXISTS idx_source_assessments_composite ON source_assessments(source_id, assessment);
    CREATE INDEX IF NOT EXISTS idx_retraction_statistics_journal_id ON retraction_statistics(journal_id);
    CREATE INDEX IF NOT EXISTS idx_assessment_cache_expires ON assessment_cache(expires_at);
    CREATE INDEX IF NOT EXISTS idx_article_retractions_doi ON article_retractions(doi);
    CREATE INDEX IF NOT EXISTS idx_article_retractions_expires ON article_retractions(expires_at);
    CREATE INDEX IF NOT EXISTS idx_doi_venues_expires ON doi_venues(expires_at);
    CREATE INDEX IF NOT EXISTS idx_dblp_works_title_hash ON dblp_works(title_hash);
    CREATE INDEX IF NOT EXISTS idx_dblp_works_author_year ON dblp_works(author_key, year);
    CREATE INDEX IF NOT EXISTS idx_openalex_cache_issn ON openalex_cache(issn);
    CREATE INDEX IF NOT EXISTS idx_openalex_cache_journal_name ON openalex_cache(normalized_journal_name);
    CREATE INDEX IF NOT EXISTS idx_openalex_cache_expires ON openalex_cache(expires_at);
    CREATE INDEX IF NOT EXISTS idx_custom_lists_list_name ON custom_lists(list_name);
    CREATE INDEX IF NOT EXISTS idx_custom_lists_enabled ON custom_lists(enabled);
        """


# Column types of the SQLite schema and what PostgreSQL stores for them. The
# PostgreSQL schema keeps SQLite's storage (timestamps as text in SQLite's
# format, booleans as 0/1), so both backends return the same values.
_PG_TYPE_RULES: list[tuple[str, str]] = [
    (
        r"INTEGER PRIMARY KEY AUTOINCREMENT",
        "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
    ),
    (r"TIMESTAMP DEFAULT CURRENT_TIMESTAMP", f"TEXT DEFAULT ({PG_NOW_TEXT})"),
    (r"\bTIMESTAMP\b", "TEXT"),
    (r"BOOLEAN DEFAULT TRUE", "SMALLINT DEFAULT 1"),
    (r"BOOLEAN NOT NULL DEFAULT FALSE", "SMALLINT NOT NULL DEFAULT 0"),
    (r"BOOLEAN DEFAULT FALSE", "SMALLINT DEFAULT 0"),
    (r"\bBOOLEAN\b", "SMALLINT"),
    (r"\bREAL\b", "DOUBLE PRECISION"),
    (r"\bINTEGER\b", "BIGINT"),
    (r"COLLATE NOCASE", "COLLATE nocase"),
]


def _postgresql_schema_script(sqlite_script: str) -> str:
    """Return the PostgreSQL version of the SQLite schema script.

    The collation ``nocase`` compares text ignoring case, as SQLite's
    ``COLLATE NOCASE`` does.
    """
    script = sqlite_script
    for pattern, replacement in _PG_TYPE_RULES:
        script = re.sub(pattern, replacement, script)
    collation = (
        "CREATE COLLATION IF NOT EXISTS nocase "
        "(provider = icu, locale = 'und-u-ks-level2', deterministic = false);\n"
    )
    return collation + script


def init_database(db_path: Path) -> None:
    """Initialize normalized database schema with version tracking.

    For existing databases, the schema version must match SCHEMA_VERSION exactly.
    Pre-1.0: no migration support — if the schema is outdated, delete the database
    and run sync again.

    Args:
        db_path: Path to the SQLite database file

    Raises:
        SchemaVersionError: If existing database has an incompatible schema version
    """
    pg = postgresql_enabled()
    if pg and os.getpid() in _pg_checked_pids:
        # The server's schema was created or checked earlier in this process.
        return
    _init_database(db_path)
    if pg:
        _pg_checked_pids.add(os.getpid())


# Processes that have created or checked the PostgreSQL schema.
_pg_checked_pids: set[int] = set()


def _init_database(db_path: Path) -> None:
    with get_configured_connection(db_path) as conn:
        cursor = conn.cursor()

        # Check if database already exists
        is_new_db = not _any_table_exists(cursor)

        if not is_new_db:
            # Existing database: version must match. No migration in pre-1.0.
            check_schema_compatibility(db_path)
            return

        # New database - create with current schema
        if postgresql_enabled():
            # Several processes may start on an empty database at once.
            cursor.execute("SELECT pg_advisory_xact_lock(1268)")
            if _any_table_exists(cursor):
                return
            conn.executescript(_postgresql_schema_script(_sqlite_schema_script()))
            # Same transaction: other processes see schema and version together.
            _write_schema_version(conn, SCHEMA_VERSION, _SCHEMA_DESCRIPTION)
            return
        conn.executescript(_sqlite_schema_script())

    # Set initial schema version for new database
    set_schema_version(db_path, SCHEMA_VERSION, _SCHEMA_DESCRIPTION)
