# SPDX-License-Identifier: MIT
"""Tests for texmeta.py (synthetic sources only)."""

from __future__ import annotations

from aletheia_refparse.arxiv import texmeta


def test_words_leave_out_math_keys_and_bibliography() -> None:
    text = (
        "Hello world \\cite{a,b} see Fig.~\\ref{fig:x}. "
        "\\begin{equation} x = y \\end{equation} $a+b$ und Grüße \\textbf{bold text} 3 cats "
        "\\begin{align*} z \\end{align*}"
        "\\begin{thebibliography}{9}\\bibitem{a} Foo Bar\\end{thebibliography}"
    )
    # Hello world see Fig und Grüße bold text cats
    assert texmeta.count_words(text) == 9


def _meta(files: dict[str, str], main: str | None) -> dict:
    return texmeta.document_meta(
        files, {n: len(t.encode()) for n, t in files.items()}, main, sorted(files)
    )


def test_preamble_is_not_body_and_comments_are_removed() -> None:
    files = {
        "main.tex": "\\documentclass{amsart}\n% \\usepackage{old}\n\\usepackage{amsthm}\n"
        "\\title{Many title words}\n\\begin{document}One two\\end{document}\nafter end"
    }
    meta = _meta(files, "main.tex")
    assert meta["documentclass"] == {"name": "amsart", "options": None}
    assert [p["name"] for p in meta["packages"]] == ["amsthm"]
    assert meta["body_words"] == 2


def test_without_main_file_all_used_files_are_body() -> None:
    meta = _meta({"a.tex": "One \\section{Two}", "b.tex": "\\subsection{Three}"}, None)
    assert meta["documentclass"] is None
    assert meta["body_words"] == 3
    assert meta["structure"]["sections"] == 1
    assert meta["structure"]["subsections"] == 1


def test_structure_counts_starred_environments() -> None:
    body = (
        "\\begin{figure*}\\end{figure*}\\begin{table}\\end{table}\\begin{equation*}x\\end{equation*}"
        "\\begin{theorem}\\end{theorem}\\footnote{n}\\chapter{C}"
    )
    meta = _meta({"m.tex": "\\begin{document}" + body + "\\end{document}"}, "m.tex")
    structure = meta["structure"]
    assert (structure["figures"], structure["tables"], structure["equations"]) == (
        1,
        1,
        1,
    )
    assert (structure["theorems"], structure["footnotes"], structure["chapters"]) == (
        1,
        1,
        1,
    )


def test_language_commands_are_listed() -> None:
    files = {
        "m.tex": "\\setmainlanguage[variant=british]{english}\\begin{document}\\selectlanguage{french}\\end{document}"
    }
    assert _meta(files, "m.tex")["language_commands"] == [
        {"command": "setmainlanguage", "language": "english"},
        {"command": "selectlanguage", "language": "french"},
    ]


def test_file_head_is_cut() -> None:
    assert texmeta.file_head("x" * 1000) == "x" * texmeta.MAX_HEAD


def test_begin_and_end_document_inside_macro_definitions_are_not_the_body_bounds() -> (
    None
):
    text = (
        "\\documentclass{article}\\title{T}\n"
        "\\newcommand{\\bd}{\\begin{document}}\\newcommand{\\ed}{\\end{document}}\n"
        "\\bd One two three \\ed"
    )
    meta = _meta({"main.tex": text}, "main.tex")
    assert meta["body_words"] >= 3
