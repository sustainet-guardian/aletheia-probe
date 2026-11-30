# SPDX-License-Identifier: MIT
"""Tests for the CryptoBib data source."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest

from aletheia_probe.enums import AssessmentType
from aletheia_probe.updater.sources.cryptobib import (
    CryptobibSource,
    collect_venue_expressions,
    parse_string_definitions,
    resolve_macros,
)


CRYPTO_BIB = r"""
@InProceedings{C:Shamir84,
  author =       "Adi Shamir",
  title =        "Identity-Based Cryptosystems and Signature Schemes",
  booktitle =    crypto84name,
  year =         1984,
}

@InProceedings{C:Other84,
  title =        "Second paper of the same volume",
  booktitle =    crypto84name,
}

@Article{JC:Author20,
  title =        "A journal paper",
  journal =      jcname,
}

@Article{DutBar06,
  title =        "Not part of a curated series",
  journal =      ijns,
}

@Misc{EPRINT:Someone20,
  howpublished = "Cryptology ePrint Archive, Report 2020/001",
}
"""

ABBREV0 = r"""
@string{cryptoname =            "Advances in Cryptology -- {CRYPTO}"}
@string{crypto84name =          cryptoname # "'84"}
@string{jcname =                "Journal of Cryptology"}
@string{ijns =                  "International Journal of Network Security"}
"""

ABBREV3 = r"""
@string{cryptoname =            "CRYPTO"}
@string{crypto84name =          cryptoname # "'84"}
@string{jcname =                "J. Cryptology"}
@string{ijns =                  "Int. J. Netw. Secur."}
"""


def test_resolve_macros_expands_nested_concatenations():
    strings = parse_string_definitions(ABBREV0)
    assert (
        resolve_macros("crypto84name", strings)
        == "Advances in Cryptology -- {CRYPTO}'84"
    )
    assert resolve_macros('"Proc. " # jcname # " 2020"', strings) == (
        "Proc. Journal of Cryptology 2020"
    )
    # Undefined macros and plain numbers are kept as written
    assert resolve_macros("unknownmacro # 2020", strings) == "unknownmacro2020"


def test_collect_venue_expressions_keeps_only_curated_series():
    """Entries without a series label ("DutBar06") and non-venue types are skipped."""
    expressions = collect_venue_expressions(CRYPTO_BIB)
    assert expressions == {"crypto84name": "C", "jcname": "JC"}


@pytest.fixture
def source():
    with patch(
        "aletheia_probe.updater.sources.cryptobib.get_config_manager"
    ) as mock_config_manager:
        mock_config_manager.return_value.load_config.return_value = Mock(
            data_source_urls=Mock(
                cryptobib_export_base_url="https://example.org/export/"
            )
        )
        yield CryptobibSource()


def test_source_basics(source):
    assert source.get_name() == "cryptobib"
    assert source.get_list_type() == AssessmentType.LEGITIMATE
    assert source.base_url == "https://example.org/export"


@pytest.mark.parametrize(
    ("last_update", "expected"),
    [
        (None, True),
        (datetime.now() - timedelta(days=1), False),
        (datetime.now() - timedelta(days=8), True),
    ],
)
def test_should_update(source, last_update, expected):
    with patch("aletheia_probe.updater.sources.cryptobib.DataSourceManager") as dsm:
        dsm.return_value.get_source_last_updated.return_value = last_update
        assert source.should_update() is expected


@pytest.mark.asyncio
async def test_fetch_data_stores_names_of_all_abbreviation_levels(source):
    files = {
        "crypto.bib": CRYPTO_BIB,
        "abbrev0.bib": ABBREV0,
        "abbrev1.bib": ABBREV0,
        "abbrev2.bib": ABBREV3,
        "abbrev3.bib": ABBREV3,
    }

    async def download(_session, file_name):
        return files[file_name]

    with patch.object(source, "_download", side_effect=download):
        entries = await source.fetch_data()

    names = {entry["journal_name"] for entry in entries}
    assert "Advances in Cryptology -- CRYPTO'84" in names
    assert "CRYPTO'84" in names
    assert "Journal of Cryptology" in names
    assert "J. Cryptology" in names
    assert not any("Network Security" in name for name in names)
    labels = {entry["metadata"]["cryptobib_label"] for entry in entries}
    assert labels == {"C", "JC"}


@pytest.mark.asyncio
async def test_fetch_data_returns_empty_on_download_error(source):
    from aiohttp import ClientError

    with patch.object(source, "_download", new=AsyncMock(side_effect=ClientError())):
        assert await source.fetch_data() == []
