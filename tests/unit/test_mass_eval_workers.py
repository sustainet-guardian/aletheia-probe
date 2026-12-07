# SPDX-License-Identifier: MIT
"""Tests for mass evaluation in worker processes (``workers`` > 1).

The workers are real (spawned) processes. The unit source is a stand-in that
queues one record per entry, so no backend, network or database is needed.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from aletheia_probe import paths
from aletheia_probe.cli_logic import mass_eval


class _FakeSource:
    """Picklable unit source: one record per entry; the unit ``bad`` fails."""

    name = "fake"

    def __init__(self, units: dict[str, int]) -> None:
        self.units = units

    def unit_keys(self) -> list[str]:
        return list(self.units)

    async def process(
        self, unit_key: str, executor: Any, common: dict[str, Any]
    ) -> None:
        assert executor is None, "a worker parses in its own threads"
        if unit_key == "bad":
            raise RuntimeError("broken unit")
        state: mass_eval.MassEvalState = common["state"]
        progress = state.file_progress.setdefault(
            unit_key, {"next_entry_index": 0, "written_records": 0, "last_error": None}
        )
        output_file = common["output_dir"] / f"{unit_key}.jsonl"
        for index in range(progress["next_entry_index"], self.units[unit_key]):
            mass_eval._queue_record(
                state, output_file, {"record_id": f"{unit_key}-{index}"}
            )
            state.processed_entries += 1
            state.written_records += 1
            progress["next_entry_index"] = index + 1
            await mass_eval._checkpoint_state_async(state)
        state.completed_files.append(unit_key)


async def _run(
    tmp_path: Path, units: dict[str, int], workers: int, resume: bool = False
) -> dict[str, Any]:
    with pytest.raises(SystemExit):
        await mass_eval.run_mass_eval(
            input_path=str(tmp_path),
            make_source=lambda _root: _FakeSource(units),
            mode="assess",
            output_dir=str(tmp_path / "out"),
            state_file=str(tmp_path / "state.json"),
            resume=resume,
            retry_forever=False,
            workers=workers,
        )
    return json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))


def _record_ids(output_dir: Path) -> list[str]:
    return sorted(
        json.loads(line)["record_id"]
        for path in output_dir.glob("*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    )


@pytest.mark.asyncio
async def test_workers_write_every_record_once_and_merge_the_state(
    tmp_path: Path,
) -> None:
    """Each unit is processed in a worker; the parent's state counts all of them."""
    units = {f"u{i}": 3 for i in range(6)} | {"bad": 2}

    state = await _run(tmp_path, units, workers=3)

    expected = sorted(f"u{i}-{j}" for i in range(6) for j in range(3))
    assert _record_ids(tmp_path / "out") == expected
    assert sorted(state["completed_files"]) == [f"u{i}" for i in range(6)]
    assert state["failed_files"] == {"bad": "broken unit"}
    assert state["processed_entries"] == 18
    assert state["written_records"] == 18
    assert state["file_progress"]["u0"]["next_entry_index"] == 3
    # Each worker writes its own log file next to the main one.
    worker_logs = {p.name for p in paths.log_dir().glob("aletheia-probe.worker*.log")}
    assert worker_logs
    assert worker_logs <= {f"aletheia-probe.worker{n}.log" for n in (1, 2, 3)}


@pytest.mark.asyncio
async def test_workers_resume_a_unit_from_the_saved_progress(tmp_path: Path) -> None:
    """A worker continues a unit at the progress the parent saved."""
    state = mass_eval.MassEvalState(
        state_path=tmp_path / "state.json",
        mode="assess",
        input_path=tmp_path.resolve(),
    )
    state.file_progress["a"] = {
        "next_entry_index": 2,
        "written_records": 2,
        "last_error": None,
    }
    mass_eval._checkpoint_state(state, force=True)

    saved = await _run(tmp_path, {"a": 4, "b": 1}, workers=2, resume=True)

    assert _record_ids(tmp_path / "out") == ["a-2", "a-3", "b-0"]
    assert sorted(saved["completed_files"]) == ["a", "b"]
    assert saved["processed_entries"] == 3


def _result(**overrides: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "unit_key": "u",
        "error": None,
        "completed": True,
        "progress": {"next_entry_index": 5, "written_records": 5, "last_error": None},
        "processed_entries": 5,
        "written_records": 5,
        "retry_count": 1,
        "collect_cache_hits": 2,
    }
    result.update(overrides)
    return result


def test_merge_unit_result_adds_counters_and_completes_the_unit(
    tmp_path: Path,
) -> None:
    """A completed unit is added once, its counters are summed."""
    state = mass_eval.MassEvalState(tmp_path / "s.json", "assess", tmp_path)
    state.processed_entries = 10
    state.failed_files["u"] = "earlier error"

    mass_eval._merge_unit_result(state, _result())

    assert state.completed_files == ["u"]
    assert state.failed_files == {}
    assert state.processed_entries == 15
    assert state.retry_count == 1
    assert state.collect_cache_hits == 2
    assert state.file_progress["u"]["next_entry_index"] == 5


def test_merge_unit_result_records_a_failure(tmp_path: Path) -> None:
    """A failed unit keeps its progress and gets the error."""
    state = mass_eval.MassEvalState(tmp_path / "s.json", "assess", tmp_path)

    mass_eval._merge_unit_result(
        state,
        _result(error="boom", completed=False, progress=None, processed_entries=0),
    )

    assert state.completed_files == []
    assert state.failed_files == {"u": "boom"}
    assert state.file_progress["u"]["last_error"] == "boom"
    assert state.file_progress["u"]["next_entry_index"] == 0


@pytest.mark.asyncio
async def test_invalid_number_of_workers_is_rejected(tmp_path: Path) -> None:
    """workers < 1 is an error before any unit is processed."""
    with pytest.raises(SystemExit):
        await mass_eval.run_mass_eval(
            input_path=str(tmp_path),
            make_source=lambda _root: _FakeSource({"a": 1}),
            mode="assess",
            output_dir=str(tmp_path / "out"),
            state_file=str(tmp_path / "state.json"),
            resume=False,
            retry_forever=False,
            workers=0,
        )
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())
