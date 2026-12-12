# SPDX-License-Identifier: MIT
"""A negative-list hit by venue name on a venue of another type (#1314).

A list of conferences names many conferences after a field ("Radiology",
"Neurology"); journals of that name are other venues. A hit of such a list
by name on a cited entry whose venue is a journal is a name collision: the
hit is discarded and reported as such.

Only hits by name are checked: an ISSN given in the citation identifies the
venue itself.
"""

from __future__ import annotations

from .cited_work import is_name_hit
from .models import BackendResult, BackendStatus, QueryInput, VenueType


# Key of BackendResult.data that records the check
VENUE_TYPE_KEY = "venue_type_mismatch"

# Cited venue types that a list of venues of the key type does not hold
_OTHER_TYPES: dict[VenueType, frozenset[VenueType]] = {
    VenueType.CONFERENCE: frozenset({VenueType.JOURNAL}),
}


def mark_venue_type(
    result: BackendResult,
    query_input: QueryInput,
    listed_venue_type: VenueType | None,
) -> BackendResult:
    """Discard a negative-list hit by name on a venue of another type.

    ``listed_venue_type`` is the type of the venues on the backend's list
    (``Backend.listed_venue_type``). The hit becomes ``not_found``, with
    ``data["venue_type_mismatch"]`` naming both types.
    """
    if (
        listed_venue_type is None
        or query_input.venue_type not in _OTHER_TYPES.get(listed_venue_type, ())
        or not is_name_hit(result)
    ):
        return result
    return result.model_copy(
        update={
            "status": BackendStatus.NOT_FOUND,
            "assessment": None,
            "confidence": 0.0,
            "data": {
                **result.data,
                VENUE_TYPE_KEY: {
                    "listed": listed_venue_type.value,
                    "cited": query_input.venue_type.value,
                },
            },
        }
    )


def venue_type_reasons(backend_results: list[BackendResult]) -> list[str]:
    """One line per negative-list hit discarded for its venue type."""
    reasons: list[str] = []
    for result in backend_results:
        check = result.data.get(VENUE_TYPE_KEY)
        if isinstance(check, dict):
            reasons.append(
                f"{result.backend_name}: name match discarded, the list holds "
                f"{check.get('listed')}s and the cited venue is a "
                f"{check.get('cited')}"
            )
    return reasons
