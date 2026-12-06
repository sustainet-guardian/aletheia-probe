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


def test_group_min_is_the_smallest_command_that_names_the_key() -> None:
    text = "\\begin{document}\\cite{a,b,c}\\cite{a}\\citep[p.~3]{b,c}\\end{document}"
    result = analyze({"main.tex": text})
    assert result.cite_group_min == {"a": 1, "b": 2, "c": 2}


def test_cite_commands_are_counted_by_name_without_star() -> None:
    text = "\\begin{document}\\cite{a}\\citep*{b}\\citep{a}\\citet{c}\\end{document}"
    result = analyze({"main.tex": text})
    assert result.cite_commands == {"cite": 1, "citep": 2, "citet": 1}


def test_cite_commands_count_commands_without_entry_keys() -> None:
    result = analyze({"main.tex": "\\begin{document}\\cite{}\\cite{#1}\\end{document}"})
    assert result.cite_commands == {"cite": 2}
    assert result.cited_keys == set()


def test_first_cite_position_follows_the_input_files_in_place() -> None:
    files = {
        "main.tex": "\\begin{document}\\cite{a}"
        + "x" * 80
        + "\\input{sec}\\cite{c}\\end{document}",
        "sec.tex": "\\cite{b}",
    }
    result = analyze(files)
    pos = result.first_cite_position
    assert pos["a"] == 0.0
    assert pos["a"] < pos["b"] < pos["c"] < 1.0


def test_first_cite_position_counts_from_the_body() -> None:
    preamble = "\\documentclass{article}" + "y" * 500
    text = (
        preamble + "\\begin{document}\\cite{a}" + "x" * 90 + "\\cite{b}\\end{document}"
    )
    result = analyze({"main.tex": text})
    assert result.first_cite_position["a"] == 0.0
    assert 0.9 < result.first_cite_position["b"] < 1.0


def test_first_cite_section_is_the_heading_above_the_first_citation() -> None:
    text = (
        "\\begin{document}\\cite{a}\\section{Introduction}\\cite{b}"
        "\\section*[Short]{Related\n  Work}\\subsection{Details}\\cite{c,b}"
        "\\chapter{Results}\\cite{d}\\end{document}"
    )
    result = analyze({"main.tex": text})
    assert result.first_cite_section == {
        "a": None,
        "b": "Introduction",
        "c": "Related Work",
        "d": "Results",
    }


def test_a_file_input_twice_is_read_once() -> None:
    files = {
        "main.tex": "\\begin{document}\\input{sec}\\input{sec}\\end{document}",
        "sec.tex": "\\cite{a}",
    }
    result = analyze(files)
    assert result.cite_counts == {"a": 1}
    assert result.cite_commands == {"cite": 1}


def test_include_with_star_is_followed_and_gives_the_heading() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\include*{intro}\\end{document}",
        "intro.tex": "\\section{Introduction}\\cite{k}",
    }
    result = analyze(files)
    assert result.cited_keys == {"k"}
    assert result.first_cite_section["k"] == "Introduction"


def test_input_without_braces_is_followed() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\n\\input intro\n\\end{document}",
        "intro.tex": "\\section{Intro}\\cite{k}",
    }
    result = analyze(files)
    assert result.cited_keys == {"k"}
    assert result.first_cite_section["k"] == "Intro"


def test_input_without_braces_keeps_the_text_after_it_in_place() -> None:
    files = {
        "main.tex": "\\begin{document}\\input sec \\cite{c}\\end{document}",
        "sec.tex": "\\cite{b}",
    }
    pos = analyze(files).first_cite_position
    assert pos["b"] < pos["c"]


def test_commands_that_only_start_with_input_or_include_are_no_includes() -> None:
    files = {
        "main.tex": (
            "\\title{T}\\usepackage[utf8]{inputenc}\\begin{document}"
            "\\includegraphics{fig} \\includeonly{part}\\inputencoding{x}\\end{document}"
        ),
        "fig.tex": "\\cite{no}",
        "part.tex": "\\cite{no2}",
        "x.tex": "\\cite{no3}",
    }
    assert analyze(files).cited_keys == set()


def test_import_of_the_import_package_is_followed() -> None:
    files = {
        "main.tex": (
            "\\title{T}\\begin{document}\\import{./sections/}{intro.tex}"
            "\\import{sections/}{method}\\end{document}"
        ),
        "sections/intro.tex": "\\section{Intro}\\cite{a}",
        "sections/method.tex": "\\section{Method}\\cite{b}",
    }
    result = analyze(files)
    assert result.cited_keys == {"a", "b"}
    assert result.first_cite_section == {"a": "Intro", "b": "Method"}


def test_import_with_an_empty_directory_and_subimport() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\import{}{part}\\subimport{dir}{sub}\\end{document}",
        "part.tex": "\\cite{p}",
        "dir/sub.tex": "\\cite{s}",
    }
    assert analyze(files).cited_keys == {"p", "s"}


def test_begin_document_inside_a_macro_definition_is_not_the_body_start() -> None:
    files = {
        "main.tex": (
            "\\newcommand{\\bd}{\\begin{document}}\\newcommand{\\ed}{\\end{document}}"
            "\\title{T}\\bd text \\cite{a} more text \\ed"
        ),
        "other.tex": "\\cite{b}",
    }
    result = analyze(files)
    assert result.main_tex is None
    assert result.cited_keys == {"a", "b"}


def test_end_document_inside_a_macro_definition_does_not_end_the_body() -> None:
    text = (
        "\\begin{document}\\newcommand{\\ed}{\\end{document}}"
        + "x" * 100
        + "\\cite{a}"
        + "y" * 100
        + "\\end{document}"
    )
    position = analyze({"main.tex": text}).first_cite_position["a"]
    assert 0.4 < position < 0.6


def test_a_real_begin_document_after_macro_definitions_is_found() -> None:
    files = {
        "main.tex": (
            "\\def\\bd{\\begin{document}}\\title{T}\\begin{document}\\cite{a}\\end{document}"
        )
    }
    assert analyze(files).main_tex == "main.tex"


def test_main_file_is_the_file_that_includes_the_template_with_begin_document() -> None:
    files = {
        "paper.tex": "\\documentclass{x}\\input{template}\\section{A}\\cite{a}\\end{document}",
        "template.tex": "\\title{T}\\begin{document}",
    }
    result = analyze(files)
    assert result.main_tex == "paper.tex"
    assert result.main_tex_candidates == ["paper.tex"]
    assert result.cited_keys == {"a"}
    assert result.title_raw == "T"


def test_main_file_candidates_fall_back_to_begin_document_files_in_a_cycle() -> None:
    files = {
        "a.tex": "\\input{b}\\begin{document}\\cite{x}",
        "b.tex": "\\input{a}",
    }
    assert analyze(files).main_tex_candidates == ["a.tex"]


def test_included_file_with_begin_document_is_not_a_candidate() -> None:
    files = {
        "main.tex": "\\title{T}\\begin{document}\\input{part}\\end{document}",
        "part.tex": "\\begin{document}\\cite{a}",
    }
    assert analyze(files).main_tex_candidates == ["main.tex"]


def test_label_in_a_heading_is_not_part_of_first_section() -> None:
    text = "\\begin{document}\\section{Intro\\label{sec:i}}\\cite{a}\\end{document}"
    assert analyze({"main.tex": text}).first_cite_section["a"] == "Intro"


def test_standard_citation_commands_of_common_packages_are_counted() -> None:
    text = (
        "\\begin{document}\\onlinecite{a}\\shortcite{b}\\citeA{c}\\citen{d,e}"
        "\\citetalias{f}\\citenamefont{g}\\end{document}"
    )
    assert analyze({"main.tex": text}).cited_keys == {"a", "b", "c", "d", "e"}
