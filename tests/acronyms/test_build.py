# SPDX-License-Identifier: MIT
"""Building the dataset and the report; the `ap-acronym` command."""

from __future__ import annotations

import json
from pathlib import Path

from aletheia_acronyms.build import build_dataset
from aletheia_acronyms.cli import main
from aletheia_acronyms.evidence import Evidence, read_evidence, write_evidence
from aletheia_acronyms.report import render_report


CCS_2021 = "CCS '21: 2021 ACM SIGSAC Conference on Computer and Communications Security"
CCS_2023 = "Proceedings of the 2023 ACM SIGSAC Conference on Computer and Communications Security"
CCS_OLD = "ACM Conference on Computer and Communications Security"


def _dblp(acronym: str, name: str, record: str, count: int = 1) -> Evidence:
    return Evidence(acronym, name, "conference", "dblp", "CC0-1.0", record, count)


def _openalex(acronym: str, name: str, record: str, entity_type: str) -> Evidence:
    return Evidence(acronym, name, entity_type, "openalex", "CC0-1.0", record)


EVIDENCE = [
    # Two editions with the same key, and an older name of the same series
    _dblp("CCS", CCS_2021, "conf/ccs"),
    _dblp("CCS", CCS_2023, "conf/ccs", 2),
    _dblp("CCS", CCS_OLD, "conf/ccs", 3),
    # OpenAlex names the old name as a journal: same venue, mixed type
    _openalex("CCS", CCS_OLD, "S1", "journal"),
    # Another venue with the same acronym
    _openalex(
        "CCS",
        "International Symposium on Community-centric Systems",
        "S2",
        "conference",
    ),
    # Research-only source
    Evidence("CCS", CCS_OLD, "conference", "acl", "CC-BY-4.0", "x"),
]


def test_editions_and_series_form_one_venue_and_all_venues_stay() -> None:
    dataset = build_dataset(EVIDENCE, licenses={"CC0-1.0"})

    [entry] = dataset["acronyms"]
    assert entry["acronym"] == "CCS"
    assert [venue["name"] for venue in entry["venues"]] == [
        CCS_OLD,
        "International Symposium on Community-centric Systems",
    ]
    ccs = entry["venues"][0]
    assert ccs["keys"] == [
        "acm conference on computer and communications security",
        "acm sigsac conference on computer and communications security",
    ]
    assert ccs["entity_types"] == {"conference": 6, "journal": 1}
    assert ccs["evidence"] == {
        "dblp": {"records": 1, "count": 6},
        "openalex": {"records": 1, "count": 1},
    }


def test_license_filter() -> None:
    public = build_dataset(EVIDENCE, licenses={"CC0-1.0"})
    research = build_dataset(EVIDENCE)

    assert public["licenses"] == ["CC0-1.0"]
    assert "acl" not in public["sources"]
    assert research["licenses"] == ["CC-BY-4.0", "CC0-1.0"]
    assert research["acronyms"][0]["venues"][0]["evidence"]["acl"]["count"] == 1


def test_build_is_deterministic() -> None:
    assert build_dataset(EVIDENCE) == build_dataset(list(reversed(EVIDENCE)))


def test_report_lists_ambiguity_and_venue_table() -> None:
    report = render_report(build_dataset(EVIDENCE, {"CC0-1.0"}), ["ccs", "XYZ"])

    assert "- Acronyms with more than one venue: 1" in report
    assert "- Venues typed both conference and journal: 1" in report
    assert f"| {CCS_OLD} | conference/journal | 6 | 1 |" in report
    assert "## XYZ\n\nNot in the dataset." in report


def test_cli_extract_build_report(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence.jsonl"
    write_evidence(evidence, EVIDENCE)
    assert list(read_evidence([evidence])) == EVIDENCE

    dataset = tmp_path / "dataset.json"
    assert (
        main(["build", str(evidence), "--license", "CC0-1.0", "-o", str(dataset)]) == 0
    )
    assert json.loads(dataset.read_text())["format"] == "aletheia-acronyms"

    report = tmp_path / "report.md"
    assert main(["report", str(dataset), "--acronym", "CCS", "-o", str(report)]) == 0
    assert report.read_text().startswith("# Acronym dataset report")


def test_cli_reports_bad_evidence(tmp_path: Path, capsys) -> None:
    evidence = tmp_path / "bad.jsonl"
    evidence.write_text('{"acronym": "X"}\n')
    assert main(["build", str(evidence), "-o", str(tmp_path / "out.json")]) == 1
    assert "bad.jsonl:1" in capsys.readouterr().err


def test_display_name_is_the_clean_form_of_the_strongest_key() -> None:
    """Not an edition name, and not a rarely used older name."""
    evidence = [
        _dblp(
            "AAAI",
            "Thirty-Eighth AAAI Conference on Artificial Intelligence",
            "conf/aaai",
            1,
        ),
        _dblp(
            "AAAI",
            "Thirty-Seventh AAAI Conference on Artificial Intelligence",
            "conf/aaai",
            1,
        ),
        _dblp("AAAI", "AAAI Conference on Artificial Intelligence", "conf/aaai", 1),
        _dblp("AAAI", "National Conference on Artificial Intelligence", "conf/aaai", 2),
    ]
    [venue] = build_dataset(evidence)["acronyms"][0]["venues"]
    assert venue["name"] == "AAAI Conference on Artificial Intelligence"


def test_venue_issns_are_the_union_of_its_evidence(tmp_path: Path) -> None:
    evidence = [
        Evidence(
            "TOSN",
            "ACM Transactions on Sensor Networks",
            "journal",
            "openalex",
            "CC0-1.0",
            "S5",
            1,
            ("1550-4859",),
        ),
        Evidence(
            "TOSN",
            "ACM Transactions on Sensor Networks",
            "journal",
            "openalex",
            "CC0-1.0",
            "S6",
            1,
            ("1550-4867",),
        ),
    ]
    path = tmp_path / "evidence.jsonl"
    write_evidence(path, evidence)
    assert list(read_evidence([path])) == evidence

    [venue] = build_dataset(evidence)["acronyms"][0]["venues"]
    assert venue["issns"] == ["1550-4859", "1550-4867"]
