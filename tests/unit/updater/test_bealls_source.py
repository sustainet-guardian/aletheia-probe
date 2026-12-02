# SPDX-License-Identifier: MIT
"""Beall's list source: the list is synced only with all of its pages (#1167)."""

import asyncio
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiohttp import ClientError

from aletheia_probe.updater.sources.bealls import BeallsListSource


def _entry(name: str) -> dict[str, Any]:
    return {"journal_name": name, "normalized_name": name.lower()}


@pytest.fixture
def source() -> Iterator[BeallsListSource]:
    with patch(
        "aletheia_probe.updater.sources.bealls.get_config_manager"
    ) as get_config:
        config = Mock()
        config.data_source_urls.bealls_publishers_url = "https://example.org/pub"
        config.data_source_urls.bealls_standalone_url = "https://example.org/sa"
        get_config.return_value.load_config.return_value = config
        yield BeallsListSource()


@pytest.mark.asyncio
async def test_all_pages_are_combined(source: BeallsListSource) -> None:
    pages = AsyncMock(side_effect=[[_entry("A Publisher")], [_entry("B Journal")]])
    with patch.object(source, "_fetch_from_source", new=pages):
        entries = await source.fetch_data()
    assert [e["journal_name"] for e in entries] == ["A Publisher", "B Journal"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [asyncio.TimeoutError(), ClientError("reset"), ValueError("HTTP 503")],
)
async def test_a_failed_page_gives_no_list(
    source: BeallsListSource, failure: Exception
) -> None:
    """A part of the list is not returned as the whole list."""
    pages = AsyncMock(side_effect=[[_entry("A Publisher")], failure])
    with patch.object(source, "_fetch_from_source", new=pages):
        assert await source.fetch_data() == []


@pytest.mark.asyncio
async def test_a_page_without_entries_gives_no_list(source: BeallsListSource) -> None:
    pages = AsyncMock(side_effect=[[_entry("A Publisher")], []])
    with patch.object(source, "_fetch_from_source", new=pages):
        assert await source.fetch_data() == []


@pytest.mark.asyncio
async def test_http_error_status_raises(source: BeallsListSource) -> None:
    response = Mock(status=503)
    request = AsyncMock()
    request.__aenter__.return_value = response
    session = Mock()
    session.get.return_value = request
    with pytest.raises(ValueError, match="HTTP 503"):
        await source._fetch_from_source(session, "https://example.org/sa")
