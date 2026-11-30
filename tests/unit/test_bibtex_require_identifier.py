# SPDX-License-Identifier: MIT
"""Tests for the require_identifier option of the BibTeX parser."""

from pathlib import Path

from aletheia_probe.bibtex_parser import BibtexParser


BIB_TEXT = """
@article{nodoi,
    title={Without identifier},
    journal={Journal of Testing},
    author={Doe, John},
    year={2020}
}

@article{withdoi,
    title={With DOI},
    journal={Journal of Testing},
    author={Doe, John},
    year={2021},
    doi={10.1000/withdoi}
}

@article{withissn,
    title={With ISSN},
    journal={Journal of Testing},
    author={Doe, John},
    year={2022},
    issn={1234-5679}
}
"""


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "refs.bib"
    path.write_text(BIB_TEXT, encoding="utf-8")
    return path


def _states(entries: list) -> dict[str, str]:
    return {e.key: e.state for e in entries}


def test_default_keeps_name_only_entries_assessed(tmp_path: Path) -> None:
    """Without the option, an entry with only a venue name stays assessed."""
    entries = BibtexParser.parse_bibtex_file_all(_write(tmp_path))
    assert _states(entries) == {
        "nodoi": "assessed",
        "withdoi": "assessed",
        "withissn": "assessed",
    }


def test_require_identifier_marks_name_only_entries(tmp_path: Path) -> None:
    """With the option, an entry without DOI and ISSN is not assessed by name."""
    entries = BibtexParser.parse_bibtex_file_all(
        _write(tmp_path), require_identifier=True
    )
    states = _states(entries)
    assert states == {
        "nodoi": "no_identifier",
        "withdoi": "assessed",
        "withissn": "assessed",
    }
    nodoi = next(e for e in entries if e.key == "nodoi")
    assert nodoi.journal_name == "Journal of Testing"
    assert nodoi.state_reason == "No DOI or ISSN; the venue name alone is not assessed"


def test_require_identifier_counts_as_skipped(tmp_path: Path) -> None:
    """parse_bibtex_file counts a no_identifier entry as skipped, not as assessed."""
    assessed, skipped, preprints = BibtexParser.parse_bibtex_file(
        _write(tmp_path), require_identifier=True
    )
    assert sorted(e.key for e in assessed) == ["withdoi", "withissn"]
    assert skipped == 1
    assert preprints == 0
