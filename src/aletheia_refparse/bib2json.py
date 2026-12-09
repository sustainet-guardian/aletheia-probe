# SPDX-License-Identifier: MIT
"""`ap-bib2json`: BibTeX files to the input format of `aletheia-probe json`.

Every `.bib` file becomes one submission of its own. Its ID is the path of the
file relative to the directory given (without `.bib`), or the file name for a
file given directly. The entries are read by the same code as in
`ap-arxiv2json`, so both commands give the same entry lines for the same
`.bib` file. There is no TeX source, so no entry is cited (`cited` false).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from aletheia_refparse.arxiv.extract import write_outputs


Member = tuple[str, str, Callable[[], dict[str, Any]]]


class InputError(ValueError):
    """An input path is missing, is not a .bib file, or two files get the same ID."""


def _record(name: str, data: bytes) -> dict[str, Any]:
    """A record as member.read_member makes it, for one .bib file."""
    return {
        "member": name,
        "member_sha256": hashlib.sha256(data).hexdigest(),
        "member_bytes": len(data),
        "pdf": False,
        "error": None,
        "archive_files": 1,
        "archive_bytes": len(data),
        "files": {Path(name).name: data},
    }


def _member(path: Path, submission_id: str, archive: str, member: str) -> Member:
    def load() -> dict[str, Any]:
        return _record(member, path.read_bytes())

    return (submission_id, archive, load)


def bib_members(paths: Sequence[Path]) -> list[Member]:
    """(ID, archive name, loader) for every .bib file in the given files and directories."""
    found: list[Member] = []
    for path in paths:
        if path.is_dir():
            files = sorted(p for p in path.rglob("*") if p.is_file())
            for file in files:
                if file.suffix.lower() != ".bib":
                    continue
                relative = file.relative_to(path).as_posix()
                found.append(_member(file, relative[:-4], path.name, relative))
        elif path.is_file() and path.suffix.lower() == ".bib":
            found.append(_member(path, path.name[:-4], path.parent.name, path.name))
        else:
            raise InputError(f"not a .bib file or a directory: {path}")
    counts = collections.Counter(member[0] for member in found)
    repeated = sorted(i for i, n in counts.items() if n > 1)
    if repeated:
        raise InputError(f"two .bib files get the same ID: {', '.join(repeated)}")
    if not found:
        raise InputError("no .bib file found")
    return found


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ap-bib2json",
        description=(
            "Convert .bib files into submissions.jsonl and entries.jsonl "
            "(input format of `aletheia-probe json`). Each .bib file is one submission."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        type=Path,
        help=".bib files or directories (searched recursively)",
    )
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run `ap-bib2json`; return the exit status."""
    args = _parser().parse_args(argv)
    try:
        members = bib_members(args.inputs)
    except InputError as error:
        sys.stderr.write(f"ap-bib2json: {error}\n")
        return 1
    summary = write_outputs(members, args.out)
    sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return 0
