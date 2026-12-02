# SPDX-License-Identifier: MIT
"""ACL Anthology venue data source.

The ACL Anthology (https://aclanthology.org/) is the curated archive of the
Association for Computational Linguistics and related venues. Its venues are
used as a legitimacy signal.

Two files are read:

- ``anthology.bib.gz``: the full BibTeX export. It provides the titles of all
  proceedings volumes (``@proceedings`` titles and ``@inproceedings``
  booktitles) and journal names (``@article``), i.e. the venue names in the
  form in which papers cite them.
- ``venues.json``: the venue series with their full names
  (e.g. "Annual Meeting of the Association for Computational Linguistics").
"""

import asyncio
import gzip
import json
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

ACL_ANTHOLOGY_BASE_URL = "https://aclanthology.org"
DEFAULT_UPDATE_INTERVAL_DAYS = 7
DEFAULT_TIMEOUT_SECONDS = 300

# Entry type -> BibTeX field holding the venue name.
_VENUE_FIELD_BY_ENTRY_TYPE = {
    "proceedings": "title",
    "inproceedings": "booktitle",
    "article": "journal",
}
_ENTRY_START_PATTERN = re.compile(r"^@(\w+)\{", re.MULTILINE)


def _field_value(entry_text: str, field: str) -> str | None:
    """Return a double-quoted field value of one BibTeX entry, or None."""
    match = re.search(
        rf'^\s*{field}\s*=\s*"((?:[^"\\]|\\.)*)"',
        entry_text,
        re.MULTILINE | re.DOTALL,
    )
    if not match:
        return None
    return re.sub(r"\s+", " ", match.group(1)).strip() or None


class AclAnthologySource(DataSource):
    """Data source for the venues of the ACL Anthology."""

    def __init__(self) -> None:
        config = get_config_manager().load_config()
        self.bibtex_url = config.data_source_urls.acl_anthology_bibtex_url
        self.venues_url = config.data_source_urls.acl_anthology_venues_url
        self.timeout = ClientTimeout(total=DEFAULT_TIMEOUT_SECONDS)

    def get_name(self) -> str:
        """Return unique source name."""
        return "acl_anthology"

    def get_list_type(self) -> AssessmentType:
        """Return list type: the anthology's venues are legitimate."""
        return AssessmentType.LEGITIMATE

    def should_update(self) -> bool:
        """Refresh weekly; the anthology export is regenerated daily."""
        last_update = DataSourceManager().get_source_last_updated(self.get_name())
        if last_update is None:
            return True

        if (datetime.now() - last_update).days < DEFAULT_UPDATE_INTERVAL_DAYS:
            self.skip_reason = "already_up_to_date"
            return False

        return True

    async def fetch_data(self) -> list[dict[str, Any]]:
        """Download both anthology files and return one entry per venue name."""
        status_logger.info(f"    {self.get_name()}: Starting data fetch")

        try:
            async with ClientSession(timeout=self.timeout, trust_env=True) as session:
                bibtex_gz = await self._download(session, self.bibtex_url)
                venues_json = await self._download(session, self.venues_url)
        except (ClientError, asyncio.TimeoutError) as e:
            status_logger.error(
                f"    {self.get_name()}: Download failed - {describe_exception(e)}"
            )
            return []

        try:
            bibtex_text = gzip.decompress(bibtex_gz).decode("utf-8")
            venues = json.loads(venues_json)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            status_logger.error(
                f"    {self.get_name()}: Could not read downloaded data - "
                f"{describe_exception(e)}"
            )
            return []

        entries = self._parse_bibtex_venues(bibtex_text)
        entries.extend(self._parse_venue_series(venues))

        unique_entries = deduplicate_journals(entries)
        status_logger.info(
            f"    {self.get_name()}: Processed {len(unique_entries)} unique entries"
        )
        return unique_entries

    async def _download(self, session: ClientSession, url: str) -> bytes:
        """Download a file and return its raw bytes."""
        detail_logger.info(f"{self.get_name()}: Downloading {url}")
        async with session.get(url) as response:
            response.raise_for_status()
            return await response.read()

    def _parse_bibtex_venues(self, bibtex_text: str) -> list[dict[str, Any]]:
        """Collect the distinct venue names of the anthology's BibTeX export."""
        names: dict[str, str] = {}  # cleaned venue name -> volume URL

        starts = [m.start() for m in _ENTRY_START_PATTERN.finditer(bibtex_text)]
        for begin, end in zip(starts, [*starts[1:], len(bibtex_text)], strict=True):
            entry_text = bibtex_text[begin:end]
            entry_type = entry_text[1 : entry_text.index("{")].lower()
            field = _VENUE_FIELD_BY_ENTRY_TYPE.get(entry_type)
            if field is None:
                continue

            raw_name = _field_value(entry_text, field)
            if not raw_name:
                continue

            # Same cleanup as venue names read from a user's BibTeX file, so
            # that both normalize to the same name.
            name = BibtexParser._remove_nested_braces(raw_name)
            if not name:
                continue

            # Keep the volume's own URL (from its @proceedings entry); paper
            # entries only contribute names.
            url = _field_value(entry_text, "url")
            if entry_type == "proceedings" and url:
                names[name] = url
            else:
                names.setdefault(name, ACL_ANTHOLOGY_BASE_URL)

        # Volume titles of one proceedings ("... (Volume 1: Long Papers)",
        # "... (Volume 2: Short Papers)") have the same normalized name, and
        # the cache keeps one entry per normalized name. They become one
        # entry: the first title as its name, the others as aliases, with
        # the URLs of all volumes.
        by_normalized: dict[str, dict[str, Any]] = {}
        for name, url in names.items():
            entry = self._build_entry(name, url, "volume")
            if entry is None:
                continue
            # Same comparison as deduplicate_journals
            group_key = entry["normalized_name"].lower().strip()
            existing = by_normalized.get(group_key)
            if existing is None:
                by_normalized[group_key] = entry
                continue
            existing["aliases"].append(name)
            if url not in existing["urls"]:
                existing["urls"].append(url)

        entries = list(by_normalized.values())
        detail_logger.info(
            f"{self.get_name()}: {len(names)} venue names from the BibTeX export "
            f"in {len(entries)} entries"
        )
        return entries

    def _parse_venue_series(self, venues: Any) -> list[dict[str, Any]]:
        """Collect the full names of the anthology's venue series."""
        if not isinstance(venues, dict):
            return []

        entries = []
        for slug, venue in venues.items():
            if not isinstance(venue, dict) or not venue.get("name"):
                continue
            entry = self._build_entry(
                str(venue["name"]).strip(),
                f"{ACL_ANTHOLOGY_BASE_URL}/venues/{slug}/",
                "series",
                acronym=venue.get("acronym"),
            )
            if entry is not None:
                entries.append(entry)

        detail_logger.info(
            f"{self.get_name()}: {len(entries)} venue series from venues.json"
        )
        return entries

    def _build_entry(
        self, name: str, url: str, kind: str, acronym: str | None = None
    ) -> dict[str, Any] | None:
        """Build one cache entry for a venue name."""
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
            "aliases": [],
            "urls": [url],
            "metadata": {
                "source_url": url,
                "acl_entry_kind": kind,
                "acl_acronym": acronym or None,
            },
        }
