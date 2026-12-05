# SPDX-License-Identifier: MIT
"""Tests for the citation and main-file rules (synthetic sources only)."""

from __future__ import annotations

from aletheia_refparse.citations import analyze, plain_title, raw_title, strip_comments


def test_commented_citation_is_not_counted() -> None:
    result = analyze(
        {"main.tex": "\\begin{document}\n% \\cite{old}\n\\cite{new}\n\\end{document}"}
    )
    assert result.cited_keys == {"new"}


def test_escaped_percent_does_not_start_a_comment() -> None:
    assert strip_comments("50\\% of \\cite{a}") == "50\\% of \\cite{a}"


def test_citation_variants_and_options_are_found() -> None:
    text = "\\begin{document}\\citep[see][p.~3]{a,b} \\citet*{c} \\textcite{d} \\citeauthor{e}\\end{document}"
    result = analyze({"main.tex": text})
    assert result.cited_keys == {"a", "b", "c", "d", "e"}


def test_nocite_keys_and_star_are_separate_from_citations() -> None:
    result = analyze(
        {"main.tex": "\\begin{document}\\nocite{e, f}\\cite{a}\\end{document}"}
    )
    assert result.nocite_keys == {"e", "f"}
    assert result.cited_keys == {"a"}
    assert result.nocite_star is False


def test_nocite_star_is_flagged_and_not_a_key() -> None:
    result = analyze({"main.tex": "\\begin{document}\\nocite{*}\\end{document}"})
    assert result.nocite_star is True
    assert result.nocite_keys == set()


def test_main_file_is_the_one_with_title_when_several_have_begin_document() -> None:
    files = {
        "draft.tex": "\\begin{document}\\cite{x}\\end{document}",
        "paper.tex": "\\title{The Paper}\n\\begin{document}\\end{document}",
    }
    result = analyze(files)
    assert result.main_tex == "paper.tex"
    assert result.main_tex_candidates == ["draft.tex", "paper.tex"]
    assert result.title_raw == "The Paper"


def test_no_main_file_when_several_candidates_have_titles() -> None:
    files = {
        "a.tex": "\\title{A}\\begin{document}\\end{document}",
        "b.tex": "\\title{B}\\begin{document}\\end{document}",
    }
    result = analyze(files)
    assert result.main_tex is None
    assert result.main_tex_candidates == ["a.tex", "b.tex"]
    assert result.title_raw is None
    assert result.files_used == ["a.tex", "b.tex"]


def test_only_files_reachable_by_input_count() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\input{sec/intro}\\end{document}",
        "sec/intro.tex": "\\cite{reached}",
        "unused.tex": "\\cite{not_reached}",
    }
    result = analyze(files)
    assert result.cited_keys == {"reached"}
    assert result.files_used == ["main.tex", "sec/intro.tex"]


def test_include_without_extension_resolves() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\include{part}\\end{document}",
        "part.tex": "\\citep{p}",
    }
    assert analyze(files).cited_keys == {"p"}


def test_subfile_is_followed() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\subfile{sections/intro.tex}\\end{document}",
        "sections/intro.tex": "\\cite{s}",
    }
    assert analyze(files).cited_keys == {"s"}


def test_include_ignores_case_when_no_exact_name_exists() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\include{chapter1}\\end{document}",
        "Chapter1.tex": "\\cite{c}",
    }
    assert analyze(files).cited_keys == {"c"}


def test_exact_name_is_preferred_over_other_case() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\input{Part}\\end{document}",
        "Part.tex": "\\cite{exact}",
        "part.tex": "\\cite{other}",
    }
    assert analyze(files).cited_keys == {"exact"}


def test_title_with_nested_braces_and_escaped_brace() -> None:
    assert (
        raw_title("\\title{A \\emph{Test} of {Braces}}") == "A \\emph{Test} of {Braces}"
    )
    assert raw_title("\\title{Set \\{a\\} here}") == "Set \\{a\\} here"
    assert plain_title("A \\emph{Test} of {Braces}") == "A Test of Braces"


def test_missing_title_is_none() -> None:
    result = analyze({"main.tex": "\\begin{document}\\end{document}"})
    assert result.title_raw is None
    assert result.title_plain is None


def test_no_begin_document_uses_all_tex_files() -> None:
    result = analyze({"a.tex": "\\cite{a}", "b.tex": "\\cite{b}"})
    assert result.main_tex is None
    assert result.cited_keys == {"a", "b"}


def test_bibliography_style_formatting_commands_are_not_citations() -> None:
    text = (
        "\\begin{document}\\bibitem{x} {\\citenamefont {Aaronson}}"
        " \\providecommand \\cite [1]{\\citenamefont{#1}}\\end{document}"
    )
    result = analyze({"main.tex": text})
    assert result.cited_keys == set()


def test_cite_counts_count_commands_per_key() -> None:
    files = {
        "main.tex": "\\begin{document}\\cite{a,b}\\citep{a}\n% \\cite{a}\n"
        "\\input{sec}\\nocite{a,n}\\cite{a,a}\\end{document}",
        "sec.tex": "\\citet{b}",
    }
    result = analyze(files)
    assert result.cite_counts == {"a": 3, "b": 2}
    assert set(result.cite_counts) == result.cited_keys
