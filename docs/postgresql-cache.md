# PostgreSQL Cache

The cache (journal lists, assessment results, DOI venues, OpenAlex statistics,
retraction data) is an SQLite file by default. Optionally it can live on a
PostgreSQL server instead. Nothing changes unless the configuration selects
it.

## When to use it

SQLite allows one writer at a time. With `--workers N` (`json`, `mass-eval`)
every worker process writes assessment results to the cache, and the workers
wait for each other's write lock. A PostgreSQL server accepts concurrent
writers.

On 1,000 submissions of the arXiv 2601 test data (478,936 entries,
`--cited-only`, `--log-level info`, 16 workers, local OpenAlex, Crossref and
OpenCitations), `json --mode assess` took 103 s with the SQLite cache and
70 s with the PostgreSQL cache, starting from the same cache content. The
assessments were the same.

For single assessments, BibTeX files and runs with one process, SQLite is
the simpler choice.

## Switching it on

1. Install the driver with the package extra:

   ```bash
   pip install 'aletheia-probe[postgresql]'
   ```

2. Select the backend and give the connection string (libpq key/value DSN
   or URI). The connection string holds a password, so set it in the
   environment rather than in the configuration file:

   ```bash
   export ALETHEIA_PROBE_CACHE_BACKEND=postgresql
   export ALETHEIA_PROBE_CACHE_PG_DSN='postgresql://aletheia_cache:PASSWORD@db-host:5432/aletheia_cache'
   ```

   or in the configuration file:

   ```yaml
   cache:
     backend: postgresql    # sqlite (default) or postgresql
     pg_pool_size: 4        # connections each process keeps open
   ```

3. Fill the cache with `aletheia-probe sync`. The tool creates its tables on
   first use (schema version as for SQLite); several processes starting at
   the same time create them once.

To switch back, set `cache.backend: sqlite` (or unset
`ALETHEIA_PROBE_CACHE_BACKEND`); the SQLite file at `cache.db_path` is used
again. The two caches are separate: nothing is copied between them.

`db version` works with both backends. `db migrate` and `db reset` work on
the SQLite file only; for the PostgreSQL cache drop its tables on the server
(they are created again on first use, then run `sync`).

## Server requirements

The tool needs one database and one role that owns it. It does not need a
superuser.

| Item | Requirement |
|---|---|
| PostgreSQL | 13 or newer with ICU (the case-insensitive collation `nocase` is created with `provider = icu`) |
| Database | empty, for example `aletheia_cache` |
| Role | owner of the database, `LOGIN`, `CREATE` on schema `public` |
| `max_connections` | at least processes × `pg_pool_size` plus some spare; 32 workers × 4 = 128, so 200 |
| Storage | the SQLite cache of the arXiv runs was 1.4 GB (assessment results 1.0 GB); 20 GB leave room to grow |
| Memory | 8 GB; `shared_buffers` 2 GB, `effective_cache_size` 6 GB, `work_mem` 16 MB, `maintenance_work_mem` 512 MB |
| CPU | 8 cores for 16 workers |
| `synchronous_commit` | `off` is fine: it is a cache, and losing the last writes in a crash costs only their recomputation; keep `fsync` on |

`pg_stat_statements` helps to find slow statements but is not required.

## How it works

The cache code is written against the `sqlite3` interface. With the
PostgreSQL backend each process keeps a pool of `pg_pool_size` connections,
and each statement is translated once (`?` placeholders, `GROUP_CONCAT`,
`LIKE` as `ILIKE`, `COLLATE NOCASE`, `CURRENT_TIMESTAMP` as text) and
prepared once per connection, so the server plans it only once. The schema
keeps SQLite's storage (timestamps as text, booleans as 0/1), so both backends
return the same values. Database errors are raised as the matching `sqlite3`
exceptions.
