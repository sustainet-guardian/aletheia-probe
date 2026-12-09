# SPDX-License-Identifier: MIT
"""Document facts of one submission that only the TeX text has.

Used by extract.py for texmeta.jsonl (one line per submission). The
rules are simple text rules, not a LaTeX engine; they are defined in
docs/arxiv2json.md (section "texmeta.jsonl").
"""

from __future__ import annotations

import re
from typing import Any

from aletheia_refparse.citations import find_outside_definition, strip_comments


# Lengths at which texts are cut.
MAX_OPTIONS = 300
MAX_HEAD = 300
MAX_PACKAGES = 300

_BEGIN_DOC = "\\begin{document}"
_END_DOC = "\\end{document}"
_DOCUMENTCLASS = re.compile(r"\\documentclass\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}")
_USEPACKAGE = re.compile(r"\\usepackage\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}")
_BIBSTYLE = re.compile(r"\\bibliographystyle\s*\{([^{}]*)\}")
_LANGUAGE_CMD = re.compile(
    r"\\(setmainlanguage|setdefaultlanguage|selectlanguage)\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}"
)
_THEBIBLIOGRAPHY = re.compile(
    r"\\begin\{thebibliography\}.*?(?:\\end\{thebibliography\}|\Z)", re.DOTALL
)
_MATH = re.compile(r"\$\$.*?\$\$|\$[^$]*\$|\\\[.*?\\\]|\\\(.*?\\\)", re.DOTALL)
_COMMAND = re.compile(r"\\[A-Za-z@]+\*?|\\.")
# Commands whose argument is not running text (keys, labels, file names, URLs).
_NON_TEXT_ARGUMENT = re.compile(
    r"\\(?:label|ref|eqref|autoref|cref|Cref|pageref|begin|end|includegraphics|input|include"
    r"|subfile|url|href|bibliography|bibliographystyle|addbibresource|[A-Za-z]*cite[A-Za-z]*)"
    r"\*?(?:\s*\[[^\]]*\])*\s*\{[^{}]*\}"
)
_WORD = re.compile(r"[^\W\d_]+")

_MATH_ENVS = r"equation|align|gather|multline|eqnarray|flalign"
_MATH_ENV = re.compile(
    rf"\\begin\{{({_MATH_ENVS})(\*?)\}}.*?\\end\{{\1\2\}}", re.DOTALL
)

# Structure counts: name -> pattern. Environments count with and without star.
_ENVIRONMENTS = {
    "figures": r"figure|SCfigure|wrapfigure",
    "tables": r"table|wraptable",
    "equations": _MATH_ENVS,
    "theorems": r"theorem|lemma|proposition|corollary|definition",
    "algorithms": r"algorithm",
}
_COMMANDS = {
    "chapters": r"chapter",
    "sections": r"section",
    "subsections": r"subsection",
    "includegraphics": r"includegraphics",
    "footnotes": r"footnote",
}


def _options(text: str | None) -> str | None:
    if text is None:
        return None
    return " ".join(text.split())[:MAX_OPTIONS]


def _body(text: str) -> str:
    begin = find_outside_definition(text, _BEGIN_DOC)
    start = 0 if begin < 0 else begin + len(_BEGIN_DOC)
    end = find_outside_definition(text, _END_DOC, start)
    return text[start:] if end < 0 else text[start:end]


def count_words(text: str) -> int:
    """Words of running text: without math, commands, braces and thebibliography."""
    text = _THEBIBLIOGRAPHY.sub(" ", text)
    text = _MATH_ENV.sub(" ", text)
    text = _MATH.sub(" ", text)
    text = _NON_TEXT_ARGUMENT.sub(" ", text)
    text = _COMMAND.sub(" ", text)
    return len(_WORD.findall(text))


def _structure(text: str) -> dict[str, int]:
    counts = {}
    for name, envs in _ENVIRONMENTS.items():
        counts[name] = len(re.findall(rf"\\begin\{{(?:{envs})\*?\}}", text))
    for name, command in _COMMANDS.items():
        counts[name] = len(re.findall(rf"\\{command}\*?(?![A-Za-z])", text))
    return counts


def document_meta(
    tex: dict[str, str],
    tex_bytes: dict[str, int],
    main_tex: str | None,
    files_used: list[str],
) -> dict[str, Any]:
    """Document class, packages, language, length and structure of the used TeX files.

    Args:
        tex: decoded text of every .tex file of the submission.
        tex_bytes: size in bytes of every .tex file.
        main_tex: the main file, or None.
        files_used: the files reached from the main file (all if there is none).
    """
    used = {name: strip_comments(tex[name]) for name in files_used if name in tex}
    preamble_source = used.get(main_tex) if main_tex else None
    ordered = ([main_tex] if main_tex in used else []) + sorted(
        n for n in used if n != main_tex
    )

    documentclass = None
    for name in ordered:
        match = _DOCUMENTCLASS.search(used[name])
        if match:
            documentclass = {
                "name": match.group(2).strip(),
                "options": _options(match.group(1)),
            }
            break

    packages: list[dict[str, Any]] = []
    styles: list[str] = []
    languages: list[dict[str, str]] = []
    for name in ordered:
        text = used[name]
        for match in _USEPACKAGE.finditer(text):
            for package in match.group(2).split(","):
                if package.strip() and len(packages) < MAX_PACKAGES:
                    packages.append(
                        {"name": package.strip(), "options": _options(match.group(1))}
                    )
        styles += [m.group(1).strip() for m in _BIBSTYLE.finditer(text)]
        languages += [
            {"command": m.group(1), "language": m.group(2).strip()}
            for m in _LANGUAGE_CMD.finditer(text)
        ]

    # The body: the main file without its preamble, and the other used files.
    body_parts = [_body(preamble_source)] if preamble_source is not None else []
    body_parts += [used[n] for n in ordered if n != main_tex or preamble_source is None]
    body = "\n".join(body_parts)
    structure = _structure(body)
    return {
        "tex_bytes": sum(tex_bytes.get(name, 0) for name in used),
        "body_chars": len(body),
        "body_words": count_words(body),
        "documentclass": documentclass,
        "packages": packages,
        "bibliographystyles": styles,
        "language_commands": languages,
        "structure": structure,
    }


def file_head(text: str) -> str:
    """The first characters of a bibliography file (generator comments and the like)."""
    return text[:MAX_HEAD]
