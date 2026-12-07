# SPDX-License-Identifier: MIT
"""Mass evaluation of normalized bibliography records (JSON Lines input).

Works like ``mass-eval``; the input is a directory with ``submissions.jsonl``
and ``entries.jsonl`` (see ``docs/input-format.md``). One unit is the set of
entries of one bibliography file of one submission.
"""

from __future__ import annotations

import asyncio
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from ..logging_config import get_status_logger
from ..normalized_input import (
    ENTRIES_FILE_NAME,
    SUBMISSIONS_FILE_NAME,
    EntryUnit,
    NormalizedInputError,
    index_entry_units,
    load_unit,
    read_submission_ids,
)
from .mass_eval import (
    CHECKPOINT_INTERVAL_SECONDS,
    DEFAULT_MAX_CONCURRENCY,
    DEFAULT_MAX_PARALLEL_FILES,
    MASS_EVAL_DEFAULT_CACHE_TTL_HOURS,
    _process_single_file,
    run_mass_eval,
)


_UNSAFE_FILE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def output_file_name(unit: EntryUnit) -> str:
    """Name of the output file of a unit; never contains a path separator."""
    return _UNSAFE_FILE_NAME_CHARS.sub("_", unit.key) + ".jsonl"


class _JsonEntriesSource:
    """Units of an ``entries.jsonl`` file."""

    name = "json"

    def __init__(
        self, input_root: Path, require_identifier: bool, cited_only: bool
    ) -> None:
        if not input_root.is_dir():
            raise NormalizedInputError(
                f"Input path must be a directory with {SUBMISSIONS_FILE_NAME} "
                f"and {ENTRIES_FILE_NAME}: {input_root}"
            )
        self.submissions_path = input_root / SUBMISSIONS_FILE_NAME
        self.entries_path = input_root / ENTRIES_FILE_NAME
        for path in (self.submissions_path, self.entries_path):
            if not path.is_file():
                raise NormalizedInputError(f"Input file not found: {path}")
        self.require_identifier = require_identifier
        self.cited_only = cited_only
        self._units: dict[str, EntryUnit] = {}

    def unit_keys(self) -> list[str]:
        status_logger = get_status_logger()
        status_logger.info(f"Reading {self.submissions_path}")
        submission_ids = read_submission_ids(self.submissions_path)
        status_logger.info(f"Checking and indexing {self.entries_path}")
        units = index_entry_units(self.entries_path, submission_ids)
        self._units = {unit.key: unit for unit in units}
        status_logger.info(
            f"Input: {len(submission_ids)} submissions, "
            f"{sum(unit.line_count for unit in units)} entries in "
            f"{len(units)} bibliography files"
        )
        return [unit.key for unit in units]

    async def process(
        self,
        unit_key: str,
        executor: ProcessPoolExecutor | None,
        common: dict[str, Any],
    ) -> None:
        unit = self._units[unit_key]
        loop = asyncio.get_running_loop()
        entries, extras = await loop.run_in_executor(
            executor,
            load_unit,
            self.entries_path,
            unit,
            self.require_identifier,
            self.cited_only,
        )
        await _process_single_file(
            file_path=Path(unit_key),
            input_root=self.entries_path.parent,
            relax_bibtex=False,
            require_identifier=self.require_identifier,
            preloaded_entries=entries,
            output_name=output_file_name(unit),
            entry_extras=extras,
            **common,
        )


async def _async_json_eval_main(
    input_path: str,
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
    require_identifier: bool = False,
    cited_only: bool = False,
) -> None:
    """Run the two-phase evaluation on normalized JSON Lines input.

    Args:
        input_path: Directory with submissions.jsonl and entries.jsonl
        require_identifier: Whether entries without DOI and ISSN are excluded from
            assessment by venue name (state no_identifier)
        cited_only: Whether entries that are not cited are left out of the
            assessment (state not_cited)

    The other arguments are those of ``run_mass_eval``.
    """
    await run_mass_eval(
        input_path=input_path,
        make_source=lambda root: _JsonEntriesSource(
            root, require_identifier, cited_only
        ),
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


__all__ = ["_async_json_eval_main", "output_file_name"]
