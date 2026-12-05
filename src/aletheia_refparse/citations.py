# SPDX-License-Identifier: MIT
"""Citation keys and the main file of a LaTeX submission.

Reads the LaTeX sources of one submission (a mapping from file name to text) and
finds:
  - the main file: the file with \\begin{document}; if several files have it,
    the one with \\title{...} is chosen when exactly one does, otherwise None;
  - the citation keys of all files reachable from the main file via \\input and
    \\include (all .tex files if there is no main file), and for each key the
    number of citation commands that name it;
  - the \\nocite keys, and whether \\nocite{*} is used;
  - the raw and the plain title.

Comments (an unescaped % up to the end of the line) are removed before the
search, so commented-out citations are not counted.

This module is a rule set, not a LaTeX engine. Macros are not expanded, so a
key that is built by a macro is not found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


# Citation commands: \cite, \citep, \citet, \citeauthor, ... and the biblatex
# commands. An optional star and up to two optional arguments may precede the key
# list.
_CITE_COMMANDS = (
    "cite|Cite|citep|Citep|citet|Citet|citealp|citealt|citeauthor|Citeauthor"
    "|citeyear|citeyearpar|citenum|citetext|citetitle|cites|Cites"
    "|textcite|Textcite|textcites|parencite|Parencite|parencites"
    "|autocite|Autocite|autocites|footcite|footcites|supercite|fullcite"
    "|smartcite|Smartcite"
)
# Citation commands with an optional star and up to two optional arguments before
# the key list. Formatting commands of bibliography styles (\citenamefont and
# the like) are not citations and are not matched.
_CITE_RE = re.compile(
    rf"\\(?:{_CITE_COMMANDS})\*?(?:\s*\[[^\]]*\]){{0,2}}\s*\{{([^{{}}]*)\}}"
)
_NOCITE_RE = re.compile(r"\\nocite\s*\{([^{}]*)\}")
_INPUT_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^{}]+)\}")
_BEGIN_DOC = "\\begin{document}"
_TITLE_START = re.compile(r"\\title\s*(?:\[[^\]]*\]\s*)?\{")


@dataclass
class TexAnalysis:
    """What one submission's LaTeX sources say about citations."""

    main_tex: str | None
    main_tex_candidates: list[str]
    title_raw: str | None
    title_plain: str | None
    cited_keys: set[str] = field(default_factory=set)
    # Number of citation commands that name the key. A key named twice in one
    # command counts once. \nocite is not counted.
    cite_counts: dict[str, int] = field(default_factory=dict)
    nocite_keys: set[str] = field(default_factory=set)
    nocite_star: bool = False
    files_used: list[str] = field(default_factory=list)


def strip_comments(text: str) -> str:
    """Remove LaTeX comments: an unescaped % and the rest of its line."""
    out: list[str] = []
    for line in text.splitlines():
        cut = _comment_start(line)
        out.append(line if cut is None else line[:cut])
    return "\n".join(out)


def _comment_start(line: str) -> int | None:
    backslashes = 0
    for index, char in enumerate(line):
        if char == "\\":
            backslashes += 1
            continue
        if char == "%" and backslashes % 2 == 0:
            return index
        backslashes = 0
    return None


def _split_keys(group: str) -> set[str]:
    """Split a key list; keys with a # are macro parameters (e.g. #1), not keys."""
    return {key.strip() for key in group.split(",") if key.strip() and "#" not in key}


def _brace_argument(text: str, open_index: int) -> str | None:
    """Return the text between the brace at open_index and its matching brace."""
    depth = 0
    index = open_index
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2  # an escaped character, such as \{, does not count
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[open_index + 1 : index]
        index += 1
    return None


def raw_title(text: str) -> str | None:
    """Return the argument of \\title{...}, as written, or None."""
    clean = strip_comments(text)
    match = _TITLE_START.search(clean)
    if match is None:
        return None
    argument = _brace_argument(clean, match.end() - 1)
    if argument is None or not argument.strip():
        return None
    return " ".join(argument.split())


def plain_title(title: str | None) -> str | None:
    """Return a title without LaTeX commands and braces, or None."""
    if title is None:
        return None
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", title)
    text = re.sub(r"[{}$~\\^_&%]", " ", text)
    text = " ".join(text.split())
    return text or None


def _match_input(candidates: set[str], members: list[str], fold: bool) -> str | None:
    for member in members:
        normalized = member.removeprefix("./")
        if fold:
            normalized = normalized.lower()
        if normalized in candidates or any(
            normalized.endswith("/" + c) for c in candidates
        ):
            return member
    return None


def _resolve_input(name: str, members: list[str]) -> str | None:
    """Find the member file that an \\input, \\include or \\subfile name refers to.

    An exact match is preferred. If there is none, the match ignores case,
    because a name such as chapter1 may refer to Chapter1.tex.
    """
    wanted = name.strip().removeprefix("./")
    candidates = {wanted, wanted + ".tex"} if not wanted.endswith(".tex") else {wanted}
    exact = _match_input(candidates, members, fold=False)
    if exact is not None:
        return exact
    folded = {c.lower() for c in candidates}
    return _match_input(folded, members, fold=True)


def analyze(files: dict[str, str]) -> TexAnalysis:
    """Analyze the LaTeX sources of one submission.

    Args:
        files: mapping from file name (as in the archive) to the decoded text
            of every .tex file of the submission.
    """
    tex = {
        name: strip_comments(text)
        for name, text in files.items()
        if name.lower().endswith(".tex")
    }
    candidates = sorted(name for name, text in tex.items() if _BEGIN_DOC in text)
    with_title = [name for name in candidates if raw_title(tex[name]) is not None]
    if len(candidates) == 1:
        main: str | None = candidates[0]
    elif len(with_title) == 1:
        main = with_title[0]
    else:
        main = None

    if main is None:
        start = sorted(tex)
    else:
        start = [main]
    seen: list[str] = []
    stack = list(reversed(start))
    while stack:
        name = stack.pop()
        if name in seen or name not in tex:
            continue
        seen.append(name)
        for match in reversed(list(_INPUT_RE.finditer(tex[name]))):
            target = _resolve_input(match.group(1), list(tex))
            if target is not None:
                stack.append(target)

    result = TexAnalysis(
        main_tex=main,
        main_tex_candidates=candidates,
        title_raw=raw_title(tex[main]) if main is not None else None,
        title_plain=None,
        files_used=sorted(seen),
    )
    result.title_plain = plain_title(result.title_raw)
    for name in seen:
        text = tex[name]
        for match in _CITE_RE.finditer(text):
            keys = _split_keys(match.group(1))
            result.cited_keys |= keys
            for key in keys:
                result.cite_counts[key] = result.cite_counts.get(key, 0) + 1
        for match in _NOCITE_RE.finditer(text):
            keys = _split_keys(match.group(1))
            if "*" in keys:
                result.nocite_star = True
            result.nocite_keys |= keys - {"*"}
    return result
