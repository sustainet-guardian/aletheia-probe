# SPDX-License-Identifier: MIT
"""Importing the packages must not create files in the working directory (#1174)."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "module", ["aletheia_probe", "aletheia_probe.cli", "aletheia_acronyms.cli"]
)
def test_import_creates_no_files(tmp_path: Path, module: str) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    subprocess.run([sys.executable, "-c", f"import {module}"], cwd=workdir, check=True)
    assert list(workdir.iterdir()) == []


def test_import_ignores_an_outdated_cache(tmp_path: Path) -> None:
    """A cache of another schema version only matters once it is used."""
    workdir = tmp_path / "work"
    cache_dir = workdir / ".aletheia-probe"
    cache_dir.mkdir(parents=True)
    # A cache of schema version 1, which the current code rejects
    with sqlite3.connect(cache_dir / "cache.db") as conn:
        conn.execute("CREATE TABLE schema_version (version INTEGER)")
        conn.execute("INSERT INTO schema_version VALUES (1)")
    subprocess.run(
        [sys.executable, "-c", "import aletheia_probe, aletheia_acronyms.cli"],
        cwd=workdir,
        env={**os.environ, "ALETHEIA_PROBE_HOME": str(cache_dir)},
        check=True,
    )
    assert [p.name for p in cache_dir.iterdir()] == ["cache.db"]
