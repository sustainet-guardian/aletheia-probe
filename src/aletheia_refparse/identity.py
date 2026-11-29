# SPDX-License-Identifier: MIT
"""Identity basis of a reference entry.

The identity basis says how an entry is identified. Only a DOI, an ISSN or an
arXiv identifier is stable. A venue name alone is not (see the identity issues
of aletheia-probe), so such entries are marked as `name_only`.
"""

from __future__ import annotations


def identity_basis(
    doi: str | None,
    issn: str | None,
    arxiv_id: str | None,
    venue_name: str | None,
) -> str:
    """Return the identity basis of an entry.

    The first available stable identifier wins, in the order doi, issn, arxiv.

    Args:
        doi: The DOI, if known.
        issn: The ISSN, if known.
        arxiv_id: The arXiv identifier, if known.
        venue_name: The journal or conference name, if known.

    Returns:
        One of "doi", "issn", "arxiv", "name_only" or "none".
    """
    if doi:
        return "doi"
    if issn:
        return "issn"
    if arxiv_id:
        return "arxiv"
    if venue_name:
        return "name_only"
    return "none"
