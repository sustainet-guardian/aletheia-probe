# SPDX-License-Identifier: MIT
"""Tests for the DOAJ withdrawn-journals change log source."""

from unittest.mock import AsyncMock, Mock, patch

import pytest

from aletheia_probe.enums import AssessmentType
from aletheia_probe.updater.sources.doaj_withdrawn import DoajWithdrawnSource


OLD_LOG = (
    '"A change log showing journals withdrawn from DOAJ ... Journal Title","ISSN",'
    '"Date Removed (dd/mm/yyyy)","Reason"\n'
    '"Journal A","2149-4428","30-January-2024","Journal not adhering to Best practice"\n'
    '"Journal B","1234-5679","29-January-2024","Ceased publishing"\n'
    '"Journal C","23456786","28-January-2024","Journal not adhering to best practice"\n'
    '"Journal D","not an issn","27-January-2024","Journal not adhering to Best Practice"\n'
    '"Journal E","1111-1111","26-January-2024"\n'
)
NEW_LOG = (
    '"A change log showing journals withdrawn from DOAJ from 1st February 2024",'
    '"ISSN","This data is licensed with a CC BY-SA 4.0 license","Reason"\n'
    '"Journal A (renamed)","2149-4428","29-November-2026",'
    '"Journal not adhering to Best practice"\n'
)


@pytest.fixture
def source():
    with patch(
        "aletheia_probe.updater.sources.doaj_withdrawn.get_config_manager"
    ) as mock_config_manager:
        urls = Mock(
            doaj_withdrawn_log_until_2024_url="https://example.org/old.csv",
            doaj_withdrawn_log_url="https://example.org/new.csv",
        )
        mock_config_manager.return_value.load_config.return_value = Mock(
            data_source_urls=urls
        )
        yield DoajWithdrawnSource()


def test_source_basics(source):
    assert source.get_name() == "doaj_withdrawn"
    assert source.get_list_type() == AssessmentType.QUALITY_INDICATOR


def test_parse_keeps_only_best_practice_withdrawals(source):
    """Banner row, other reasons, invalid ISSNs and short rows are skipped."""
    entries = source._parse_change_log(OLD_LOG)

    assert [(e["journal_name"], e["issn"]) for e in entries] == [
        ("Journal A", "2149-4428"),
        ("Journal C", "2345-6786"),
    ]
    assert entries[0]["metadata"]["doaj_withdrawn_date"] == "30-January-2024"


@pytest.mark.asyncio
async def test_fetch_data_prefers_newest_entry_per_issn(source):
    """Both logs are read; the newest withdrawal of an ISSN wins."""
    payloads = {
        "https://example.org/new.csv": NEW_LOG,
        "https://example.org/old.csv": OLD_LOG,
    }
    source.log_urls = ["https://example.org/new.csv", "https://example.org/old.csv"]

    async def download(_session, url):
        return payloads[url]

    with patch.object(source, "_download", side_effect=download):
        entries = await source.fetch_data()

    by_issn = {e["issn"]: e for e in entries}
    assert set(by_issn) == {"2149-4428", "2345-6786"}
    assert by_issn["2149-4428"]["journal_name"] == "Journal A (renamed)"


@pytest.mark.asyncio
async def test_fetch_data_returns_empty_on_download_error(source):
    from aiohttp import ClientError

    with patch.object(source, "_download", new=AsyncMock(side_effect=ClientError())):
        assert await source.fetch_data() == []
