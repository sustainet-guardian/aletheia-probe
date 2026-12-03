# SPDX-License-Identifier: MIT
"""Fixtures for all unit tests."""

from typing import Any

import pytest


class _NoWorksClient:
    """Stands in for the OpenAlex and Crossref clients: knows no DOI."""

    async def __aenter__(self) -> "_NoWorksClient":
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def get_works_by_dois(self, dois: list[str]) -> list[dict[str, Any]]:
        return []


@pytest.fixture(autouse=True)
def no_doi_venue_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never ask OpenAlex or Crossref for the venue of a DOI.

    Tests of the DOI lookup itself patch the clients again.
    """
    from aletheia_probe import doi_venues  # noqa: PLC0415

    monkeypatch.setattr(
        doi_venues, "create_openalex_client", lambda *_a, **_k: _NoWorksClient()
    )
    monkeypatch.setattr(
        doi_venues, "create_crossref_client", lambda *_a, **_k: _NoWorksClient()
    )
