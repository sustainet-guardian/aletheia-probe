# SPDX-License-Identifier: MIT
"""`ap-arxiv2json`: arXiv source archives to the normalized input format.

    ap-arxiv2json extract --input DIR --out DIR [--texmeta] [--citations] [--limit N]
    ap-arxiv2json merge OUT_DIR CHUNK_DIR...

`extract` reads every arXiv source tar (`*.tar`) and slim file
(`*.slim.jsonl.xz`) in DIR and writes `submissions.jsonl`, `entries.jsonl` and
`summary.json`; `aletheia-probe json` reads the first two. `merge` merges the
outputs of several extract runs (one per tar) into one set.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from .extract import EXTRACTOR_VERSION, run
from .merge import MergeError, merge


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ap-arxiv2json",
        description="Convert arXiv source archives to the input format of "
        f"aletheia-probe (extractor {EXTRACTOR_VERSION}).",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    extract = commands.add_parser(
        "extract", help="extract all tars and slim files of a directory"
    )
    extract.add_argument(
        "--input",
        type=Path,
        required=True,
        help="directory with arXiv source tars (*.tar) and/or slim files",
    )
    extract.add_argument("--out", type=Path, required=True, help="output directory")
    extract.add_argument(
        "--texmeta",
        action="store_true",
        help="also write texmeta.jsonl (document facts of each submission)",
    )
    extract.add_argument(
        "--citations",
        action="store_true",
        help="also write citations.jsonl (how and where each key is cited)",
    )
    extract.add_argument(
        "--limit", type=int, default=None, help="stop after N submissions (testing)"
    )
    merge_parser = commands.add_parser(
        "merge", help="merge the outputs of several extract runs"
    )
    merge_parser.add_argument("out", type=Path, help="output directory")
    merge_parser.add_argument(
        "chunks", type=Path, nargs="+", help="output directories of extract runs"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run `ap-arxiv2json`.

    Args:
        argv: Command-line arguments (without the program name), or None.

    Returns:
        The exit status.
    """
    args = _parser().parse_args(argv)
    if args.command == "extract":
        if not args.input.is_dir():
            sys.stderr.write(f"ap-arxiv2json: not a directory: {args.input}\n")
            return 1
        summary = run(args.input, args.out, args.limit, args.texmeta, args.citations)
    else:
        try:
            summary = merge(args.out, args.chunks)
        except (MergeError, OSError) as error:
            sys.stderr.write(f"ap-arxiv2json: {error}\n")
            return 1
    sys.stdout.write(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
