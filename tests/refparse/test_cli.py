# SPDX-License-Identifier: MIT
"""Tests for the bib2jsonl and bibitem2jsonl commands (synthetic fixtures only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aletheia_refparse.cli import bib2jsonl, bibitem2jsonl


FIXTURES = Path(__file__).parent / "fixtures"


def test_bib2jsonl_matches_golden_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bib2jsonl([str(FIXTURES / "sample.bib")]) == 0
    expected = (FIXTURES / "sample.bib.expected.jsonl").read_text(encoding="utf-8")
    assert capsys.readouterr().out == expected


def test_bibitem2jsonl_matches_golden_file(
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = str(FIXTURES / "sample_bibliography.tex")
    assert bibitem2jsonl([source]) == 0
    expected_path = FIXTURES / "sample_bibliography.expected.jsonl"
    expected = expected_path.read_text(encoding="utf-8")
    assert capsys.readouterr().out == expected


def test_output_is_one_json_line_with_schema_version() -> None:
    lines = (FIXTURES / "sample.bib.expected.jsonl").read_text(encoding="utf-8")
    assert lines.count("\n") == 1
    data = json.loads(lines)
    assert data["schema_version"] == "1"
    assert len(data["entries"]) == 3


def test_output_file_option(tmp_path: Path) -> None:
    target = tmp_path / "out.jsonl"
    code = bib2jsonl([str(FIXTURES / "sample.bib"), "-o", str(target)])
    assert code == 0
    assert target.read_text(encoding="utf-8") == (
        FIXTURES / "sample.bib.expected.jsonl"
    ).read_text(encoding="utf-8")


def test_missing_file_gives_error_and_status_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = bib2jsonl([str(tmp_path / "does-not-exist.bib")])
    assert code == 1
    assert "does-not-exist.bib" in capsys.readouterr().err


def test_bibitem_file_without_environment_gives_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "plain.tex"
    path.write_text("No bibliography.\n", encoding="utf-8")
    assert bibitem2jsonl([str(path)]) == 1
    assert "thebibliography" in capsys.readouterr().err
