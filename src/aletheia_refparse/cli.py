# SPDX-License-Identifier: MIT
"""Command-line entry points: `ap-bib2jsonl`, `ap-bibitem2jsonl` and `ap-bbl2jsonl`.

Each command reads one file and writes one JSON line (schema version 1) to
standard output, or to the file given with `-o`. A file that cannot be read or
parsed gives an error message and exit status 1. Nothing is skipped silently.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from .amsrefs import has_biblist_environment, parse_amsrefs_file
from .bibitem import parse_bibitem_file
from .biblatex import parse_biblatex_file
from .bibtex import decode_bibtex, parse_bib_file
from .record import SourceRecord


def _run(
    argv: Sequence[str] | None,
    prog: str,
    description: str,
    parse: Callable[[Path, bool], SourceRecord],
    *,
    strict_option: bool = False,
) -> int:
    parser = argparse.ArgumentParser(prog=prog, description=description)
    parser.add_argument("input", type=Path, help="file to read")
    parser.add_argument(
        "-o", "--output", type=Path, default=None, help="write here instead of stdout"
    )
    if strict_option:
        parser.add_argument(
            "--strict",
            action="store_true",
            help="fail on a BibTeX file that is not strictly valid (no relaxed fallback)",
        )
    args = parser.parse_args(argv)
    try:
        record = parse(args.input, not bool(getattr(args, "strict", False)))
    except (OSError, ValueError) as error:
        sys.stderr.write(f"{prog}: {args.input}: {error}\n")
        return 1
    except Exception as error:  # parser library errors (e.g. pybtex syntax errors)
        sys.stderr.write(f"{prog}: {args.input}: {type(error).__name__}: {error}\n")
        return 1
    line = record.to_json_line() + "\n"
    if args.output is None:
        sys.stdout.write(line)
    else:
        args.output.write_text(line, encoding="utf-8")
    return 0


def bib2jsonl(argv: Sequence[str] | None = None) -> int:
    """Run the BibTeX to JSON Lines command.

    Args:
        argv: Command-line arguments (without the program name), or None.

    Returns:
        The exit status.
    """
    return _run(
        argv,
        "ap-bib2jsonl",
        "Convert a BibTeX file to one line of normalized JSON.",
        lambda path, allow_relaxed: parse_bib_file(path, allow_relaxed=allow_relaxed),
        strict_option=True,
    )


def bibitem2jsonl(argv: Sequence[str] | None = None) -> int:
    """Run the `\\bibitem` to JSON Lines command.

    Args:
        argv: Command-line arguments (without the program name), or None.

    Returns:
        The exit status.
    """
    return _run(
        argv,
        "ap-bibitem2jsonl",
        "Convert the \\bibitem entries of a .tex or .bbl file to one line of JSON.",
        lambda path, _strict: parse_bibitem_file(path),
    )


def _parse_bbl(path: Path) -> SourceRecord:
    """Read a `.bbl` file: biblatex, amsrefs (biblist) or else bibitem."""
    data = path.read_bytes()
    if b"biblatex bbl format" in data[:400]:
        return parse_biblatex_file(path)
    if has_biblist_environment(decode_bibtex(data)):
        return parse_amsrefs_file(path)
    return parse_bibitem_file(path)


def bbl2jsonl(argv: Sequence[str] | None = None) -> int:
    """Run the command for `.bbl` files (biblatex or BibTeX style).

    Args:
        argv: Command-line arguments (without the program name), or None.

    Returns:
        The exit status.
    """
    return _run(
        argv,
        "ap-bbl2jsonl",
        "Convert a .bbl file to one line of JSON.",
        lambda path, _allow: _parse_bbl(path),
    )
