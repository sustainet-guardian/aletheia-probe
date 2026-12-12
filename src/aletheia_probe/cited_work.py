# SPDX-License-Identifier: MIT
"""A negative-list hit by venue name, checked against the cited work (#1309).

A venue name on a negative list can also be the name of a legitimate venue
(the conference "ICML" of a predatory organizer and the International
Conference on Machine Learning). The name alone does not tell them apart;
the cited work does. If dblp holds the cited work (outside CoRR), it was
published in a venue that dblp indexes, and the name match is a name
collision: the hit is discarded and reported as such.

Unless the list and dblp contradict each other: if the publisher of the
found work (Crossref, by the DOI of the dblp record) names the host of the
listed site, the list may mean exactly that venue. The hit is kept and
marked.

Only hits by name are checked: an ISSN given in the citation identifies the
venue itself.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from .backends.crossref_analyzer import create_crossref_client
from .cache.io_thread import run_cache_call
from .dblp_works import DblpWorksIndex
from .doi_venues import BATCH_SIZE, CROSSREF_BASE_URL, _backend_email
from .enums import EvidenceType
from .fallback_chain import FallbackStrategy
from .logging_config import get_status_logger
from .models import (
    AssessmentResult,
    BackendResult,
    BackendStatus,
    CitedWork,
    ListMatch,
    QueryInput,
)


status_logger = get_status_logger()

# Key of BackendResult.data that records the check
CITED_WORK_KEY = "cited_work"
NAME_COLLISION = "name_collision"
CONTRADICTION = "contradiction"

# Strategies that identify the venue itself, not by its name
_IDENTIFIER_STRATEGIES = frozenset({FallbackStrategy.ISSN, FallbackStrategy.EISSN})
# Words of publisher names that do not identify a publisher
_GENERIC_WORDS = frozenset(
    {
        "science",
        "sciences",
        "business",
        "media",
        "publishing",
        "publishers",
        "publisher",
        "press",
        "international",
        "society",
        "institute",
        "association",
        "group",
        "journal",
        "journals",
        "academic",
        "research",
        "university",
        "verlag",
        "online",
        "open",
    }
)
_MIN_WORD_LENGTH = 4
_WORD = re.compile(r"[a-z0-9]+")


def is_name_hit(result: BackendResult) -> bool:
    """A negative-list hit that matched the venue by its name."""
    return (
        result.status == BackendStatus.FOUND
        and result.evidence_type == EvidenceType.PREDATORY_LIST.value
        and result.successful_strategy not in _IDENTIFIER_STRATEGIES
    )


def has_name_hit(assessment: AssessmentResult) -> bool:
    """Whether the assessment has a negative-list hit by name."""
    return any(is_name_hit(result) for result in assessment.backend_results)


def _host(url: str) -> str:
    return (urlparse(url if "//" in url else "//" + url).hostname or "").lower()


def publisher_runs_site(publishers: list[str], urls: list[str]) -> bool:
    """Whether a publisher name contains a word of the host of a listed URL.

    Words shorter than four letters and generic words ("press", "science")
    do not count.
    """
    hosts = [host for host in map(_host, urls) if host]
    return any(
        word in host
        for publisher in publishers
        for word in _WORD.findall(publisher.lower())
        if len(word) >= _MIN_WORD_LENGTH and word not in _GENERIC_WORDS
        for host in hosts
    )


def _listed_urls(result: BackendResult) -> list[str]:
    match = ListMatch.from_backend_result(result)
    return [url for entry in match.entries for url in entry.urls] if match else []


def mark_cited_work(result: BackendResult, query_input: QueryInput) -> BackendResult:
    """Discard a negative-list hit by name when dblp holds the cited work.

    The hit becomes ``not_found``, with ``data["cited_work"]`` naming the
    dblp records. If the publisher of these records runs the listed site, the
    hit stays and is marked as a contradiction.
    """
    cited = query_input.cited_work
    if cited is None or not cited.dblp_keys or not is_name_hit(result):
        return result
    contradiction = publisher_runs_site(cited.publishers, _listed_urls(result))
    data = {
        **result.data,
        CITED_WORK_KEY: {
            "outcome": CONTRADICTION if contradiction else NAME_COLLISION,
            **cited.model_dump(mode="json"),
        },
    }
    if contradiction:
        return result.model_copy(update={"data": data})
    return result.model_copy(
        update={
            "status": BackendStatus.NOT_FOUND,
            "assessment": None,
            "confidence": 0.0,
            "data": data,
        }
    )


def cited_work_reasons(backend_results: list[BackendResult]) -> list[str]:
    """One line per negative-list hit checked against the cited work."""
    reasons: list[str] = []
    for result in backend_results:
        check = result.data.get(CITED_WORK_KEY)
        if not isinstance(check, dict):
            continue
        keys = ", ".join(check.get("dblp_keys") or [])
        if check.get("outcome") == NAME_COLLISION:
            reasons.append(
                f"{result.backend_name}: name match discarded, the cited work "
                f"is in dblp ({keys})"
            )
        else:
            reasons.append(
                f"{result.backend_name}: the cited work is in dblp ({keys}), but "
                "its publisher runs the listed site; hit kept"
            )
    return reasons


class CitedWorkResolver:
    """Finds cited works in the dblp index and the publishers of their DOIs."""

    def __init__(self, index: DblpWorksIndex | None = None) -> None:
        self.index = index or DblpWorksIndex()
        self._available: bool | None = None
        self._publishers: dict[str, list[str]] = {}

    async def available(self) -> bool:
        """Whether the cache holds the DBLP publications (warned once if not)."""
        if self._available is None:
            self._available = await run_cache_call(self.index.exists)
            if not self._available:
                status_logger.warning(
                    "Cited works are not checked: the cache holds no DBLP "
                    "publications (run 'aletheia-probe sync dblp_venues')"
                )
        return self._available

    async def resolve(
        self, title: str | None, authors: str | None, year: str | None
    ) -> CitedWork | None:
        """The cited work in dblp, None if dblp does not hold it."""
        if not await self.available():
            return None
        works = await run_cache_call(self.index.find, title, authors, year)
        if not works:
            return None
        dois = sorted({work.doi for work in works if work.doi})
        return CitedWork(
            dblp_keys=sorted({work.key for work in works}),
            venue_keys=sorted({work.venue_key for work in works}),
            publishers=await self._publishers_of(dois),
        )

    async def _publishers_of(self, dois: list[str]) -> list[str]:
        """Crossref publishers of the DOIs (cached for the run)."""
        missing = [
            doi for doi in dois if doi not in self._publishers and "," not in doi
        ]
        if missing:
            email = _backend_email("crossref_analyzer")
            headers = {"User-Agent": f"AletheiaProbe/1.0 (mailto:{email})"}
            # A failed lookup stops the entry: without the publishers a
            # contradiction would go unseen.
            async with create_crossref_client(
                email, CROSSREF_BASE_URL, headers
            ) as client:
                for start in range(0, len(missing), BATCH_SIZE):
                    chunk = missing[start : start + BATCH_SIZE]
                    found: dict[str, list[str]] = {doi: [] for doi in chunk}
                    for item in await client.get_works_by_dois(chunk):
                        doi = str(item.get("DOI") or "").lower()
                        publisher = item.get("publisher")
                        if doi in found and isinstance(publisher, str):
                            found[doi].append(publisher)
                    self._publishers.update(found)
        return sorted({name for doi in dois for name in self._publishers.get(doi, [])})
