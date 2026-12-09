# SPDX-License-Identifier: MIT
"""Tests for `aletheia-probe summarize` (synthetic records only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from aletheia_probe.cli import main
from aletheia_probe.cli_logic.summarize import (
    PER_FILE_NAME,
    SUMMARY_FILE_NAME,
    RecordClasses,
    record_classes,
    summarize,
)


def _match(name: str, list_type: str, strategy: str, confidence: float) -> dict:
    return {
        "backend_name": name,
        "list_type": list_type,
        "evidence_type": "predatory_list"
        if list_type != "legitimate"
        else "legitimate_list",
        "strategy": strategy,
        "confidence": confidence,
        "entries": [],
    }


def _record(record_id: str, **fields: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "record_id": record_id,
        "arxiv_id": "2601.00001",
        "source_file": "refs.bib",
        "state": "assessed",
        "final_assessment": "legitimate",
        "has_conflict": False,
        "cited": True,
        "cite_count": 1,
        "venue_raw": "Journal A",
        "venue_origin": "structured",
        "issn": None,
        "eissn": None,
        "doi": None,
        "issn_origins": {},
        "doi_venue": None,
        "doi_venue_conflict": False,
        "list_matches": [],
        "backend_results": [],
    }
    record.update(fields)
    return record


def _write(path: Path, records: list[dict[str, Any]], extra: str = "") -> None:
    path.write_text(
        "".join(json.dumps(r) + "\n" for r in records) + extra, encoding="utf-8"
    )


@pytest.fixture
def results(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    _write(
        out / "2601.00001_refs.bib.jsonl",
        [
            _record(
                "a",
                venue_raw="Journal  of Fakes",
                final_assessment="predatory",
                has_conflict=True,
                issn="1234-5678",
                issn_origins={"1234-5678": "citation"},
                list_matches=[
                    _match("bealls", "predatory", "issn", 1.0),
                    _match("scopus", "legitimate", "issn", 1.0),
                ],
                backend_results=[
                    {
                        "backend_name": "bealls",
                        "status": "found",
                        "assessment": "predatory",
                    }
                ],
            ),
            _record(
                "b",
                venue_raw="journal of fakes",
                final_assessment="unknown",
                issn_origins={"0000-0001": "name"},
                list_matches=[
                    _match("bealls", "predatory", "name_issn", 0.95),
                    _match(
                        "kscien_hijacked_journals", "hijacked", "normalized_name", 0.95
                    ),
                ],
            ),
            _record("c", state="not_cited", cited=False, final_assessment=None),
            _record("a", final_assessment="unknown"),  # repeated record id
        ],
        extra='{"record_id": "partial',
    )
    _write(
        out / "2601.00002_main.bbl.jsonl",
        [
            _record(
                "d",
                arxiv_id="2601.00002",
                source_file="main.bbl",
                venue_raw="Journal of Fakes",
                final_assessment="suspicious",
                doi="10.1/x",
                doi_venue={"venue_name": "X", "issns": [], "source": "crossref"},
                list_matches=[_match("bealls", "predatory", "venue_key", 0.85)],
            ),
            _record(
                "e",
                arxiv_id="2601.00002",
                source_file="main.bbl",
                state="duplicate",
                final_assessment=None,
            ),
        ],
    )
    return out


def _rows(summary: dict[str, Any], table: str) -> dict[tuple, int]:
    rows = summary[table]
    return {
        tuple(
            tuple(v) if isinstance(v, list) else v
            for k, v in sorted(r.items())
            if k != "n"
        ): r["n"]
        for r in rows
    }


def test_totals(results: Path, tmp_path: Path) -> None:
    summary = summarize(results, tmp_path / "sum")

    assert summary["files"] == 2
    assert summary["records"] == 5
    assert summary["bad_lines"] == 1
    assert summary["duplicate_records"] == 1
    assert summary["has_conflict"] == 1
    assert _rows(summary, "state") == {
        ("assessed",): 3,
        ("not_cited",): 1,
        ("duplicate",): 1,
    }
    assert _rows(summary, "final_assessment") == {
        ("predatory",): 1,
        ("unknown",): 1,
        ("suspicious",): 1,
    }


def test_negative_list_matches_by_type_and_kind(results: Path, tmp_path: Path) -> None:
    summary = summarize(results, tmp_path / "sum")

    # rows sorted by key name: by, list_type, match
    assert _rows(summary, "list_match") == {
        ("identifier", "predatory", True): 1,
        ("name_only", "predatory", True): 2,
        ("name_only", "hijacked", True): 1,
        (None, "hijacked", False): 2,
    }
    assert _rows(summary, "list_combinations") == {
        (("bealls",),): 2,
        (("bealls", "kscien_hijacked_journals"),): 1,
    }


def test_list_matches_and_confidence(results: Path, tmp_path: Path) -> None:
    summary = summarize(results, tmp_path / "sum")

    matches = _rows(summary, "list_matches")
    # final_assessment, list, list_type, strategy
    assert matches[("predatory", "bealls", "predatory", "issn")] == 1
    assert matches[("unknown", "bealls", "predatory", "name_issn")] == 1
    assert matches[("predatory", "scopus", "legitimate", "issn")] == 1
    assert _rows(summary, "list_match_confidence")[(0.95, "bealls", "name_issn")] == 1


def test_identifier_and_origin_counts(results: Path, tmp_path: Path) -> None:
    summary = summarize(results, tmp_path / "sum")

    assert _rows(summary, "issn_origins") == {
        (("citation",),): 1,
        (("name",),): 1,
        ((),): 1,
    }
    # doi, issn
    assert _rows(summary, "identifiers") == {
        (False, True): 1,
        (False, False): 1,
        (True, False): 1,
    }
    # doi_venue, doi_venue_conflict, final_assessment
    assert _rows(summary, "doi_venue")[(True, False, "suspicious")] == 1
    assert _rows(summary, "backends") == {("predatory", "bealls", "found"): 1}
    # cite_count, outcome: cited records only
    assert _rows(summary, "cite_count") == {
        (1, "predatory"): 1,
        (1, "unknown"): 1,
        (1, "suspicious"): 1,
        (1, "duplicate"): 1,
    }


def test_venue_tables_count_entries_and_files(results: Path, tmp_path: Path) -> None:
    summary = summarize(results, tmp_path / "sum")

    venues = summary["venues"]
    (row,) = venues["predatory_list_match"]
    assert row == {
        "venue": "journal of fakes",
        "spelling": "Journal  of Fakes",
        "entries": 3,
        "files": 2,
    }
    assert [r["entries"] for r in venues["hijacked_list_match"]] == [1]
    assert [r["entries"] for r in venues["predatory"]] == [1]
    assert [r["entries"] for r in venues["suspicious"]] == [1]


def test_per_file_rows_add_up_to_the_totals(results: Path, tmp_path: Path) -> None:
    summary = summarize(results, tmp_path / "sum")

    rows = [
        json.loads(line)
        for line in (tmp_path / "sum" / PER_FILE_NAME).read_text().splitlines()
    ]
    assert [(r["arxiv_id"], r["source_file"]) for r in rows] == [
        ("2601.00001", "refs.bib"),
        ("2601.00002", "main.bbl"),
    ]
    assert sum(r["records"] for r in rows) == summary["records"]
    assert rows[1]["venues"]["predatory_list_match"] == {"journal of fakes": 1}
    on_disk = json.loads((tmp_path / "sum" / SUMMARY_FILE_NAME).read_text())
    assert on_disk == summary


def test_workers_give_the_same_result(results: Path, tmp_path: Path) -> None:
    one = summarize(results, tmp_path / "one")
    two = summarize(results, tmp_path / "two", workers=2)

    assert one == two
    assert (tmp_path / "one" / PER_FILE_NAME).read_bytes() == (
        tmp_path / "two" / PER_FILE_NAME
    ).read_bytes()


def test_command(results: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        main, ["summarize", str(results), "--output", str(tmp_path / "sum")]
    )

    assert result.exit_code == 0, result.output
    assert "2 files, 5 records (1 unreadable lines)" in result.output


def test_empty_directory_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="No .jsonl files"):
        summarize(tmp_path, tmp_path / "sum")


def test_record_classes_of_an_assessed_record() -> None:
    record = _record(
        "x",
        final_assessment="suspicious",
        list_matches=[
            _match("bealls", "predatory", "name_issn", 0.95),
            _match("algerian_ministry", "predatory", "issn", 1.0),
            _match("kscien_hijacked_journals", "hijacked", "aliases", 0.9),
            _match("scopus", "legitimate", "issn", 1.0),
        ],
    )

    classes = record_classes(record)

    assert classes == RecordClasses(
        suspicious=True,
        predatory_list_match="identifier",
        hijacked_list_match="name_only",
        negative_lists=("algerian_ministry", "bealls", "kscien_hijacked_journals"),
    )
    assert classes.venue_classes() == [
        "predatory_list_match",
        "hijacked_list_match",
        "suspicious",
    ]
    assert classes.list_match("hijacked") == "name_only"
    with pytest.raises(ValueError):
        classes.list_match("legitimate")


def test_record_classes_of_other_states_are_empty() -> None:
    record = _record(
        "y",
        state="preprint",
        final_assessment="predatory",
        list_matches=[_match("bealls", "predatory", "issn", 1.0)],
    )

    assert record_classes(record) == RecordClasses()
    assert record_classes(record).venue_classes() == []


def test_records_without_list_matches_are_refused(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    old = _record("old")
    del old["list_matches"]
    _write(out / "2601.00001_refs.bib.jsonl", [old])

    with pytest.raises(ValueError, match="has no list_matches"):
        summarize(out, tmp_path / "sum")
    with pytest.raises(ValueError, match="has no list_matches"):
        record_classes(old)
