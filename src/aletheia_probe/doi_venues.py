# SPDX-License-Identifier: MIT
"""The venue of a cited work, looked up by its DOI.

OpenAlex is asked first, in batches; DOIs it does not know (or knows without
a venue) are asked from Crossref. Both go through the clients that the
backends use, so ``OPENALEX_MODE`` and ``CROSSREF_MODE`` select the API or
the local platform. Answers, including "no source knows this DOI", are
cached in the ``doi_venues`` table.
"""

import re
from collections.abc import Iterable
from typing import Any

from .backend_exceptions import RateLimitError
from .backends.crossref_analyzer import create_crossref_client
from .cache.doi_venue_cache import DoiVenueCache
from .config import get_config_manager
from .enums import IssnOrigin
from .logging_config import get_detail_logger, get_status_logger
from .models import DoiVenue, QueryInput, VenueType
from .openalex import create_openalex_client
from .validation import normalize_issn


detail_logger = get_detail_logger()
status_logger = get_status_logger()

# DOIs per request; OpenAlex allows up to 100 values in one OR filter.
BATCH_SIZE = 50
CROSSREF_BASE_URL = "https://api.crossref.org"
DEFAULT_EMAIL = "noreply@aletheia-probe.org"

OPENALEX_REPOSITORY_TYPE = "repository"
_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
# Venue types whose DOI venue is a journal; a proceedings DOI often names a
# book series (e.g. LNCS) whose ISSN is not the conference.
_DOI_VENUE_TYPES = frozenset({VenueType.JOURNAL, VenueType.UNKNOWN})


def normalize_doi(value: str | None) -> str | None:
    """A DOI in lower case without URL or "doi:" prefix, or None if invalid."""
    if not value:
        return None
    doi = _DOI_PREFIX.sub("", value.strip()).strip().lower()
    if not doi.startswith("10.") or "/" not in doi or any(c.isspace() for c in doi):
        return None
    return doi


def _issns(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    issns: list[str] = []
    for value in values:
        issn = normalize_issn(value) if isinstance(value, str) else None
        if issn and issn not in issns:
            issns.append(issn)
    return issns


def venue_from_openalex_work(work: dict[str, Any]) -> DoiVenue | None:
    """The venue of an OpenAlex work (its primary location's source)."""
    doi = normalize_doi(work.get("doi"))
    location = work.get("primary_location") or {}
    source = location.get("source") if isinstance(location, dict) else None
    if not doi or not isinstance(source, dict):
        return None
    # A repository (arXiv, Zenodo, ...) holds the work but is not its venue.
    if source.get("type") == OPENALEX_REPOSITORY_TYPE:
        return None
    name = source.get("display_name")
    issns = _issns(source.get("issn"))
    if not name and not issns:
        return None
    return DoiVenue(
        doi=doi,
        venue_name=name if isinstance(name, str) else None,
        issns=issns,
        source="openalex",
    )


def venue_from_crossref_work(item: dict[str, Any]) -> DoiVenue | None:
    """The venue of a Crossref work (container title and ISSNs)."""
    doi = normalize_doi(item.get("DOI"))
    titles = item.get("container-title")
    name = titles[0] if isinstance(titles, list) and titles else None
    issns = _issns(item.get("ISSN"))
    if not doi or (not name and not issns):
        return None
    return DoiVenue(
        doi=doi,
        venue_name=name if isinstance(name, str) else None,
        issns=issns,
        source="crossref",
    )


def _chunks(values: list[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _backend_email(backend_name: str) -> str:
    try:
        backend_config = get_config_manager().get_backend_config(backend_name)
    except Exception as exc:  # noqa: BLE001 - config is optional for library use
        detail_logger.debug(f"Could not load config of {backend_name}: {exc}")
        return DEFAULT_EMAIL
    if backend_config and backend_config.email:
        return str(backend_config.email)
    return DEFAULT_EMAIL


class DoiVenueResolver:
    """Looks up the venues of DOIs, from the cache or from OpenAlex and Crossref."""

    def __init__(self, cache: DoiVenueCache | None = None) -> None:
        self.cache = cache or DoiVenueCache()
        # Sources left out for the rest of the run: a client that cannot
        # look up DOIs (e.g. an older local adapter) or a rate limit.
        self._unsupported: set[str] = set()

    def _skip(self, source: str, reason: str) -> None:
        """Leave a source out for the rest of the run (warned once)."""
        if source not in self._unsupported:
            self._unsupported.add(source)
            status_logger.warning(
                f"DOI venue lookup: {source} skipped for this run: {reason}"
            )

    def _supports_dois(self, source: str, client: Any) -> bool:
        if hasattr(client, "get_works_by_dois"):
            return True
        self._skip(source, f"its client ({type(client).__name__}) cannot look up DOIs")
        return False

    async def resolve(self, values: Iterable[str | None]) -> dict[str, DoiVenue]:
        """Venues of the given DOIs, keyed by normalized DOI.

        DOIs that no source knows, or that could not be asked because of an
        error, are left out. Only DOIs that were asked successfully are
        cached.
        """
        dois = sorted({doi for doi in map(normalize_doi, values) if doi})
        cached = self.cache.get_many(dois)
        venues = {doi: venue for doi, venue in cached.items() if venue is not None}
        missing = [doi for doi in dois if doi not in cached]
        if not missing:
            return venues

        found: dict[str, DoiVenue] = {}
        # "|" and "," separate values in the OpenAlex and Crossref filters.
        openalex_dois = [doi for doi in missing if "|" not in doi]
        openalex_asked = await self._ask_openalex(openalex_dois, found)
        crossref_dois = [doi for doi in missing if doi not in found and "," not in doi]
        crossref_asked = await self._ask_crossref(crossref_dois, found)

        def unknown(doi: str) -> bool:
            """No source knows the DOI, and every source could be asked."""
            if doi in found:
                return False
            if "|" not in doi and doi not in openalex_asked:
                return False
            return "," in doi or doi in crossref_asked

        not_found = [doi for doi in missing if unknown(doi)]
        self.cache.put_many(found.values(), not_found)
        detail_logger.debug(
            f"DOI venues: {len(cached)} cached, {len(found)} found, "
            f"{len(not_found)} unknown, "
            f"{len(missing) - len(found) - len(not_found)} not answered"
        )
        return venues | found

    async def _ask_openalex(
        self, dois: list[str], found: dict[str, DoiVenue]
    ) -> set[str]:
        """Ask OpenAlex; return the DOIs that were asked successfully."""
        asked: set[str] = set()
        if not dois or "openalex" in self._unsupported:
            return asked
        try:
            async with create_openalex_client(
                email=_backend_email("openalex_analyzer")
            ) as client:
                if not self._supports_dois("openalex", client):
                    return asked
                for chunk in _chunks(dois, BATCH_SIZE):
                    for work in await client.get_works_by_dois(chunk):
                        venue = venue_from_openalex_work(work)
                        if venue:
                            found[venue.doi] = venue
                    asked.update(chunk)
        except RateLimitError as exc:
            self._skip("openalex", f"rate limit ({exc})")
        except Exception as exc:  # noqa: BLE001 - a failed source must not stop the run
            status_logger.warning(f"DOI venue lookup in OpenAlex failed: {exc}")
        return asked

    async def _ask_crossref(
        self, dois: list[str], found: dict[str, DoiVenue]
    ) -> set[str]:
        """Ask Crossref; return the DOIs that were asked successfully."""
        asked: set[str] = set()
        if not dois or "crossref" in self._unsupported:
            return asked
        email = _backend_email("crossref_analyzer")
        headers = {"User-Agent": f"AletheiaProbe/1.0 (mailto:{email})"}
        try:
            async with create_crossref_client(
                email, CROSSREF_BASE_URL, headers
            ) as client:
                if not self._supports_dois("crossref", client):
                    return asked
                for chunk in _chunks(dois, BATCH_SIZE):
                    for item in await client.get_works_by_dois(chunk):
                        venue = venue_from_crossref_work(item)
                        if venue:
                            found[venue.doi] = venue
                    asked.update(chunk)
        except RateLimitError as exc:
            self._skip("crossref", f"rate limit ({exc})")
        except Exception as exc:  # noqa: BLE001 - a failed source must not stop the run
            status_logger.warning(f"DOI venue lookup in Crossref failed: {exc}")
        return asked


def apply_doi_venue(query_input: QueryInput, venue: DoiVenue | None) -> None:
    """Add the venue of the cited work's DOI to a query.

    Its ISSNs become input identifiers (free ``issn``/``eissn`` slots), so
    the backends use them and the dispatcher compares them with the venue
    name. Only for journal (or unknown) venue types.
    """
    if venue is None or query_input.venue_type not in _DOI_VENUE_TYPES:
        return
    query_input.doi_venue = venue
    normalized = query_input.normalized_venue
    if normalized is None:
        return
    identifiers = normalized.input_identifiers
    for issn in venue.issns:
        if issn in (identifiers.get("issn"), identifiers.get("eissn")):
            continue
        if not identifiers.get("issn"):
            identifiers["issn"] = issn
        elif not identifiers.get("eissn"):
            identifiers["eissn"] = issn
        else:
            continue
        normalized.identifier_origins[issn] = IssnOrigin.DOI
    normalized.issn = identifiers.get("issn")
    normalized.eissn = identifiers.get("eissn")
