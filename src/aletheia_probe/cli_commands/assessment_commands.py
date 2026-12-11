# SPDX-License-Identifier: MIT
"""Assessment-oriented CLI commands."""

from pathlib import Path

import click

from ..cli_logic.summarize import PER_FILE_NAME, SUMMARY_FILE_NAME, summarize
from ..models import VenueType
from ..paths import state_dir
from .context import CoreCommandContext


def default_json_state_file(mode: str) -> str:
    """Default checkpoint file of ``json --mode MODE``.

    One per mode: with a shared file, ``assess`` after a finished ``collect``
    found the collect state and stopped with a mode mismatch (#1238).
    """
    return str(state_dir() / f"json-eval-{mode}-state.json")


def register_assessment_commands(
    main: click.Group, context: CoreCommandContext
) -> None:
    """Register assessment and BibTeX commands."""

    @main.command()
    @click.argument("journal_name")
    @click.option("--verbose", "-v", is_flag=True, help="Enable verbose output")
    @click.option(
        "--no-acronyms",
        is_flag=True,
        help="Do not retry with a name from the acronym table",
    )
    @click.option(
        "--format",
        "output_format",
        default="text",
        type=click.Choice(["text", "json"]),
        help="Output format",
    )
    def journal(
        journal_name: str,
        verbose: bool,
        no_acronyms: bool,
        output_format: str,
    ) -> None:
        """Assess whether a journal is predatory or legitimate."""
        context.run_async(
            context.async_assess_publication(
                journal_name,
                "journal",
                verbose,
                output_format,
                use_acronyms=not no_acronyms,
            )
        )

    @main.command()
    @click.argument("conference_name")
    @click.option("--verbose", "-v", is_flag=True, help="Enable verbose output")
    @click.option(
        "--no-acronyms",
        is_flag=True,
        help="Do not retry with a name from the acronym table",
    )
    @click.option(
        "--format",
        "output_format",
        default="text",
        type=click.Choice(["text", "json"]),
        help="Output format",
    )
    def conference(
        conference_name: str,
        verbose: bool,
        no_acronyms: bool,
        output_format: str,
    ) -> None:
        """Assess whether a conference is predatory or legitimate."""
        context.run_async(
            context.async_assess_publication(
                conference_name,
                "conference",
                verbose,
                output_format,
                use_acronyms=not no_acronyms,
            )
        )

    @main.command()
    @click.argument("bibtex_file", type=click.Path(exists=True))
    @click.option("--verbose", "-v", is_flag=True, help="Enable verbose output")
    @click.option(
        "--format",
        "output_format",
        default="text",
        type=click.Choice(["text", "json"]),
        help="Output format",
    )
    @click.option(
        "--relax-bibtex",
        is_flag=True,
        help="Enable relaxed BibTeX parsing to handle malformed files",
    )
    @click.option(
        "--require-identifier",
        is_flag=True,
        help="Do not assess by venue name entries without DOI and ISSN",
    )
    def bibtex(
        bibtex_file: str,
        verbose: bool,
        output_format: str,
        relax_bibtex: bool,
        require_identifier: bool,
    ) -> None:
        """Assess all journals in a BibTeX file for predatory status."""
        context.run_async(
            context.async_bibtex_main(
                bibtex_file,
                verbose,
                output_format,
                relax_bibtex,
                require_identifier,
            )
        )

    @main.command("json")
    @click.argument(
        "input_dir", type=click.Path(exists=True, file_okay=False, dir_okay=True)
    )
    @click.option(
        "--mode",
        type=click.Choice(["collect", "assess"]),
        default="assess",
        show_default=True,
        help="Execution phase: collect (cache warm-up) or assess (write output)",
    )
    @click.option(
        "--output-dir",
        type=click.Path(file_okay=False, dir_okay=True),
        default=None,
        help="Directory for JSONL output, one file per bibliography file "
        "(required in assess mode)",
    )
    @click.option(
        "--state-file",
        type=click.Path(dir_okay=False),
        default=None,
        show_default="<state dir>/json-eval-<mode>-state.json",
        help="Checkpoint state file for resume support; each mode has its own "
        "by default",
    )
    @click.option(
        "--resume/--no-resume",
        default=True,
        show_default=True,
        help="Resume from checkpoint state if available",
    )
    @click.option(
        "--retry-forever",
        is_flag=True,
        help="Retry indefinitely on transient backend failures (rate limits/timeouts)",
    )
    @click.option(
        "--max-concurrency",
        type=click.IntRange(min=1),
        default=1,
        show_default=True,
        help="Concurrent entry workers per bibliography file",
    )
    @click.option(
        "--collect-cache-file",
        type=click.Path(dir_okay=False),
        default=lambda: str(state_dir() / "mass-eval-collect-cache.keys"),
        show_default="<state dir>/mass-eval-collect-cache.keys",
        help="Persistent dedupe key file used in collect mode",
    )
    @click.option(
        "--cache-ttl-hours",
        type=click.IntRange(min=1),
        default=720,
        show_default=True,
        help="Assessment cache TTL in hours (default: 720 = 30 days)",
    )
    @click.option(
        "--max-parallel-files",
        type=click.IntRange(min=1),
        default=8,
        show_default=True,
        help="Maximum number of bibliography files processed concurrently",
    )
    @click.option(
        "--workers",
        type=click.IntRange(min=1),
        default=1,
        show_default=True,
        help=(
            "Number of processes that assess files in parallel; with more than "
            "one, each process handles one file at a time"
        ),
    )
    @click.option(
        "--require-identifier",
        is_flag=True,
        help="Do not assess by venue name entries without DOI and ISSN",
    )
    @click.option(
        "--cited-only",
        is_flag=True,
        help="Do not assess entries that are not cited (state not_cited)",
    )
    def json_eval(
        input_dir: str,
        mode: str,
        output_dir: str | None,
        state_file: str | None,
        resume: bool,
        retry_forever: bool,
        max_concurrency: int,
        collect_cache_file: str,
        cache_ttl_hours: int,
        max_parallel_files: int,
        workers: int,
        require_identifier: bool,
        cited_only: bool,
    ) -> None:
        """Evaluate normalized bibliography records (submissions.jsonl, entries.jsonl).

        INPUT_DIR holds the two JSON Lines files described in
        docs/input-format.md. Runs in two phases (collect, assess), with checkpoint/resume.
        """
        context.run_async(
            context.async_json_eval_main(
                input_path=input_dir,
                mode=mode,
                output_dir=output_dir,
                state_file=state_file or default_json_state_file(mode),
                resume=resume,
                retry_forever=retry_forever,
                max_concurrency=max_concurrency,
                collect_cache_file=collect_cache_file,
                cache_ttl_hours=cache_ttl_hours,
                max_parallel_files=max_parallel_files,
                workers=workers,
                require_identifier=require_identifier,
                cited_only=cited_only,
            )
        )

    @main.command("summarize")
    @click.argument(
        "results_dir", type=click.Path(exists=True, file_okay=False, dir_okay=True)
    )
    @click.option(
        "--output",
        "output_dir",
        type=click.Path(file_okay=False, dir_okay=True),
        required=True,
        help=f"Directory for {SUMMARY_FILE_NAME} and {PER_FILE_NAME}",
    )
    @click.option(
        "--workers",
        type=click.IntRange(min=1),
        default=1,
        show_default=True,
        help="Number of processes that read the result files",
    )
    @context.handle_cli_errors
    def summarize_command(results_dir: str, output_dir: str, workers: int) -> None:
        """Count the records of `json --mode assess` (see docs/summarize.md).

        RESULTS_DIR is the --output-dir of the assess run. Writes the totals to
        summary.json and the same counts per result file to per_file.jsonl.
        """
        summary = summarize(Path(results_dir), Path(output_dir), workers=workers)
        click.echo(
            f"{summary['files']} files, {summary['records']} records "
            f"({summary['bad_lines']} unreadable lines) -> {output_dir}"
        )


__all__ = ["register_assessment_commands", "VenueType"]
