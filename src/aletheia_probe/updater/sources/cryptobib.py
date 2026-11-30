# SPDX-License-Identifier: MIT
"""CryptoBib venue data source.

CryptoBib (https://cryptobib.di.ens.fr/) is a manually checked BibTeX
database of cryptography papers. Its venues (CRYPTO, EUROCRYPT, CHES, CCS,
TCC, Journal of Cryptology, ...) are used as a legitimacy signal.

CryptoBib's ``crypto.bib`` names venues by ``@string`` macros
(``booktitle = crypto25name1``); the names themselves are defined in one of
four abbreviation files (``abbrev0.bib`` full names ... ``abbrev3.bib``
shortest). A paper that cites from CryptoBib carries whichever expansion its
author included, so the names of all four files are stored.
"""

import asyncio
import re
from datetime import datetime
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from ...bibtex_parser import BibtexParser
from ...cache import DataSourceManager
from ...config import get_config_manager
from ...enums import AssessmentType
from ...logging_config import describe_exception, get_detail_logger, get_status_logger
from ...normalizer import input_normalizer
from ..core import DataSource
from ..utils import deduplicate_journals


detail_logger = get_detail_logger()
status_logger = get_status_logger()

CRYPTOBIB_URL = "https://cryptobib.di.ens.fr/"
BIBTEX_FILE = "crypto.bib"
ABBREVIATION_FILES = ("abbrev0.bib", "abbrev1.bib", "abbrev2.bib", "abbrev3.bib")
DEFAULT_UPDATE_INTERVAL_DAYS = 7
DEFAULT_TIMEOUT_SECONDS = 300
MAX_MACRO_DEPTH = 10

# Entry type -> field holding the venue name.
_VENUE_FIELD_BY_ENTRY_TYPE = {"inproceedings": "booktitle", "article": "journal"}
# Only entries whose key carries a series label ("C:Shamir84" for CRYPTO):
# those belong to the venue series CryptoBib curates. Entries without one
# ("DutBar06") are individual papers from arbitrary journals; CryptoBib
# listing such a paper says nothing about that journal.
_ENTRY_PATTERN = re.compile(r"^@(\w+)\{([^,:\s]+):", re.MULTILINE)
_STRING_PATTERN = re.compile(r"^@string\{(\w+)\s*=\s*(.*)\}\s*$", re.MULTILINE)


def _split_concatenation(expression: str) -> list[str]:
    """Split a BibTeX value expression on ``#`` outside of quotes."""
    parts: list[str] = []
    current: list[str] = []
    in_quotes = False
    for char in expression:
        if char == '"':
            in_quotes = not in_quotes
        if char == "#" and not in_quotes:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def resolve_macros(expression: str, strings: dict[str, str], depth: int = 0) -> str:
    """Expand a BibTeX value expression (quoted parts, macros, ``#``).

    Args:
        expression: Value as written in the file, e.g. ``cryptoname # "~2025"``
        strings: ``@string`` definitions (lower-case keys)
        depth: Current recursion depth

    Returns:
        The expanded text; an undefined macro is kept by its name.
    """
    result = []
    for part in _split_concatenation(expression):
        if part.startswith('"') and part.endswith('"') and len(part) >= 2:
            result.append(part[1:-1])
        elif part.isdigit():
            result.append(part)
        elif part.lower() in strings and depth < MAX_MACRO_DEPTH:
            result.append(resolve_macros(strings[part.lower()], strings, depth + 1))
        else:
            result.append(part)
    return "".join(result)


def parse_string_definitions(abbrev_text: str) -> dict[str, str]:
    """Return the ``@string`` definitions of an abbreviation file."""
    return {
        match.group(1).lower(): match.group(2).strip()
        for match in _STRING_PATTERN.finditer(abbrev_text)
    }


def collect_venue_expressions(bibtex_text: str) -> dict[str, str]:
    """Return each distinct venue expression with the label of its series.

    CryptoBib keys start with the series label (``C:Shamir84`` for CRYPTO);
    entries without a series label are skipped.
    """
    expressions: dict[str, str] = {}
    matches = list(_ENTRY_PATTERN.finditer(bibtex_text))
    for index, match in enumerate(matches):
        field = _VENUE_FIELD_BY_ENTRY_TYPE.get(match.group(1).lower())
        if field is None:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else None
        entry_text = bibtex_text[match.start() : end]
        value = re.search(rf"^\s*{field}\s*=\s*(.+?),?\s*$", entry_text, re.MULTILINE)
        if value:
            expressions.setdefault(value.group(1).strip(), match.group(2).strip())
    return expressions


class CryptobibSource(DataSource):
    """Data source for the venues of CryptoBib."""

    def __init__(self) -> None:
        config = get_config_manager().load_config()
        self.base_url = config.data_source_urls.cryptobib_export_base_url.rstrip("/")
        self.timeout = ClientTimeout(total=DEFAULT_TIMEOUT_SECONDS)

    def get_name(self) -> str:
        """Return unique source name."""
        return "cryptobib"

    def get_list_type(self) -> AssessmentType:
        """Return list type: CryptoBib's venues are legitimate."""
        return AssessmentType.LEGITIMATE

    def should_update(self) -> bool:
        """Refresh weekly; the export is regenerated about once a week."""
        last_update = DataSourceManager().get_source_last_updated(self.get_name())
        if last_update is None:
            return True

        if (datetime.now() - last_update).days < DEFAULT_UPDATE_INTERVAL_DAYS:
            self.skip_reason = "already_up_to_date"
            return False

        return True

    async def fetch_data(self) -> list[dict[str, Any]]:
        """Download the export and return one entry per venue name."""
        status_logger.info(f"    {self.get_name()}: Starting data fetch")

        try:
            async with ClientSession(timeout=self.timeout, trust_env=True) as session:
                bibtex_text = await self._download(session, BIBTEX_FILE)
                abbreviations = [
                    await self._download(session, name) for name in ABBREVIATION_FILES
                ]
        except (ClientError, asyncio.TimeoutError) as e:
            status_logger.error(
                f"    {self.get_name()}: Download failed - {describe_exception(e)}"
            )
            return []

        expressions = collect_venue_expressions(bibtex_text)
        names: dict[str, str] = {}  # venue name -> series label
        for abbrev_text in abbreviations:
            strings = parse_string_definitions(abbrev_text)
            for expression, label in expressions.items():
                name = BibtexParser._remove_nested_braces(
                    resolve_macros(expression, strings)
                )
                if name:
                    names.setdefault(name, label)

        entries = []
        for name, label in names.items():
            # The BibTeX parser drops a leading "Proceedings of (the)" from
            # booktitles, a name given on the command line keeps it.
            for variant in dict.fromkeys(
                [name, BibtexParser._normalize_conference_name(name)]
            ):
                entry = self._build_entry(variant, label)
                if entry is not None:
                    entries.append(entry)

        unique_entries = deduplicate_journals(entries)
        status_logger.info(
            f"    {self.get_name()}: Processed {len(unique_entries)} unique entries "
            f"from {len(expressions)} venue expressions"
        )
        return unique_entries

    async def _download(self, session: ClientSession, file_name: str) -> str:
        """Download one file of the export as text."""
        url = f"{self.base_url}/{file_name}"
        detail_logger.info(f"{self.get_name()}: Downloading {url}")
        async with session.get(url) as response:
            response.raise_for_status()
            return await response.text(encoding="utf-8")

    def _build_entry(self, name: str, label: str) -> dict[str, Any] | None:
        """Build one cache entry for a venue name."""
        # A name that is only a few characters (e.g. the abbreviated "CCS"
        # of abbrev3.bib) is an acronym and too ambiguous to match on its own.
        if len(name) < 6:
            return None

        try:
            normalized = input_normalizer.normalize(name)
        except Exception as e:
            detail_logger.debug(
                f"{self.get_name()}: Failed to normalize '{name}' - "
                f"{describe_exception(e)}"
            )
            return None

        normalized_name = (
            normalized.normalized_venue.name if normalized.normalized_venue else ""
        )
        if not normalized_name:
            return None

        return {
            "journal_name": name,
            "normalized_name": normalized_name,
            "urls": [CRYPTOBIB_URL],
            "metadata": {"source_url": CRYPTOBIB_URL, "cryptobib_label": label},
        }
