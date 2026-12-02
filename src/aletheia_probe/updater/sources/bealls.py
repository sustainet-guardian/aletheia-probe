# SPDX-License-Identifier: MIT
"""Beall's List predatory journal data source."""

import asyncio
from datetime import datetime
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from ...cache import DataSourceManager
from ...config import get_config_manager
from ...enums import AssessmentType
from ...logging_config import describe_exception, get_detail_logger, get_status_logger
from ..core import DataSource
from ..utils import deduplicate_journals
from .bealls_helpers import BeallsHTMLParser


detail_logger = get_detail_logger()
status_logger = get_status_logger()


class BeallsListSource(DataSource):
    """Data source for Beall's predatory journal list from archived sources."""

    def __init__(self) -> None:
        # Load URLs from configuration
        config = get_config_manager().load_config()
        self.sources = {
            "beallslist_publishers": config.data_source_urls.bealls_publishers_url,
            "beallslist_standalone": config.data_source_urls.bealls_standalone_url,
        }
        self.timeout = ClientTimeout(total=30)
        self.parser = BeallsHTMLParser()

    def get_name(self) -> str:
        """Return the source name.

        Returns:
            str: Unique identifier for this data source ('bealls').
        """
        return "bealls"

    def get_list_type(self) -> AssessmentType:
        """Return the list type.

        Returns:
            AssessmentType: PREDATORY for Beall's list.
        """
        return AssessmentType.PREDATORY

    def should_update(self) -> bool:
        """Check if the source should be updated.

        Updates are performed weekly for this static list.

        Returns:
            bool: True if an update is needed, False otherwise.
        """
        data_source_manager = DataSourceManager()
        last_update = data_source_manager.get_source_last_updated(self.get_name())
        if last_update is None:
            return True

        # Update weekly
        if (datetime.now() - last_update).days < 7:
            self.skip_reason = "already_up_to_date"
            return False

        return True

    async def fetch_data(self) -> list[dict[str, Any]]:
        """Fetch Beall's list data from all configured pages.

        The list is complete only with every page: if one page fails or
        yields no entry, nothing is returned, so the sync reports a failure
        and keeps the cached list instead of replacing it with a part.

        Returns:
            list[dict[str, Any]]: The unique journal entries of all pages, or
                an empty list if a page could not be fetched.
        """
        status_logger.info(f"    {self.get_name()}: Starting data fetch")
        all_journals = []

        async with ClientSession(timeout=self.timeout, trust_env=True) as session:
            for source_name, url in self.sources.items():
                detail_logger.info(f"Fetching data from {source_name}: {url}")
                try:
                    journals = await self._fetch_from_source(session, url)
                except (ClientError, asyncio.TimeoutError, ValueError) as e:
                    status_logger.error(
                        f"    {self.get_name()}: Failed to fetch {source_name} - "
                        f"{describe_exception(e)}; the cached list is kept"
                    )
                    return []
                if not journals:
                    status_logger.error(
                        f"    {self.get_name()}: No entries in {source_name}; "
                        "the cached list is kept"
                    )
                    return []
                all_journals.extend(journals)
                status_logger.info(
                    f"    {self.get_name()}: Retrieved {len(journals)} entries "
                    f"from {source_name}"
                )

        # Remove duplicates based on normalized name
        unique_journals = deduplicate_journals(all_journals)
        status_logger.info(
            f"    {self.get_name()}: Processed {len(unique_journals)} unique entries"
        )
        return unique_journals

    async def _fetch_from_source(
        self, session: ClientSession, url: str
    ) -> list[dict[str, Any]]:
        """Fetch and parse one page of the list.

        Args:
            session: The aiohttp client session to use for the request.
            url: The URL of the page.

        Returns:
            The journal entries of the page.

        Raises:
            ClientError: On a network error.
            asyncio.TimeoutError: On a timeout.
            ValueError: On an HTTP status other than 200.
        """
        async with session.get(url) as response:
            if response.status != 200:
                raise ValueError(f"HTTP {response.status} from {url}")
            html_content = await response.text()
        return self.parser.parse_beallslist_html(html_content, url)
