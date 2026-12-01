# SPDX-License-Identifier: MIT
"""Command line: `ap-acronym extract|build|report`.

    ap-acronym extract dblp dblp.xml.gz -o dblp.jsonl
    ap-acronym extract openalex openalex-sources/ -o openalex.jsonl
    ap-acronym extract acl acl-anthology/ -o acl.jsonl
    ap-acronym build dblp.jsonl openalex.jsonl --license CC0-1.0 -o dataset.json
    ap-acronym report dataset.json --acronym CCS --acronym ICML

`extract` writes evidence, `build` groups it into a dataset (optionally only
evidence under the given licenses), `report` renders a Markdown review
report.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from .build import build_dataset
from .evidence import Evidence, read_evidence, write_evidence
from .report import render_report
from .sources import acl, dblp, openalex


EXTRACTORS: dict[str, Callable[[Path], Iterator[Evidence]]] = {
    "acl": acl.extract,
    "dblp": dblp.extract,
    "openalex": openalex.extract,
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ap-acronym", description="Build venue acronym datasets."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    extract = commands.add_parser("extract", help="extract evidence from a source")
    extract.add_argument("source", choices=sorted(EXTRACTORS))
    extract.add_argument(
        "input",
        type=Path,
        help=(
            "dblp: dblp.xml.gz; openalex: directory of the sources snapshot; "
            "acl: directory with anthology.bib.gz and venues.json"
        ),
    )
    extract.add_argument("-o", "--output", type=Path, required=True)

    build = commands.add_parser("build", help="build a dataset from evidence")
    build.add_argument("evidence", type=Path, nargs="+")
    build.add_argument(
        "--license",
        dest="licenses",
        action="append",
        help="include only evidence under this SPDX license (repeatable)",
    )
    build.add_argument("-o", "--output", type=Path, required=True)

    report = commands.add_parser("report", help="render a review report")
    report.add_argument("dataset", type=Path)
    report.add_argument(
        "--acronym",
        dest="acronyms",
        action="append",
        default=[],
        help="show all venues of this acronym (repeatable)",
    )
    report.add_argument("-o", "--output", type=Path, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run `ap-acronym`; return the exit status."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "extract":
            count = write_evidence(args.output, EXTRACTORS[args.source](args.input))
            print(f"{count:,} evidence written to {args.output}", file=sys.stderr)
        elif args.command == "build":
            dataset = build_dataset(read_evidence(args.evidence), args.licenses)
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(dataset, f, ensure_ascii=False, indent=1)
                f.write("\n")
            print(
                f"{len(dataset['acronyms']):,} acronyms written to {args.output}",
                file=sys.stderr,
            )
        else:
            with open(args.dataset, encoding="utf-8") as f:
                text = render_report(json.load(f), args.acronyms)
            if args.output:
                args.output.write_text(text, encoding="utf-8")
            else:
                sys.stdout.write(text)
    except (OSError, ValueError) as e:
        print(f"ap-acronym: {e}", file=sys.stderr)
        return 1
    return 0


def run() -> None:
    """Console script entry point."""
    sys.exit(main())
