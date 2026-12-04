# SPDX-License-Identifier: MIT
"""Tests for the \\bibitem parser (synthetic fixtures only)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aletheia_refparse.bibitem import (
    _valid_issn,
    find_bibitems,
    has_bibitem_environment,
    parse_bibitem_file,
)
from aletheia_refparse.record import Entry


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


def test_plain_journal_without_markup_is_not_guessed() -> None:
    record = parse_bibitem_file(FIXTURES / "sample_bibliography.tex")
    beta = record.entries[1]
    assert beta.fields["journal"] is None
    assert beta.field_origin["journal"] == "absent"
    assert beta.identity_basis == "none"


def test_title_from_bibinfo_markup(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{t} \\bibfield{author}{\\bibinfo{author}{A.~Author}} "
        '\\bibfield{title}{\\bibinfo{title}{{The} Black hole {\\"u}ber}} '
        "\\bibfield{journal}{\\bibinfo{journal}{Phys. Rev.}} (1992).",
    )
    assert entry.fields["title"] == "The Black hole über"
    assert entry.field_origin["title"] == "markup"


def test_title_is_null_without_bibinfo_markup(tmp_path: Path) -> None:
    entry = _one_item(tmp_path, "\\bibitem{u} Smith (2001). A plain title. Journal, 1.")
    assert entry.fields["title"] is None
    assert entry.field_origin["title"] == "absent"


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


def _one_item(tmp_path: Path, body: str) -> Entry:
    path = tmp_path / "one.tex"
    path.write_text(
        "\\begin{thebibliography}{1}\n" + body + "\n\\end{thebibliography}\n",
        encoding="utf-8",
    )
    return parse_bibitem_file(path).entries[0]


def test_bold_volume_after_quoted_title_gives_no_journal(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{btz} M.~Banados, C.~Teitelboim and J.~Zanelli, "
        "``The Black hole,'' Phys.\\ Rev.\\ Lett.\\  {\\bf 69}, 1849 (1992).",
    )
    assert entry.fields["journal"] is None
    assert entry.field_origin["journal"] == "absent"


def test_color_command_is_removed(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{x} K.~Steinberg, {\\color{blue}\\emph{Rev. Sci. Instrum.} "
        "\\textbf{83}, 024704 (2012).}",
    )
    assert entry.fields["journal"] == "Rev. Sci. Instrum."


def test_macro_output_is_not_a_journal(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{m} \\bauthor{\\bsnm{Day}} \\bjournalBMJ \\bvolume299 "
        "\\bpages663--665.",
    )
    assert entry.fields["journal"] is None


def test_long_fragment_is_not_a_journal(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{l} Kolwankar, K.M., Gangal, A.D.: Holder exponents of irregular "
        "signals and local fractional derivatives. Pramana J. Phys. {\\bf 48}, 49 (1997)",
    )
    assert entry.fields["journal"] is None


def test_astronomy_style_plain_journal_is_not_guessed(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{rbl} {Roettiger} K., {Burns} J.~O., 1996, ApJ, 473, 651",
    )
    assert entry.fields["journal"] is None
    assert entry.field_origin["journal"] == "absent"


def test_arxiv_old_style_identifier(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{old} M.~Li, Phys.\\ Lett.\\ B {\\bf 603}, 1 (2004) "
        "[hep-th/0403127].",
    )
    assert entry.fields["arxiv_id"] == "hep-th/0403127"
    assert entry.identity_basis == "arxiv"


def test_italic_title_without_volume_is_not_a_journal(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{bowen} R. Bowen, \\emph{Periodic orbits for hyperbolic flows}, "
        "Amer. J. Math. 94 (1972), pp. 1--30.",
    )
    assert entry.field_origin["journal"] != "markup"


def test_book_title_followed_by_edition_is_not_a_journal(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{dobson} J.~F. Dobson, in {\\em Topics in Condensed Matter "
        "Physics}, edited by M.~P. Das (Nova, 1994).",
    )
    assert entry.fields["journal"] is None


def test_bibinfo_journal_markup(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{na60} Arnaldi, R., \\bibinfo{journal}{Phys. Rev. Lett.} "
        "\\bibinfo{volume}{96}, 2006",
    )
    assert entry.fields["journal"] == "Phys. Rev. Lett."
    assert entry.field_origin["journal"] == "markup"


def test_journal_macro_table(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{momany} Momany, Y., Piotto, G., 2002, \\apjl, 576, L65",
    )
    assert entry.fields["journal"] == "ApJL"
    assert entry.field_origin["journal"] == "macro"


def test_arxiv_identifier_as_macro_argument(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{Lacey15} {Lacey} C.~G., et~al., 2015, preprint "
        "(\\mn@eprint {arXiv} {1509.08473})",
    )
    assert entry.fields["arxiv_id"] == "1509.08473"
    assert entry.identity_basis == "arxiv"


def test_old_style_identifier_with_misspelt_marker(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{M01} A.~Miyazaki, Arxive: gr-qc/0012104.",
    )
    assert entry.fields["arxiv_id"] == "gr-qc/0012104"


def test_preprint_server_name_without_identifier(tmp_path: Path) -> None:
    entry = _one_item(
        tmp_path,
        "\\bibitem{brendle3} S.~Brendle, \\emph{Rotational symmetry of "
        "self-similar solutions to the {R}icci flow}, ArXiv Preprint Server "
        "-- http://arxiv.org, 2012.",
    )
    assert entry.fields["arxiv_id"] is None
    assert entry.identity_basis == "none"


def test_bibitem_with_space_before_optional_label(tmp_path: Path) -> None:
    text = (
        "\\begin{thebibliography}{2}\n"
        "\\bibitem [{\\citenamefont {Asboth}(2024)}]{Asboth2024}%\n"
        "A.~Asboth, Some title, Phys. Rev. Lett. {\\bf 12}, 1 (2024).\n"
        "\\bibitem{Second} B.~Second, Other title (2020).\n"
        "\\end{thebibliography}\n"
    )
    path = tmp_path / "spaced.tex"
    path.write_text(text, encoding="utf-8")
    record = parse_bibitem_file(path)
    assert [entry.key for entry in record.entries] == ["Asboth2024", "Second"]


def test_mcitethebibliography_is_read_like_thebibliography() -> None:
    text = (
        "\\begin{mcitethebibliography}{2}\n"
        "\\bibitem{a} Doe, J. (2020). Title A. \\emph{Journal A}, 1, 2.\n"
        "\\bibitem{b} Roe, R. (2019). Title B.\n"
        "\\end{mcitethebibliography}\n"
    )
    items = find_bibitems(text)
    assert [item.key for item in items] == ["a", "b"]
    assert "mcite" not in items[-1].raw_text
    assert has_bibitem_environment(text)


def test_starred_thebibliography_is_read_like_thebibliography(tmp_path: Path) -> None:
    text = (
        "\\begin{thebibliography*}{2}\n"
        "\\bibitem{a} Doe, J. (2020). Title A. \\emph{Journal A}, 1, 2.\n"
        "\\bibitem{b} Roe, R. (2019). Title B.\n"
        "\\end{thebibliography*}\n"
    )
    items = find_bibitems(text)
    assert [item.key for item in items] == ["a", "b"]
    assert "thebibliography" not in items[-1].raw_text
    assert has_bibitem_environment(text)
    path = tmp_path / "starred.bbl"
    path.write_text(text, encoding="utf-8")
    assert [entry.key for entry in parse_bibitem_file(path).entries] == ["a", "b"]


def test_commented_environment_is_not_an_environment() -> None:
    assert not has_bibitem_environment("% \\begin{thebibliography}{00}\n\\cite{x}")
