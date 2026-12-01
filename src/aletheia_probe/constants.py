# SPDX-License-Identifier: MIT
"""Constants for shared configuration used across the journal assessment tool.

This module contains configuration constants that are used by multiple modules:

- **Assessment thresholds**: Confidence levels and agreement bonuses for quality scoring
- **Default configurations**: Fallback values for backend weights, timeouts, cache settings, and output formats

Domain-specific constants are co-located with their implementations:
- Normalization constants → normalizer.py
- OpenAlex analysis constants → backends/openalex_analyzer.py
- Retraction risk thresholds → risk_calculator.py
"""

# Assessment confidence thresholds
CONFIDENCE_THRESHOLD_HIGH: float = 0.98
CONFIDENCE_THRESHOLD_MEDIUM: float = 0.85
CONFIDENCE_THRESHOLD_LOW: float = 0.3

# Agreement bonuses
AGREEMENT_BONUS_AMOUNT: float = 0.05

# Cache database path
DEFAULT_CACHE_DB_PATH: str = ".aletheia-probe/cache.db"  # Relative to current directory

# Default configuration values
# Default backend configuration
DEFAULT_BACKEND_WEIGHT: float = 0.8
DEFAULT_BACKEND_TIMEOUT: int = 120

# Default heuristic thresholds
DEFAULT_CONFIDENCE_THRESHOLD: float = 0.6
DEFAULT_UNKNOWN_THRESHOLD: float = 0.3
DEFAULT_BACKEND_AGREEMENT_BONUS: float = 0.2

# Default cache settings
DEFAULT_CACHE_UPDATE_THRESHOLD_DAYS: int = 7
DEFAULT_CACHE_AUTO_SYNC: bool = True

# Default output format
DEFAULT_OUTPUT_FORMAT: str = "json"

# Backends that support a runtime mode switch (env var → "local" or "remote")
RUNTIME_MODE_ENV_BY_BACKEND: dict[str, str] = {
    "crossref_analyzer": "CROSSREF_MODE",
    "doaj": "DOAJ_MODE",
    "openalex_analyzer": "OPENALEX_MODE",
    "opencitations_analyzer": "OPENCITATIONS_MODE",
}

# GitHub repository whose latest release holds the acronym dataset
DEFAULT_ACRONYM_DATASET_REPO: str = "sustainet-guardian/venue-acronyms-2026"

# Resolving a bare acronym (e.g. "ICML") to one venue of the acronym dataset.
# The venue must have at least this share of the evidence of all venues of
# the acronym (of the queried venue type, if any) ...
ACRONYM_MIN_EVIDENCE_SHARE: float = 0.95
# ... and records from at least this many dataset sources.
ACRONYM_MIN_SOURCES: int = 2
# Factor applied to the confidence of an assessment reached via an acronym.
ACRONYM_CONFIDENCE_FACTOR: float = 0.9
