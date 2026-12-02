# Scripts Directory

This directory contains utility scripts for development, testing, and analysis.

## Quality Assurance Scripts

### `run-quality-checks.sh`

Pre-commit quality checks script that runs all code quality checks executed in CI/CD.

**Usage:**
```bash
./scripts/run-quality-checks.sh
```

**What it does:**
1. **Ruff linting** - Checks code for style and common issues
2. **Ruff format check** - Verifies code formatting consistency
3. **Mypy type checking** - Validates type annotations with strict mode
4. **Pytest with coverage** - Runs all tests with coverage reporting

**When to use:**
- Before committing code changes
- Before creating a pull request
- To ensure your changes will pass CI/CD checks

**Exit codes:**
- `0` - All checks passed
- `1` - One or more checks failed

The script provides colored output showing the status of each check and a final summary.

### `scan-dependencies.sh`

Scans the packages of the current Python environment for known vulnerabilities with `safety`.

**Usage:**
```bash
./scripts/scan-dependencies.sh            # uses "python" on PATH
PYTHON=venv/bin/python ./scripts/scan-dependencies.sh
```

`safety` is not a project dependency. The script installs it into a temporary virtual environment and passes it a frozen package list of the scanned environment. Installed alongside the project, `safety`'s own dependency pins (e.g. `filelock<4.0`) would hold packages back on vulnerable versions and make the scan report the scanner's own dependencies. Extra arguments are passed to `safety check` (CI uses `--json --output safety-report.json`).

### `validate_setup.sh`

Validates the development environment setup.

## Analysis Scripts

### `analyze_retraction_data.py`

Python script for analyzing retraction data patterns.

### `test_openalex_integration.py`

Integration testing script for OpenAlex API interactions.

### `venue_resolution_benchmark.py`

Measures how well venue names alone resolve to the right venue, without a
hand-maintained answer list: the reference answer comes from each entry's
DOI (Crossref: journal ISSN, or proceedings title and event). aletheia-probe
is given only the venue name and its match is compared with that answer.

```bash
python scripts/venue_resolution_benchmark.py select CORPUS_DIR -o testset.jsonl --limit 1000
python scripts/venue_resolution_benchmark.py reference testset.jsonl -o reference.jsonl
python scripts/venue_resolution_benchmark.py measure testset.jsonl --reference reference.jsonl -o results.jsonl
python scripts/venue_resolution_benchmark.py compare results-before.jsonl results-after.jsonl -v
```

- `select` reads `.bib` files (and `aletheia_refparse` JSONL) and keeps one
  entry with a DOI per distinct venue string, the most frequent first;
  preprints are skipped. Deterministic for the same input and `--seed`.
- `reference` looks up each DOI in a local PostgreSQL database of a Crossref
  public data file (tables `crossref_work`, `crossref_title_variant`,
  `crossref_journal`), so the answers come from one fixed snapshot. It needs
  `psycopg` (`pip install "psycopg[binary]"`) and connects with
  `CROSSREF_PGHOST`, `CROSSREF_PGPORT`, `CROSSREF_PGDATABASE`,
  `CROSSREF_PGUSER` and `CROSSREF_PGPASSWORD`; unset ones fall back to
  libpq's defaults. Besides the DOI's ISSNs, each answer lists the other
  ISSNs of its journal title (`title_issns`): those under which the same
  publisher published works whose most frequent container title is the same
  (Physical Review B has seven, from 1970 to today).
- `measure` runs the BibTeX venue name through the dispatcher. By default
  the live API backends and the OpenAlex ISSN lookup are skipped, and `doaj`
  answers from the synced DOAJ data (`DOAJ_MODE=local`): fast and
  repeatable. `--with-api` includes the API backends and the DOAJ API.
- Judgements: `correct`/`wrong` by ISSN (the DOI's and its title's, so a
  journal that changed its ISSN is still `correct`); `plausible`/`doubtful`
  by name for proceedings without ISSN (word overlap with the proceedings
  title or event name, or the event acronym); `not_found`; `no_reference`
  (DOI not in the Crossref snapshot).

## Notes

- All shell scripts are executable (`chmod +x`)
- Scripts should be run from the project root directory
- Python scripts require the development environment to be activated
