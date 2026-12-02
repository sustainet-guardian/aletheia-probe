# SPDX-License-Identifier: MIT
"""Tests for the ACL Anthology data source."""

import gzip
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest

from aletheia_probe.enums import AssessmentType
from aletheia_probe.updater.sources.acl_anthology import AclAnthologySource


BIBTEX_EXPORT = r"""% https://aclanthology.org/anthology.bib.gz generated on 2026-11-29

@proceedings{naacl-2019-1,
    title = "Proceedings of the 2019 Conference of the {N}orth {A}merican Chapter of the {A}ssociation for {C}omputational {L}inguistics: Human Language Technologies, Volume 1 (Long and Short Papers)",
    editor = "Burstein, Jill  and
      Doran, Christy",
    year = "2019",
    url = "https://aclanthology.org/N19-1000/",
}
@inproceedings{devlin-etal-2019-bert,
    title = "{BERT}: Pre-training of Deep Bidirectional Transformers",
    booktitle = "Proceedings of the 2019 Conference of the {N}orth {A}merican Chapter of the {A}ssociation for {C}omputational {L}inguistics: Human Language Technologies, Volume 1 (Long and Short Papers)",
    url = "https://aclanthology.org/N19-1423/",
}
@inproceedings{other-2022,
    title = "Some paper",
    booktitle = "Findings of the Association for Computational Linguistics: {ACL} 2022",
    url = "https://aclanthology.org/2022.findings-acl.1/",
}
@article{tacl-2021,
    title = "A journal paper",
    journal = "Transactions of the Association for Computational Linguistics",
    url = "https://aclanthology.org/2021.tacl-1.1/",
}
@book{ignored-book,
    title = "Not a venue",
}
"""

VENUES = {
    "naacl": {
        "acronym": "NAACL",
        "name": "North American Chapter of the Association for Computational Linguistics",
    },
    "broken": {"acronym": "X"},
}


@pytest.fixture
def source():
    """Source with mocked configuration."""
    with patch(
        "aletheia_probe.updater.sources.acl_anthology.get_config_manager"
    ) as mock_config_manager:
        urls = Mock(
            acl_anthology_bibtex_url="https://example.org/anthology.bib.gz",
            acl_anthology_venues_url="https://example.org/venues.json",
        )
        mock_config_manager.return_value.load_config.return_value = Mock(
            data_source_urls=urls
        )
        yield AclAnthologySource()


def test_source_basics(source):
    """Name and list type."""
    assert source.get_name() == "acl_anthology"
    assert source.get_list_type() == AssessmentType.LEGITIMATE


@pytest.mark.parametrize(
    ("last_update", "expected"),
    [
        (None, True),
        (datetime.now() - timedelta(days=1), False),
        (datetime.now() - timedelta(days=8), True),
    ],
)
def test_should_update(source, last_update, expected):
    """Weekly refresh."""
    with patch(
        "aletheia_probe.updater.sources.acl_anthology.DataSourceManager"
    ) as mock_dsm:
        mock_dsm.return_value.get_source_last_updated.return_value = last_update
        assert source.should_update() is expected


@pytest.mark.asyncio
async def test_fetch_data_collects_volume_journal_and_series_names(source):
    """Volume titles, journal names and series names become entries."""
    payloads = {
        source.bibtex_url: gzip.compress(BIBTEX_EXPORT.encode("utf-8")),
        source.venues_url: json.dumps(VENUES).encode("utf-8"),
    }

    async def download(_session, url):
        return payloads[url]

    with patch.object(source, "_download", side_effect=download):
        entries = await source.fetch_data()

    names = {entry["journal_name"] for entry in entries}
    volume = (
        "Proceedings of the 2019 Conference of the North American Chapter of the "
        "Association for Computational Linguistics: Human Language Technologies, "
        "Volume 1 (Long and Short Papers)"
    )
    # LaTeX braces removed; stored once, as written (matching without
    # "Proceedings of the" is done via the venue key)
    assert volume in names
    assert volume.removeprefix("Proceedings of the ") not in names
    assert (
        "Findings of the Association for Computational Linguistics: ACL 2022" in names
    )
    assert "Transactions of the Association for Computational Linguistics" in names
    assert (
        "North American Chapter of the Association for Computational Linguistics"
        in names
    )
    assert "Not a venue" not in names

    by_name = {entry["journal_name"]: entry for entry in entries}
    # The volume keeps the URL of its @proceedings entry, not of a paper
    assert by_name[volume]["urls"] == ["https://aclanthology.org/N19-1000/"]
    series = by_name[
        "North American Chapter of the Association for Computational Linguistics"
    ]
    assert series["metadata"]["acl_acronym"] == "NAACL"
    assert series["urls"] == ["https://aclanthology.org/venues/naacl/"]


@pytest.mark.asyncio
async def test_fetch_data_returns_empty_on_download_error(source):
    """A failed download yields no entries instead of raising."""
    from aiohttp import ClientError

    with patch.object(source, "_download", new=AsyncMock(side_effect=ClientError())):
        assert await source.fetch_data() == []


@pytest.mark.asyncio
async def test_fetch_data_returns_empty_on_corrupt_download(source):
    """A download that is not gzip data yields no entries instead of raising."""
    with patch.object(source, "_download", new=AsyncMock(return_value=b"<html>")):
        assert await source.fetch_data() == []


VOLUMES_EXPORT = r"""
@proceedings{acl-2023-long,
    title = "Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics (Volume 1: Long Papers)",
    url = "https://aclanthology.org/2023.acl-long.0/",
}
@proceedings{acl-2023-short,
    title = "Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics (Volume 2: Short Papers)",
    url = "https://aclanthology.org/2023.acl-short.0/",
}
@inproceedings{paper-2023,
    title = "A paper",
    booktitle = "Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics (Volume 2: Short Papers)",
    url = "https://aclanthology.org/2023.acl-short.1/",
}
"""


@pytest.mark.asyncio
async def test_volumes_of_one_proceedings_are_one_entry_with_aliases(source):
    """Volume titles with the same normalized name are kept as aliases (#1168)."""
    payloads = {
        source.bibtex_url: gzip.compress(VOLUMES_EXPORT.encode("utf-8")),
        source.venues_url: json.dumps({}).encode("utf-8"),
    }

    async def download(_session, url):
        return payloads[url]

    with patch.object(source, "_download", side_effect=download):
        entries = await source.fetch_data()

    prefix = (
        "Proceedings of the 61st Annual Meeting of the Association for "
        "Computational Linguistics"
    )
    assert len(entries) == 1
    assert entries[0]["journal_name"] == f"{prefix} (Volume 1: Long Papers)"
    assert entries[0]["aliases"] == [f"{prefix} (Volume 2: Short Papers)"]
    assert entries[0]["urls"] == [
        "https://aclanthology.org/2023.acl-long.0/",
        "https://aclanthology.org/2023.acl-short.0/",
    ]
