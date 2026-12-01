# SPDX-License-Identifier: MIT
"""Resolve an acronym, a venue name or an ISSN to one venue of the acronym dataset.

This is the only place that decides which venue of the acronym dataset an
input stands for; the dispatcher, the lookup and the BibTeX parser use it.

* The venue type of the query is a preference, not a filter: venues of that
  type are considered first; if the acronym has none, all its venues are.
* A bare acronym is resolved only if one venue dominates the evidence
  (``ACRONYM_MIN_EVIDENCE_SHARE``), has records from enough sources
  (``ACRONYM_MIN_SOURCES``) and no predatory list uses the acronym for
  another venue. Otherwise the resolution carries a note saying why not.
* A venue name or an ISSN identifies the venue already; the venue with the
  most evidence among the matches is taken.
"""

from dataclasses import dataclass

from .cache import AcronymCache, AcronymVenue, JournalCache
from .constants import ACRONYM_MIN_EVIDENCE_SHARE, ACRONYM_MIN_SOURCES
from .enums import AssessmentType
from .logging_config import get_detail_logger


detail_logger = get_detail_logger()

# Number of venues or listings named in a note
_NOTE_ITEMS = 3


@dataclass(frozen=True)
class AcronymResolution:
    """The venue an input resolved to, or None with the reason in `note`."""

    query: str
    via: str  # "acronym", "name" or "issn"
    venue: AcronymVenue | None = None
    share: float = 0.0
    note: str | None = None


def preferred_venues(
    venues: list[AcronymVenue], venue_type: str | None
) -> list[AcronymVenue]:
    """The venues of `venue_type`, or all venues if none has that type."""
    typed = [venue for venue in venues if venue.entity_type == venue_type]
    return typed or venues


def evidence_share(venue: AcronymVenue, venues: list[AcronymVenue]) -> float:
    """Share of the evidence of `venues` that `venue` has."""
    total = sum(item.weight for item in venues)
    return venue.weight / total if total else 1.0 / len(venues)


def _describe(venue: AcronymVenue, venues: list[AcronymVenue]) -> str:
    sources = ", ".join(venue.sources) or "no source"
    return f"'{venue.name}' ({sources}; {evidence_share(venue, venues):.0%})"


class AcronymResolver:
    """Resolve inputs against the acronym dataset with the guards above."""

    def __init__(
        self,
        acronym_cache: AcronymCache | None = None,
        journal_cache: JournalCache | None = None,
    ) -> None:
        self.acronym_cache = acronym_cache or AcronymCache()
        self.journal_cache = journal_cache or JournalCache()

    def resolve_acronym(
        self, acronym: str, venue_type: str | None
    ) -> AcronymResolution:
        """Resolve a bare acronym, if one venue clearly dominates."""
        acronym = acronym.strip()
        venues = preferred_venues(
            self.acronym_cache.venues_for_acronym(acronym), venue_type
        )
        if not venues:
            return AcronymResolution(acronym, "acronym")
        venue = venues[0]
        share = evidence_share(venue, venues)

        conflicts = [
            listing
            for listing in self.journal_cache.venues_with_acronym(
                acronym, AssessmentType.PREDATORY.value
            )
            if not listing["venue_key"] or listing["venue_key"] not in venue.keys
        ]
        if conflicts:
            listed = "; ".join(
                f"'{item['name']}' ({item['source']})"
                for item in conflicts[:_NOTE_ITEMS]
            )
            more = len(conflicts) - _NOTE_ITEMS
            if more > 0:
                listed += f"; {more} more"
            note = (
                f"Acronym '{acronym}' not resolved: predatory lists use it for "
                f"another venue: {listed}"
            )
        elif share < ACRONYM_MIN_EVIDENCE_SHARE:
            listed = "; ".join(_describe(item, venues) for item in venues[:_NOTE_ITEMS])
            more = len(venues) - _NOTE_ITEMS
            if more > 0:
                listed += f"; {more} more"
            note = f"Acronym '{acronym}' is ambiguous: {listed}"
        elif len(venue.sources) < ACRONYM_MIN_SOURCES:
            note = (
                f"Acronym '{acronym}' not resolved: {_describe(venue, venues)} "
                f"has records from fewer than {ACRONYM_MIN_SOURCES} sources"
            )
        else:
            note = (
                f"Acronym '{acronym}' resolved to {_describe(venue, venues)} "
                "of the acronym dataset"
            )
            detail_logger.debug(note)
            return AcronymResolution(acronym, "acronym", venue, share, note)

        detail_logger.debug(note)
        return AcronymResolution(acronym, "acronym", None, share, note)

    def resolve_name(self, name: str, venue_type: str | None) -> AcronymResolution:
        """Resolve another name of a venue (matched by its venue key)."""
        venues = preferred_venues(self.acronym_cache.venues_for_name(name), venue_type)
        return self._first(name, "name", venues)

    def resolve_issn(self, issn: str) -> AcronymResolution:
        """Resolve an ISSN of a venue."""
        return self._first(issn, "issn", self.acronym_cache.venues_for_issn(issn))

    @staticmethod
    def _first(query: str, via: str, venues: list[AcronymVenue]) -> AcronymResolution:
        if not venues:
            return AcronymResolution(query, via)
        venue = venues[0]
        note = f"'{query}' matched {_describe(venue, venues)} of the acronym dataset"
        if len({item.acronym.upper() for item in venues}) > 1:
            others = sorted({item.acronym for item in venues} - {venue.acronym})
            note += f" as '{venue.acronym}' (also: {', '.join(others)})"
        detail_logger.debug(note)
        return AcronymResolution(query, via, venue, evidence_share(venue, venues), note)
