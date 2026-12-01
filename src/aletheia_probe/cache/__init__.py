# SPDX-License-Identifier: MIT
"""Cache module for journal data and assessment results.

This module provides a refactored cache system with focused components:
- JournalCache: Journal data management
- AcronymCache: Conference acronym mappings
- RetractionCache: Article retraction tracking
- AssessmentCache: Assessment result caching
- OpenAlexCache: OpenAlex publication statistics caching
- DataSourceManager: Data source management
"""

from .acronym_cache import AcronymCache, AcronymVenue
from .assessment_cache import AssessmentCache
from .data_source_manager import DataSourceManager
from .journal_cache import IdentifierClaims, JournalCache
from .openalex_cache import OpenAlexCache
from .retraction_cache import RetractionCache


__all__ = [
    "JournalCache",
    "IdentifierClaims",
    "AcronymCache",
    "AcronymVenue",
    "RetractionCache",
    "AssessmentCache",
    "OpenAlexCache",
    "DataSourceManager",
]
