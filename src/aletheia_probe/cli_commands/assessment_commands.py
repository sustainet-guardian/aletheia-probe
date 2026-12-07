# SPDX-License-Identifier: MIT
"""Assessment-oriented CLI commands."""

import click

from ..models import VenueType
from ..paths import state_dir
from .context import CoreCommandContext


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

    @main.command("mass-eval")
    @click.argument("input_path", type=click.Path(exists=True))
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
        help="Directory for per-file JSONL output (required in assess mode)",
    )
    @click.option(
        "--state-file",
        type=click.Path(dir_okay=False),
        default=lambda: str(state_dir() / "mass-eval-state.json"),
        show_default="<state dir>/mass-eval-state.json",
        help="Checkpoint state file for resume support",
    )
    @click.option(
        "--resume/--no-resume",
        default=True,
        show_default=True,
        help="Resume from checkpoint state if available",
    )
    @click.option(
        "--relax-bibtex",
        is_flag=True,
        help="Enable relaxed BibTeX parsing for malformed files",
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
        help="Concurrent entry workers per file",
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
        help="Maximum number of .bib files processed concurrently",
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
    def mass_eval(
        input_path: str,
        mode: str,
        output_dir: str | None,
        state_file: str,
        resume: bool,
        relax_bibtex: bool,
        retry_forever: bool,
        max_concurrency: int,
        collect_cache_file: str,
        cache_ttl_hours: int,
        max_parallel_files: int,
        workers: int,
        require_identifier: bool,
    ) -> None:
        """Run massive multi-file BibTeX evaluation with checkpoint/resume."""
        context.run_async(
            context.async_mass_eval_main(
                input_path=input_path,
                mode=mode,
                output_dir=output_dir,
                state_file=state_file,
                resume=resume,
                relax_bibtex=relax_bibtex,
                retry_forever=retry_forever,
                max_concurrency=max_concurrency,
                collect_cache_file=collect_cache_file,
                cache_ttl_hours=cache_ttl_hours,
                max_parallel_files=max_parallel_files,
                workers=workers,
                require_identifier=require_identifier,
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
        default=lambda: str(state_dir() / "json-eval-state.json"),
        show_default="<state dir>/json-eval-state.json",
        help="Checkpoint state file for resume support",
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
        state_file: str,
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
        docs/input-format.md. Works like mass-eval, with checkpoint/resume.
        """
        context.run_async(
            context.async_json_eval_main(
                input_path=input_dir,
                mode=mode,
                output_dir=output_dir,
                state_file=state_file,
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


__all__ = ["register_assessment_commands", "VenueType"]
