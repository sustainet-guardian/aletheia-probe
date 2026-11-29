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
        """Fetch Beall's list data from multiple sources.

        Returns:
            list[dict[str, Any]]: A list of unique journal entries fetched from
                the configured sources.
        """
        status_logger.info(f"    {self.get_name()}: Starting data fetch")
        all_journals = []

        async with ClientSession(timeout=self.timeout, trust_env=True) as session:
            # Try each source
            for source_name, url in self.sources.items():
                try:
                    detail_logger.info(f"Fetching data from {source_name}: {url}")
                    journals = await self._fetch_from_source(session, url, source_name)
                    all_journals.extend(journals)
                    detail_logger.info(
                        f"Successfully fetched {len(journals)} entries from {source_name}"
                    )
                    status_logger.info(
                        f"    {self.get_name()}: Retrieved {len(journals)} entries from {source_name}"
                    )
                except (ClientError, asyncio.TimeoutError) as e:
                    status_logger.error(
                        f"    {self.get_name()}: Failed to fetch from {source_name} - {describe_exception(e)}"
                    )

        # Remove duplicates based on normalized name
        unique_journals = deduplicate_journals(all_journals)
        detail_logger.info(
            f"Total unique journals after deduplication: {len(unique_journals)}"
        )
        status_logger.info(
            f"    {self.get_name()}: Processed {len(unique_journals)} unique entries"
        )

        return unique_journals

    async def _fetch_from_source(
        self, session: ClientSession, url: str, source_name: str
    ) -> list[dict[str, Any]]:
        """Fetch journal data from a specific source.

        Args:
            session (ClientSession): The aiohttp client session to use for the request.
            url (str): The URL to fetch data from.
            source_name (str): The name of the source (e.g., 'beallslist_publishers').

        Returns:
            list[dict[str, Any]]: A list of journal data dictionaries.
        """
        journals = []

        try:
            async with session.get(url) as response:
                if response.status == 200:
                    html_content = await response.text()
                    journals = self.parser.parse_beallslist_html(html_content, url)

                else:
                    detail_logger.warning(f"HTTP {response.status} from {url}")
                    status_logger.warning(
                        f"    {self.get_name()}: HTTP {response.status} from {url}"
                    )

        except asyncio.TimeoutError:
            detail_logger.error(f"Timeout fetching from {url}")
            status_logger.error(f"    {self.get_name()}: Timeout fetching from {url}")
        except ClientError as e:
            detail_logger.error(f"Error fetching from {url}: {describe_exception(e)}")
            status_logger.error(
                f"    {self.get_name()}: Error - {describe_exception(e)}"
            )

        return journals
