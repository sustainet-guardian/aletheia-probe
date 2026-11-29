# SPDX-License-Identifier: MIT
"""Normalized reference records from BibTeX files and `\\bibitem` lists.

The package has one dependency (pybtex). It does not import aletheia_probe,
so the command-line tools stay small.
"""

from .bibitem import find_bibitems, parse_bibitem_file
from .biblatex import parse_biblatex_file
from .bibtex import parse_bib_file
from .record import SCHEMA_VERSION, Entry, SourceRecord


__all__ = [
    "SCHEMA_VERSION",
    "Entry",
    "SourceRecord",
    "find_bibitems",
    "parse_bib_file",
    "parse_bibitem_file",
    "parse_biblatex_file",
]
