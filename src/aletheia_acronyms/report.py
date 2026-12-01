# SPDX-License-Identifier: MIT
"""Review report of a dataset: ambiguity and disagreement between sources."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


TOP_AMBIGUOUS = 25


def _weight(venue: dict[str, Any]) -> int:
    return sum(item["count"] for item in venue["evidence"].values())


def _evidence_cell(venue: dict[str, Any], source: str) -> str:
    item = venue["evidence"].get(source)
    return str(item["count"]) if item else "–"


def venue_table(entry: dict[str, Any], sources: list[str]) -> list[str]:
    """Markdown table of all venues of one acronym, evidence per source."""
    lines = [
        "| Venue | type | " + " | ".join(sources) + " |",
        "|---|---|" + "---|" * len(sources),
    ]
    for venue in entry["venues"]:
        types = "/".join(venue["entity_types"])
        cells = " | ".join(_evidence_cell(venue, source) for source in sources)
        lines.append(f"| {venue['name']} | {types} | {cells} |")
    return lines


def _top_venue_per_source(entry: dict[str, Any]) -> dict[str, str]:
    top: dict[str, tuple[int, str]] = {}
    for venue in entry["venues"]:
        for source, item in venue["evidence"].items():
            if source not in top or item["count"] > top[source][0]:
                top[source] = (item["count"], venue["name"])
    return {source: name for source, (_count, name) in top.items()}


def render_report(dataset: dict[str, Any], acronyms: Iterable[str] = ()) -> str:
    """Render the review report as Markdown.

    Args:
        dataset: A dataset built by `build_dataset`.
        acronyms: Acronyms to show in full, in addition to the summary.
    """
    sources = sorted(dataset["sources"])
    entries = dataset["acronyms"]
    venues = sum(len(entry["venues"]) for entry in entries)
    ambiguous = [entry for entry in entries if len(entry["venues"]) > 1]
    mixed_types = [
        (entry["acronym"], venue)
        for entry in entries
        for venue in entry["venues"]
        if len(venue["entity_types"]) > 1
    ]
    disagreeing = []
    for entry in ambiguous:
        top = _top_venue_per_source(entry)
        if len(set(top.values())) > 1:
            disagreeing.append((entry, top))

    lines = [
        "# Acronym dataset report",
        "",
        f"- Licenses: {', '.join(dataset['licenses'])}",
        "- Sources: "
        + ", ".join(
            f"{name} ({info['license']}, {info['evidence']:,} evidence)"
            for name, info in dataset["sources"].items()
        ),
        f"- Acronyms: {len(entries):,}; venues: {venues:,}",
        f"- Acronyms with more than one venue: {len(ambiguous):,}",
        f"- Venues typed both conference and journal: {len(mixed_types):,}",
        f"- Ambiguous acronyms whose sources name different top venues: "
        f"{len(disagreeing):,}",
        "",
        f"## Most ambiguous acronyms (top {TOP_AMBIGUOUS})",
        "",
        "| Acronym | venues | top venue | share of evidence |",
        "|---|---|---|---|",
    ]
    for entry in sorted(ambiguous, key=lambda e: (-len(e["venues"]), e["acronym"]))[
        :TOP_AMBIGUOUS
    ]:
        total = sum(_weight(venue) for venue in entry["venues"])
        top = entry["venues"][0]
        lines.append(
            f"| {entry['acronym']} | {len(entry['venues'])} | {top['name']} "
            f"| {_weight(top) / total:.0%} |"
        )

    lines += ["", "## Sources naming different top venues", ""]
    for entry, top in disagreeing[:TOP_AMBIGUOUS]:
        named = "; ".join(f"{source}: {name}" for source, name in sorted(top.items()))
        lines.append(f"- {entry['acronym']}: {named}")
    if len(disagreeing) > TOP_AMBIGUOUS:
        lines.append(f"- … and {len(disagreeing) - TOP_AMBIGUOUS:,} more")

    by_acronym = {entry["acronym"].casefold(): entry for entry in entries}
    for acronym in acronyms:
        lines += ["", f"## {acronym}", ""]
        entry = by_acronym.get(acronym.casefold())
        if entry is None:
            lines.append("Not in the dataset.")
        else:
            lines += venue_table(entry, sources)
    return "\n".join(lines) + "\n"
