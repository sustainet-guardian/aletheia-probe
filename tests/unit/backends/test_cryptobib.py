# SPDX-License-Identifier: MIT
"""Unit tests for the CryptoBib backend."""

from aletheia_probe.backends.base import get_backend_registry
from aletheia_probe.backends.cryptobib import CryptobibBackend
from aletheia_probe.enums import AssessmentType, EvidenceType
from aletheia_probe.updater.sources.cryptobib import CryptobibSource


def test_cryptobib_backend_initialization():
    backend = CryptobibBackend()
    assert backend.get_name() == "cryptobib"
    assert backend.source_name == "cryptobib"
    assert backend.list_type == AssessmentType.LEGITIMATE
    assert backend.get_evidence_type() == EvidenceType.LEGITIMATE_LIST
    assert backend.cache_ttl_hours == 24 * 7
    assert isinstance(backend.get_data_source(), CryptobibSource)


def test_cryptobib_backend_registration():
    backend = get_backend_registry().create_backend("cryptobib")
    assert isinstance(backend, CryptobibBackend)
