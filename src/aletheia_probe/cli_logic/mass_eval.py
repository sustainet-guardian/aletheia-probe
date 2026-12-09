# SPDX-License-Identifier: MIT
"""Massive BibTeX evaluation workflow with resume/checkpoint support."""

from __future__ import annotations

import asyncio
import hashlib
import json
import multiprocessing
import os
import random
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from ..batch_assessor import BibtexBatchAssessor
from ..bibtex_parser import BibtexParser
from ..config import get_config_manager
from ..dispatcher import query_dispatcher
from ..doi_venues import DoiVenueResolver, apply_doi_venue, normalize_doi
from ..enums import AssessmentType
from ..logging_config import (
    get_detail_logger,
    get_log_level,
    get_status_logger,
    setup_logging,
)
from ..models import (
    AssessmentResult,
    BackendStatus,
    BibtexEntry,
    DoiVenue,
    QueryInput,
)
from ..normalizer import input_normalizer
from .error_handling import handle_cli_exception


STATE_VERSION = 2
CHECKPOINT_INTERVAL_SECONDS = 120
# Output records are buffered and written in batches; this many pending
# records are written without waiting for the next checkpoint.
RECORD_FLUSH_THRESHOLD = 1000
RETRY_INITIAL_SECONDS = 15.0
RETRY_MAX_SECONDS = 600.0
# Consecutive TIMEOUTs from one backend after which its failures are treated
# as systematic rather than transient, so an entry is not retried forever.
MAX_CONSECUTIVE_BACKEND_TIMEOUTS = 5
DEFAULT_MAX_CONCURRENCY = 1
COLLECT_CACHE_FLUSH_BATCH_SIZE = 2000
COLLECT_CACHE_FLUSH_INTERVAL_SECONDS = 30
# 30 days: prevents cache expiry during multi-day mass-eval runs
MASS_EVAL_DEFAULT_CACHE_TTL_HOURS = 720
DEFAULT_MAX_PARALLEL_FILES = 8


class AssessDedupeCache:
    """Process-level dedupe cache for mass-eval assess mode.

    The first article for a given journal key performs the full assessment;
    concurrent and subsequent articles for the same journal reuse the result.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._results: dict[str, AssessmentResult] = {}
        self._inflight: dict[str, asyncio.Future[AssessmentResult]] = {}
        self.cache_hits: int = 0
        self.cache_misses: int = 0

    async def get_or_claim(
        self, key: str
    ) -> tuple[bool, asyncio.Future[AssessmentResult] | AssessmentResult]:
        """Return (is_owner=True, owner_future) or (is_owner=False, result_or_future).

        When is_owner is True the caller must call mark_done or mark_failure.
        When is_owner is False the second element is either a cached AssessmentResult
        or an in-flight Future to await.
        """
        async with self._lock:
            if key in self._results:
                self.cache_hits += 1
                return False, self._results[key]
            if key in self._inflight:
                self.cache_hits += 1
                return False, self._inflight[key]
            owner_future: asyncio.Future[AssessmentResult] = (
                asyncio.get_running_loop().create_future()
            )
            self._inflight[key] = owner_future
            self.cache_misses += 1
            return True, owner_future

    async def mark_done(
        self,
        key: str,
        result: AssessmentResult,
        owner_future: asyncio.Future[AssessmentResult],
    ) -> None:
        """Store result and resolve the owner future."""
        async with self._lock:
            self._inflight.pop(key, None)
            self._results[key] = result
            if not owner_future.done():
                owner_future.set_result(result)

    async def mark_failure(
        self,
        key: str,
        error: Exception,
        owner_future: asyncio.Future[AssessmentResult],
    ) -> None:
        """Release in-flight key and propagate failure to waiters."""
        async with self._lock:
            self._inflight.pop(key, None)
            if not owner_future.done():
                owner_future.set_exception(error)

    async def snapshot(self) -> dict[str, int]:
        """Return cache statistics for status reporting."""
        async with self._lock:
            return {
                "cached": len(self._results),
                "inflight": len(self._inflight),
                "hits": self.cache_hits,
                "misses": self.cache_misses,
            }


class CollectDedupeCache:
    """Process-level dedupe cache for mass-eval collect mode."""

    def __init__(
        self,
        cache_path: Path | None,
        status_logger: Any,
        detail_logger: Any,
    ) -> None:
        self.cache_path = cache_path
        self.status_logger = status_logger
        self.detail_logger = detail_logger
        self._seen_keys: set[str] = set()
        self._pending_keys: list[str] = []
        self._inflight: dict[str, asyncio.Future[None]] = {}
        self._lock = asyncio.Lock()
        self._last_flush_time = time.time()
        self.cache_accesses: int = 0
        self.cache_hits_seen: int = 0
        self.cache_hits_wait: int = 0
        self.cache_miss_claims: int = 0
        self.cache_flushes: int = 0

    @classmethod
    async def load(
        cls,
        cache_path: Path | None,
        status_logger: Any,
        detail_logger: Any,
    ) -> CollectDedupeCache:
        """Create cache and load persisted keys from disk when available."""
        cache = cls(
            cache_path=cache_path,
            status_logger=status_logger,
            detail_logger=detail_logger,
        )
        if cache_path is None or not cache_path.exists():
            return cache

        loaded_count = 0
        with open(cache_path, encoding="utf-8") as f:
            for line in f:
                key = line.strip()
                if key:
                    cache._seen_keys.add(key)
                    loaded_count += 1

        status_logger.info(
            f"Loaded {loaded_count:,} collect dedupe keys from {cache_path}"
        )
        return cache

    async def claim_or_wait(self, key: str) -> tuple[bool, asyncio.Future[None] | None]:
        """Claim ownership for processing key, or return existing inflight future.

        Returns:
            (is_owner, future)
            - is_owner=False, future=None: key already in seen cache (skip)
            - is_owner=False, future=<Future>: wait on in-flight owner
            - is_owner=True,  future=<Future>: caller is owner and must complete key
        """
        async with self._lock:
            self.cache_accesses += 1
            if key in self._seen_keys:
                self.cache_hits_seen += 1
                return False, None

            if key in self._inflight:
                self.cache_hits_wait += 1
                return False, self._inflight[key]

            owner_future: asyncio.Future[None] = (
                asyncio.get_running_loop().create_future()
            )
            self._inflight[key] = owner_future
            self.cache_miss_claims += 1
            return True, owner_future

    async def mark_success(self, key: str, owner_future: asyncio.Future[None]) -> None:
        """Mark key processed successfully and flush pending persisted keys as needed."""
        async with self._lock:
            self._inflight.pop(key, None)
            self._seen_keys.add(key)
            self._pending_keys.append(key)
            if not owner_future.done():
                owner_future.set_result(None)

            should_flush = (
                len(self._pending_keys) >= COLLECT_CACHE_FLUSH_BATCH_SIZE
                or (time.time() - self._last_flush_time)
                >= COLLECT_CACHE_FLUSH_INTERVAL_SECONDS
            )
            if should_flush:
                self._flush_pending_locked()

    async def mark_failure(
        self, key: str, owner_future: asyncio.Future[None], error: Exception
    ) -> None:
        """Release in-flight key and propagate owner failure to waiters."""
        async with self._lock:
            self._inflight.pop(key, None)
            if not owner_future.done():
                owner_future.set_exception(error)

    async def flush(self, force: bool = False) -> None:
        """Flush pending keys to disk."""
        async with self._lock:
            if not force and len(self._pending_keys) < COLLECT_CACHE_FLUSH_BATCH_SIZE:
                if (
                    time.time() - self._last_flush_time
                ) < COLLECT_CACHE_FLUSH_INTERVAL_SECONDS:
                    return
            self._flush_pending_locked()

    def _flush_pending_locked(self) -> None:
        """Flush pending keys to disk (lock must be held)."""
        if not self._pending_keys or self.cache_path is None:
            self._last_flush_time = time.time()
            return

        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.cache_path, "a", encoding="utf-8") as f:
            f.write("\n".join(self._pending_keys))
            f.write("\n")

        flushed = len(self._pending_keys)
        self._pending_keys.clear()
        self._last_flush_time = time.time()
        self.cache_flushes += 1
        self.detail_logger.debug(
            f"Flushed {flushed:,} collect dedupe keys to {self.cache_path}"
        )

    async def snapshot(self) -> dict[str, int]:
        """Return cache statistics for status reporting."""
        async with self._lock:
            return {
                "seen_keys": len(self._seen_keys),
                "pending_keys": len(self._pending_keys),
                "inflight_keys": len(self._inflight),
                "accesses": self.cache_accesses,
                "hits_seen": self.cache_hits_seen,
                "hits_wait": self.cache_hits_wait,
                "miss_claims": self.cache_miss_claims,
                "flushes": self.cache_flushes,
            }


class MassEvalState:
    """Simple file-backed checkpoint state for long-running mass evaluation."""

    def __init__(self, state_path: Path, mode: str, input_path: Path):
        self.state_path = state_path
        self.mode = mode
        self.input_path = str(input_path)
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.updated_at = self.started_at
        self.completed_files: list[str] = []
        self.failed_files: dict[str, str] = {}
        self.file_progress: dict[str, dict[str, Any]] = {}
        self.current_file: str | None = None
        self.processed_entries: int = 0
        self.written_records: int = 0
        self.retry_count: int = 0
        self.collect_cache_hits: int = 0
        # Runtime-only: not persisted to disk
        self._last_checkpoint_time: float = 0.0
        # False in a worker process: its checkpoints write only the records,
        # the parent process keeps the state file.
        self.persist: bool = True
        # Output records not yet written, per output file (see _queue_record).
        self._pending_records: dict[Path, list[dict[str, Any]]] = {}
        self._pending_count: int = 0
        self._io_lock: asyncio.Lock | None = None

    def take_pending_records(self) -> dict[Path, list[dict[str, Any]]]:
        """Remove and return the buffered output records."""
        pending, self._pending_records = self._pending_records, {}
        self._pending_count = 0
        return pending

    def io_lock(self) -> asyncio.Lock:
        """Lock that serializes record and checkpoint writes (created in the loop)."""
        if self._io_lock is None:
            self._io_lock = asyncio.Lock()
        return self._io_lock

    def to_dict(self) -> dict[str, Any]:
        """Serialize state to dictionary."""
        return {
            "version": STATE_VERSION,
            "mode": self.mode,
            "input_path": self.input_path,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "completed_files": list(self.completed_files),
            "failed_files": dict(self.failed_files),
            "file_progress": {k: dict(v) for k, v in self.file_progress.items()},
            "current_file": self.current_file,
            "processed_entries": self.processed_entries,
            "written_records": self.written_records,
            "retry_count": self.retry_count,
            "collect_cache_hits": self.collect_cache_hits,
        }

    @classmethod
    def from_dict(cls, state_path: Path, data: dict[str, Any]) -> MassEvalState:
        """Restore state from serialized dictionary."""
        mode = str(data.get("mode", "assess"))
        input_path = Path(str(data.get("input_path", "")))
        state = cls(state_path=state_path, mode=mode, input_path=input_path)
        state.started_at = str(data.get("started_at", state.started_at))
        state.updated_at = str(data.get("updated_at", state.updated_at))
        state.completed_files = list(data.get("completed_files", []))
        state.failed_files = dict(data.get("failed_files", {}))
        state.file_progress = dict(data.get("file_progress", {}))
        current_file = data.get("current_file")
        state.current_file = str(current_file) if current_file else None
        state.processed_entries = int(data.get("processed_entries", 0))
        state.written_records = int(data.get("written_records", 0))
        state.retry_count = int(data.get("retry_count", 0))
        state.collect_cache_hits = int(data.get("collect_cache_hits", 0))
        return state


def _dedupe_key(query_input: QueryInput) -> str:
    """Key under which entries share one collect or assess result.

    Built from the whole query (``QueryInput.identity``), so entries share a
    result only if their queries are equal and the result does not depend on
    which of them is processed first.
    """
    return hashlib.blake2b(
        query_input.identity().encode("utf-8"), digest_size=16
    ).hexdigest()


def _utc_now() -> str:
    """Return UTC timestamp in ISO format."""
    return datetime.now(timezone.utc).isoformat()


def _write_checkpoint_payload(payload: dict[str, Any], state_path: Path) -> None:
    """Write a pre-built checkpoint payload to disk atomically (I/O only, safe to call from a thread).

    Uses a per-call unique temp file (mkstemp) so concurrent checkpoint threads
    cannot collide on the same .tmp path and cause FileNotFoundError on rename.
    """
    state_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=state_path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_name, state_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _checkpoint_state(state: MassEvalState, *, force: bool = False) -> None:
    """Persist checkpoint state atomically (sync — only call when no concurrent mutations).

    Throttled to CHECKPOINT_INTERVAL_SECONDS to avoid writing on every entry.
    Use force=True at structural boundaries (file completion, retries, end-of-run).
    """
    now = time.monotonic()
    if not force and (now - state._last_checkpoint_time) < CHECKPOINT_INTERVAL_SECONDS:
        return
    state.updated_at = _utc_now()
    payload = state.to_dict()
    _write_checkpoint_payload(payload, state.state_path)
    state._last_checkpoint_time = now


def _queue_record(
    state: MassEvalState, output_file: Path, record: dict[str, Any]
) -> None:
    """Buffer one output record; written by the next flush or checkpoint.

    Must be called in the same step (no await in between) as the state update
    that marks the entry as processed: every checkpoint writes the buffered
    records before the state, so a checkpoint never marks an entry as done
    whose record is not on disk.
    """
    state._pending_records.setdefault(output_file, []).append(record)
    state._pending_count += 1


def _write_records(pending: dict[Path, list[dict[str, Any]]]) -> None:
    """Append buffered records, one write per output file (I/O only, thread-safe)."""
    for output_file, records in pending.items():
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with open(output_file, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r, default=str) + "\n" for r in records))


def _write_records_and_checkpoint(
    pending: dict[Path, list[dict[str, Any]]],
    payload: dict[str, Any] | None,
    state_path: Path,
) -> None:
    """Write the records first, then the checkpoint (if any)."""
    _write_records(pending)
    if payload is not None:
        _write_checkpoint_payload(payload, state_path)


async def _checkpoint_state_async(state: MassEvalState, *, force: bool = False) -> None:
    """Write buffered records and checkpoint state without blocking the event loop.

    The event loop thread must not perform synchronous file I/O: a slow CephFS
    write (5–120 s is realistic under contention) would prevent asyncio.wait_for
    timers from firing, causing spurious backend timeouts even when the actual
    DB queries complete in milliseconds.

    The snapshot (to_dict) and the buffered records are taken here in the event
    loop before dispatching to a thread.  Because this step contains no awaits,
    no other coroutine can mutate the state in between, so the snapshot marks as
    processed exactly the entries whose records are in the batch or already
    written.  The I/O lock keeps the batches in order: records reach the disk
    before any checkpoint that counts them, and an older checkpoint never
    replaces a newer one.

    Between checkpoints (throttled to CHECKPOINT_INTERVAL_SECONDS) the records
    are written once RECORD_FLUSH_THRESHOLD of them are pending.
    """
    now = time.monotonic()
    due = force or (now - state._last_checkpoint_time) >= CHECKPOINT_INTERVAL_SECONDS
    if not due and state._pending_count < RECORD_FLUSH_THRESHOLD:
        return
    async with state.io_lock():
        payload: dict[str, Any] | None = None
        if due and state.persist:
            state.updated_at = _utc_now()
            payload = state.to_dict()
        pending = state.take_pending_records()
        await asyncio.to_thread(
            _write_records_and_checkpoint, pending, payload, state.state_path
        )
        if due:
            state._last_checkpoint_time = now


def _load_or_init_state(
    state_path: Path,
    mode: str,
    input_path: Path,
    resume: bool,
    status_logger: Any,
) -> MassEvalState:
    """Load state from disk or create a fresh state."""
    if resume and state_path.exists():
        with open(state_path, encoding="utf-8") as f:
            data = json.load(f)

        if int(data.get("version", -1)) != STATE_VERSION:
            raise ValueError(
                f"Unsupported state version in {state_path}: {data.get('version')}"
            )

        state = MassEvalState.from_dict(state_path, data)
        if state.mode != mode:
            raise ValueError(
                f"State mode mismatch: requested '{mode}', state has '{state.mode}'"
            )
        if Path(state.input_path) != input_path:
            raise ValueError(
                "State input_path mismatch: requested "
                f"'{input_path}', state has '{state.input_path}'"
            )

        status_logger.info(
            f"Resuming mass-eval from checkpoint: {state_path} "
            f"({len(state.completed_files)} completed files)"
        )
        return state

    state = MassEvalState(state_path=state_path, mode=mode, input_path=input_path)
    _checkpoint_state(state, force=True)
    return state


class _NullContext:
    """No-op async context manager used when no files_lock is provided."""

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_: object) -> None:
        pass


def _discover_bib_files(input_path: Path) -> list[Path]:
    """Discover BibTeX files from a single file or recursively from a directory."""
    if input_path.is_file():
        if input_path.suffix.lower() != ".bib":
            raise ValueError(f"Input file must end with .bib: {input_path}")
        return [input_path]

    if not input_path.is_dir():
        raise ValueError(f"Input path must be a .bib file or directory: {input_path}")

    files = sorted(path for path in input_path.rglob("*.bib") if path.is_file())
    if not files:
        raise ValueError(f"No .bib files found under {input_path}")
    return files


def _parse_bibtex_for_executor(
    file_path: Path, relax_bibtex: bool, require_identifier: bool = False
) -> list[BibtexEntry]:
    """Top-level wrapper for ProcessPoolExecutor: parse BibTeX and strip raw_entry.

    Must be a module-level function (not a closure) so ProcessPoolExecutor can
    pickle it by name.  The raw_entry field holds a pybtex Entry object which
    is not guaranteed to be picklable; it is not used downstream in mass-eval.
    """
    entries = BibtexParser.parse_bibtex_file_all(
        file_path, relax_parsing=relax_bibtex, require_identifier=require_identifier
    )
    return [e.model_copy(update={"raw_entry": None}) for e in entries]


def _build_minimal_record(
    file_path: Path,
    entry: Any,
    entry_index: int,
) -> dict[str, Any]:
    """Build minimal output record for a non-assessed entry (preprint, no_venue, etc.)."""
    return {
        "record_id": _record_id_for_entry(file_path, entry, entry_index),
        "timestamp": _utc_now(),
        "file_path": str(file_path),
        "entry_key": entry.key,
        "venue_raw": entry.journal_name,
        "venue_type": entry.venue_type.value,
        "issn": entry.issn,
        "eissn": getattr(entry, "eissn", None),
        "doi": entry.doi,
        "state": entry.state,
        "state_reason": entry.state_reason,
        "final_assessment": None,
        "confidence": None,
        "overall_score": None,
        "is_suspicious": None,
        "has_conflict": None,
        "predatory_votes": None,
        "legitimate_votes": None,
        "predatory_list_hits": [],
        "list_matches": [],
        "backend_results": [],
        "reasoning": None,
    }


def _enrich_issn_from_backends(
    entry_issn: str | None,
    entry_eissn: str | None,
    backend_results: list[Any],
) -> tuple[str | None, str | None]:
    """Return (issn, eissn) enriched from backend discoveries when input had none.

    Priority: CrossRef (distinguishes print/electronic) → OpenAlex.
    Input values are returned unchanged if already set.
    """
    issn = entry_issn
    eissn = entry_eissn

    for result in backend_results:
        if result.status != BackendStatus.FOUND:
            continue
        data = result.data or {}

        if result.backend_name == "crossref_analyzer":
            issn_types = (data.get("crossref_data") or {}).get("issn-type", [])
            for issn_entry in issn_types:
                value = issn_entry.get("value")
                if not value:
                    continue
                if issn_entry.get("type") == "print" and not issn:
                    issn = value
                elif issn_entry.get("type") == "electronic" and not eissn:
                    eissn = value
            if issn or eissn:
                break

        elif result.backend_name == "openalex_analyzer":
            oa = data.get("openalex_data") or {}
            issns = oa.get("issns") or []
            if not issn and issns:
                issn = issns[0]
            # openalex doesn't distinguish print/electronic, skip eissn

    return issn, eissn


def _build_assess_record(
    file_path: Path,
    entry: Any,
    entry_index: int,
    assessment: AssessmentResult,
    doi_venue: DoiVenue | None = None,
) -> dict[str, Any]:
    """Build output record for one entry assessment."""
    backend_results = assessment.backend_results
    predatory_votes = sum(
        1
        for result in backend_results
        if result.status == BackendStatus.FOUND
        and result.assessment == AssessmentType.PREDATORY
    )
    legitimate_votes = sum(
        1
        for result in backend_results
        if result.status == BackendStatus.FOUND
        and result.assessment == AssessmentType.LEGITIMATE
    )

    has_conflict = predatory_votes > 0 and legitimate_votes > 0

    enriched_issn, enriched_eissn = _enrich_issn_from_backends(
        entry.issn, getattr(entry, "eissn", None), backend_results
    )

    predatory_list_hits = [
        result.backend_name
        for result in backend_results
        if result.status == BackendStatus.FOUND
        and result.assessment == AssessmentType.PREDATORY
        and result.evidence_type == "predatory_list"
    ]

    return {
        "record_id": _record_id_for_entry(file_path, entry, entry_index),
        "timestamp": _utc_now(),
        "file_path": str(file_path),
        "entry_key": entry.key,
        "venue_raw": entry.journal_name,
        "venue_type": entry.venue_type.value,
        "issn": enriched_issn,
        "eissn": enriched_eissn,
        "doi": entry.doi,
        "state": "assessed",
        "state_reason": None,
        "final_assessment": assessment.assessment.value,
        "confidence": assessment.confidence,
        "overall_score": assessment.overall_score,
        "is_suspicious": assessment.assessment == AssessmentType.SUSPICIOUS,
        "has_conflict": has_conflict,
        "predatory_votes": predatory_votes,
        "legitimate_votes": legitimate_votes,
        "predatory_list_hits": predatory_list_hits,
        "list_matches": [
            match.model_dump(mode="json") for match in assessment.list_matches
        ],
        "backend_results": [
            result.model_dump(mode="json") for result in backend_results
        ],
        "reasoning": assessment.reasoning,
        "doi_venue": (
            doi_venue.model_dump(include={"venue_name", "issns", "source"})
            if doi_venue
            else None
        ),
        "doi_venue_conflict": assessment.doi_venue_conflict,
    }


def _record_id_for_entry(file_path: Path, entry: Any, entry_index: int) -> str:
    """Build the record identifier used to skip written records on resume.

    One identifier per entry of the file: the position of the entry in the
    file makes it unique, also when a key occurs twice with the same venue.
    """
    return f"{file_path}::{entry_index}::{entry.key}"


def _advance_file_progress(
    progress: dict[str, Any],
    completed_indices: set[int],
    total_entries: int,
) -> None:
    """Advance contiguous completion pointer and persist sparse completion state."""
    next_index = int(progress.get("next_entry_index", 0))
    while next_index < total_entries and next_index in completed_indices:
        completed_indices.remove(next_index)
        next_index += 1

    progress["next_entry_index"] = next_index
    progress["completed_entry_indices"] = sorted(completed_indices)


def _entry_query_input(
    entry: BibtexEntry, doi_venue: DoiVenue | None = None
) -> QueryInput:
    """Query for one entry: its venue name, venue type and ISSNs.

    The ISSNs are passed as in the ``bibtex`` command
    (``BibtexBatchAssessor.add_entry_identifiers``), followed by those of
    the venue of the entry's DOI (``apply_doi_venue``). ``doi`` and ``url``
    themselves are not passed: no backend reads them, and they would make
    every entry its own dedupe key.
    """
    query_input = input_normalizer.normalize(entry.journal_name)
    query_input.venue_type = entry.venue_type
    BibtexBatchAssessor.add_entry_identifiers(query_input, entry)
    query_input.doi = None
    query_input.url = None
    apply_doi_venue(query_input, doi_venue)
    return query_input


_doi_venue_resolver: DoiVenueResolver | None = None


async def _resolve_doi_venues(entries: list[BibtexEntry]) -> dict[str, DoiVenue]:
    """Venues of the DOIs of the entries that will be assessed."""
    global _doi_venue_resolver
    dois = [entry.doi for entry in entries if entry.state == "assessed" and entry.doi]
    if not dois:
        return {}
    if _doi_venue_resolver is None:
        _doi_venue_resolver = DoiVenueResolver()
    return await _doi_venue_resolver.resolve(dois)


async def _assess_with_retry(
    venue_name: str,
    venue_type: Any,
    retry_forever: bool,
    state: MassEvalState,
    detail_logger: Any,
    status_logger: Any,
    on_retry: Callable[[], Awaitable[int]] | None = None,
    prepared_query_input: QueryInput | None = None,
) -> AssessmentResult:
    """Assess one venue with optional retry-forever mode on transient backend failures."""
    retry_delay = RETRY_INITIAL_SECONDS
    if prepared_query_input is not None:
        query_input = prepared_query_input
    else:
        query_input = input_normalizer.normalize(venue_name)
        query_input.venue_type = venue_type

    # Track consecutive TIMEOUT responses per backend to detect systematic
    # (non-transient) failures; see MAX_CONSECUTIVE_BACKEND_TIMEOUTS.
    _consecutive_timeouts: dict[str, int] = {}

    while True:
        result = await query_dispatcher.assess_journal(query_input)

        if not retry_forever:
            return result

        # Update per-backend consecutive timeout counters.
        for br in result.backend_results:
            if br.status == BackendStatus.TIMEOUT:
                _consecutive_timeouts[br.backend_name] = (
                    _consecutive_timeouts.get(br.backend_name, 0) + 1
                )
            elif br.backend_name in _consecutive_timeouts:
                del _consecutive_timeouts[br.backend_name]

        transient_statuses = {BackendStatus.RATE_LIMITED, BackendStatus.TIMEOUT}
        transient_backends = [
            f"{backend_result.backend_name}:{backend_result.status.value}"
            for backend_result in result.backend_results
            if backend_result.status in transient_statuses
            and _consecutive_timeouts.get(backend_result.backend_name, 0)
            < MAX_CONSECUTIVE_BACKEND_TIMEOUTS
        ]
        if not transient_backends:
            return result

        if on_retry is not None:
            attempt_number = await on_retry()
        else:
            state.retry_count += 1
            await _checkpoint_state_async(state, force=True)
            attempt_number = state.retry_count

        # TIMEOUT means a local backend was too slow (system under load) — retry
        # immediately with minimal jitter, no exponential backoff.
        # RATE_LIMITED means an external API asked us to slow down — use backoff.
        only_timeouts = all(
            backend_result.status == BackendStatus.TIMEOUT
            for backend_result in result.backend_results
            if backend_result.status in transient_statuses
        )
        if only_timeouts:
            wait_seconds = random.uniform(0.1, 1.0)
        else:
            sleep_seconds = min(retry_delay, RETRY_MAX_SECONDS)
            jitter = random.uniform(0.0, sleep_seconds * 0.2)
            wait_seconds = sleep_seconds + jitter
            retry_delay = min(RETRY_MAX_SECONDS, retry_delay * 2)

        status_logger.warning(
            f"Transient backend statuses encountered for '{venue_name}'. "
            f"Backends={transient_backends}. "
            f"Retrying in {wait_seconds:.1f}s (attempt #{attempt_number})."
        )
        detail_logger.debug(
            f"Retry details: only_timeouts={only_timeouts}, wait={wait_seconds:.1f}"
        )

        await _sleep(wait_seconds)


async def _collect_with_retry(
    venue_name: str,
    venue_type: Any,
    retry_forever: bool,
    state: MassEvalState,
    detail_logger: Any,
    status_logger: Any,
    on_retry: Callable[[], Awaitable[int]] | None = None,
    prepared_query_input: QueryInput | None = None,
) -> None:
    """Warm normalization/identifier caches without running assessments."""
    retry_delay = RETRY_INITIAL_SECONDS

    while True:
        try:
            if prepared_query_input is not None:
                # A copy, because a failed attempt may have changed it.
                query_input = prepared_query_input.model_copy(deep=True)
            else:
                query_input = input_normalizer.normalize(venue_name)
                query_input.venue_type = venue_type

            (
                normalization,
                failure_reason,
            ) = await query_dispatcher._normalize_for_dispatch(query_input)
            query_input = query_dispatcher._attach_normalization_to_query(
                query_input, normalization
            )
            query_input = await query_dispatcher._enrich_query_identifiers(query_input)

            # Collect mode is best-effort cache warm-up; normalization misses are
            # recorded as detail diagnostics but do not fail processing.
            if failure_reason:
                detail_logger.debug(
                    f"Collect mode normalization note for '{venue_name}': {failure_reason}"
                )
            return

        except Exception as e:
            if not retry_forever:
                raise

            if on_retry is not None:
                attempt_number = await on_retry()
            else:
                state.retry_count += 1
                await _checkpoint_state_async(state, force=True)
                attempt_number = state.retry_count

            sleep_seconds = min(retry_delay, RETRY_MAX_SECONDS)
            jitter = random.uniform(0.0, sleep_seconds * 0.2)
            wait_seconds = sleep_seconds + jitter

            status_logger.warning(
                f"Collect mode transient failure for '{venue_name}': {e}. "
                f"Retrying in {wait_seconds:.1f}s (attempt #{attempt_number})."
            )
            detail_logger.debug(
                f"Collect retry details: base_delay={retry_delay:.1f}, "
                f"jitter={jitter:.1f}, wait={wait_seconds:.1f}"
            )

            await _sleep(wait_seconds)
            retry_delay = min(RETRY_MAX_SECONDS, retry_delay * 2)


async def _sleep(seconds: float) -> None:
    """Async sleep wrapper to keep this module easy to test."""
    import asyncio

    await asyncio.sleep(seconds)


def _load_existing_record_ids(output_file: Path) -> set[str]:
    """Load existing record IDs from JSONL file for duplicate suppression."""
    if not output_file.exists():
        return set()

    record_ids: set[str] = set()
    with open(output_file, encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            record_id = payload.get("record_id")
            if isinstance(record_id, str) and record_id:
                record_ids.add(record_id)
    return record_ids


async def _process_single_file(
    file_path: Path,
    input_root: Path,
    mode: str,
    retry_forever: bool,
    relax_bibtex: bool,
    output_dir: Path | None,
    max_concurrency: int,
    state: MassEvalState,
    detail_logger: Any,
    status_logger: Any,
    collect_dedupe_cache: CollectDedupeCache | None = None,
    assess_dedupe_cache: AssessDedupeCache | None = None,
    files_lock: asyncio.Lock | None = None,
    executor: ProcessPoolExecutor | None = None,
    require_identifier: bool = False,
    preloaded_entries: list[BibtexEntry] | None = None,
    output_name: str | None = None,
    entry_extras: list[dict[str, Any]] | None = None,
) -> None:
    """Process one .bib file with entry-level checkpointing and resume.

    With ``preloaded_entries`` the file is not parsed: the given entries are processed
    and ``file_path`` only names the unit in records and checkpoints. In that
    case ``output_name`` is the name of the output file. ``entry_extras``
    holds, per entry, fields that are added to its output record.
    """
    # Counts of this file only; the state counters are shared by all files
    # processed in parallel.
    file_counts = {"processed": 0, "written": 0, "collect_hits": 0}

    loop = asyncio.get_running_loop()

    async def _parse(relax: bool) -> list[BibtexEntry]:
        if executor is not None:
            return await loop.run_in_executor(
                executor,
                _parse_bibtex_for_executor,
                file_path,
                relax,
                require_identifier,
            )
        return BibtexParser.parse_bibtex_file_all(
            file_path, relax_parsing=relax, require_identifier=require_identifier
        )

    entries: list[BibtexEntry]
    if preloaded_entries is not None:
        entries = preloaded_entries
    else:
        try:
            entries = await _parse(relax_bibtex)
        except ValueError as parse_error:
            if relax_bibtex:
                raise

            status_logger.warning(
                f"Strict BibTeX parse failed for {file_path}. "
                "Retrying with relaxed parser mode."
            )
            detail_logger.warning(
                f"Strict parse error for {file_path}: {parse_error}. "
                "Retrying with relax_parsing=True."
            )
            entries = await _parse(True)

    def _record_with_extras(record: dict[str, Any], entry_index: int) -> dict[str, Any]:
        if entry_extras is not None:
            record.update(entry_extras[entry_index])
        return record

    async def _log_file_completion(summary_status: str) -> None:
        """Emit one status-log line with file and cache statistics."""
        message = (
            f"File completed: status={summary_status}, file={file_path}, "
            f"entries_total={len(entries)}, "
            f"entries_processed={file_counts['processed']}, "
            f"records_written={file_counts['written']}, "
            f"collect_cache_hits={file_counts['collect_hits']}"
        )
        if assess_dedupe_cache is not None:
            assess_stats = await assess_dedupe_cache.snapshot()
            message += (
                f", assess_cache_hits={assess_stats['hits']}"
                f", assess_cache_misses={assess_stats['misses']}"
                f", assess_cache_cached={assess_stats['cached']}"
            )

        if collect_dedupe_cache is None:
            status_logger.info(message)
            return

        cache_stats = await collect_dedupe_cache.snapshot()
        status_logger.info(
            f"{message}, "
            f"collect_cache_seen_keys={cache_stats['seen_keys']}, "
            f"collect_cache_accesses={cache_stats['accesses']}, "
            f"collect_cache_hit_seen={cache_stats['hits_seen']}, "
            f"collect_cache_hit_wait={cache_stats['hits_wait']}, "
            f"collect_cache_miss_claims={cache_stats['miss_claims']}, "
            f"collect_cache_inflight={cache_stats['inflight_keys']}, "
            f"collect_cache_pending_flush={cache_stats['pending_keys']}, "
            f"collect_cache_flushes={cache_stats['flushes']}"
        )

    file_key = str(file_path)
    progress = state.file_progress.setdefault(
        file_key,
        {
            "next_entry_index": 0,
            "completed_entry_indices": [],
            "written_records": 0,
            "last_error": None,
        },
    )
    next_entry_index = int(progress.get("next_entry_index", 0))
    completed_entry_indices = {
        int(index)
        for index in progress.get("completed_entry_indices", [])
        if isinstance(index, int) and index >= next_entry_index
    }

    output_file: Path | None = None
    existing_record_ids: set[str] = set()
    if mode == "assess" and output_dir is not None:
        if output_name is not None:
            relative_jsonl = output_name
        elif input_root.is_dir():
            relative_base = file_path.relative_to(input_root)
            relative_jsonl = (
                "__".join(relative_base.parts).replace(".bib", "") + ".jsonl"
            )
        else:
            relative_jsonl = file_path.stem + ".jsonl"
        output_file = output_dir / relative_jsonl
        existing_record_ids = _load_existing_record_ids(output_file)

    if next_entry_index >= len(entries):
        status_logger.info(
            f"File already complete by checkpoint: {file_path} (entries={len(entries)})"
        )
        async with files_lock if files_lock else _NullContext():
            if file_key not in state.completed_files:
                state.completed_files.append(file_key)
            state.failed_files.pop(file_key, None)
            progress["completed_entry_indices"] = []
            progress["last_error"] = None
            await _checkpoint_state_async(state, force=True)
        await _log_file_completion("already_complete")
        return

    pending_indices = [
        index
        for index in range(next_entry_index, len(entries))
        if index not in completed_entry_indices
    ]
    if not pending_indices:
        _advance_file_progress(progress, completed_entry_indices, len(entries))
        async with files_lock if files_lock else _NullContext():
            if file_key not in state.completed_files:
                state.completed_files.append(file_key)
            state.failed_files.pop(file_key, None)
            progress["last_error"] = None
            await _checkpoint_state_async(state, force=True)
        await _log_file_completion("already_complete_sparse")
        return

    # One batch lookup for the file; the dedupe keys include the DOI's ISSNs.
    doi_venues = await _resolve_doi_venues([entries[i] for i in pending_indices])

    workers = max(1, min(max_concurrency, len(pending_indices)))
    index_queue: asyncio.Queue[int] = asyncio.Queue()
    for index in pending_indices:
        index_queue.put_nowait(index)

    state_lock = asyncio.Lock()

    async def _reserve_retry_attempt() -> int:
        async with state_lock:
            state.retry_count += 1
            await _checkpoint_state_async(state, force=True)
            return state.retry_count

    async def _write_assessment_error_record(entry_index: int, e: Exception) -> None:
        """Write an error record for an entry that failed with a non-transient error."""
        if output_file is None:
            return
        entry = entries[entry_index]
        record = _record_with_extras(
            _build_minimal_record(file_path, entry, entry_index), entry_index
        )
        record["state"] = "error"
        record["state_reason"] = str(e)
        record_id = str(record["record_id"])
        status_logger.warning(f"Skipping entry '{entry.key}' in {file_path}: {e}")
        async with state_lock:
            if record_id not in existing_record_ids:
                _queue_record(state, output_file, record)
                existing_record_ids.add(record_id)
                state.written_records += 1
                file_counts["written"] += 1
                progress["written_records"] = (
                    int(progress.get("written_records", 0)) + 1
                )
            state.processed_entries += 1
            file_counts["processed"] += 1
            completed_entry_indices.add(entry_index)
            _advance_file_progress(progress, completed_entry_indices, len(entries))
            progress["last_error"] = str(e)
            await _checkpoint_state_async(state)

    async def _process_entry(entry_index: int) -> None:
        entry = entries[entry_index]
        detail_logger.debug(
            f"Processing entry {entry_index + 1}/{len(entries)} in {file_path}: "
            f"key={entry.key}, venue_type={entry.venue_type.value}, state={entry.state}"
        )

        if entry.state != "assessed":
            # Non-assessed entry: skip backend calls, write minimal record in assess mode
            if mode == "assess":
                if output_file is None:
                    raise ValueError("Output file is not configured in assess mode")
                record = _record_with_extras(
                    _build_minimal_record(file_path, entry, entry_index), entry_index
                )
                record_id = str(record["record_id"])
                async with state_lock:
                    if record_id not in existing_record_ids:
                        _queue_record(state, output_file, record)
                        existing_record_ids.add(record_id)
                        state.written_records += 1
                        file_counts["written"] += 1
                        progress["written_records"] = (
                            int(progress.get("written_records", 0)) + 1
                        )
                    state.processed_entries += 1
                    file_counts["processed"] += 1
                    completed_entry_indices.add(entry_index)
                    _advance_file_progress(
                        progress, completed_entry_indices, len(entries)
                    )
                    progress["last_error"] = None
                    await _checkpoint_state_async(state)
            else:
                # collect mode: nothing to cache for non-assessed entry
                async with state_lock:
                    state.processed_entries += 1
                    file_counts["processed"] += 1
                    completed_entry_indices.add(entry_index)
                    _advance_file_progress(
                        progress, completed_entry_indices, len(entries)
                    )
                    progress["last_error"] = None
                    await _checkpoint_state_async(state)
            return

        doi_venue = doi_venues.get(normalize_doi(entry.doi) or "")
        entry_query_input = _entry_query_input(entry, doi_venue)
        if mode == "collect":
            collect_cache_key = _dedupe_key(entry_query_input)

            if collect_dedupe_cache is not None:
                is_owner, wait_future = await collect_dedupe_cache.claim_or_wait(
                    collect_cache_key
                )
                if not is_owner:
                    if wait_future is not None:
                        await wait_future
                    async with state_lock:
                        state.collect_cache_hits += 1
                        file_counts["collect_hits"] += 1
                        state.processed_entries += 1
                        file_counts["processed"] += 1
                        completed_entry_indices.add(entry_index)
                        _advance_file_progress(
                            progress, completed_entry_indices, len(entries)
                        )
                        progress["last_error"] = None
                        await _checkpoint_state_async(state)
                    return

                if wait_future is None:
                    raise ValueError("Collect dedupe cache owner future is missing")

                try:
                    await _collect_with_retry(
                        venue_name=entry.journal_name,
                        venue_type=entry.venue_type,
                        retry_forever=retry_forever,
                        state=state,
                        detail_logger=detail_logger,
                        status_logger=status_logger,
                        on_retry=_reserve_retry_attempt,
                        prepared_query_input=entry_query_input,
                    )
                    await collect_dedupe_cache.mark_success(
                        collect_cache_key, wait_future
                    )
                except Exception as e:
                    await collect_dedupe_cache.mark_failure(
                        collect_cache_key, wait_future, e
                    )
                    raise
            else:
                await _collect_with_retry(
                    venue_name=entry.journal_name,
                    venue_type=entry.venue_type,
                    retry_forever=retry_forever,
                    state=state,
                    detail_logger=detail_logger,
                    status_logger=status_logger,
                    on_retry=_reserve_retry_attempt,
                    prepared_query_input=entry_query_input,
                )

            async with state_lock:
                state.processed_entries += 1
                file_counts["processed"] += 1
                completed_entry_indices.add(entry_index)
                _advance_file_progress(progress, completed_entry_indices, len(entries))
                progress["last_error"] = None
                await _checkpoint_state_async(state)
        else:
            if assess_dedupe_cache is not None:
                assess_key = _dedupe_key(entry_query_input)
                is_owner, future_or_result = await assess_dedupe_cache.get_or_claim(
                    assess_key
                )
                if is_owner:
                    owner_future = future_or_result
                    assert isinstance(owner_future, asyncio.Future)
                    try:
                        assessment = await _assess_with_retry(
                            venue_name=entry.journal_name,
                            venue_type=entry.venue_type,
                            retry_forever=retry_forever,
                            state=state,
                            detail_logger=detail_logger,
                            status_logger=status_logger,
                            on_retry=_reserve_retry_attempt,
                            prepared_query_input=entry_query_input,
                        )
                        await assess_dedupe_cache.mark_done(
                            assess_key, assessment, owner_future
                        )
                    except ValueError as exc:
                        await assess_dedupe_cache.mark_failure(
                            assess_key, exc, owner_future
                        )
                        await _write_assessment_error_record(entry_index, exc)
                        return
                    except Exception as exc:
                        await assess_dedupe_cache.mark_failure(
                            assess_key, exc, owner_future
                        )
                        raise
                elif isinstance(future_or_result, asyncio.Future):
                    try:
                        assessment = await future_or_result
                    except ValueError as e:
                        await _write_assessment_error_record(entry_index, e)
                        return
                else:
                    assessment = future_or_result
            else:
                try:
                    assessment = await _assess_with_retry(
                        venue_name=entry.journal_name,
                        venue_type=entry.venue_type,
                        retry_forever=retry_forever,
                        state=state,
                        detail_logger=detail_logger,
                        status_logger=status_logger,
                        on_retry=_reserve_retry_attempt,
                        prepared_query_input=entry_query_input,
                    )
                except ValueError as e:
                    await _write_assessment_error_record(entry_index, e)
                    return
            if output_file is None:
                raise ValueError("Output file is not configured in assess mode")
            record = _record_with_extras(
                _build_assess_record(
                    file_path, entry, entry_index, assessment, doi_venue
                ),
                entry_index,
            )
            record_id = str(record["record_id"])

            async with state_lock:
                if record_id not in existing_record_ids:
                    _queue_record(state, output_file, record)
                    existing_record_ids.add(record_id)
                    state.written_records += 1
                    file_counts["written"] += 1
                    progress["written_records"] = (
                        int(progress.get("written_records", 0)) + 1
                    )

                state.processed_entries += 1

                file_counts["processed"] += 1
                completed_entry_indices.add(entry_index)
                _advance_file_progress(progress, completed_entry_indices, len(entries))
                progress["last_error"] = None
                await _checkpoint_state_async(state)

    async def _worker() -> None:
        while True:
            try:
                entry_index = index_queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            try:
                await _process_entry(entry_index)
            except Exception:
                raise
            finally:
                index_queue.task_done()

    status_logger.info(
        f"Processing file with {workers} worker(s): {file_path} "
        f"(pending entries: {len(pending_indices)})"
    )
    tasks = [asyncio.create_task(_worker()) for _ in range(workers)]
    try:
        await asyncio.gather(*tasks)
    except Exception:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise

    async with files_lock if files_lock else _NullContext():
        if file_key not in state.completed_files:
            state.completed_files.append(file_key)
        state.failed_files.pop(file_key, None)
        progress["completed_entry_indices"] = []
        progress["last_error"] = None
        await _checkpoint_state_async(state, force=True)
    await _log_file_completion("processed")


class UnitSource(Protocol):
    """Input of a mass evaluation run: a list of units, each processed alone.

    A unit is one bibliography file; its key names it in the checkpoint
    state and in the output records.
    """

    #: Name of the run in log messages
    name: str

    def unit_keys(self) -> list[str]:
        """Return the keys of all units, in processing order."""
        ...

    async def process(
        self,
        unit_key: str,
        executor: ProcessPoolExecutor | None,
        common: dict[str, Any],
    ) -> None:
        """Process one unit; ``common`` holds the shared ``_process_single_file`` arguments.

        ``executor`` is None in a worker process (``workers`` > 1); CPU-bound
        parsing then runs in a thread of the worker.
        """
        ...


class _BibFileSource:
    """BibTeX files: a single .bib file or all .bib files under a directory."""

    name = "mass-eval"

    def __init__(
        self, input_root: Path, relax_bibtex: bool, require_identifier: bool
    ) -> None:
        self.input_root = input_root
        self.relax_bibtex = relax_bibtex
        self.require_identifier = require_identifier

    def unit_keys(self) -> list[str]:
        return [str(path) for path in _discover_bib_files(self.input_root)]

    async def process(
        self,
        unit_key: str,
        executor: ProcessPoolExecutor | None,
        common: dict[str, Any],
    ) -> None:
        await _process_single_file(
            file_path=Path(unit_key),
            input_root=self.input_root,
            relax_bibtex=self.relax_bibtex,
            require_identifier=self.require_identifier,
            executor=executor,
            **common,
        )


# ── Worker processes (``workers`` > 1) ─────────────────────────────────────
# Each worker process processes whole units, one at a time, on its own event
# loop, and writes their output records itself. The parent process keeps the
# state file: a worker returns the unit's progress and counters, the parent
# merges them. A unit interrupted in a worker starts again from the progress
# the parent last saved; records already written are not written twice
# (record ids of the output file).

# Per-process objects of a worker, set by _worker_init.
_WORKER: dict[str, Any] = {}


def _worker_init(
    source: UnitSource,
    settings: dict[str, Any],
    worker_counter: Any,
    log_level: str,
    config_path: Path | None,
) -> None:
    """Set up a worker process: logging, configuration, event loop, dedupe caches.

    Each worker writes its own log file, ``aletheia-probe.worker<N>.log`` next
    to the main log file (N counts the workers from 1), rotated like it.
    Sending the records to the main process instead would cost more CPU time
    than the assessment itself.
    """
    with worker_counter.get_lock():
        worker_counter.value += 1
        worker_number = worker_counter.value
    setup_logging(level=log_level, log_name=f"aletheia-probe.worker{worker_number}.log")
    if config_path is not None:
        get_config_manager(config_path, force_reload=True)
    query_dispatcher.set_cache_ttl_hours_override(settings["cache_ttl_hours"])
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    status_logger = get_status_logger()
    detail_logger = get_detail_logger()
    collect_dedupe_cache: CollectDedupeCache | None = None
    assess_dedupe_cache: AssessDedupeCache | None = None
    if settings["mode"] == "collect":
        collect_dedupe_cache = loop.run_until_complete(
            CollectDedupeCache.load(
                cache_path=settings["collect_cache_path"],
                status_logger=status_logger,
                detail_logger=detail_logger,
            )
        )
    else:
        assess_dedupe_cache = AssessDedupeCache()
    _WORKER.update(
        loop=loop,
        source=source,
        settings=settings,
        collect_dedupe_cache=collect_dedupe_cache,
        assess_dedupe_cache=assess_dedupe_cache,
    )


def _worker_process_unit(
    unit_key: str, progress: dict[str, Any] | None, index: int, total: int
) -> dict[str, Any]:
    """Process one unit in a worker process (runs in the worker)."""
    loop: asyncio.AbstractEventLoop = _WORKER["loop"]
    return loop.run_until_complete(_worker_unit(unit_key, progress, index, total))


async def _worker_unit(
    unit_key: str, progress: dict[str, Any] | None, index: int, total: int
) -> dict[str, Any]:
    """Process one unit with a state of its own; return what the parent merges."""
    settings = _WORKER["settings"]
    status_logger = get_status_logger()
    detail_logger = get_detail_logger()
    state = MassEvalState(
        state_path=settings["state_path"],
        mode=settings["mode"],
        input_path=Path(settings["input_path"]),
    )
    state.persist = False
    if progress is not None:
        state.file_progress[unit_key] = dict(progress)
    collect_dedupe_cache: CollectDedupeCache | None = _WORKER["collect_dedupe_cache"]
    common: dict[str, Any] = {
        "mode": settings["mode"],
        "retry_forever": settings["retry_forever"],
        "output_dir": settings["output_dir"],
        "max_concurrency": settings["max_concurrency"],
        "state": state,
        "detail_logger": detail_logger,
        "status_logger": status_logger,
        "collect_dedupe_cache": collect_dedupe_cache,
        "assess_dedupe_cache": _WORKER["assess_dedupe_cache"],
        "files_lock": asyncio.Lock(),
    }
    error: str | None = None
    status_logger.info(f"[{index}/{total}] Processing {unit_key}")
    try:
        await _WORKER["source"].process(unit_key, None, common)
    except Exception as e:
        error = str(e)
        status_logger.error(f"Failed processing {unit_key}: {e}")
        detail_logger.exception(f"worker file failure: {unit_key}: {e}")
    # Records of the entries counted in the returned progress reach the disk
    # before the parent can save that progress.
    await _checkpoint_state_async(state, force=True)
    if collect_dedupe_cache is not None:
        await collect_dedupe_cache.flush(force=True)
    return {
        "unit_key": unit_key,
        "error": error,
        "completed": unit_key in state.completed_files,
        "progress": state.file_progress.get(unit_key),
        "processed_entries": state.processed_entries,
        "written_records": state.written_records,
        "retry_count": state.retry_count,
        "collect_cache_hits": state.collect_cache_hits,
    }


def _merge_unit_result(state: MassEvalState, result: dict[str, Any]) -> None:
    """Merge the result of a worker's unit into the parent's state."""
    unit_key = result["unit_key"]
    for counter in (
        "processed_entries",
        "written_records",
        "retry_count",
        "collect_cache_hits",
    ):
        setattr(state, counter, getattr(state, counter) + int(result[counter]))
    if result["progress"] is not None:
        state.file_progress[unit_key] = result["progress"]
    if result["error"] is not None:
        state.failed_files[unit_key] = result["error"]
        progress = state.file_progress.setdefault(
            unit_key,
            {"next_entry_index": 0, "written_records": 0, "last_error": None},
        )
        progress["last_error"] = result["error"]
    elif result["completed"]:
        if unit_key not in state.completed_files:
            state.completed_files.append(unit_key)
        state.failed_files.pop(unit_key, None)


async def _run_units_in_workers(
    source: UnitSource,
    pending_units: list[str],
    state: MassEvalState,
    files_lock: asyncio.Lock,
    workers: int,
    settings: dict[str, Any],
) -> None:
    """Process the pending units in ``workers`` processes; the parent keeps the state."""
    status_logger = get_status_logger()
    context = multiprocessing.get_context("spawn")
    worker_counter = context.Value("i", 0)
    config_path = get_config_manager().config_path
    total = len(pending_units)
    loop = asyncio.get_running_loop()
    with ProcessPoolExecutor(
        max_workers=workers,
        mp_context=context,
        initializer=_worker_init,
        initargs=(
            source,
            settings,
            worker_counter,
            get_log_level(),
            config_path,
        ),
    ) as pool:

        async def _unit(index: int, unit_key: str) -> None:
            async with files_lock:
                progress = state.file_progress.get(unit_key)
                progress = dict(progress) if progress is not None else None
            try:
                result = await loop.run_in_executor(
                    pool, _worker_process_unit, unit_key, progress, index, total
                )
            except Exception as e:
                # The worker process itself failed (e.g. it was killed).
                status_logger.error(f"Failed processing {unit_key}: {e}")
                result = {
                    "unit_key": unit_key,
                    "error": str(e) or type(e).__name__,
                    "completed": False,
                    "progress": None,
                    "processed_entries": 0,
                    "written_records": 0,
                    "retry_count": 0,
                    "collect_cache_hits": 0,
                }
            async with files_lock:
                _merge_unit_result(state, result)
                await _checkpoint_state_async(state)

        await asyncio.gather(
            *[_unit(index, key) for index, key in enumerate(pending_units, start=1)]
        )


async def run_mass_eval(
    input_path: str,
    make_source: Callable[[Path], UnitSource],
    mode: str,
    output_dir: str | None,
    state_file: str,
    resume: bool,
    retry_forever: bool,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    checkpoint_interval_seconds: int = CHECKPOINT_INTERVAL_SECONDS,
    collect_cache_file: str | None = None,
    cache_ttl_hours: int = MASS_EVAL_DEFAULT_CACHE_TTL_HOURS,
    max_parallel_files: int = DEFAULT_MAX_PARALLEL_FILES,
    workers: int = 1,
) -> None:
    """Run a two-phase mass evaluation with checkpointing over the units of a source.

    Args:
        input_path: Input file or directory; passed to ``make_source``
        make_source: Builds the unit source from the resolved input path
        mode: 'collect' or 'assess'
        output_dir: Output directory for assess mode JSONL records
        state_file: Checkpoint JSON file path
        resume: Whether to resume from an existing checkpoint
        retry_forever: Retry indefinitely on transient backend failures
        max_concurrency: Number of concurrent entry workers per unit
        checkpoint_interval_seconds: Maximum interval between forced checkpoints
        collect_cache_file: Persistent dedupe key file used in collect mode (None: none)
        cache_ttl_hours: Assessment cache TTL in hours (default: 30 days)
        max_parallel_files: Maximum number of units processed concurrently
            (in one process, i.e. with ``workers`` 1)
        workers: Number of processes that process units; with more than one,
            each worker process handles one unit at a time
    """
    status_logger = get_status_logger()
    detail_logger = get_detail_logger()
    run_name = "mass evaluation"

    try:
        normalized_mode = mode.strip().lower()
        if normalized_mode not in {"collect", "assess"}:
            raise ValueError(f"Invalid mode: {mode}. Use 'collect' or 'assess'.")
        if max_concurrency < 1:
            raise ValueError(
                f"Invalid max_concurrency={max_concurrency}; expected value >= 1."
            )
        if max_parallel_files < 1:
            raise ValueError(
                f"Invalid max_parallel_files={max_parallel_files}; expected value >= 1."
            )
        if workers < 1:
            raise ValueError(f"Invalid workers={workers}; expected value >= 1.")

        query_dispatcher.set_cache_ttl_hours_override(cache_ttl_hours)
        status_logger.info(f"Assessment cache TTL set to {cache_ttl_hours}h")

        input_root = Path(input_path).expanduser().resolve()
        state_path = Path(state_file).expanduser().resolve()
        source = make_source(input_root)
        run_name = source.name

        if normalized_mode == "assess":
            if not output_dir:
                raise ValueError("--output-dir is required in assess mode")
            output_root = Path(output_dir).expanduser().resolve()
            output_root.mkdir(parents=True, exist_ok=True)
        else:
            output_root = None

        collect_dedupe_cache: CollectDedupeCache | None = None
        if normalized_mode == "collect":
            cache_path = (
                Path(collect_cache_file).expanduser().resolve()
                if collect_cache_file
                else None
            )
            collect_dedupe_cache = await CollectDedupeCache.load(
                cache_path=cache_path,
                status_logger=status_logger,
                detail_logger=detail_logger,
            )

        assess_dedupe_cache: AssessDedupeCache | None = None
        if normalized_mode == "assess":
            assess_dedupe_cache = AssessDedupeCache()

        unit_keys = source.unit_keys()
        state = _load_or_init_state(
            state_path=state_path,
            mode=normalized_mode,
            input_path=input_root,
            resume=resume,
            status_logger=status_logger,
        )

        completed = set(state.completed_files)
        pending_units = [key for key in unit_keys if key not in completed]

        status_logger.info(
            f"{run_name} mode={normalized_mode}, files_total={len(unit_keys)}, "
            f"files_pending={len(pending_units)}, max_concurrency={max_concurrency}, "
            f"max_parallel_files={max_parallel_files}, workers={workers}"
        )

        files_lock = asyncio.Lock()
        semaphore = asyncio.Semaphore(max_parallel_files)
        # Pre-assign display indices so log messages are ordered by start position
        unit_indices = {key: i for i, key in enumerate(pending_units, start=1)}
        total_pending = len(pending_units)

        common: dict[str, Any] = {
            "mode": normalized_mode,
            "retry_forever": retry_forever,
            "output_dir": output_root,
            "max_concurrency": max_concurrency,
            "state": state,
            "detail_logger": detail_logger,
            "status_logger": status_logger,
            "collect_dedupe_cache": collect_dedupe_cache,
            "assess_dedupe_cache": assess_dedupe_cache,
            "files_lock": files_lock,
        }

        async def _checkpoint_loop() -> None:
            while True:
                await asyncio.sleep(checkpoint_interval_seconds)
                async with files_lock:
                    await _checkpoint_state_async(state, force=True)
                    if collect_dedupe_cache is not None:
                        await collect_dedupe_cache.flush()

        checkpoint_task = asyncio.create_task(_checkpoint_loop())

        async def _unit_task(unit_key: str) -> None:
            index = unit_indices[unit_key]
            async with semaphore:
                async with files_lock:
                    state.current_file = unit_key
                status_logger.info(f"[{index}/{total_pending}] Processing {unit_key}")
                try:
                    await source.process(unit_key, executor, common)
                except Exception as e:
                    async with files_lock:
                        state.failed_files[unit_key] = str(e)
                        file_progress = state.file_progress.setdefault(
                            unit_key,
                            {
                                "next_entry_index": 0,
                                "written_records": 0,
                                "last_error": None,
                            },
                        )
                        file_progress["last_error"] = str(e)
                    status_logger.error(f"Failed processing {unit_key}: {e}")
                    detail_logger.exception(f"{run_name} file failure: {unit_key}: {e}")

        if workers > 1:
            await _run_units_in_workers(
                source,
                pending_units,
                state,
                files_lock,
                workers,
                {
                    "mode": normalized_mode,
                    "retry_forever": retry_forever,
                    "output_dir": output_root,
                    "max_concurrency": max_concurrency,
                    "state_path": state_path,
                    "input_path": str(input_root),
                    "cache_ttl_hours": cache_ttl_hours,
                    "collect_cache_path": (
                        collect_dedupe_cache.cache_path
                        if collect_dedupe_cache is not None
                        else None
                    ),
                },
            )
        else:
            with ProcessPoolExecutor(
                max_workers=max_parallel_files,
                mp_context=multiprocessing.get_context("spawn"),
            ) as executor:
                await asyncio.gather(*[_unit_task(key) for key in pending_units])

        checkpoint_task.cancel()
        try:
            await checkpoint_task
        except asyncio.CancelledError:
            pass

        state.current_file = None
        await _checkpoint_state_async(state, force=True)
        if collect_dedupe_cache is not None:
            await collect_dedupe_cache.flush(force=True)

        status_logger.info(
            f"{run_name} completed. "
            f"processed_entries={state.processed_entries}, "
            f"written_records={state.written_records}, "
            f"failed_files={len(state.failed_files)}, "
            f"collect_cache_hits={state.collect_cache_hits}"
        )

        sys.exit(0 if not state.failed_files else 1)

    except Exception as e:
        handle_cli_exception(e, verbose=True, context=run_name)


async def _async_mass_eval_main(
    input_path: str,
    mode: str,
    output_dir: str | None,
    state_file: str,
    resume: bool,
    relax_bibtex: bool,
    retry_forever: bool,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    checkpoint_interval_seconds: int = CHECKPOINT_INTERVAL_SECONDS,
    collect_cache_file: str | None = None,
    cache_ttl_hours: int = MASS_EVAL_DEFAULT_CACHE_TTL_HOURS,
    max_parallel_files: int = DEFAULT_MAX_PARALLEL_FILES,
    workers: int = 1,
    require_identifier: bool = False,
) -> None:
    """Run massive two-phase BibTeX evaluation workflow with checkpointing.

    Args:
        input_path: Path to a .bib file or directory containing .bib files
        relax_bibtex: Whether to use relaxed BibTeX parsing
        require_identifier: Whether entries without DOI and ISSN are excluded from
            assessment by venue name (state no_identifier)

    The other arguments are those of ``run_mass_eval``.
    """
    await run_mass_eval(
        input_path=input_path,
        make_source=lambda root: _BibFileSource(root, relax_bibtex, require_identifier),
        mode=mode,
        output_dir=output_dir,
        state_file=state_file,
        resume=resume,
        retry_forever=retry_forever,
        max_concurrency=max_concurrency,
        checkpoint_interval_seconds=checkpoint_interval_seconds,
        collect_cache_file=collect_cache_file,
        cache_ttl_hours=cache_ttl_hours,
        max_parallel_files=max_parallel_files,
        workers=workers,
    )


__all__ = ["UnitSource", "_async_mass_eval_main", "run_mass_eval"]
