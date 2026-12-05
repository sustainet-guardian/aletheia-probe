# SPDX-License-Identifier: MIT
"""Tests for the json command workflow (mass evaluation of JSON Lines input)."""

import json
from pathlib import Path

import pytest

from aletheia_probe.cli_logic import json_eval, mass_eval
from aletheia_probe.enums import AssessmentType
from aletheia_probe.models import AssessmentResult
from aletheia_probe.normalized_input import EntryUnit, NormalizedInputError

from .test_normalized_input import make_entry, make_submission, write_jsonl


def _fake_assessment() -> AssessmentResult:
    return AssessmentResult(
        input_query="q",
        assessment=AssessmentType.LEGITIMATE,
        confidence=0.9,
        overall_score=0.9,
        backend_results=[],
        metadata=None,
        reasoning=[],
        processing_time=0.01,
    )


def _write_input(input_dir: Path) -> None:
    input_dir.mkdir()
    write_jsonl(
        input_dir / "submissions.jsonl",
        [make_submission("2601.00001"), make_submission("2601.00002")],
    )
    write_jsonl(
        input_dir / "entries.jsonl",
        [
            make_entry("2601.00001", "refs.bib", "a", journal="Journal A"),
            make_entry("2601.00001", "refs.bib", "b", entry_type="book"),
            make_entry("2601.00002", "main.bbl", "c", entry_type=None, cited=True),
            make_entry("2601.00002", "sub/x.bib", "d", journal="Journal A"),
        ],
    )


@pytest.mark.asyncio
async def test_assess_writes_one_record_per_entry_with_extras(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_dir = tmp_path / "in"
    output_dir = tmp_path / "out"
    _write_input(input_dir)
    assessed: list[str] = []

    async def _fake_assess(*_args, **kwargs) -> AssessmentResult:
        assessed.append(str(kwargs["venue_name"]))
        return _fake_assessment()

    monkeypatch.setattr(mass_eval, "_assess_with_retry", _fake_assess)

    with pytest.raises(SystemExit) as exit_info:
        await json_eval._async_json_eval_main(
            input_path=str(input_dir),
            mode="assess",
            output_dir=str(output_dir),
            state_file=str(tmp_path / "state.json"),
            resume=False,
            retry_forever=False,
            max_parallel_files=2,
        )
    assert exit_info.value.code == 0

    records = [
        json.loads(line)
        for path in sorted(output_dir.glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    by_key = {r["entry_key"]: r for r in records}
    assert set(by_key) == {"a", "b", "c", "d"}
    assert by_key["a"]["state"] == "assessed"
    assert by_key["a"]["final_assessment"] == "legitimate"
    assert by_key["a"]["arxiv_id"] == "2601.00001"
    assert by_key["a"]["source_file"] == "refs.bib"
    assert by_key["a"]["cited"] is True
    assert by_key["a"]["record_id"] == "2601.00001/refs.bib::0::a"
    assert by_key["b"]["state"] == "unsupported_type"
    assert by_key["c"]["state"] == "unsupported_type"
    assert by_key["d"]["source_file"] == "sub/x.bib"
    # The same venue is assessed once (dedupe cache)
    assert assessed == ["Journal A"]

    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert sorted(state["completed_files"]) == [
        "2601.00001/refs.bib",
        "2601.00002/main.bbl",
        "2601.00002/sub/x.bib",
    ]


@pytest.mark.asyncio
async def test_resume_skips_completed_units(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_dir = tmp_path / "in"
    _write_input(input_dir)
    collected: list[str] = []

    async def _fake_collect(*_args, **kwargs) -> None:
        collected.append(str(kwargs["venue_name"]))

    monkeypatch.setattr(mass_eval, "_collect_with_retry", _fake_collect)
    run_args = {
        "input_path": str(input_dir),
        "mode": "collect",
        "output_dir": None,
        "state_file": str(tmp_path / "state.json"),
        "retry_forever": False,
        "collect_cache_file": None,
    }

    with pytest.raises(SystemExit):
        await json_eval._async_json_eval_main(resume=False, **run_args)
    assert collected == ["Journal A"]

    with pytest.raises(SystemExit):
        await json_eval._async_json_eval_main(resume=True, **run_args)
    assert collected == ["Journal A"]


@pytest.mark.asyncio
async def test_unknown_schema_version_stops_the_run(tmp_path: Path) -> None:
    input_dir = tmp_path / "in"
    _write_input(input_dir)
    write_jsonl(
        input_dir / "submissions.jsonl",
        [make_submission("2601.00001") | {"schema_version": "4"}],
    )

    with pytest.raises(SystemExit) as exit_info:
        await json_eval._async_json_eval_main(
            input_path=str(input_dir),
            mode="collect",
            output_dir=None,
            state_file=str(tmp_path / "state.json"),
            resume=False,
            retry_forever=False,
            collect_cache_file=None,
        )
    assert exit_info.value.code != 0
    assert not (tmp_path / "state.json").exists()


def test_source_requires_both_files(tmp_path: Path) -> None:
    (tmp_path / "entries.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(NormalizedInputError, match="submissions.jsonl"):
        json_eval._JsonEntriesSource(
            tmp_path, require_identifier=False, cited_only=False
        )


@pytest.mark.parametrize(
    ("source_file", "expected"),
    [
        ("refs.bib", "2601.00001_refs.bib.jsonl"),
        ("sub/dir/refs.bib", "2601.00001_sub_dir_refs.bib.jsonl"),
        ("../../etc/passwd", "2601.00001_.._.._etc_passwd.jsonl"),
    ],
)
def test_output_file_name_has_no_path_separator(
    source_file: str, expected: str
) -> None:
    unit = EntryUnit("2601.00001", source_file, 0, 1)
    assert json_eval.output_file_name(unit) == expected


@pytest.mark.asyncio
async def test_duplicate_line_is_written_but_not_assessed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_dir = tmp_path / "in"
    output_dir = tmp_path / "out"
    input_dir.mkdir()
    write_jsonl(input_dir / "submissions.jsonl", [make_submission("2601.00001")])
    copy = make_entry(
        "2601.00001", "main.bbl", "a", entry_type=None, journal="Journal B"
    )
    copy["duplicate_of"] = "refs.bib"
    write_jsonl(
        input_dir / "entries.jsonl",
        [copy, make_entry("2601.00001", "refs.bib", "a", journal="Journal A")],
    )
    assessed: list[str] = []

    async def _fake_assess(*_args, **kwargs) -> AssessmentResult:
        assessed.append(str(kwargs["venue_name"]))
        return _fake_assessment()

    monkeypatch.setattr(mass_eval, "_assess_with_retry", _fake_assess)

    with pytest.raises(SystemExit) as exit_info:
        await json_eval._async_json_eval_main(
            input_path=str(input_dir),
            mode="assess",
            output_dir=str(output_dir),
            state_file=str(tmp_path / "state.json"),
            resume=False,
            retry_forever=False,
        )
    assert exit_info.value.code == 0

    records = {
        json.loads(line)["source_file"]: json.loads(line)
        for path in output_dir.glob("*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    }
    assert records["main.bbl"]["state"] == "duplicate"
    assert records["main.bbl"]["duplicate_of"] == "refs.bib"
    assert records["refs.bib"]["state"] == "assessed"
    assert records["refs.bib"]["cite_count"] == 1
    assert assessed == ["Journal A"]


@pytest.mark.asyncio
async def test_cited_only_writes_but_does_not_assess_uncited_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_dir = tmp_path / "in"
    output_dir = tmp_path / "out"
    input_dir.mkdir()
    write_jsonl(input_dir / "submissions.jsonl", [make_submission("2601.00001")])
    write_jsonl(
        input_dir / "entries.jsonl",
        [
            make_entry("2601.00001", "refs.bib", "a", journal="Journal A"),
            make_entry("2601.00001", "refs.bib", "b", journal="Journal B", cited=False),
        ],
    )
    assessed: list[str] = []

    async def _fake_assess(*_args, **kwargs) -> AssessmentResult:
        assessed.append(str(kwargs["venue_name"]))
        return _fake_assessment()

    monkeypatch.setattr(mass_eval, "_assess_with_retry", _fake_assess)

    with pytest.raises(SystemExit) as exit_info:
        await json_eval._async_json_eval_main(
            input_path=str(input_dir),
            mode="assess",
            output_dir=str(output_dir),
            state_file=str(tmp_path / "state.json"),
            resume=False,
            retry_forever=False,
            cited_only=True,
        )
    assert exit_info.value.code == 0

    records = {
        json.loads(line)["entry_key"]: json.loads(line)
        for path in output_dir.glob("*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    }
    assert records["a"]["state"] == "assessed"
    assert records["b"]["state"] == "not_cited"
    assert assessed == ["Journal A"]


@pytest.mark.asyncio
async def test_repeated_key_with_same_venue_gives_two_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_dir = tmp_path / "in"
    output_dir = tmp_path / "out"
    input_dir.mkdir()
    write_jsonl(input_dir / "submissions.jsonl", [make_submission("2601.00001")])
    write_jsonl(
        input_dir / "entries.jsonl",
        [
            make_entry("2601.00001", "main.bbl", "a", journal="Journal A"),
            make_entry("2601.00001", "main.bbl", "a", journal="Journal A"),
        ],
    )

    async def _fake_assess(*_args, **_kwargs) -> AssessmentResult:
        return _fake_assessment()

    monkeypatch.setattr(mass_eval, "_assess_with_retry", _fake_assess)
    run_args = {
        "input_path": str(input_dir),
        "mode": "assess",
        "output_dir": str(output_dir),
        "state_file": str(tmp_path / "state.json"),
        "retry_forever": False,
    }

    with pytest.raises(SystemExit):
        await json_eval._async_json_eval_main(resume=False, **run_args)
    lines = (output_dir / "2601.00001_main.bbl.jsonl").read_text().splitlines()
    assert [json.loads(line)["record_id"] for line in lines] == [
        "2601.00001/main.bbl::0::a",
        "2601.00001/main.bbl::1::a",
    ]
