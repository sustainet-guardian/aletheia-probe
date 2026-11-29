# SPDX-License-Identifier: MIT
"""Tests for the \\bibitem parser (synthetic fixtures only)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aletheia_refparse.bibitem import (
    _valid_issn,
    find_bibitems,
    parse_bibitem_file,
)


FIXTURES = Path(__file__).parent / "fixtures"


def test_finds_all_items_in_order() -> None:
    text = (FIXTURES / "sample_bibliography.tex").read_text(encoding="utf-8")
    items = find_bibitems(text)
    assert [item.key for item in items] == ["alpha", "beta", "gamma", "delta"]


def test_comment_lines_are_not_part_of_an_entry() -> None:
    text = (FIXTURES / "sample_bibliography.tex").read_text(encoding="utf-8")
    last = find_bibitems(text)[-1]
    assert "comment line" not in last.raw_text


def test_missing_environment_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "plain.tex"
    path.write_text("No bibliography here.\n", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_bibitem_file(path)


def test_doi_and_italic_journal_from_markup() -> None:
    record = parse_bibitem_file(FIXTURES / "sample_bibliography.tex")
    alpha = record.entries[0]
    assert alpha.key == "alpha"
    assert alpha.fields["doi"] == "10.1234/example.2020.002"
    assert alpha.fields["journal"] == "Journal of Examples"
    assert alpha.field_origin["journal"] == "markup"
    assert alpha.identity_basis == "doi"
    assert alpha.fields["year"] == "2020"
    assert alpha.raw_text is not None and "Journal of Examples" in alpha.raw_text


def test_plain_journal_is_heuristic_and_name_only() -> None:
    record = parse_bibitem_file(FIXTURES / "sample_bibliography.tex")
    beta = record.entries[1]
    assert beta.fields["journal"] == "Some Review"
    assert beta.field_origin["journal"] == "heuristic"
    assert beta.identity_basis == "name_only"


def test_arxiv_identifier_is_not_taken_as_journal() -> None:
    record = parse_bibitem_file(FIXTURES / "sample_bibliography.tex")
    gamma = record.entries[2]
    assert gamma.fields["arxiv_id"] == "2201.12345"
    assert gamma.fields["journal"] is None
    assert gamma.field_origin["journal"] == "absent"
    assert gamma.identity_basis == "arxiv"


def test_nothing_identifying_gives_identity_none(tmp_path: Path) -> None:
    path = tmp_path / "bare.tex"
    path.write_text(
        "\\begin{thebibliography}{1}\n"
        "\\bibitem{bare} Some note without any identifier.\n"
        "\\end{thebibliography}\n",
        encoding="utf-8",
    )
    entry = parse_bibitem_file(path).entries[0]
    assert entry.identity_basis == "none"
    assert entry.fields["journal"] is None


@pytest.mark.parametrize(
    ("digits", "valid"),
    [
        ("01389130", True),  # 0138-9130, a valid ISSN
        ("00280836", True),  # 0028-0836, a valid ISSN
        ("01389131", False),  # wrong check digit
    ],
)
def test_issn_check_digit(digits: str, valid: bool) -> None:
    assert _valid_issn(digits) is valid


def test_invalid_issn_is_not_recorded(tmp_path: Path) -> None:
    path = tmp_path / "bad.tex"
    path.write_text(
        "\\begin{thebibliography}{1}\n"
        "\\bibitem{x} Smith (2021). Title. Journal, 1. ISSN 0138-9131.\n"
        "\\end{thebibliography}\n",
        encoding="utf-8",
    )
    record = parse_bibitem_file(path)
    assert record.entries[0].fields["issn"] is None
