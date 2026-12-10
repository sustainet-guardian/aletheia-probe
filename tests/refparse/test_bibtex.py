# SPDX-License-Identifier: MIT
"""Tests for the BibTeX reader (synthetic fixtures only)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pybtex.scanner import PybtexError  # type: ignore

from aletheia_refparse.bibtex import clean_latex, parse_bib_file


FIXTURES = Path(__file__).parent / "fixtures"


def test_entries_in_file_order_with_keys() -> None:
    record = parse_bib_file(FIXTURES / "sample.bib")
    assert [entry.key for entry in record.entries] == [
        "alpha2020",
        "beta2021",
        "gamma2022",
    ]
    assert record.extraction_method == "bib"


def test_article_with_doi_is_identified_by_doi() -> None:
    entry = parse_bib_file(FIXTURES / "sample.bib").entries[0]
    assert entry.entry_type == "article"
    assert entry.fields["doi"] == "10.1234/example.2020.001"
    assert entry.fields["issn"] == "0138-9130"
    assert entry.identity_basis == "doi"
    assert entry.field_origin["doi"] == "structured"


def test_latex_braces_and_escapes_are_cleaned() -> None:
    entry = parse_bib_file(FIXTURES / "sample.bib").entries[0]
    assert entry.fields["title"] == "A Study of Things & Other Things"


def test_conference_without_doi_is_name_only() -> None:
    entry = parse_bib_file(FIXTURES / "sample.bib").entries[1]
    assert entry.entry_type == "inproceedings"
    assert entry.fields["booktitle"] == "Proceedings of the Example Conference"
    assert entry.identity_basis == "name_only"


def test_arxiv_eprint_is_recorded() -> None:
    entry = parse_bib_file(FIXTURES / "sample.bib").entries[2]
    assert entry.fields["arxiv_id"] == "2201.12345"
    assert entry.identity_basis == "arxiv"


def test_absent_fields_are_null_and_marked_absent() -> None:
    entry = parse_bib_file(FIXTURES / "sample.bib").entries[2]
    assert entry.fields["doi"] is None
    assert entry.field_origin["doi"] == "absent"


def test_source_hash_is_stable() -> None:
    first = parse_bib_file(FIXTURES / "sample.bib").entries[0].source_sha256
    second = parse_bib_file(FIXTURES / "sample.bib").entries[0].source_sha256
    assert first == second
    assert len(first) == 64


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("{A} \\& {B}", "A & B"),
        ("Tilde~here", "Tilde here"),
        ("  spaced   out  ", "spaced out"),
        ("50\\% of \\$5", "50% of $5"),
        ('Zeitschrift f\\"ur Naturforschung c', "Zeitschrift für Naturforschung c"),
        ("Contadur\\'\\ia y administraci\\'on", "Contaduría y administración"),
        ("Fran\\c{c}ois", "François"),
        ('\\"{O}zt\\"urk', "Öztürk"),
        ("M\\o{}ller", "Møller"),
        ("{\\ss}ure", "ßure"),
        ("\\'{E}cole", "École"),
        ('Na\\"{\\i}ve', "Naïve"),
        ("\\usepackage x", "\\usepackage x"),
        # #1290: a dotless i or j without an accent is the plain letter.
        (
            "Revista Mexicana de Astronom{\\i}a y Astrof{\\i}sica",
            "Revista Mexicana de Astronomia y Astrofisica",
        ),
        ("Revista Mexicana de Astronom\\'{\\i}a", "Revista Mexicana de Astronomía"),
        ("\\it Journal", "\\it Journal"),
        # #1289: a command with a braced argument is replaced by the argument.
        (
            "\\emph{see S. S. Razamat,} Geometrization, \\emph{talk} at X",
            "see S. S. Razamat, Geometrization, talk at X",
        ),
        (
            "\\href{https://arxiv.org/abs/2506.20172}{arXiv:2506.20172}",
            "arXiv:2506.20172",
        ),
        ("\\url{http://example.org/a_b}", "http://example.org/a_b"),
        ("\\href{https://doi.org/10.1038/x} {Nature}", "Nature"),
        # Line breaks, control spaces and text symbols.
        ("Phys.\\ Rev.\\ Lett.", "Phys. Rev. Lett."),
        ("Quasioptical\\\\ Propagation", "Quasioptical Propagation"),
        ("{\\textbackslash}apj", "\\apj"),
        ("Genes{\\textbar}Genomes", "Genes|Genomes"),
        # A special letter alone is a macro (\aa is a journal in astronomy).
        ("\\aa", "\\aa"),
        ("{\\aa}rhus", "århus"),
        ("Medd.\\ fr\\aa n Lunds", "Medd. från Lunds"),
        (
            "Global {{Analysis}}\\textendash{{Analysis}}",
            "Global Analysis\u2013Analysis",
        ),
        # Fixed argument counts of LaTeX commands; macros of the document stay.
        ("\\emph{X} {Y}", "X Y"),
        ("\\color{red}{Red} Journal", "Red Journal"),
        ("\\hspace{-1pt}Vision", "Vision"),
        ("\\FOCS{1997}", "\\FOCS 1997"),
        # Escaped LaTeX from reference managers.
        (
            "Computing in Science {\\textbackslash}{\\&} Engineering",
            "Computing in Science & Engineering",
        ),
        ("HPC {\\textbackslash}textbar Altair", "HPC | Altair"),
        ("\\bibinfo{journal}{\\emph{Phys. Rev.}} B", "Phys. Rev. B"),
        ("\\textbf{\\emph{Nested}} Name", "Nested Name"),
        ("\\emph {Spaced} out", "Spaced out"),
        ("The {\\apj{}} Letters", "The \\apj Letters"),
        ("\\textit{Unclosed", "\\textitUnclosed"),
    ],
)
def test_clean_latex(raw: str, expected: str) -> None:
    assert clean_latex(raw) == expected
    # Cleaning twice (ap-arxiv2json, then aletheia-probe json) changes nothing.
    assert clean_latex(expected) == expected


def test_invalid_bibtex_raises_when_relaxed_is_not_allowed(tmp_path: Path) -> None:
    path = tmp_path / "broken.bib"
    path.write_text("@article{broken, title = {unclosed\n", encoding="utf-8")
    with pytest.raises(PybtexError):
        parse_bib_file(path, allow_relaxed=False)


def test_invalid_bibtex_is_read_relaxed_and_marked(tmp_path: Path) -> None:
    path = tmp_path / "broken.bib"
    path.write_text("@article{broken, title = {unclosed\n", encoding="utf-8")
    record = parse_bib_file(path)
    assert record.parse_mode == "relaxed"
    assert record.parse_note is not None
    assert "strict parse failed" in record.parse_note
    assert [entry.key for entry in record.entries] == ["broken"]


def test_valid_bibtex_is_marked_strict() -> None:
    record = parse_bib_file(FIXTURES / "sample.bib")
    assert record.parse_mode == "strict"
    assert record.parse_note is None


def test_windows_1252_bibtex_is_read(tmp_path: Path) -> None:
    path = tmp_path / "cp1252.bib"
    path.write_bytes(
        b"@article{k1, title = {\x91Quoted\x92 title}, journal = {Journal X}, "
        b"year = {2001}}\n"
    )
    record = parse_bib_file(path)
    assert record.parse_mode == "strict"
    assert record.entries[0].fields["journal"] == "Journal X"
    assert record.entries[0].fields["title"] == "‘Quoted’ title"


def test_macro_value_is_marked_macro_and_undefined_is_null(tmp_path: Path) -> None:
    path = tmp_path / "macro.bib"
    path.write_text(
        "@string{jr = {Journal X}}\n"
        "@article{k, journal = jr, title = {T}, publisher = NOPE}\n",
        encoding="utf-8",
    )
    entry = parse_bib_file(path).entries[0]
    assert entry.fields["journal"] == "Journal X"
    assert entry.field_origin["journal"] == "macro"
    assert entry.fields["publisher"] is None
    assert entry.field_origin["publisher"] == "absent"


def test_entry_type_ignores_text_before_the_at_sign(tmp_path: Path) -> None:
    path = tmp_path / "glued.bib"
    path.write_text(
        "@ar@article{k1, title = {First}, year = {2021}}\n"
        "@@ARTICLE{k2, title = {Second}, year = {2022}}\n",
        encoding="utf-8",
    )
    record = parse_bib_file(path)
    assert [entry.entry_type for entry in record.entries] == ["article", "article"]
    assert record.entries[0].fields["title"] == "First"
    assert record.entries[1].fields["title"] == "Second"
