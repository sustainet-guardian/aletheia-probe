# SPDX-License-Identifier: MIT
"""Backend for DOAJ's change log of journals withdrawn for not adhering to best practice."""

from ..enums import AssessmentType, EvidenceType
from ..fallback_chain import FallbackStrategy
from ..fallback_executor import automatic_fallback
from ..models import BackendResult, QueryInput
from ..updater.sources.doaj_withdrawn import DoajWithdrawnSource
from ..utils.dead_code import code_is_used
from .base import ConfiguredCachedBackend, get_backend_registry


class DoajWithdrawnBackend(ConfiguredCachedBackend):
    """Quality indicator: the journal was withdrawn from DOAJ over its practices.

    Does not vote. Journals are matched by ISSN only: the change log lists
    journals by title and one ISSN, and a warning raised for a different
    journal that merely shares the title would be misleading.
    """

    def __init__(self) -> None:
        super().__init__(
            backend_name="doaj_withdrawn",
            list_type=AssessmentType.QUALITY_INDICATOR,
            evidence_type=EvidenceType.QUALITY_INDICATOR,
            cache_ttl_hours=24 * 7,
            data_source_factory=lambda: DoajWithdrawnSource(),
        )

    @code_is_used  # Decorator replaces method body
    @automatic_fallback([FallbackStrategy.ISSN, FallbackStrategy.EISSN])
    async def query(self, query_input: QueryInput) -> BackendResult:
        """Look the journal up by ISSN and eISSN in the withdrawal log."""
        raise NotImplementedError(
            "This method is handled by @automatic_fallback decorator"
        )


get_backend_registry().register_factory(
    "doaj_withdrawn",
    lambda: DoajWithdrawnBackend(),
    default_config={},
)
