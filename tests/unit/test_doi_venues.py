# SPDX-License-Identifier: MIT
"""Tests for looking up the venue of a cited work by its DOI."""

from typing import Any
from unittest.mock import Mock

import pytest

from aletheia_probe import doi_venues
from aletheia_probe.backend_exceptions import RateLimitError
from aletheia_probe.cache.doi_venue_cache import DoiVenueCache
from aletheia_probe.dispatcher import QueryDispatcher
from aletheia_probe.doi_venues import (
    DoiVenueResolver,
    apply_doi_venue,
    normalize_doi,
    venue_from_crossref_work,
    venue_from_openalex_work,
)
from aletheia_probe.lookup import LookupCandidate, LookupResult
from aletheia_probe.models import DoiVenue, VenueType
from aletheia_probe.normalizer import input_normalizer


def _openalex_work(doi: str, name: str, issns: list[str]) -> dict[str, Any]:
    return {
        "doi": f"https://doi.org/{doi}",
        "primary_location": {"source": {"display_name": name, "issn": issns}},
    }


def _crossref_work(doi: str, name: str, issns: list[str]) -> dict[str, Any]:
    return {"DOI": doi, "container-title": [name], "ISSN": issns}


class _FakeClient:
    """Answers DOI batches from a fixed table and records the requests."""

    def __init__(self, works: dict[str, dict[str, Any]], fail: bool = False):
        self.works = works
        self.fail = fail
        self.requests: list[list[str]] = []

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def get_works_by_dois(self, dois: list[str]) -> list[dict[str, Any]]:
        self.requests.append(list(dois))
        if self.fail:
            raise RuntimeError("source not reachable")
        return [self.works[doi] for doi in dois if doi in self.works]


def _use_clients(
    monkeypatch: pytest.MonkeyPatch, openalex: _FakeClient, crossref: _FakeClient
) -> None:
    monkeypatch.setattr(
        doi_venues, "create_openalex_client", lambda *_a, **_k: openalex
    )
    monkeypatch.setattr(
        doi_venues, "create_crossref_client", lambda *_a, **_k: crossref
    )


@pytest.mark.parametrize(
    ("value", "doi"),
    [
        ("10.1038/Nature12373", "10.1038/nature12373"),
        ("https://doi.org/10.1103/PhysRevB.1.1", "10.1103/physrevb.1.1"),
        ("http://dx.doi.org/10.1/x", "10.1/x"),
        ("doi: 10.1/x", "10.1/x"),
        ("not a doi", None),
        ("10.1/with space", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_doi(value: str | None, doi: str | None) -> None:
    assert normalize_doi(value) == doi


def test_venue_from_openalex_work() -> None:
    venue = venue_from_openalex_work(
        _openalex_work("10.1/a", "Nature", ["0028-0836", "1476-4687"])
    )
    assert venue == DoiVenue(
        doi="10.1/a",
        venue_name="Nature",
        issns=["0028-0836", "1476-4687"],
        source="openalex",
    )


def test_openalex_work_without_source_has_no_venue() -> None:
    work = {"doi": "https://doi.org/10.1/a", "primary_location": {"source": None}}
    assert venue_from_openalex_work(work) is None


def test_openalex_repository_is_not_a_venue() -> None:
    work = _openalex_work("10.1/a", "arXiv (Cornell University)", [])
    work["primary_location"]["source"]["type"] = "repository"
    assert venue_from_openalex_work(work) is None


def test_venue_from_crossref_work() -> None:
    venue = venue_from_crossref_work(_crossref_work("10.1/B", "J. X", ["1234-5679"]))
    assert venue == DoiVenue(
        doi="10.1/b", venue_name="J. X", issns=["1234-5679"], source="crossref"
    )


@pytest.mark.asyncio
async def test_resolver_asks_openalex_then_crossref_and_caches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openalex = _FakeClient({"10.1/a": _openalex_work("10.1/a", "A", ["0028-0836"])})
    crossref = _FakeClient({"10.1/b": _crossref_work("10.1/b", "B", ["1234-5679"])})
    _use_clients(monkeypatch, openalex, crossref)
    resolver = DoiVenueResolver(DoiVenueCache())

    venues = await resolver.resolve(["10.1/A", "https://doi.org/10.1/b", "10.1/c"])

    assert {doi: venue.source for doi, venue in venues.items()} == {
        "10.1/a": "openalex",
        "10.1/b": "crossref",
    }
    assert openalex.requests == [["10.1/a", "10.1/b", "10.1/c"]]
    assert crossref.requests == [["10.1/b", "10.1/c"]]

    # Second run: everything, including the unknown DOI, comes from the cache.
    again = await resolver.resolve(["10.1/a", "10.1/b", "10.1/c"])
    assert again == venues
    assert len(openalex.requests) == 1
    assert len(crossref.requests) == 1


@pytest.mark.asyncio
async def test_failed_source_leaves_dois_uncached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openalex = _FakeClient({}, fail=True)
    crossref = _FakeClient({})
    _use_clients(monkeypatch, openalex, crossref)
    cache = DoiVenueCache()

    assert await DoiVenueResolver(cache).resolve(["10.1/a"]) == {}
    # OpenAlex could not be asked, so "unknown" is not cached.
    assert cache.get_many(["10.1/a"]) == {}


def test_apply_doi_venue_adds_issns_of_journal_query() -> None:
    query = input_normalizer.normalize("Nature")
    query.venue_type = VenueType.JOURNAL
    venue = DoiVenue(
        doi="10.1/a",
        venue_name="Nature",
        issns=["0028-0836", "1476-4687"],
        source="openalex",
    )

    apply_doi_venue(query, venue)

    assert query.doi_venue == venue
    assert query.normalized_venue is not None
    assert query.normalized_venue.input_identifiers == {
        "issn": "0028-0836",
        "eissn": "1476-4687",
    }


def test_apply_doi_venue_ignores_conference_query() -> None:
    query = input_normalizer.normalize("Proc. of Some Conference")
    query.venue_type = VenueType.CONFERENCE
    venue = DoiVenue(
        doi="10.1/a", venue_name="LNCS", issns=["0302-9743"], source="crossref"
    )

    apply_doi_venue(query, venue)

    assert query.doi_venue is None
    assert query.normalized_venue is not None
    assert query.normalized_venue.input_identifiers == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("doi_issns", "conflict"),
    [(["0028-0836"], False), (["1234-5679"], True)],
)
async def test_dispatcher_reports_doi_venue_conflict(
    doi_issns: list[str], conflict: bool
) -> None:
    dispatcher = QueryDispatcher()
    dispatcher.lookup_service = Mock()
    dispatcher.lookup_service.lookup.return_value = LookupResult(
        raw_input="Nature",
        venue_type=VenueType.JOURNAL,
        normalized_name="nature",
        candidates=[
            LookupCandidate(
                source="test",
                normalized_name="nature",
                issn="0028-0836",
                eissn="1476-4687",
            )
        ],
    )
    query = input_normalizer.normalize("Nature")
    query.venue_type = VenueType.JOURNAL
    apply_doi_venue(
        query,
        DoiVenue(doi="10.1/a", venue_name="Other", issns=doi_issns, source="x"),
    )

    normalized, failure = await dispatcher._normalize_for_dispatch(query)

    assert normalized.doi_venue_conflict is conflict
    if conflict:
        assert failure is not None
        assert "DOI venue mismatch" in failure
        assert "Input mismatch" not in failure
    else:
        assert failure is None


class _OldAdapter:
    """A local adapter from before the DOI lookup."""

    async def __aenter__(self) -> "_OldAdapter":
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None


@pytest.mark.asyncio
async def test_client_without_doi_lookup_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    crossref = _FakeClient({"10.1/a": _crossref_work("10.1/a", "A", ["1234-5679"])})
    monkeypatch.setattr(
        doi_venues, "create_openalex_client", lambda *_a, **_k: _OldAdapter()
    )
    monkeypatch.setattr(
        doi_venues, "create_crossref_client", lambda *_a, **_k: crossref
    )
    cache = DoiVenueCache()
    resolver = DoiVenueResolver(cache)

    venues = await resolver.resolve(["10.1/a", "10.1/b"])

    assert list(venues) == ["10.1/a"]
    # OpenAlex was not asked, so "10.1/b" is not cached as unknown.
    assert set(cache.get_many(["10.1/a", "10.1/b"])) == {"10.1/a"}


class _RateLimitedClient(_FakeClient):
    async def get_works_by_dois(self, dois: list[str]) -> list[dict[str, Any]]:
        self.requests.append(list(dois))
        raise RateLimitError("rate limit hit", retry_after=3600)


@pytest.mark.asyncio
async def test_rate_limited_source_is_skipped_for_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openalex = _RateLimitedClient({})
    crossref = _FakeClient({"10.1/a": _crossref_work("10.1/a", "A", ["1234-5679"])})
    _use_clients(monkeypatch, openalex, crossref)
    resolver = DoiVenueResolver(DoiVenueCache())

    await resolver.resolve(["10.1/a"])
    venues = await resolver.resolve(["10.1/b"])

    assert venues == {}
    assert len(openalex.requests) == 1
    assert crossref.requests == [["10.1/a"], ["10.1/b"]]
