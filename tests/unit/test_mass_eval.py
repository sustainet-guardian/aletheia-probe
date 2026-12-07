# SPDX-License-Identifier: MIT
"""Tests for mass evaluation workflow helpers."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from aletheia_probe.cli_logic import mass_eval
from aletheia_probe.enums import AssessmentType
from aletheia_probe.models import AssessmentResult, BibtexEntry, QueryInput, VenueType


def test_advance_file_progress_tracks_sparse_completion() -> None:
    """Advance contiguous index while preserving out-of-order completions."""
    progress: dict[str, object] = {"next_entry_index": 0}
    completed_indices = {0, 2, 3}

    mass_eval._advance_file_progress(progress, completed_indices, total_entries=5)
    assert progress["next_entry_index"] == 1
    assert progress["completed_entry_indices"] == [2, 3]

    completed_indices.add(1)
    mass_eval._advance_file_progress(progress, completed_indices, total_entries=5)
    assert progress["next_entry_index"] == 4
    assert progress["completed_entry_indices"] == []


@pytest.mark.asyncio
async def test_process_single_file_respects_sparse_resume_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Do not reprocess entries already marked complete in sparse resume state."""
    bib_file = tmp_path / "input.bib"
    bib_file.write_text("@article{a,title={x}}\n", encoding="utf-8")
    output_dir = tmp_path / "out"
    output_file = output_dir / "input.jsonl"
    output_dir.mkdir(parents=True, exist_ok=True)

    entries = [
        BibtexEntry(
            key="k0",
            journal_name="Journal 0",
            entry_type="article",
            venue_type=VenueType.JOURNAL,
        ),
        BibtexEntry(
            key="k1",
            journal_name="Journal 1",
            entry_type="article",
            venue_type=VenueType.JOURNAL,
        ),
        BibtexEntry(
            key="k2",
            journal_name="Journal 2",
            entry_type="article",
            venue_type=VenueType.JOURNAL,
        ),
    ]

    monkeypatch.setattr(
        mass_eval.BibtexParser,
        "parse_bibtex_file_all",
        lambda _path, relax_parsing=False, require_identifier=False: entries,
    )

    existing_record_id = mass_eval._record_id_for_entry(bib_file, entries[2], 2)
    output_file.write_text(
        f'{{"record_id":"{existing_record_id}"}}\n', encoding="utf-8"
    )

    async def _fake_assess(*_args, **_kwargs) -> AssessmentResult:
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

    monkeypatch.setattr(mass_eval, "_assess_with_retry", _fake_assess)

    state = mass_eval.MassEvalState(
        state_path=tmp_path / "state.json",
        mode="assess",
        input_path=bib_file,
    )
    state.file_progress[str(bib_file)] = {
        "next_entry_index": 1,
        "completed_entry_indices": [2],
        "written_records": 1,
        "last_error": None,
    }

    await mass_eval._process_single_file(
        file_path=bib_file,
        input_root=bib_file,
        mode="assess",
        retry_forever=False,
        relax_bibtex=False,
        output_dir=output_dir,
        max_concurrency=2,
        state=state,
        detail_logger=mass_eval.get_detail_logger(),
        status_logger=mass_eval.get_status_logger(),
    )

    assert state.processed_entries == 1
    progress = state.file_progress[str(bib_file)]
    assert progress["next_entry_index"] == 3
    assert progress["completed_entry_indices"] == []

    lines = [
        line for line in output_file.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(lines) == 2


@pytest.mark.asyncio
async def test_process_single_file_retries_parse_with_relaxed_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retry with relax_parsing=True when strict parse fails."""
    bib_file = tmp_path / "input.bib"
    bib_file.write_text("@article{a,title={x}}\n", encoding="utf-8")
    output_dir = tmp_path / "out"
    output_dir.mkdir(parents=True, exist_ok=True)

    entry = BibtexEntry(
        key="k0",
        journal_name="Journal 0",
        entry_type="article",
        venue_type=VenueType.JOURNAL,
    )
    parse_calls: list[bool] = []

    def _fake_parse(
        _path: Path, relax_parsing: bool = False, require_identifier: bool = False
    ):
        parse_calls.append(relax_parsing)
        if not relax_parsing:
            raise ValueError("duplicate doi field")
        return [entry]

    monkeypatch.setattr(mass_eval.BibtexParser, "parse_bibtex_file_all", _fake_parse)

    async def _fake_assess(*_args, **_kwargs) -> AssessmentResult:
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

    monkeypatch.setattr(mass_eval, "_assess_with_retry", _fake_assess)

    state = mass_eval.MassEvalState(
        state_path=tmp_path / "state.json",
        mode="assess",
        input_path=bib_file,
    )

    await mass_eval._process_single_file(
        file_path=bib_file,
        input_root=bib_file,
        mode="assess",
        retry_forever=False,
        relax_bibtex=False,
        output_dir=output_dir,
        max_concurrency=1,
        state=state,
        detail_logger=mass_eval.get_detail_logger(),
        status_logger=mass_eval.get_status_logger(),
    )

    assert parse_calls == [False, True]
    assert state.processed_entries == 1


@pytest.mark.asyncio
async def test_process_single_file_collect_dedupes_repeated_venues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Collect mode should skip repeated venue strings using dedupe cache."""
    bib_file = tmp_path / "input.bib"
    bib_file.write_text("@article{a,title={x}}\n", encoding="utf-8")

    entries = [
        BibtexEntry(
            key="k0",
            journal_name="International Conference on Language Resources and Evaluation",
            entry_type="inproceedings",
            venue_type=VenueType.CONFERENCE,
        ),
        BibtexEntry(
            key="k1",
            journal_name="International Conference on Language Resources and Evaluation",
            entry_type="inproceedings",
            venue_type=VenueType.CONFERENCE,
        ),
        BibtexEntry(
            key="k2",
            journal_name="Computational Linguistics",
            entry_type="article",
            venue_type=VenueType.JOURNAL,
        ),
    ]

    monkeypatch.setattr(
        mass_eval.BibtexParser,
        "parse_bibtex_file_all",
        lambda _path, relax_parsing=False, require_identifier=False: entries,
    )

    collect_calls: list[str] = []

    async def _fake_collect(*_args, **kwargs) -> None:
        collect_calls.append(str(kwargs["venue_name"]))

    monkeypatch.setattr(mass_eval, "_collect_with_retry", _fake_collect)

    cache_file = tmp_path / "collect.keys"
    collect_cache = await mass_eval.CollectDedupeCache.load(
        cache_path=cache_file,
        status_logger=mass_eval.get_status_logger(),
        detail_logger=mass_eval.get_detail_logger(),
    )
    state = mass_eval.MassEvalState(
        state_path=tmp_path / "state.json",
        mode="collect",
        input_path=bib_file,
    )

    await mass_eval._process_single_file(
        file_path=bib_file,
        input_root=bib_file,
        mode="collect",
        retry_forever=False,
        relax_bibtex=False,
        output_dir=None,
        max_concurrency=3,
        state=state,
        detail_logger=mass_eval.get_detail_logger(),
        status_logger=mass_eval.get_status_logger(),
        collect_dedupe_cache=collect_cache,
    )
    await collect_cache.flush(force=True)

    assert len(collect_calls) == 2
    assert state.processed_entries == 3
    assert state.collect_cache_hits == 1

    persisted = [
        line for line in cache_file.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(persisted) == 2


@pytest.mark.asyncio
async def test_collect_dedupe_cache_reads_existing_keys_and_skips(
    tmp_path: Path,
) -> None:
    """Cache should be read at startup and avoid reprocessing known keys."""
    key_file = tmp_path / "collect.keys"
    key_file.write_text("abc123\n", encoding="utf-8")

    cache = await mass_eval.CollectDedupeCache.load(
        cache_path=key_file,
        status_logger=mass_eval.get_status_logger(),
        detail_logger=mass_eval.get_detail_logger(),
    )
    is_owner, wait_future = await cache.claim_or_wait("abc123")
    assert is_owner is False
    assert wait_future is None


def test_entry_query_input_carries_the_entry_issn() -> None:
    entry = BibtexEntry(
        key="k",
        journal_name="Nature",
        entry_type="article",
        venue_type=VenueType.JOURNAL,
        issn="0028-0836, 1476-4687",
        doi="10.1038/x",
        url="https://example.org/x",
    )

    query_input = mass_eval._entry_query_input(entry)

    assert query_input.venue_type == VenueType.JOURNAL
    assert _issns(query_input) == ("0028-0836", "1476-4687")
    assert query_input.doi is None
    assert query_input.url is None


def _issns(query_input: QueryInput) -> tuple[str, ...]:
    """ISSNs of the query in slot order."""
    venue = query_input.normalized_venue
    assert venue is not None
    ids = venue.input_identifiers
    return tuple(value for value in (ids.get("issn"), ids.get("eissn")) if value)


def _journal_query(
    issn: str | None, doi_venue: Any = None, doi: str = "10.1/a"
) -> QueryInput:
    entry = BibtexEntry(
        key="k",
        journal_name="Nature",
        entry_type="article",
        venue_type=VenueType.JOURNAL,
        issn=issn,
        doi=doi,
    )
    return mass_eval._entry_query_input(entry, doi_venue)


def test_dedupe_key_separates_entries_with_other_issns() -> None:
    key = mass_eval._dedupe_key
    assert key(_journal_query(None)) != key(_journal_query("0028-0836"))
    assert key(_journal_query("0028-0836")) == key(
        _journal_query("0028-0836", doi="10.1/b")
    )


def test_dedupe_key_separates_issn_slot_order() -> None:
    """Same ISSNs in other slots are another query: backends read the first slot."""
    key = mass_eval._dedupe_key
    a = _journal_query("0028-0836, 1476-4687")
    b = _journal_query("1476-4687, 0028-0836")
    assert _issns(a) != _issns(b)
    assert key(a) != key(b)


def test_dedupe_key_includes_doi_venue_but_not_its_doi() -> None:
    from aletheia_probe.models import DoiVenue

    def venue(doi: str, issns: list[str]) -> DoiVenue:
        return DoiVenue(doi=doi, venue_name="Nature", issns=issns, source="openalex")

    key = mass_eval._dedupe_key
    with_venue = _journal_query(
        "0028-0836", venue("10.1/a", ["0028-0836"]), doi="10.1/a"
    )
    without = _journal_query("0028-0836")
    other_work = _journal_query(
        "0028-0836", venue("10.1/b", ["0028-0836"]), doi="10.1/b"
    )
    assert key(with_venue) != key(without)
    assert key(with_venue) == key(other_work)


def test_doi_venue_issns_are_part_of_query_and_record(tmp_path: Path) -> None:
    from aletheia_probe.models import DoiVenue

    entry = BibtexEntry(
        key="k",
        journal_name="Nature",
        entry_type="article",
        venue_type=VenueType.JOURNAL,
        doi="10.1038/x",
    )
    venue = DoiVenue(
        doi="10.1038/x", venue_name="Nature", issns=["0028-0836"], source="openalex"
    )

    query_input = mass_eval._entry_query_input(entry, venue)
    record = mass_eval._build_assess_record(
        tmp_path / "a.bib",
        entry,
        0,
        AssessmentResult(
            input_query="Nature",
            assessment=AssessmentType.UNKNOWN,
            confidence=0.0,
            overall_score=0.0,
            backend_results=[],
            reasoning=[],
            processing_time=0.0,
            doi_venue_conflict=True,
        ),
        venue,
    )

    assert _issns(query_input) == ("0028-0836",)
    assert record["doi_venue"] == {
        "venue_name": "Nature",
        "issns": ["0028-0836"],
        "source": "openalex",
    }
    assert record["doi_venue_conflict"] is True


class _CapturingLogger:
    def __init__(self) -> None:
        self.infos: list[str] = []

    def info(self, message: str) -> None:
        self.infos.append(message)

    def warning(self, message: str) -> None:
        pass

    def debug(self, message: str) -> None:
        pass


@pytest.mark.asyncio
async def test_file_completed_line_counts_only_its_own_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Files processed in parallel do not add to each other's log counts."""
    import asyncio

    sizes = {"a.bib": 2, "b.bib": 3}
    for name in sizes:
        (tmp_path / name).write_text("@article{a,title={x}}\n", encoding="utf-8")

    def _fake_parse(
        path: Path, relax_parsing: bool = False, require_identifier: bool = False
    ) -> list[BibtexEntry]:
        return [
            BibtexEntry(
                key=f"k{i}",
                journal_name=f"Journal {path.name} {i}",
                entry_type="article",
                venue_type=VenueType.JOURNAL,
            )
            for i in range(sizes[path.name])
        ]

    monkeypatch.setattr(mass_eval.BibtexParser, "parse_bibtex_file_all", _fake_parse)

    async def _fake_assess(*_args, **_kwargs) -> AssessmentResult:
        await asyncio.sleep(0)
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

    monkeypatch.setattr(mass_eval, "_assess_with_retry", _fake_assess)

    output_dir = tmp_path / "out"
    output_dir.mkdir()
    state = mass_eval.MassEvalState(
        state_path=tmp_path / "state.json", mode="assess", input_path=tmp_path
    )
    status_logger = _CapturingLogger()

    await asyncio.gather(
        *(
            mass_eval._process_single_file(
                file_path=tmp_path / name,
                input_root=tmp_path,
                mode="assess",
                retry_forever=False,
                relax_bibtex=False,
                output_dir=output_dir,
                max_concurrency=1,
                state=state,
                detail_logger=_CapturingLogger(),
                status_logger=status_logger,
                files_lock=asyncio.Lock(),
            )
            for name in sizes
        )
    )

    completed = [m for m in status_logger.infos if m.startswith("File completed")]
    assert len(completed) == 2
    for name, size in sizes.items():
        (line,) = [m for m in completed if f"{name}," in m]
        assert f"entries_processed={size}," in line
        assert f"records_written={size}," in line
    assert state.processed_entries == 5


def test_written_backend_results_can_be_read_back(tmp_path: Path) -> None:
    """A backend result in a written record validates again as BackendResult."""
    import json

    from aletheia_probe.fallback_chain import FallbackStrategy, QueryFallbackChain
    from aletheia_probe.models import BackendResult, BackendStatus

    chain = QueryFallbackChain(strategies=[FallbackStrategy.ISSN])
    chain.log_attempt(FallbackStrategy.ISSN, True)
    result = BackendResult(
        backend_name="scopus",
        status=BackendStatus.FOUND,
        confidence=0.9,
        assessment=AssessmentType.LEGITIMATE,
        response_time=0.1,
        fallback_chain=chain,
    )
    entry = BibtexEntry(
        key="k",
        journal_name="Nature",
        entry_type="article",
        venue_type=VenueType.JOURNAL,
    )
    record = mass_eval._build_assess_record(
        tmp_path / "a.bib",
        entry,
        0,
        AssessmentResult(
            input_query="Nature",
            assessment=AssessmentType.LEGITIMATE,
            confidence=0.9,
            overall_score=0.9,
            backend_results=[result],
            reasoning=[],
            processing_time=0.0,
        ),
        None,
    )

    (stored,) = json.loads(json.dumps(record, default=str))["backend_results"]
    assert stored["successful_strategy"] == "issn"
    assert stored["fallback_chain"]["attempts"][0]["strategy"] == "issn"
    assert BackendResult.model_validate(stored) == result


def _state_with_records(
    tmp_path: Path, count: int
) -> tuple[mass_eval.MassEvalState, Path]:
    state = mass_eval.MassEvalState(
        state_path=tmp_path / "state.json", mode="assess", input_path=tmp_path
    )
    output_file = tmp_path / "out" / "a.jsonl"
    for i in range(count):
        mass_eval._queue_record(state, output_file, {"record_id": f"r{i}"})
    return state, output_file


def _record_ids(output_file: Path) -> list[str]:
    if not output_file.exists():
        return []
    return [
        json.loads(line)["record_id"]
        for line in output_file.read_text(encoding="utf-8").splitlines()
    ]


@pytest.mark.asyncio
async def test_checkpoint_writes_buffered_records_before_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkpoint never reaches the disk before the records it counts."""
    state, output_file = _state_with_records(tmp_path, 3)
    seen_at_checkpoint: list[list[str]] = []
    write_payload = mass_eval._write_checkpoint_payload

    def _spy(payload: dict[str, Any], state_path: Path) -> None:
        seen_at_checkpoint.append(_record_ids(output_file))
        write_payload(payload, state_path)

    monkeypatch.setattr(mass_eval, "_write_checkpoint_payload", _spy)

    await mass_eval._checkpoint_state_async(state, force=True)

    assert seen_at_checkpoint == [["r0", "r1", "r2"]]
    assert state.state_path.exists()
    assert state.take_pending_records() == {}


@pytest.mark.asyncio
async def test_records_are_flushed_at_threshold_without_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between checkpoints the records are written in batches of the threshold."""
    monkeypatch.setattr(mass_eval, "RECORD_FLUSH_THRESHOLD", 4)
    state, output_file = _state_with_records(tmp_path, 3)
    state._last_checkpoint_time = mass_eval.time.monotonic()

    await mass_eval._checkpoint_state_async(state)
    assert _record_ids(output_file) == []

    mass_eval._queue_record(state, output_file, {"record_id": "r3"})
    await mass_eval._checkpoint_state_async(state)

    assert _record_ids(output_file) == ["r0", "r1", "r2", "r3"]
    assert not state.state_path.exists()


@pytest.mark.asyncio
async def test_concurrent_checkpoints_keep_the_newest_state(tmp_path: Path) -> None:
    """Checkpoints written concurrently reach the disk in the order they were taken."""
    state, output_file = _state_with_records(tmp_path, 0)

    async def _process(i: int) -> None:
        mass_eval._queue_record(state, output_file, {"record_id": f"r{i}"})
        state.processed_entries += 1
        await mass_eval._checkpoint_state_async(state, force=True)

    await asyncio.gather(*[_process(i) for i in range(20)])

    saved = json.loads(state.state_path.read_text(encoding="utf-8"))
    assert saved["processed_entries"] == 20
    assert sorted(_record_ids(output_file)) == sorted(f"r{i}" for i in range(20))
