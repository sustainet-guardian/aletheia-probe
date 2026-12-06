# SPDX-License-Identifier: MIT
"""Citation keys and the main file of a LaTeX submission.

Reads the LaTeX sources of one submission (a mapping from file name to text) and
finds:
  - the main file: the file with \\begin{document}; if several files have it,
    the one with \\title{...} is chosen when exactly one does, otherwise None;
  - the citation keys of all files reachable from the main file via \\input and
    \\include (all .tex files if there is no main file), and for each key the
    number of citation commands that name it;
  - for each key the smallest number of keys in a command that names it, the
    position of its first citation in the text and the section heading above
    that citation; and how often each citation command is used;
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
    # revtex, AAAI/ACL styles, apacite and the cite package
    "|onlinecite|shortcite|shortcites|citeA|citeNP|citeN|citen"
)
# Citation commands with an optional star and up to two optional arguments before
# the key list. Formatting commands of bibliography styles (\citenamefont and
# the like) and \\citetalias (its argument is an alias, not a key) are not
# citations and are not matched.
_CITE_RE = re.compile(
    rf"\\({_CITE_COMMANDS})\*?(?:\s*\[[^\]]*\]){{0,2}}\s*\{{([^{{}}]*)\}}"
)
_NOCITE_RE = re.compile(r"\\nocite\s*\{([^{}]*)\}")
# \input, \include and \subfile with an optional star, and the name either in
# braces or (as TeX allows) bare after white space. Commands that merely start
# with these words (\includegraphics, \inputenc) are not matched.
_INPUT_RE = re.compile(
    r"\\(?:input|include|subfile)(?![A-Za-z@])\*?\s*(?:\{([^{}]+)\}|(?<=\s)([^\s{}\\%$]+))"
)
# \import{dir/}{file} and \subimport{dir/}{file} of the import package.
_IMPORT_RE = re.compile(r"\\(?:sub)?import\*?\s*\{([^{}]*)\}\s*\{([^{}]+)\}")
_BEGIN_DOC = "\\begin{document}"
_TITLE_START = re.compile(r"\\title\s*(?:\[[^\]]*\]\s*)?\{")
_END_DOC = "\\end{document}"
# The text just before a token ends with the start of a macro definition, so the
# token is part of the definition (\newcommand{\bd}{\begin{document}}).
_DEFINITION_START = re.compile(
    r"(?:\\(?:re)?newcommand\*?\s*\{?\\[A-Za-z@]+\}?\s*(?:\[\d\]\s*)*\{"
    r"|\\[gex]?def\s*\\[A-Za-z@]+\s*\{"
    r"|\\let\s*\\[A-Za-z@]+\s*=?\s*)\s*$"
)
# \chapter and \section (with star and short title); \subsection is not a
# section heading here.
_LABEL = re.compile(r"\\label\s*\{[^{}]*\}")
_SECTION_START = re.compile(r"\\(?:chapter|section)\*?\s*(?:\[[^\]]*\]\s*)?\{")
# A heading is kept up to this length.
MAX_HEADING_LENGTH = 200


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
    # Smallest number of keys in a citation command that names the key
    # (1: the key is cited alone at least once).
    cite_group_min: dict[str, int] = field(default_factory=dict)
    # Position of the first citation of the key in the document body
    # (\begin{document} to \end{document}, \input files in place), 0 to 1.
    first_cite_position: dict[str, float] = field(default_factory=dict)
    # Heading of the \chapter or \section above the first citation, None
    # before the first heading.
    first_cite_section: dict[str, str | None] = field(default_factory=dict)
    # Number of uses of each citation command name (without star).
    cite_commands: dict[str, int] = field(default_factory=dict)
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


def _includes(text: str) -> list[tuple[int, int, str]]:
    """Start, end and file name of every include command, in text order.

    Covers \\input, \\include and \\subfile (name in braces or bare) and the
    \\import and \\subimport commands of the import package (directory and file).
    """
    found = []
    for match in _INPUT_RE.finditer(text):
        found.append((match.start(), match.end(), match.group(1) or match.group(2)))
    for match in _IMPORT_RE.finditer(text):
        directory = match.group(1).strip().removeprefix("./").strip("/")
        name = match.group(2).strip().removeprefix("./")
        found.append(
            (match.start(), match.end(), f"{directory}/{name}" if directory else name)
        )
    return sorted(found)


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


def _reading_text(tex: dict[str, str], start: list[str]) -> str:
    """Join the files in reading order: each \\input is replaced by its file.

    A file is inserted once, at its first \\input; later ones are left out.
    """
    inserted: set[str] = set()

    def expand(name: str) -> str:
        inserted.add(name)
        text = tex[name]
        parts: list[str] = []
        last = 0
        for begin, end, include in _includes(text):
            target = _resolve_input(include, list(tex))
            if target is None or target in inserted:
                continue
            parts.append(text[last:begin])
            parts.append(expand(target))
            last = end
        parts.append(text[last:])
        return "".join(parts)

    return "\n".join(expand(name) for name in start if name not in inserted)


def find_outside_definition(text: str, token: str, start: int = 0) -> int:
    """Index of the first token that is not inside a macro definition, or -1."""
    index = text.find(token, start)
    while index >= 0:
        if _DEFINITION_START.search(text[max(0, index - 200) : index]) is None:
            return index
        index = text.find(token, index + 1)
    return -1


def _body_bounds(text: str) -> tuple[int, int]:
    """Start and end of the document body, or of the whole text without one."""
    begin = find_outside_definition(text, _BEGIN_DOC)
    start = 0 if begin < 0 else begin + len(_BEGIN_DOC)
    end = find_outside_definition(text, _END_DOC, start)
    return start, len(text) if end < 0 else end


def _headings(text: str) -> list[tuple[int, str]]:
    """Positions and texts of the \\chapter and \\section headings."""
    headings = []
    for match in _SECTION_START.finditer(text):
        argument = _brace_argument(text, match.end() - 1)
        if argument is None:
            continue
        heading = " ".join(_LABEL.sub(" ", argument).split())[:MAX_HEADING_LENGTH]
        headings.append((match.start(), heading))
    return headings


def _add_citation_details(result: TexAnalysis, text: str) -> None:
    """Count the citation commands of the text and record where keys occur."""
    start, end = _body_bounds(text)
    length = max(end - start, 1)
    headings = _headings(text)
    heading_index = 0
    heading: str | None = None
    for match in _CITE_RE.finditer(text):
        while (
            heading_index < len(headings) and headings[heading_index][0] < match.start()
        ):
            heading = headings[heading_index][1]
            heading_index += 1
        name = match.group(1)
        result.cite_commands[name] = result.cite_commands.get(name, 0) + 1
        keys = _split_keys(match.group(2))
        position = round(min(max((match.start() - start) / length, 0.0), 1.0), 4)
        for key in keys:
            result.cited_keys.add(key)
            result.cite_counts[key] = result.cite_counts.get(key, 0) + 1
            result.cite_group_min[key] = min(
                result.cite_group_min.get(key, len(keys)), len(keys)
            )
            if key not in result.first_cite_position:
                result.first_cite_position[key] = position
                result.first_cite_section[key] = heading


def _children(tex: dict[str, str], name: str) -> set[str]:
    """The files that file `name` includes."""
    members = list(tex)
    targets = (_resolve_input(i, members) for _, _, i in _includes(tex[name]))
    return {t for t in targets if t is not None and t != name}


def _main_candidates(tex: dict[str, str]) -> list[str]:
    """Files that can be the main file of the submission.

    A candidate is a file that no other file includes and that reaches a
    \\begin{document}, in itself or in an included file. The `\\begin{document}`
    is often in an included template file, so the file that holds it is not the
    main file then. If every file is included by another (a cycle), the files
    with their own `\\begin{document}` are the candidates.
    """
    children = {name: _children(tex, name) for name in tex}
    included = set().union(*children.values()) if children else set()
    roots = sorted(name for name in tex if name not in included)

    def reaches(name: str) -> bool:
        seen: set[str] = set()
        stack = [name]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            if find_outside_definition(tex[current], _BEGIN_DOC) >= 0:
                return True
            stack.extend(children[current])
        return False

    if not roots:
        return sorted(
            name
            for name, text in tex.items()
            if find_outside_definition(text, _BEGIN_DOC) >= 0
        )
    return [name for name in roots if reaches(name)]


def _title_of(tex: dict[str, str], main: str | None) -> str | None:
    """Raw title of the main file, also when it comes from an included file."""
    if main is None:
        return None
    return raw_title(tex[main]) or raw_title(_reading_text(tex, [main]))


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
    candidates = _main_candidates(tex)
    with_title = [
        name for name in candidates if raw_title(_reading_text(tex, [name])) is not None
    ]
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
        for _, _, include in reversed(_includes(tex[name])):
            target = _resolve_input(include, list(tex))
            if target is not None:
                stack.append(target)

    result = TexAnalysis(
        main_tex=main,
        main_tex_candidates=candidates,
        title_raw=_title_of(tex, main),
        title_plain=None,
        files_used=sorted(seen),
    )
    result.title_plain = plain_title(result.title_raw)
    _add_citation_details(result, _reading_text(tex, start))
    for name in seen:
        text = tex[name]
        for match in _NOCITE_RE.finditer(text):
            keys = _split_keys(match.group(1))
            if "*" in keys:
                result.nocite_star = True
            result.nocite_keys |= keys - {"*"}
    return result
