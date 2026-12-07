# SPDX-License-Identifier: MIT
"""Optional PostgreSQL backend of the cache.

The cache code is written against the ``sqlite3`` connection interface. With
``cache.backend: postgresql`` the cache connections come from this module
instead: a connection of a per-process pool, wrapped so that it offers the
part of the ``sqlite3`` interface the cache code uses (``execute``,
``executemany``, ``cursor``, ``row_factory = sqlite3.Row``, ``commit``,
``rollback``). The SQL is translated once per statement text:

- ``?`` placeholders become ``%s``, literal ``%`` becomes ``%%``;
- ``GROUP_CONCAT(x)`` becomes ``string_agg(x, ',')``;
- ``LIKE`` becomes ``ILIKE`` (SQLite's ``LIKE`` ignores ASCII case);
- ``COLLATE NOCASE`` names the case-insensitive collation ``nocase`` the
  schema creates;
- ``CURRENT_TIMESTAMP`` and ``datetime('now')`` give the text SQLite stores;
- ``PRAGMA`` statements and ``BEGIN TRANSACTION`` do nothing, ``COMMIT`` and
  ``ROLLBACK`` end the transaction of the connection.

The schema stores what SQLite stores (timestamps as text, booleans as 0/1),
so values read back are the same with both backends. Errors are raised as
the matching ``sqlite3`` exceptions so the existing error handling applies.

``psycopg2`` is imported only when the backend is used; it is in the
``postgresql`` extra of the package.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import weakref
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from ..config import get_config_manager


# Text of the current time in the format SQLite's CURRENT_TIMESTAMP gives.
PG_NOW_TEXT = "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"

# Statements prepared on each pooled connection: SQL text -> statement name.
# PostgreSQL then parses and plans a statement once per connection instead of
# at every call; for the short indexed lookups of the cache that work costs
# more than running them.
_prepared: weakref.WeakKeyDictionary[Any, dict[str, str]] = weakref.WeakKeyDictionary()
MAX_PREPARED_STATEMENTS = 256
_PREPARABLE = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b", re.I)

_pool_lock = threading.Lock()
_pool: Any = None
_pool_pid: int | None = None


def postgresql_enabled() -> bool:
    """Return whether the configuration selects the PostgreSQL cache."""
    return bool(get_config_manager().load_config().cache.backend == "postgresql")


def _import_psycopg2() -> Any:
    try:
        import psycopg2
        import psycopg2.extras
        import psycopg2.pool
    except ImportError as e:
        raise RuntimeError(
            "cache.backend is 'postgresql' but psycopg2 is not installed; "
            "install aletheia-probe with the 'postgresql' extra"
        ) from e
    return psycopg2


def _dsn() -> str:
    dsn = get_config_manager().load_config().cache.pg_dsn
    if dsn is None or not dsn.get_secret_value():
        raise RuntimeError(
            "cache.backend is 'postgresql' but no connection string is set; "
            "set the environment variable ALETHEIA_PROBE_CACHE_PG_DSN"
        )
    return dsn.get_secret_value()


def _get_pool() -> Any:
    """Return the connection pool of this process, creating it on first use."""
    global _pool, _pool_pid
    with _pool_lock:
        if _pool is None or _pool_pid != os.getpid():
            psycopg2 = _import_psycopg2()
            size = get_config_manager().load_config().cache.pg_pool_size
            try:
                _pool = psycopg2.pool.ThreadedConnectionPool(1, size, _dsn())
            except psycopg2.Error as e:
                raise _as_sqlite_error(e) from e
            _pool_pid = os.getpid()
        return _pool


def close_pool() -> None:
    """Close all connections of this process's pool (tests, shutdown)."""
    global _pool, _pool_pid
    with _pool_lock:
        if _pool is not None and _pool_pid == os.getpid():
            _pool.closeall()
        _pool = None
        _pool_pid = None


def _as_sqlite_error(error: Exception) -> sqlite3.Error:
    """Return the sqlite3 exception that matches a psycopg2 exception."""
    import psycopg2

    message = str(error).strip()
    if isinstance(error, psycopg2.IntegrityError):
        return sqlite3.IntegrityError(message)
    if isinstance(error, psycopg2.OperationalError):
        return sqlite3.OperationalError(message)
    if isinstance(error, psycopg2.ProgrammingError):
        return sqlite3.OperationalError(message)
    return sqlite3.DatabaseError(message)


_GROUP_CONCAT = re.compile(r"GROUP_CONCAT\(\s*(DISTINCT\s+)?([^()]*?)\s*\)", re.I)
_LIKE = re.compile(r"(?<![A-Za-z_])LIKE(?![A-Za-z_])", re.I)
_NOCASE = re.compile(r"COLLATE\s+NOCASE", re.I)
_NOW = re.compile(r"CURRENT_TIMESTAMP|datetime\(\s*'now'\s*\)", re.I)
_CONTROL = re.compile(
    r"^\s*(PRAGMA\b|BEGIN(\s+TRANSACTION)?\s*;?\s*$|COMMIT\s*;?\s*$|ROLLBACK\s*;?\s*$)",
    re.I,
)


def _split_literals(sql: str) -> list[tuple[bool, str]]:
    """Split SQL into (is_literal, text) parts at single-quoted string literals."""
    parts: list[tuple[bool, str]] = []
    i = 0
    start = 0
    while i < len(sql):
        if sql[i] == "'":
            if start < i:
                parts.append((False, sql[start:i]))
            j = i + 1
            while j < len(sql):
                if sql[j] == "'":
                    if j + 1 < len(sql) and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            parts.append((True, sql[i : j + 1]))
            i = start = j + 1
        else:
            i += 1
    if start < len(sql):
        parts.append((False, sql[start:]))
    return parts


@lru_cache(maxsize=1024)
def translate_sql(sql: str) -> str:
    """Translate one SQLite statement of the cache code to PostgreSQL.

    Placeholders become ``%s`` for psycopg2's parameter formatting.
    """
    return _translate(sql, prepared=False)


@lru_cache(maxsize=1024)
def translate_prepared_sql(sql: str) -> str:
    """Translate a statement to the body of ``PREPARE``: placeholders ``$1``, ``$2`` ..."""
    return _translate(sql, prepared=True)


def _translate(sql: str, prepared: bool) -> str:
    # Before the split: an argument may contain a string literal.
    sql = _GROUP_CONCAT.sub(
        lambda m: f"string_agg({m.group(1) or ''}{m.group(2)}, ',')", sql
    )
    out = []
    parameter_count = 0
    for is_literal, text in _split_literals(sql):
        if is_literal:
            out.append(text if prepared else text.replace("%", "%%"))
            continue
        if prepared:
            pieces = text.split("?")
            text = pieces[0]
            for piece in pieces[1:]:
                parameter_count += 1
                text += f"${parameter_count}{piece}"
        else:
            text = text.replace("%", "%%").replace("?", "%s")
        text = _LIKE.sub("ILIKE", text)
        text = _NOCASE.sub("COLLATE nocase", text)
        text = _NOW.sub(PG_NOW_TEXT, text)
        out.append(text)
    return "".join(out)


def _adapt(params: Sequence[Any] | None) -> tuple[Any, ...]:
    """Store booleans as 0/1, as SQLite does."""
    if not params:
        return ()
    return tuple(int(p) if isinstance(p, bool) else p for p in params)


class PgRow(tuple):  # type: ignore[type-arg]
    """A result row with access by index and by column name (like sqlite3.Row)."""

    _columns: tuple[str, ...] = ()

    def __new__(cls, values: Sequence[Any], columns: tuple[str, ...]) -> PgRow:
        row = super().__new__(cls, values)
        row._columns = columns
        return row

    def keys(self) -> list[str]:
        return list(self._columns)

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._columns.index(key))
            except ValueError:
                raise IndexError(f"No item with that key: {key}") from None
        return tuple.__getitem__(self, key)


class PgCursor:
    """A psycopg2 cursor with the sqlite3 cursor interface the cache code uses."""

    def __init__(self, connection: PgConnection) -> None:
        self._connection = connection
        self._cursor = connection.raw.cursor()
        self.rowcount = -1
        self.lastrowid: int | None = None

    @property
    def description(self) -> Any:
        return self._cursor.description

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> PgCursor:
        control = _CONTROL.match(sql)
        if control:
            word = control.group(1).split()[0].upper().rstrip(";")
            if word == "COMMIT":
                self._connection.commit()
            elif word == "ROLLBACK":
                self._connection.rollback()
            self.rowcount = -1
            return self
        import psycopg2

        values = _adapt(params)
        try:
            name = self._prepare(sql) if values and _PREPARABLE.match(sql) else None
            if name is not None:
                placeholders = ", ".join(["%s"] * len(values))
                self._cursor.execute(f"EXECUTE {name} ({placeholders})", values)
            else:
                self._cursor.execute(translate_sql(sql), values)
        except psycopg2.Error as e:
            raise _as_sqlite_error(e) from e
        self.rowcount = self._cursor.rowcount
        return self

    def _prepare(self, sql: str) -> str | None:
        """Return the name of ``sql`` prepared on this connection, preparing it once.

        Returns None once a connection holds MAX_PREPARED_STATEMENTS (statements
        with a varying number of placeholders, ``IN (?, ?, ...)``, are distinct
        texts); such a statement is then sent unprepared.
        """
        raw = self._connection.raw
        statements = _prepared.setdefault(raw, {})
        name = statements.get(sql)
        if name is None:
            if len(statements) >= MAX_PREPARED_STATEMENTS:
                return None
            name = f"ap_{len(statements) + 1}"
            self._cursor.execute(f"PREPARE {name} AS {translate_prepared_sql(sql)}")
            statements[sql] = name
        return name

    def executemany(self, sql: str, seq_of_params: Any) -> PgCursor:
        import psycopg2
        import psycopg2.extras

        rows = [_adapt(p) for p in seq_of_params]
        try:
            psycopg2.extras.execute_batch(
                self._cursor, translate_sql(sql), rows, page_size=500
            )
        except psycopg2.Error as e:
            raise _as_sqlite_error(e) from e
        # execute_batch reports only the last page; sqlite3 reports the sum
        self.rowcount = len(rows) if rows else 0
        return self

    def executescript(self, script: str) -> PgCursor:
        import psycopg2

        try:
            self._cursor.execute(script)
        except psycopg2.Error as e:
            raise _as_sqlite_error(e) from e
        return self

    def _wrap(self, row: Any) -> Any:
        if row is None or self._connection.row_factory is None:
            return row
        columns = tuple(d[0] for d in self._cursor.description)
        return PgRow(row, columns)

    def fetchone(self) -> Any:
        if self._cursor.description is None:
            return None
        return self._wrap(self._cursor.fetchone())

    def fetchall(self) -> list[Any]:
        if self._cursor.description is None:
            return []
        rows = self._cursor.fetchall()
        if self._connection.row_factory is None:
            return list(rows)
        columns = tuple(d[0] for d in self._cursor.description)
        return [PgRow(row, columns) for row in rows]

    def fetchmany(self, size: int = 1) -> list[Any]:
        if self._cursor.description is None:
            return []
        return [self._wrap(row) for row in self._cursor.fetchmany(size)]

    def __iter__(self) -> Iterator[Any]:
        return iter(self.fetchall())

    def close(self) -> None:
        self._cursor.close()


class PgConnection:
    """A pooled psycopg2 connection with the sqlite3 interface the cache uses."""

    def __init__(self, raw: Any) -> None:
        self.raw = raw
        self.row_factory: Any = None

    def cursor(self) -> PgCursor:
        return PgCursor(self)

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> PgCursor:
        return self.cursor().execute(sql, params)

    def executemany(self, sql: str, seq_of_params: Any) -> PgCursor:
        return self.cursor().executemany(sql, seq_of_params)

    def executescript(self, script: str) -> PgCursor:
        return self.cursor().executescript(script)

    def commit(self) -> None:
        import psycopg2

        try:
            self.raw.commit()
        except psycopg2.Error as e:
            raise _as_sqlite_error(e) from e

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        """Do nothing: the connection goes back to the pool at the end of the block."""


@contextmanager
def pg_connection() -> Iterator[PgConnection]:
    """Yield a pooled connection; commit on success, roll back on error."""
    import psycopg2

    pool = _get_pool()
    try:
        raw = pool.getconn()
    except psycopg2.Error as e:
        raise _as_sqlite_error(e) from e
    connection = PgConnection(raw)
    broken = False
    try:
        yield connection
        connection.commit()
    except BaseException:
        try:
            raw.rollback()
        except psycopg2.Error:
            broken = True
        raise
    finally:
        pool.putconn(raw, close=broken or bool(raw.closed))
