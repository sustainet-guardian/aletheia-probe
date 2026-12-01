# SPDX-License-Identifier: MIT
"""Build venue acronym datasets from open bibliographic data (`ap-acronym`).

The tool collects evidence that an acronym stands for a venue name, from
sources with a known license, and builds a dataset that keeps every venue
of an acronym together with its evidence per source. Nothing is selected or
discarded while building; resolving an acronym is left to the consumer.

Venue names are grouped with `aletheia_probe.normalizer.venue_key`, the
same function aletheia-probe uses to match names, so editions of a venue
fall together.
"""

from .build import DATASET_SCHEMA_VERSION, build_dataset
from .evidence import Evidence, read_evidence, write_evidence


__all__ = [
    "DATASET_SCHEMA_VERSION",
    "Evidence",
    "build_dataset",
    "read_evidence",
    "write_evidence",
]
