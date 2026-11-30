# SPDX-License-Identifier: MIT
"""DOAJ change log of journals withdrawn for not adhering to best practice.

DOAJ records every journal it removes from the directory, with the reason,
in a public change log (CC BY-SA 4.0). The log is kept in two Google Sheets:
one for 19 March 2014 to 31 January 2024 (no longer updated) and its
successor from 1 February 2024 on. Only the withdrawals for "Journal not
adhering to Best practice" are used; the other reasons (ceased publishing,
website gone, no longer open access, ...) say nothing about a journal's
practices.

A withdrawal is an event in time, not a verdict: journals can be reinstated
later. The data is therefore used as a quality indicator, not as a vote.
"""

import asyncio
import csv
import io
from datetime import datetime
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from ...cache import DataSourceManager
from ...config import get_config_manager
from ...enums import AssessmentType
from ...logging_config import describe_exception, get_detail_logger, get_status_logger
from ...normalizer import input_normalizer
from ...validation import normalize_issn
from ..core import DataSource


detail_logger = get_detail_logger()
status_logger = get_status_logger()

DEFAULT_UPDATE_INTERVAL_DAYS = 7
DEFAULT_TIMEOUT_SECONDS = 120
BEST_PRACTICE_REASON = "not adhering to best practice"

# Column order of both change logs: title, ISSN, date removed, reason.
_TITLE, _ISSN, _DATE, _REASON = range(4)


class DoajWithdrawnSource(DataSource):
    """Data source for DOAJ's change log of withdrawn journals."""

    def __init__(self) -> None:
        config = get_config_manager().load_config()
        self.log_urls = [
            config.data_source_urls.doaj_withdrawn_log_until_2024_url,
            config.data_source_urls.doaj_withdrawn_log_url,
        ]
        self.timeout = ClientTimeout(total=DEFAULT_TIMEOUT_SECONDS)

    def get_name(self) -> str:
        """Return unique source name."""
        return "doaj_withdrawn"

    def get_list_type(self) -> AssessmentType:
        """Return list type: a quality indicator, not a predatory list."""
        return AssessmentType.QUALITY_INDICATOR

    def should_update(self) -> bool:
        """Refresh weekly; the current change log is updated continuously."""
        last_update = DataSourceManager().get_source_last_updated(self.get_name())
        if last_update is None:
            return True

        if (datetime.now() - last_update).days < DEFAULT_UPDATE_INTERVAL_DAYS:
            self.skip_reason = "already_up_to_date"
            return False

        return True

    async def fetch_data(self) -> list[dict[str, Any]]:
        """Download both change logs and return the best-practice withdrawals."""
        status_logger.info(f"    {self.get_name()}: Starting data fetch")

        entries_by_issn: dict[str, dict[str, Any]] = {}
        try:
            async with ClientSession(timeout=self.timeout, trust_env=True) as session:
                for url in self.log_urls:
                    csv_text = await self._download(session, url)
                    for entry in self._parse_change_log(csv_text):
                        # A journal can be withdrawn more than once and appear
                        # in both logs; the logs list newest first, older
                        # duplicates are dropped.
                        entries_by_issn.setdefault(entry["issn"], entry)
        except (ClientError, asyncio.TimeoutError) as e:
            status_logger.error(
                f"    {self.get_name()}: Download failed - {describe_exception(e)}"
            )
            return []

        entries = list(entries_by_issn.values())
        status_logger.info(
            f"    {self.get_name()}: Processed {len(entries)} withdrawn journals"
        )
        return entries

    async def _download(self, session: ClientSession, url: str) -> str:
        """Download one change log as CSV text."""
        detail_logger.info(f"{self.get_name()}: Downloading {url}")
        async with session.get(url) as response:
            response.raise_for_status()
            return await response.text(encoding="utf-8")

    def _parse_change_log(self, csv_text: str) -> list[dict[str, Any]]:
        """Return the best-practice withdrawals of one change log.

        The first row of each sheet is a banner (description and the column
        headers merged into one row), not data.
        """
        rows = list(csv.reader(io.StringIO(csv_text)))[1:]

        entries = []
        for row in rows:
            if len(row) <= _REASON:
                continue
            if BEST_PRACTICE_REASON not in row[_REASON].lower():
                continue

            issn = normalize_issn(row[_ISSN])
            title = row[_TITLE].strip()
            if not issn or not title:
                continue

            try:
                normalized = input_normalizer.normalize(title)
            except Exception as e:
                detail_logger.debug(
                    f"{self.get_name()}: Failed to normalize '{title}' - "
                    f"{describe_exception(e)}"
                )
                continue

            normalized_name = (
                normalized.normalized_venue.name if normalized.normalized_venue else ""
            )
            if not normalized_name:
                continue

            entries.append(
                {
                    "journal_name": title,
                    "normalized_name": normalized_name,
                    "issn": issn,
                    "metadata": {
                        "doaj_withdrawn_date": row[_DATE].strip() or None,
                        "doaj_withdrawn_reason": row[_REASON].strip(),
                    },
                }
            )

        detail_logger.info(
            f"{self.get_name()}: {len(entries)} best-practice withdrawals of "
            f"{len(rows)} rows"
        )
        return entries
