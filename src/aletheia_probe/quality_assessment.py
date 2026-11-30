# SPDX-License-Identifier: MIT
"""Quality assessment processor for backend results.

This module provides processing for quality indicator backends that provide
metrics like retraction data, citation patterns, etc.
"""

from typing import Any

from aletheia_probe.enums import AssessmentType, EvidenceType
from aletheia_probe.models import BackendResult, BackendStatus


DOAJ_WITHDRAWN_BACKEND = "doaj_withdrawn"
DOAJ_BACKEND = "doaj"


class QualityAssessmentProcessor:
    """Process quality assessment data from backend results.

    This processor extracts data from backends that provide quality indicators
    (like retraction data) and formats them for use in final assessments.
    Uses evidence type classification, not backend names.
    """

    def extract_quality_data(
        self, backend_results: list[BackendResult], reasoning: list[str]
    ) -> dict[str, Any]:
        """Extract quality indicator data from backend results.

        Searches for backends with QUALITY_INDICATOR evidence type and
        extracts their data. Formats reasoning messages based on risk levels.

        Args:
            backend_results: List of all backend results
            reasoning: List to append reasoning messages to

        Returns:
            Dictionary with quality data including risk_level and total_retractions
        """
        found_indicators = [
            r
            for r in backend_results
            if r.evidence_type == EvidenceType.QUALITY_INDICATOR.value
            and r.status == BackendStatus.FOUND
        ]

        self._add_withdrawal_reasoning(found_indicators, backend_results, reasoning)

        # The risk level comes from the indicator that reports one (retraction
        # data); other indicators only add reasoning.
        quality_result = next(
            (r for r in found_indicators if r.data and "risk_level" in r.data),
            None,
        )

        if not quality_result or not quality_result.data:
            return {}

        # Extract common quality fields (structure depends on backend implementation)
        quality_data = quality_result.data
        risk_level = quality_data.get("risk_level")
        total_retractions = quality_data.get("total_retractions", 0)
        recent_retractions = quality_data.get("recent_retractions", 0)
        has_publication_data = quality_data.get("has_publication_data", False)
        retraction_rate = quality_data.get("retraction_rate")
        total_publications = quality_data.get("total_publications")

        # Format reasoning messages based on risk level
        if risk_level in ["critical", "high"]:
            if has_publication_data and retraction_rate is not None:
                reasoning.append(
                    f"⚠️ {risk_level.upper()} retraction risk: "
                    f"{total_retractions} retractions ({recent_retractions} recent) "
                    f"= {retraction_rate:.3f}% rate ({total_publications:,} total publications)"
                )
            else:
                reasoning.append(
                    f"⚠️ {risk_level.upper()} retraction risk: "
                    f"{total_retractions} total retractions ({recent_retractions} recent)"
                    f" (by count; publication volume unknown)"
                )
        elif risk_level == "moderate":
            if has_publication_data and retraction_rate is not None:
                reasoning.append(
                    f"⚠️ Moderate retraction risk: "
                    f"{total_retractions} retractions ({recent_retractions} recent) "
                    f"= {retraction_rate:.3f}% rate ({total_publications:,} publications)"
                )
            else:
                reasoning.append(
                    f"⚠️ Moderate retraction risk: "
                    f"{total_retractions} total retractions ({recent_retractions} recent)"
                    f" (by count; publication volume unknown)"
                )
        elif total_retractions > 0:
            if has_publication_data and retraction_rate is not None:
                reasoning.append(
                    f"📊 {total_retractions} retraction(s): {retraction_rate:.3f}% rate "
                    f"(within normal range for {total_publications:,} publications)"
                )
            else:
                reasoning.append(
                    f"📊 {total_retractions} retraction(s) found in Retraction Watch database"
                )

        return {"risk_level": risk_level, "total_retractions": total_retractions}

    @staticmethod
    def _add_withdrawal_reasoning(
        found_indicators: list[BackendResult],
        backend_results: list[BackendResult],
        reasoning: list[str],
    ) -> None:
        """Report a match in DOAJ's change log of withdrawn journals.

        A withdrawal is an event in time; if DOAJ lists the journal again
        today, that is said too.
        """
        if not any(r.backend_name == DOAJ_WITHDRAWN_BACKEND for r in found_indicators):
            return

        listed_again = any(
            r.backend_name == DOAJ_BACKEND
            and r.status == BackendStatus.FOUND
            and r.assessment == AssessmentType.LEGITIMATE
            for r in backend_results
        )
        message = (
            "⚠️ Withdrawn from DOAJ for not adhering to best practice (DOAJ change log)"
        )
        if listed_again:
            message += "; listed in DOAJ again"
        reasoning.append(message)
