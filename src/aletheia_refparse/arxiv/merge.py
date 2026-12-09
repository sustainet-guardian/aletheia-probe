# SPDX-License-Identifier: MIT
"""Merge the outputs of several tars into one set, streaming.

The result has the same order and summary as one extract run over all tars.
submissions.jsonl and entries.jsonl are always merged. texmeta.jsonl (sorted by
arxiv_id) and citations.jsonl (sorted by arxiv_id, key) are merged when every
chunk has them; a file that only some chunks have is an error.
"""

from __future__ import annotations

import collections
import heapq
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any


class MergeError(Exception):
    """The chunks cannot be merged."""


def _merged(paths: list[Path], key: Callable[[dict[str, Any]], Any]) -> Iterator[str]:
    """Lines of sorted files, in the order of `key`, unchanged."""

    def lines(path: Path) -> Iterator[tuple[Any, str]]:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                yield key(json.loads(line)), line

    for _, line in heapq.merge(*(lines(p) for p in paths), key=lambda t: t[0]):
        yield line


def merge(out: Path, chunks: list[Path]) -> dict[str, Any]:
    """Merge the output directories `chunks` into `out`; return the summary.

    Raises:
        MergeError: if texmeta.jsonl or citations.jsonl exists in only some chunks
    """
    if not chunks:
        raise MergeError("no chunks to merge")
    out.mkdir(parents=True, exist_ok=True)
    member: collections.Counter[str] = collections.Counter()
    n_sub = n_ent = with_main = without_main = nocite = 0
    with (out / "submissions.jsonl").open("w", encoding="utf-8") as handle:
        for line in _merged(
            [c / "submissions.jsonl" for c in chunks], lambda d: d["arxiv_id"]
        ):
            sub = json.loads(line)
            n_sub += 1
            member[sub["member_class"]] += 1
            if sub.get("main_tex"):
                with_main += 1
            elif sub.get("member_class") == "tex":
                without_main += 1
            if (sub.get("flags") or {}).get("nocite_star"):
                nocite += 1
            handle.write(line)
    with (out / "entries.jsonl").open("w", encoding="utf-8") as handle:
        for line in _merged(
            [c / "entries.jsonl" for c in chunks],
            lambda d: (d["arxiv_id"], d["source_file"], d["key"]),
        ):
            n_ent += 1
            handle.write(line)
    extra: dict[str, int] = {}
    optional: tuple[tuple[str, Callable[[dict[str, Any]], Any]], ...] = (
        ("texmeta.jsonl", lambda d: d["arxiv_id"]),
        ("citations.jsonl", lambda d: (d["arxiv_id"], d["key"])),
    )
    for name, key in optional:
        present = [(c / name).exists() for c in chunks]
        if any(present) and not all(present):
            raise MergeError(f"{name} exists in only some chunks; refusing to merge")
        if all(present):
            count = 0
            with (out / name).open("w", encoding="utf-8") as handle:
                for line in _merged([c / name for c in chunks], key):
                    count += 1
                    handle.write(line)
            extra[name.split(".")[0]] = count
    first = json.loads((chunks[0] / "summary.json").read_text(encoding="utf-8"))
    summary: dict[str, Any] = {
        "schema_version": first["schema_version"],
        "extractor_version": first["extractor_version"],
        "submissions": n_sub,
        "entries": n_ent,
        "member_class": dict(member),
        "with_main_tex": with_main,
        "without_main_tex": without_main,
        "nocite_star": nocite,
    }
    summary.update(extra)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    return summary
