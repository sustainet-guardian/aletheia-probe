# SPDX-License-Identifier: MIT
"""Tests for `ap-bib2json` (synthetic .bib files only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aletheia_probe.normalized_input import (
    index_entry_units,
    load_unit,
    read_submission_ids,
)
from aletheia_refparse.arxiv.extract import process_submission
from aletheia_refparse.bib2json import InputError, _record, bib_members, main


BIB = (
    "@string{jr = {Journal of Tests}}\n"
    "@article{a, author = {Smith, Ann}, title = {First}, journal = jr,"
    " year = {2001}, issn = {1234-5678}}\n"
    "@inproceedings{b, title = {Second}, booktitle = {Proc. of X}, year = {2002}}\n"
)


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_each_bib_file_is_one_submission(tmp_path: Path) -> None:
    (tmp_path / "in" / "sub").mkdir(parents=True)
    (tmp_path / "in" / "one.bib").write_text(BIB, encoding="utf-8")
    (tmp_path / "in" / "sub" / "two.BIB").write_text(BIB, encoding="utf-8")
    (tmp_path / "in" / "notes.txt").write_text("not read", encoding="utf-8")

    assert main([str(tmp_path / "in"), "--out", str(tmp_path / "out")]) == 0

    subs = _lines(tmp_path / "out" / "submissions.jsonl")
    assert [s["arxiv_id"] for s in subs] == ["one", "sub/two"]
    assert [s["source_member"] for s in subs] == ["one.bib", "sub/two.BIB"]
    assert all(s["schema_version"] == "5" and s["main_tex"] is None for s in subs)
    entries = _lines(tmp_path / "out" / "entries.jsonl")
    assert [(e["arxiv_id"], e["source_file"], e["key"]) for e in entries] == [
        ("one", "one.bib", "a"),
        ("one", "one.bib", "b"),
        ("sub/two", "two.BIB", "a"),
        ("sub/two", "two.BIB", "b"),
    ]
    first = entries[0]
    assert first["cited"] is False
    assert first["fields"]["journal"] == "Journal of Tests"
    assert first["field_origin"]["journal"] == "macro"
    assert first["fields"]["issn"] == "1234-5678"


def test_output_is_read_by_aletheia_probe_json(tmp_path: Path) -> None:
    (tmp_path / "refs.bib").write_text(BIB, encoding="utf-8")
    assert main([str(tmp_path / "refs.bib"), "--out", str(tmp_path / "out")]) == 0

    out = tmp_path / "out"
    units = index_entry_units(
        out / "entries.jsonl", read_submission_ids(out / "submissions.jsonl")
    )
    assert [(u.arxiv_id, u.source_file, u.line_count) for u in units] == [
        ("refs", "refs.bib", 2)
    ]
    entries, _extras = load_unit(out / "entries.jsonl", units[0])
    assert [(e.key, e.journal_name) for e in entries] == [
        ("a", "Journal of Tests"),
        ("b", "Proc. of X"),
    ]


def test_same_entries_as_ap_arxiv2json(tmp_path: Path) -> None:
    """The entry fields do not depend on the command that read the .bib file."""
    data = BIB.encode()
    (tmp_path / "refs.bib").write_bytes(data)
    main([str(tmp_path / "refs.bib"), "--out", str(tmp_path / "out")])
    _sub, arxiv_entries, _meta, _cit = process_submission(
        "refs", "x", _record("refs.bib", data)
    )

    ours = _lines(tmp_path / "out" / "entries.jsonl")
    assert [e["fields"] for e in ours] == [e["fields"] for e in arxiv_entries]


def test_inputs_are_checked(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "x.bib").write_text(BIB, encoding="utf-8")
    (tmp_path / "b" / "x.bib").write_text(BIB, encoding="utf-8")
    (tmp_path / "x.txt").write_text("", encoding="utf-8")

    with pytest.raises(InputError, match="same ID"):
        bib_members([tmp_path / "a", tmp_path / "b"])
    with pytest.raises(InputError, match="not a .bib file"):
        bib_members([tmp_path / "x.txt"])
    (tmp_path / "empty").mkdir()
    with pytest.raises(InputError, match="no .bib file"):
        bib_members([tmp_path / "empty"])
    assert main([str(tmp_path / "missing.bib"), "--out", str(tmp_path / "out")]) == 1
