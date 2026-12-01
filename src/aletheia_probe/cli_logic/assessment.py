# SPDX-License-Identifier: MIT
"""Assessment CLI workflow helpers."""

import json
import sys
from pathlib import Path

from ..batch_assessor import BibtexBatchAssessor
from ..constants import DEFAULT_ACRONYM_CONFIDENCE_MIN
from ..dispatcher import query_dispatcher
from ..logging_config import get_status_logger
from ..models import VenueType
from ..normalizer import input_normalizer
from ..output_formatter import output_formatter
from .error_handling import handle_cli_exception


async def _async_bibtex_main(
    bibtex_file: str,
    verbose: bool,
    output_format: str,
    relax_bibtex: bool,
    require_identifier: bool = False,
) -> None:
    """Async main function for BibTeX assessment."""
    status_logger = get_status_logger()

    try:
        file_path = Path(bibtex_file)

        if verbose:
            status_logger.info(f"Assessing BibTeX file: {file_path}")

        result = await BibtexBatchAssessor.assess_bibtex_file(
            file_path, verbose, relax_bibtex, require_identifier
        )

        if output_format == "json":
            result_dict = result.model_dump()
            assessment_list = []
            for entry, assessment in result.assessment_results:
                assessment_list.append(
                    {"entry": entry.model_dump(), "assessment": assessment.model_dump()}
                )
            result_dict["assessment_results"] = assessment_list
            print(json.dumps(result_dict, indent=2, default=str))
        else:
            summary = BibtexBatchAssessor.format_summary(result, verbose)
            print(summary)

        exit_code = BibtexBatchAssessor.get_exit_code(result)
        sys.exit(exit_code)

    except Exception as e:
        handle_cli_exception(e, verbose, "BibTeX processing")


async def _async_assess_publication(
    publication_name: str,
    publication_type: str,
    verbose: bool,
    output_format: str,
    use_acronyms: bool = True,
    confidence_min: float = DEFAULT_ACRONYM_CONFIDENCE_MIN,
) -> None:
    """Assess one journal or conference name.

    The name goes through the same dispatcher path as a BibTeX entry, so a
    venue string is resolved the same way by both commands.
    """
    status_logger = get_status_logger()

    try:
        query_input = input_normalizer.normalize(publication_name)
        query_input.venue_type = (
            VenueType.CONFERENCE
            if publication_type == "conference"
            else VenueType.JOURNAL
        )

        if verbose:
            normalized = query_input.normalized_venue
            status_logger.info(f"Publication type: {publication_type}")
            status_logger.info(
                f"Normalized input: {normalized.name if normalized else None}"
            )
            if normalized and normalized.input_identifiers:
                status_logger.info(f"Identifiers: {normalized.input_identifiers}")

        result = await query_dispatcher.assess_journal(
            query_input,
            use_acronyms=use_acronyms,
            acronym_confidence_min=confidence_min,
        )

        if output_format == "json":
            print(json.dumps(result.model_dump(), indent=2, default=str))
        else:
            formatted_output = output_formatter.format_text_output(
                result, publication_type, verbose
            )
            print(formatted_output)

    except Exception as e:
        handle_cli_exception(e, verbose, "publication assessment")
