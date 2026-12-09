# SPDX-License-Identifier: MIT
"""Enhanced output formatting for journal assessment results."""

import os

from .constants import RUNTIME_MODE_ENV_BY_BACKEND
from .enums import AssessmentType
from .models import AssessmentResult, BackendResult, BackendStatus, ListMatchEntry


class OutputFormatter:
    """Formats assessment results with detailed explanations and recommendations."""

    def format_text_output(
        self, result: AssessmentResult, publication_type: str, verbose: bool
    ) -> str:
        """Format assessment result as enhanced text output.

        Args:
            result: Assessment result to format
            publication_type: Type of publication (journal, conference)
            verbose: Whether to include verbose details

        Returns:
            Formatted text output string
        """
        lines = []

        # Header with publication name
        label = "Conference" if publication_type == "conference" else "Journal"
        lines.append(f"{label}: {result.input_query}")

        # Acronym expansion note
        if result.acronym_expansion_used and result.acronym_expanded_from:
            lines.append(
                f"Note: Expanded input '{result.acronym_expanded_from}' using the acronym dataset"
            )

        # Assessment summary
        lines.append(f"Assessment: {result.assessment.upper()}")
        lines.append(f"Confidence: {result.confidence:.2f}")
        lines.append(f"Overall Score: {result.overall_score:.2f}")
        lines.append(f"Processing Time: {result.processing_time:.2f}s")

        lines.extend(format_list_matches(result))

        # Detailed analysis section
        if verbose:
            lines.append(self._format_detailed_analysis(result))

        # Backend results (always show in verbose mode)
        if verbose and result.backend_results:
            lines.append(self._format_backend_results(result.backend_results))

        # Reasoning (show if available)
        if result.reasoning:
            lines.append("\nReasoning:")
            for reason in result.reasoning:
                lines.append(f"  • {reason}")

        # Recommendation
        lines.append(self._format_recommendation(result))

        return "\n".join(lines)

    def _format_detailed_analysis(self, result: AssessmentResult) -> str:
        """Format detailed analysis section with metrics and flags.

        Args:
            result: Assessment result containing backend data

        Returns:
            Formatted detailed analysis section
        """
        lines = ["\nDetailed Analysis:"]

        # Find OpenAlex analyzer result for detailed metrics
        openalex_result = self._find_backend_result(result, "openalex_analyzer")
        if openalex_result and openalex_result.status == BackendStatus.FOUND:
            lines.append(self._format_openalex_analysis(openalex_result))

        # Publication pattern indicators
        lines.append(self._format_quality_indicators(result))

        # List presence
        lines.append(self._format_list_presence(result))

        # Conflicting signals warning
        conflicting_msg = self._check_conflicting_signals(result)
        if conflicting_msg:
            lines.append(f"\n  {conflicting_msg}")

        return "\n".join(lines)

    def _format_openalex_analysis(self, openalex_result: BackendResult) -> str:
        """Format OpenAlex analysis metrics.

        Args:
            openalex_result: Backend result from OpenAlex analyzer

        Returns:
            Formatted OpenAlex metrics section
        """
        lines = ["  Publication Pattern (OpenAlex):"]

        data = openalex_result.data
        metrics = data.get("metrics", {})

        if not metrics:
            return ""

        # Extract metrics
        years_active = metrics.get("years_active", 0)
        total_pubs = metrics.get("total_publications", 0)
        pub_rate = metrics.get("publication_rate_per_year", 0)
        citation_ratio = metrics.get("citation_ratio", 0)
        first_year = metrics.get("first_year")
        last_year = metrics.get("last_year")
        pub_type = data.get("publication_type", "journal")

        # Format basic metrics
        if first_year and last_year:
            lines.append(
                f"    • Years active: {years_active} years ({first_year}-{last_year})"
            )
        elif years_active:
            lines.append(f"    • Years active: {years_active} years")

        if total_pubs:
            lines.append(f"    • Total publications: {total_pubs:,} papers")

        if pub_rate:
            flag = " [⚠️ Publication mill pattern]" if pub_rate > 1000 else ""
            lines.append(f"    • Publication rate: {pub_rate:.0f} papers/year{flag}")

        if citation_ratio is not None:
            flag = " [⚠️ Very low]" if citation_ratio < 1.0 else ""
            lines.append(
                f"    • Citation ratio: {citation_ratio:.1f} citations/paper{flag}"
            )

        # Note publication type if it's a conference
        if pub_type == "conference":
            lines.append("    • Type: Conference proceedings")

        return "\n".join(lines)

    def _format_quality_indicators(self, result: AssessmentResult) -> str:
        """Format quality indicators (red and green flags).

        Args:
            result: Assessment result containing backend data

        Returns:
            Formatted quality indicators section
        """
        lines = ["\n  Quality Indicators:"]

        # Collect red and green flags from OpenAlex
        openalex_result = self._find_backend_result(result, "openalex_analyzer")
        red_flags: list[str] = []
        green_flags: list[str] = []

        if openalex_result and openalex_result.status == BackendStatus.FOUND:
            red_flags = openalex_result.data.get("red_flags", [])
            green_flags = openalex_result.data.get("green_flags", [])

        # Display red flags
        if red_flags:
            lines.append(f"    ⚠️  Red Flags ({len(red_flags)}):")
            for flag in red_flags:
                lines.append(f"      • {flag}")
        else:
            lines.append("    ⚠️  Red Flags: None detected")

        # Display green flags
        if green_flags:
            lines.append(f"    ✓ Green Flags ({len(green_flags)}):")
            for flag in green_flags:
                lines.append(f"      • {flag}")
        else:
            lines.append("    ✓ Green Flags: None detected")

        return "\n".join(lines)

    def _format_list_presence(self, result: AssessmentResult) -> str:
        """Format list presence section showing which databases found the venue.

        Args:
            result: Assessment result containing backend data

        Returns:
            Formatted list presence section
        """
        lines = ["\n  List Presence:"]

        # Key databases to check
        key_backends = [
            ("bealls", "Beall's List"),
            ("kscien_predatory_conferences", "Kscien Predatory Conferences"),
            ("kscien_standalone_journals", "Kscien Standalone Journals"),
            (
                "ugc_care_included_from_clone_group1",
                "UGC-CARE Included (Group I clone page)",
            ),
            (
                "ugc_care_included_from_clone_group2",
                "UGC-CARE Included (Group II clone page)",
            ),
            ("ugc_care_cloned", "UGC-CARE Cloned (Group I)"),
            ("ugc_care_cloned_group2", "UGC-CARE Cloned (Group II)"),
            ("ugc_care_delisted_group2", "UGC-CARE Delisted (Group II)"),
            ("doaj", "Directory of Open Access Journals (DOAJ)"),
            ("scopus", "Scopus"),
        ]

        for backend_name, display_name in key_backends:
            backend_result = self._find_backend_result(result, backend_name)
            if not backend_result:
                continue

            if backend_result.status == BackendStatus.FOUND:
                assessment = backend_result.assessment or "unknown"
                assessment_text = (
                    assessment.value
                    if hasattr(assessment, "value")
                    else str(assessment)
                )
                confidence = backend_result.confidence
                emoji = "•" if assessment == AssessmentType.PREDATORY else "✓"
                lines.append(
                    f"    {emoji} {display_name}: Found ({assessment_text}, confidence: {confidence:.2f})"
                )
            elif backend_result.status == BackendStatus.NOT_FOUND:
                lines.append(f"    ○ {display_name}: Not found")

        return "\n".join(lines)

    def _format_backend_results(self, backend_results: list[BackendResult]) -> str:
        """Format backend results section (technical details).

        Args:
            backend_results: List of backend results

        Returns:
            Formatted backend results section
        """
        lines = [f"\nBackend Results ({len(backend_results)}):"]

        for backend_result in backend_results:
            status_emoji = (
                "✓"
                if backend_result.status == BackendStatus.FOUND
                else ("✗" if backend_result.status == BackendStatus.NOT_FOUND else "⚠")
            )
            cache_indicator = " [cached]" if backend_result.cached else ""
            mode_env = RUNTIME_MODE_ENV_BY_BACKEND.get(backend_result.backend_name)
            mode_indicator = (
                f" [{os.environ.get(mode_env, 'remote').strip().lower() or 'remote'}]"
                if mode_env and not backend_result.cached
                else ""
            )
            timing_info = ""
            if backend_result.execution_time_ms is not None:
                timing_info = f" ({backend_result.execution_time_ms:.2f}ms)"

            lines.append(
                f"  {status_emoji} {backend_result.backend_name}: {backend_result.status.value}{cache_indicator}{mode_indicator}{timing_info}"
            )

            if backend_result.assessment:
                assessment_text = (
                    backend_result.assessment.value
                    if hasattr(backend_result.assessment, "value")
                    else str(backend_result.assessment)
                )
                lines.append(
                    f"    → {assessment_text} (confidence: {backend_result.confidence:.2f})"
                )

            if backend_result.error_message:
                lines.append(f"    → Error: {backend_result.error_message}")

        return "\n".join(lines)

    def _format_recommendation(self, result: AssessmentResult) -> str:
        """Generate actionable recommendation based on assessment.

        Args:
            result: Assessment result

        Returns:
            Formatted recommendation string
        """
        assessment = result.assessment
        confidence = result.confidence

        lines = ["\nRecommendation:"]

        recommendation = self._get_recommendation_text(assessment, confidence)
        lines.append(recommendation)

        # Add specific guidance based on conflicting signals
        conflicting = self._check_conflicting_signals(result)
        if conflicting and assessment == AssessmentType.PREDATORY:
            lines.append(
                "  Note: Despite some positive indicators, predatory patterns dominate the assessment"
            )

        return "\n".join(lines)

    def _get_recommendation_text(
        self, assessment: AssessmentType, confidence: float
    ) -> str:
        """Get recommendation text based on assessment type and confidence level.

        Args:
            assessment: Assessment type
            confidence: Confidence score

        Returns:
            Recommendation text string
        """
        match assessment:
            case AssessmentType.PREDATORY:
                if confidence >= 0.8:
                    return "  🚫 AVOID - Strong evidence of predatory characteristics detected"
                elif confidence >= 0.6:
                    return "  ⚠️  AVOID - Multiple predatory indicators present, proceed with caution"
                else:
                    return "  ⚠️  USE CAUTION - Some predatory indicators detected, investigate further"
            case AssessmentType.LEGITIMATE:
                if confidence >= 0.8:
                    return "  ✓ ACCEPTABLE - Strong evidence of legitimacy, appears trustworthy"
                elif confidence >= 0.6:
                    return (
                        "  ✓ ACCEPTABLE - Generally legitimate, minor concerns if any"
                    )
                else:
                    return "  ℹ️  INVESTIGATE - Appears legitimate but confidence is moderate"
            case AssessmentType.SUSPICIOUS:
                return "  ⚠️  INVESTIGATE - Mixed signals detected, requires careful evaluation"
            case _:
                return "  ℹ️  INSUFFICIENT DATA - Unable to make definitive assessment, research required"

    def _check_conflicting_signals(self, result: AssessmentResult) -> str | None:
        """Check if there are conflicting signals from different backends.

        Args:
            result: Assessment result

        Returns:
            Conflict message if found, None otherwise
        """
        predatory_count = 0
        legitimate_count = 0

        for backend_result in result.backend_results:
            if (
                backend_result.status == BackendStatus.FOUND
                and backend_result.assessment
            ):
                if backend_result.assessment == AssessmentType.PREDATORY:
                    predatory_count += 1
                elif backend_result.assessment == AssessmentType.LEGITIMATE:
                    legitimate_count += 1

        if predatory_count > 0 and legitimate_count > 0:
            return (
                f"⚠️  CONFLICTING SIGNALS: {predatory_count} backend(s) report predatory, "
                f"{legitimate_count} report legitimate - review carefully"
            )

        return None

    def _find_backend_result(
        self, result: AssessmentResult, backend_name: str
    ) -> BackendResult | None:
        """Find a specific backend result by name.

        Args:
            result: Assessment result
            backend_name: Name of backend to find

        Returns:
            Backend result if found, None otherwise
        """
        for backend_result in result.backend_results:
            if backend_result.backend_name == backend_name:
                return backend_result
        return None


def _format_list_entry(entry: ListMatchEntry) -> str:
    """One list entry: its name and what identifies it."""
    details = [
        *([f"ISSN {entry.issn}"] if entry.issn else []),
        *([f"eISSN {entry.eissn}"] if entry.eissn else []),
        *([entry.publisher] if entry.publisher else []),
        *entry.urls,
    ]
    return f"{entry.name} ({', '.join(details)})" if details else entry.name


def format_list_matches(result: AssessmentResult, indent: str = "") -> list[str]:
    """Text lines for every list that holds the venue, with its entries.

    A list can hold several entries under the looked-up name, and lists can
    hold different venues of the same name; each entry is shown with what
    identifies it, so the reader can tell them apart.

    Args:
        result: Assessment result
        indent: Prefix of every line

    Returns:
        Lines of the section, empty if no list holds the venue
    """
    matches = result.list_matches
    if not matches:
        return []
    lines = [f"{indent}List Matches ({len(matches)}):"]
    for match in matches:
        list_type = match.list_type.value if match.list_type else "unknown"
        strategy = match.strategy or "unknown"
        count = f", {len(match.entries)} entries" if len(match.entries) > 1 else ""
        lines.append(
            f"{indent}  • {match.backend_name} ({list_type}, matched by {strategy}, "
            f"confidence {match.confidence:.2f}{count}):"
        )
        for entry in match.entries:
            lines.append(f"{indent}      {_format_list_entry(entry)}")
    return lines


# Global formatter instance
output_formatter = OutputFormatter()
