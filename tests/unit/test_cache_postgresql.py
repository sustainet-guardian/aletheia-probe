# SPDX-License-Identifier: MIT
"""Tests of the optional PostgreSQL cache backend that need no database server."""

import sqlite3
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from aletheia_probe.cache import postgresql
from aletheia_probe.cache.postgresql import (
    PgConnection,
    PgRow,
    _adapt,
    translate_prepared_sql,
    translate_sql,
)
from aletheia_probe.cache.schema import _postgresql_schema_script, _sqlite_schema_script
from aletheia_probe.config import CacheConfig, get_config_manager


class TestTranslateSql:
    """SQLite statements of the cache code in PostgreSQL syntax."""

    def test_placeholders_and_percent(self) -> None:
        assert (
            translate_sql("SELECT a FROM t WHERE b = ? AND c LIKE '%x?'")
            == "SELECT a FROM t WHERE b = %s AND c ILIKE '%%x?'"
        )

    def test_prepared_placeholders_are_numbered(self) -> None:
        assert (
            translate_prepared_sql("SELECT a FROM t WHERE b = ? AND c = '?' AND d = ?")
            == "SELECT a FROM t WHERE b = $1 AND c = '?' AND d = $2"
        )

    def test_group_concat_with_literal_argument(self) -> None:
        sql = (
            "SELECT GROUP_CONCAT(sa.assessment || ':' || ds.name) AS a, "
            "GROUP_CONCAT(DISTINCT jn.name) AS b FROM x"
        )
        assert translate_sql(sql) == (
            "SELECT string_agg(sa.assessment || ':' || ds.name, ',') AS a, "
            "string_agg(DISTINCT jn.name, ',') AS b FROM x"
        )

    def test_nocase_and_current_timestamp(self) -> None:
        translated = translate_sql(
            "UPDATE t SET at = CURRENT_TIMESTAMP WHERE a = ? COLLATE NOCASE"
        )
        assert "COLLATE nocase" in translated
        assert "CURRENT_TIMESTAMP" not in translated
        assert postgresql.PG_NOW_TEXT in translated

    def test_words_containing_like_are_kept(self) -> None:
        assert translate_sql("SELECT likely FROM t") == "SELECT likely FROM t"


class TestRowsAndParameters:
    def test_row_by_index_and_name(self) -> None:
        row = PgRow((1, "Nature"), ("id", "name"))
        assert row[0] == 1
        assert row["name"] == "Nature"
        assert dict(row) == {"id": 1, "name": "Nature"}
        with pytest.raises(IndexError):
            row["missing"]

    def test_booleans_are_stored_as_integers(self) -> None:
        assert _adapt((True, False, 1, "x", None)) == (1, 0, 1, "x", None)
        assert _adapt(None) == ()


class _FakeRawConnection:
    """Records the SQL a PgConnection sends; returns one row for EXECUTE."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, tuple]] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = 0

    def cursor(self) -> MagicMock:
        cursor = MagicMock()

        def execute(sql: str, params: tuple = ()) -> None:
            self.sent.append((sql, params))
            cursor.description = (("id",),) if sql.startswith("EXECUTE") else None
            cursor.rowcount = 1

        cursor.execute.side_effect = execute
        cursor.fetchone.return_value = (7,)
        return cursor

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class TestPgConnection:
    def test_statements_with_parameters_are_prepared_once(self) -> None:
        pytest.importorskip("psycopg2")
        raw = _FakeRawConnection()
        connection = PgConnection(raw)
        for _ in range(3):
            row = connection.execute("SELECT id FROM t WHERE a = ?", ("x",)).fetchone()
        assert row == (7,)
        prepares = [sql for sql, _ in raw.sent if sql.startswith("PREPARE")]
        executes = [entry for entry in raw.sent if entry[0].startswith("EXECUTE")]
        assert prepares == ["PREPARE ap_1 AS SELECT id FROM t WHERE a = $1"]
        assert executes == [("EXECUTE ap_1 (%s)", ("x",))] * 3

    def test_row_factory_gives_named_rows(self) -> None:
        pytest.importorskip("psycopg2")
        connection = PgConnection(_FakeRawConnection())
        connection.row_factory = sqlite3.Row
        row = connection.execute("SELECT id FROM t WHERE a = ?", ("x",)).fetchone()
        assert dict(row) == {"id": 7}

    def test_transaction_statements(self) -> None:
        pytest.importorskip("psycopg2")
        raw = _FakeRawConnection()
        connection = PgConnection(raw)
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("BEGIN TRANSACTION")
        connection.execute("COMMIT")
        connection.execute("ROLLBACK")
        assert raw.sent == []
        assert (raw.commits, raw.rollbacks) == (1, 1)

    def test_errors_are_raised_as_sqlite_errors(self) -> None:
        psycopg2 = pytest.importorskip("psycopg2")
        raw = _FakeRawConnection()
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.IntegrityError("duplicate key")
        raw.cursor = lambda: cursor  # type: ignore[method-assign]
        with pytest.raises(sqlite3.IntegrityError, match="duplicate key"):
            PgConnection(raw).execute("CREATE TEMP TABLE x (a TEXT)")


class TestSchema:
    def test_postgresql_schema_keeps_sqlite_storage(self) -> None:
        script = _postgresql_schema_script(_sqlite_schema_script())
        assert "AUTOINCREMENT" not in script
        assert "BOOLEAN" not in script
        assert "COLLATE NOCASE" not in script
        assert "CREATE COLLATION IF NOT EXISTS nocase" in script
        assert "TIMESTAMP" not in script.replace("CURRENT_TIMESTAMP", "")
        # Referenced tables are created first (PostgreSQL checks at once).
        assert script.index("TABLE IF NOT EXISTS data_sources") < script.index(
            "TABLE IF NOT EXISTS journals"
        )
        assert script.index("TABLE IF NOT EXISTS journals") < script.index(
            "TABLE IF NOT EXISTS journal_names"
        )


class TestConfiguration:
    def test_sqlite_is_the_default(self) -> None:
        assert CacheConfig().backend == "sqlite"
        assert postgresql.postgresql_enabled() is False

    def test_unknown_backend_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            CacheConfig(backend="mysql")

    def test_backend_and_dsn_from_environment(self, monkeypatch) -> None:
        monkeypatch.setenv("ALETHEIA_PROBE_CACHE_BACKEND", "postgresql")
        monkeypatch.setenv("ALETHEIA_PROBE_CACHE_PG_DSN", "postgresql://u:secret@h/db")
        monkeypatch.setenv("ALETHEIA_PROBE_CACHE_PG_POOL_SIZE", "2")
        cache = get_config_manager(force_reload=True).load_config().cache
        assert postgresql.postgresql_enabled() is True
        assert cache.pg_pool_size == 2
        assert "secret" not in repr(cache)
        assert postgresql._dsn() == "postgresql://u:secret@h/db"

    def test_missing_dsn_is_reported(self, monkeypatch) -> None:
        monkeypatch.setenv("ALETHEIA_PROBE_CACHE_BACKEND", "postgresql")
        get_config_manager(force_reload=True)
        with pytest.raises(RuntimeError, match="ALETHEIA_PROBE_CACHE_PG_DSN"):
            postgresql._dsn()

    def test_missing_driver_is_reported(self, monkeypatch) -> None:
        monkeypatch.setitem(__import__("sys").modules, "psycopg2", None)
        with pytest.raises(RuntimeError, match="'postgresql' extra"):
            postgresql._import_psycopg2()
