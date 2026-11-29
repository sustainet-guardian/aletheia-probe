# SPDX-License-Identifier: MIT
"""Tests for the biblatex .bbl reader (synthetic fixture only)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aletheia_refparse.biblatex import parse_biblatex_file, read_group
from aletheia_refparse.cli import bbl2jsonl


FIXTURES = Path(__file__).parent / "fixtures"


def test_entries_and_keys_in_order() -> None:
    record = parse_biblatex_file(FIXTURES / "sample_biblatex.bbl")
    assert [e.key for e in record.entries] == ["doe2020", "poe2021", "moe2022"]
    assert record.extraction_method == "bbl_biblatex"
    assert record.parse_mode == "biblatex"
    assert record.parse_note == "biblatex bbl format 3.2"


def test_journal_doi_and_authors_are_read() -> None:
    entry = parse_biblatex_file(FIXTURES / "sample_biblatex.bbl").entries[0]
    assert entry.entry_type == "article"
    assert entry.fields["journal"] == "Journal of Examples"
    assert entry.fields["doi"] == "10.1234/example.2020.001"
    assert entry.fields["issn"] == "0138-9130"
    assert entry.fields["authors"] == "Doe, Jane and Roe, Richard"
    assert entry.field_origin["doi"] == "structured"
    assert entry.identity_basis == "doi"


def test_braces_and_escapes_are_cleaned() -> None:
    entry = parse_biblatex_file(FIXTURES / "sample_biblatex.bbl").entries[0]
    assert entry.fields["title"] == "A Study of Things & Other Things"


def test_conference_is_name_only() -> None:
    entry = parse_biblatex_file(FIXTURES / "sample_biblatex.bbl").entries[1]
    assert entry.fields["booktitle"] == "Proceedings of the Example Conference"
    assert entry.identity_basis == "name_only"


def test_eprint_with_arxiv_type_is_arxiv_identity() -> None:
    entry = parse_biblatex_file(FIXTURES / "sample_biblatex.bbl").entries[2]
    assert entry.fields["arxiv_id"] == "2201.12345"
    assert entry.identity_basis == "arxiv"


def test_read_group_handles_nested_braces() -> None:
    value, end = read_group("{a {b} c} rest", 0)
    assert value == "a {b} c"
    assert end == 9


def test_unclosed_group_is_an_error() -> None:
    with pytest.raises(ValueError):
        read_group("{open", 0)


def test_file_without_header_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "plain.bbl"
    path.write_text("\\entry{x}{article}{}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_biblatex_file(path)


def test_bbl2jsonl_detects_biblatex(capsys: pytest.CaptureFixture[str]) -> None:
    assert bbl2jsonl([str(FIXTURES / "sample_biblatex.bbl")]) == 0
    assert '"extraction_method":"bbl_biblatex"' in capsys.readouterr().out
