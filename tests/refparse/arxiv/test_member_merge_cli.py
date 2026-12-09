# SPDX-License-Identifier: MIT
"""Slim files, merging and the `ap-arxiv2json` command (synthetic data only)."""

from __future__ import annotations

import ast
import gzip
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

from aletheia_refparse.arxiv import member
from aletheia_refparse.arxiv.cli import main
from aletheia_refparse.arxiv.merge import MergeError, merge


MAIN_TEX = (
    "\\documentclass{article}\n\\begin{document}\n"
    "Text \\cite{a}.\n\\bibliography{refs}\n\\end{document}\n"
)
REFS_BIB = "@article{a, title = {First}, journal = {Journal}, year = {2001}}\n"


def _gz_tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue())


def _outer_tar(path: Path, members: dict[str, bytes]) -> None:
    with tarfile.open(path, mode="w") as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def _submission(arxiv_id: str) -> dict[str, bytes]:
    return {
        f"{arxiv_id}.gz": _gz_tar(
            {"main.tex": MAIN_TEX.encode(), "refs.bib": REFS_BIB.encode()}
        )
    }


def test_member_uses_the_standard_library_only() -> None:
    """The download machine runs member.py without the tool installed."""
    tree = ast.parse(Path(member.__file__).read_text(encoding="utf-8"))
    modules = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 0
    }
    assert not any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree))
    assert modules <= set(sys.stdlib_module_names) | {"__future__"}


def test_slim_file_gives_the_same_output_as_the_tar(tmp_path: Path) -> None:
    """A slim file keeps every byte the extractor reads."""
    tars = tmp_path / "tars"
    tars.mkdir()
    _outer_tar(tars / "arXiv_src_2601_001.tar", _submission("2601.00001"))
    slims = tmp_path / "slims"
    slims.mkdir()
    records = (
        member.read_member(name, data)
        for name, data in member.tar_members(tars / "arXiv_src_2601_001.tar")
    )
    member.write_slim(
        slims / ("arXiv_src_2601_001" + member.SLIM_SUFFIX),
        records,
        "arXiv_src_2601_001.tar",
    )

    assert main(["extract", "--input", str(tars), "--out", str(tmp_path / "a")]) == 0
    assert main(["extract", "--input", str(slims), "--out", str(tmp_path / "b")]) == 0
    for name in ("submissions.jsonl", "entries.jsonl"):
        assert (tmp_path / "a" / name).read_bytes() == (
            tmp_path / "b" / name
        ).read_bytes()


def test_merge_equals_one_run(tmp_path: Path) -> None:
    """Merging the runs of two tars gives the output of one run over both."""
    both = tmp_path / "both"
    both.mkdir()
    for index, arxiv_id in enumerate(("2601.00002", "2601.00001"), start=1):
        single = tmp_path / f"t{index}"
        single.mkdir()
        _outer_tar(single / f"arXiv_src_2601_00{index}.tar", _submission(arxiv_id))
        _outer_tar(both / f"arXiv_src_2601_00{index}.tar", _submission(arxiv_id))
        args = ["extract", "--input", str(single), "--out", str(tmp_path / f"o{index}")]
        assert main([*args, "--texmeta", "--citations"]) == 0
    assert (
        main(
            [
                "extract",
                "--input",
                str(both),
                "--out",
                str(tmp_path / "one"),
                "--texmeta",
                "--citations",
            ]
        )
        == 0
    )

    summary = merge(tmp_path / "merged", [tmp_path / "o1", tmp_path / "o2"])

    for name in ("submissions", "entries", "texmeta", "citations"):
        assert (tmp_path / "merged" / f"{name}.jsonl").read_bytes() == (
            tmp_path / "one" / f"{name}.jsonl"
        ).read_bytes()
    one = json.loads((tmp_path / "one" / "summary.json").read_text(encoding="utf-8"))
    assert summary["submissions"] == one["submissions"] == 2
    assert summary["entries"] == one["entries"]


def test_merge_refuses_optional_file_in_some_chunks(tmp_path: Path) -> None:
    for index, flags in ((1, ["--texmeta"]), (2, [])):
        tars = tmp_path / f"t{index}"
        tars.mkdir()
        _outer_tar(tars / "a.tar", _submission(f"2601.0000{index}"))
        main(
            [
                "extract",
                "--input",
                str(tars),
                "--out",
                str(tmp_path / f"o{index}"),
                *flags,
            ]
        )

    with pytest.raises(MergeError):
        merge(tmp_path / "merged", [tmp_path / "o1", tmp_path / "o2"])
    assert (
        main(["merge", str(tmp_path / "m"), str(tmp_path / "o1"), str(tmp_path / "o2")])
        == 1
    )


def test_extract_rejects_missing_input(tmp_path: Path) -> None:
    assert (
        main(["extract", "--input", str(tmp_path / "no"), "--out", str(tmp_path)]) == 1
    )
