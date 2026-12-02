# SPDX-License-Identifier: MIT
"""PubMed NLM backend for legitimate biomedical journal verification."""

from typing import Any

from ..enums import AssessmentType, EvidenceType
from ..models import QueryInput
from ..updater.sources.pubmed import CONFIDENCE_NLM_CATALOG, PubMedNLMSource
from .base import ConfiguredCachedBackend, get_backend_registry


class PubMedBackend(ConfiguredCachedBackend):
    """Backend that checks journals against the NLM/PubMed journal lists.

    Uses two NCBI data sources with differentiated confidence scores:

    - **MEDLINE subset**: ``confidence = 0.65``
      Journals meet stricter editorial-vetting criteria (2+ years of
      peer-reviewed publishing, structured XML, content preservation).

    - **NLM Catalog only**: ``confidence = 0.50``
      Broader NCBI coverage without the same depth of vetting.

    Absence from the PubMed NLM list does **not** generate a predatory signal
    — many legitimate niche journals and all non-biomedical venues are absent
    by design.
    """

    def __init__(self) -> None:
        """Initialize PubMed NLM backend with a 30-day cache TTL."""
        super().__init__(
            backend_name="pubmed_nlm",
            list_type=AssessmentType.LEGITIMATE,
            evidence_type=EvidenceType.LEGITIMATE_LIST,
            cache_ttl_hours=24 * 30,
            data_source_factory=lambda: PubMedNLMSource(),
        )

    def _calculate_match_confidence(
        self, query_input: QueryInput, raw_data: dict[str, Any]
    ) -> float:
        """Return the confidence the source stored for the matched entry.

        The source stores 0.65 for MEDLINE journals and 0.50 for journals
        found only in the NLM Catalog (``assessment_confidence``).

        Args:
            query_input: The original query (not used for this backend).
            raw_data: Matched journal entry dict.

        Returns:
            The stored confidence; the NLM Catalog confidence if none is stored.
        """
        stored = raw_data.get("assessment_confidence")
        return float(stored) if stored is not None else CONFIDENCE_NLM_CATALOG


get_backend_registry().register_factory(
    "pubmed_nlm",
    lambda: PubMedBackend(),
    default_config={},
)
