# SPDX-License-Identifier: MIT
"""Data source implementations for journal list updates."""

from .acl_anthology import AclAnthologySource
from .algerian import AlgerianMinistrySource
from .bealls import BeallsListSource
from .core import CoreConferenceSource, CoreJournalSource
from .cryptobib import CryptobibSource
from .custom import CustomListSource
from .dblp import DblpVenueSource
from .doaj import DOAJSource
from .doaj_withdrawn import DoajWithdrawnSource
from .kscien_generic import KscienGenericSource
from .kscien_hijacked_journals import KscienHijackedJournalsSource
from .kscien_publishers import KscienPublishersSource
from .kscien_standalone_journals import KscienStandaloneJournalsSource
from .predatoryjournals import PredatoryJournalsSource
from .pubmed import PubMedNLMSource
from .retraction_watch import RetractionWatchSource
from .scopus import ScopusSource
from .ugc_care import (
    UgcCareClonedGroup2Source,
    UgcCareClonedSource,
    UgcCareDelistedGroup2Source,
    UgcCareIncludedFromCloneGroup1Source,
    UgcCareIncludedFromCloneGroup2Source,
)


__all__ = [
    "AclAnthologySource",
    "AlgerianMinistrySource",
    "BeallsListSource",
    "CryptobibSource",
    "CustomListSource",
    "CoreConferenceSource",
    "CoreJournalSource",
    "DblpVenueSource",
    "DOAJSource",
    "DoajWithdrawnSource",
    "KscienGenericSource",
    "KscienHijackedJournalsSource",
    "KscienPublishersSource",
    "KscienStandaloneJournalsSource",
    "PredatoryJournalsSource",
    "PubMedNLMSource",
    "RetractionWatchSource",
    "ScopusSource",
    "UgcCareClonedGroup2Source",
    "UgcCareClonedSource",
    "UgcCareDelistedGroup2Source",
    "UgcCareIncludedFromCloneGroup1Source",
    "UgcCareIncludedFromCloneGroup2Source",
]
