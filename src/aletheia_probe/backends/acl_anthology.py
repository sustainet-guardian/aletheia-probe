# SPDX-License-Identifier: MIT
"""ACL Anthology backend for legitimate venue verification."""

from ..enums import AssessmentType, EvidenceType
from ..updater.sources.acl_anthology import AclAnthologySource
from .base import ConfiguredCachedBackend, get_backend_registry


class AclAnthologyBackend(ConfiguredCachedBackend):
    """Backend that checks venues against the ACL Anthology."""

    def __init__(self) -> None:
        super().__init__(
            backend_name="acl_anthology",
            list_type=AssessmentType.LEGITIMATE,
            evidence_type=EvidenceType.LEGITIMATE_LIST,
            cache_ttl_hours=24 * 7,
            data_source_factory=lambda: AclAnthologySource(),
        )


get_backend_registry().register_factory(
    "acl_anthology",
    lambda: AclAnthologyBackend(),
    default_config={},
)
