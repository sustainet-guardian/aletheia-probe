# SPDX-License-Identifier: MIT
"""CryptoBib backend for legitimate cryptography venue verification."""

from ..enums import AssessmentType, EvidenceType
from ..updater.sources.cryptobib import CryptobibSource
from .base import ConfiguredCachedBackend, get_backend_registry


class CryptobibBackend(ConfiguredCachedBackend):
    """Backend that checks venues against CryptoBib."""

    def __init__(self) -> None:
        super().__init__(
            backend_name="cryptobib",
            list_type=AssessmentType.LEGITIMATE,
            evidence_type=EvidenceType.LEGITIMATE_LIST,
            cache_ttl_hours=24 * 7,
            data_source_factory=lambda: CryptobibSource(),
        )


get_backend_registry().register_factory(
    "cryptobib",
    lambda: CryptobibBackend(),
    default_config={},
)
