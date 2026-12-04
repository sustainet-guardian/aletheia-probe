# SPDX-License-Identifier: MIT
"""Tests for the amsrefs `.bbl` reader."""

from __future__ import annotations

from pathlib import Path

import pytest

from aletheia_refparse.amsrefs import (
    amsrefs_entry_texts,
    amsrefs_to_bibtex,
    has_biblist_environment,
    parse_amsrefs_file,
    parse_amsrefs_text,
)
from aletheia_refparse.cli import _parse_bbl


BBL = """% \\bib, bibdiv, biblist are defined by the amsrefs package.
\\begin{bibdiv}
\\begin{biblist}

\\bib{arbon}{article}{
      author={Arbon, R.},
      author={Bedrossian, J.},
       title={Quantitative {H}ydrodynamic stability},
        date={2024},
     journal={Some Journal},
}

\\bib{aris1956}{article}{
      author={Aris, R.},
       title={On the dispersion},
        date={1956},
      eprint={2404.02412},
  archiveprefix={arXiv},
       pages={67\\ndash 77},
}

\\bib{doe}{book}{
      editor={Doe, J.},
       title={A book},
        date={2001},
        year={2002},
}

\\end{biblist}
\\end{bibdiv}
"""


def test_entries_are_read_with_type_and_key() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    assert record.extraction_method == "amsrefs"
    assert [e.key for e in record.entries] == ["arbon", "aris1956", "doe"]
    assert [e.entry_type for e in record.entries] == ["article", "article", "book"]


def test_repeated_author_fields_are_merged_with_and() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    arbon = record.entries[0]
    assert arbon.fields["authors"] == "Arbon, R. and Bedrossian, J."
    assert arbon.field_origin["authors"] == "structured"


def test_date_is_read_as_year() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    assert record.entries[0].fields["year"] == "2024"
    assert record.entries[0].field_origin["year"] == "structured"


def test_existing_year_wins_over_date() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    assert record.entries[2].fields["year"] == "2002"


def test_editor_is_not_read_as_an_author() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    assert record.entries[2].fields["authors"] is None


def test_title_braces_are_cleaned() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    assert record.entries[0].fields["title"] == "Quantitative Hydrodynamic stability"


def test_raw_text_is_the_original_command() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    raw = record.entries[1].raw_text
    assert raw is not None
    assert raw.startswith("\\bib{aris1956}{article}{")
    assert raw.endswith("}")
    assert "\\ndash" in raw
    assert amsrefs_entry_texts(BBL)["doe"] == record.entries[2].raw_text


def test_conversion_drops_text_outside_the_commands() -> None:
    converted = amsrefs_to_bibtex(BBL)
    assert "biblist" not in converted
    assert converted.count("@") == 3


def test_identity_comes_from_the_eprint_field() -> None:
    record = parse_amsrefs_text(BBL, "main.bbl", "sha")
    assert record.entries[1].identity_basis == "arxiv"


def test_biblist_is_detected() -> None:
    assert has_biblist_environment(BBL)
    assert not has_biblist_environment(
        "\\begin{thebibliography}{1}\n\\end{thebibliography}"
    )


def test_braces_inside_a_value_do_not_end_the_command() -> None:
    text = "\\begin{biblist}\n\\bib{k}{misc}{\n title={A {B} \\{C\\} D},\n date={1999},\n}\n\\end{biblist}\n"
    record = parse_amsrefs_text(text, "x.bbl", "sha")
    assert record.entries[0].fields["title"].startswith("A B ")
    assert record.entries[0].fields["year"] == "1999"


def test_text_without_a_command_is_an_error() -> None:
    with pytest.raises(ValueError, match="no amsrefs"):
        parse_amsrefs_text("\\begin{biblist}\n\\end{biblist}\n", "x.bbl", "sha")


def test_unclosed_command_is_an_error() -> None:
    with pytest.raises(ValueError, match="no closing brace"):
        parse_amsrefs_text("\\bib{k}{article}{\n title={T},\n", "x.bbl", "sha")


def test_file_is_read_and_dispatched_by_the_cli(tmp_path: Path) -> None:
    path = tmp_path / "main.bbl"
    path.write_text(BBL, encoding="utf-8")
    record = parse_amsrefs_file(path)
    assert record.extraction_method == "amsrefs"
    assert record.entries[0].source_file == "main.bbl"
    assert _parse_bbl(path).extraction_method == "amsrefs"
