# SPDX-License-Identifier: MIT
"""Unit tests for the ACL Anthology backend."""

from aletheia_probe.backends.acl_anthology import AclAnthologyBackend
from aletheia_probe.backends.base import get_backend_registry
from aletheia_probe.enums import AssessmentType, EvidenceType
from aletheia_probe.updater.sources.acl_anthology import AclAnthologySource


def test_acl_anthology_backend_initialization():
    """The backend is a legitimate list fed by the ACL Anthology source."""
    backend = AclAnthologyBackend()
    assert backend.get_name() == "acl_anthology"
    assert backend.source_name == "acl_anthology"
    assert backend.list_type == AssessmentType.LEGITIMATE
    assert backend.get_evidence_type() == EvidenceType.LEGITIMATE_LIST
    assert backend.cache_ttl_hours == 24 * 7


def test_acl_anthology_backend_registration():
    """The backend is registered under its name."""
    backend = get_backend_registry().create_backend("acl_anthology")
    assert isinstance(backend, AclAnthologyBackend)


def test_acl_anthology_backend_data_source():
    """The backend syncs from AclAnthologySource."""
    backend = AclAnthologyBackend()
    assert isinstance(backend.get_data_source(), AclAnthologySource)
