# SPDX-License-Identifier: MIT
"""Measure how well venue names alone resolve to the right venue.

No hand-maintained list: the reference answer comes from the DOI of each
cited entry. Crossref states which journal (ISSN) or which proceedings and
event a DOI belongs to; the tool is then given only the venue name, as it
appears in the BibTeX entry, and its match is compared with that answer.

Subcommands, run in this order:

    select     BibTeX files or JSONL entries -> test set (one line per entry)
    reference  test set -> Crossref answers, from a local database of a
               Crossref public data file (fixed snapshot: repeatable)
    measure    test set + answers -> results of the current aletheia-probe
    compare    two result files -> what changed

The tool never sees the DOI, URL or ISSN of an entry during ``measure``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
import urllib.parse
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any


VENUE_ENTRY_TYPES = {"article", "inproceedings", "proceedings", "incollection"}
PREPRINT_PATTERN = re.compile(
    r"arxiv|biorxiv|medrxiv|ssrn|zenodo|research\s*square|preprints?\.org|"
    r"10\.48550/|10\.1101/|10\.2139/|10\.5281/",
    re.IGNORECASE,
)
DOI_PATTERN = re.compile(r"10\.\d{4,9}/\S+")
# Backends whose result is not a curated list match.
HEURISTIC_BACKEND_SUFFIX = "_analyzer"
NON_VENUE_BACKENDS = {"retraction_watch", "doaj_withdrawn"}
STOPWORDS = {
    "a", "an", "and", "at", "for", "in", "of", "on", "the", "to",
    "proceedings", "proc", "conference", "international", "annual",
    "symposium", "workshop", "journal",
}  # fmt: skip


# --------------------------------------------------------------------- helpers


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    match = DOI_PATTERN.search(urllib.parse.unquote(value))
    return match.group(0).rstrip(".,;}").lower() if match else None


def _tokens(text: str | None) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if w not in STOPWORDS and not w.isdigit()}


def _similarity(left: str | None, right: str | None) -> float:
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# ---------------------------------------------------------------------- select


def _entries_from_bib(path: Path) -> Iterator[dict[str, Any]]:
    from aletheia_probe.bibtex_parser import BibtexParser

    entries, _, _ = BibtexParser.parse_bibtex_file(path, relax_parsing=True)
    for entry in entries:
        yield {
            "source": str(path),
            "key": entry.key,
            "entry_type": entry.entry_type.lower(),
            "venue": entry.journal_name,
            "venue_type": entry.venue_type.value,
            "doi": entry.doi,
            "url": entry.url,
        }


def _entries_from_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Read aletheia_refparse records or flat entry objects."""
    for record in _read_jsonl(path):
        for item in record.get("entries", [record]):
            fields = item.get("fields") or item
            yield {
                "source": item.get("source_file") or str(path),
                "key": item.get("key"),
                "entry_type": (item.get("entry_type") or "").lower(),
                "venue": fields.get("journal") or fields.get("booktitle"),
                "venue_type": None,
                "doi": fields.get("doi"),
                "url": fields.get("url"),
            }


def cmd_select(args: argparse.Namespace) -> None:
    """Build the test set: entries with a DOI and a venue name."""
    paths: list[Path] = []
    for item in args.inputs:
        path = Path(item)
        paths.extend(sorted(path.rglob("*.bib")) if path.is_dir() else [path])
        if path.is_dir():
            paths.extend(sorted(path.rglob("*.jsonl")))

    by_venue: dict[str, list[dict[str, Any]]] = {}
    for path in paths:
        reader = _entries_from_jsonl if path.suffix == ".jsonl" else _entries_from_bib
        try:
            for entry in reader(path):
                doi = _normalize_doi(entry.get("doi")) or _normalize_doi(
                    entry.get("url")
                )
                venue = (entry.get("venue") or "").strip()
                if not doi or not venue:
                    continue
                if entry.get("entry_type") not in VENUE_ENTRY_TYPES:
                    continue
                if PREPRINT_PATTERN.search(f"{venue} {doi}"):
                    continue
                entry["doi"] = doi
                entry.pop("url", None)
                by_venue.setdefault(venue, []).append(entry)
        except Exception as e:  # one unreadable file must not stop the run
            _log(f"skip {path}: {e}")

    # The most frequent venue strings first; ties by name, so the selection
    # is deterministic. One DOI per venue string, chosen with a fixed seed.
    rng = random.Random(args.seed)
    ranked = sorted(by_venue.items(), key=lambda item: (-len(item[1]), item[0]))
    rows = []
    for venue, entries in ranked[: args.limit]:
        entry = rng.choice(sorted(entries, key=lambda e: e["doi"]))
        rows.append({**entry, "venue": venue, "occurrences": len(entries)})

    _write_jsonl(Path(args.output), rows)
    _log(f"{len(rows)} venue strings from {len(paths)} files -> {args.output}")


# ------------------------------------------------------------------- reference


# The answer for each DOI: its work record, plus every ISSN under which the
# same publisher published works with the same container title as their
# most frequent title. Journals change their ISSN ("Physical Review B" has
# seven), and lists carry the current one while old DOIs keep the old one.
REFERENCE_SQL = """
SELECT w.doi, w.type, w.publisher, w.container_title[1] AS container_title,
       ARRAY(SELECT DISTINCT unnest(coalesce(w.issn, '{}')
                                    || coalesce(w.issn_print, '{}')
                                    || coalesce(w.issn_electronic, '{}'))
             ORDER BY 1) AS issn,
       ARRAY(SELECT DISTINCT unnest(coalesce(w.isbn, '{}')) ORDER BY 1) AS isbn,
       w.event_name, w.event_acronym,
       ARRAY(SELECT DISTINCT t.issn
             FROM crossref_title_variant t
             JOIN crossref_journal_issn i ON i.issn = t.issn
             JOIN crossref_journal j ON j.id = i.journal_id
             WHERE t.title_type = 'container'
               AND lower(t.title) = lower(w.container_title[1])
               AND j.publisher = w.publisher
               AND t.works_count = (
                   SELECT max(t2.works_count) FROM crossref_title_variant t2
                   WHERE t2.issn = t.issn AND t2.title_type = 'container')
             ORDER BY 1) AS title_issns
FROM crossref_work w
WHERE w.doi = ANY(%s)
"""
REFERENCE_BATCH = 10_000
# Connection to the local Crossref database (the variables of the
# Crossref adapter, docs/crossref-local-platform-spec.md); unset ones fall
# back to libpq's defaults (PGHOST, ~/.pgpass, ...).
CROSSREF_DB_ENV = {
    "host": "CROSSREF_PGHOST",
    "port": "CROSSREF_PGPORT",
    "dbname": "CROSSREF_PGDATABASE",
    "user": "CROSSREF_PGUSER",
    "password": "CROSSREF_PGPASSWORD",
}


def _crossref_answers(dois: list[str]) -> tuple[dict[str, dict[str, Any]], str]:
    """The answers of the local Crossref database, and its snapshot."""
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg.rows import dict_row

    params = {k: os.environ[v] for k, v in CROSSREF_DB_ENV.items() if v in os.environ}
    answers: dict[str, dict[str, Any]] = {}
    conninfo = make_conninfo(**params)
    with psycopg.connect(conninfo) as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT release_name, snapshot_date FROM crossref_snapshot")
        snapshot = ", ".join(f"{r['release_name']} ({r['snapshot_date']})" for r in cur)
        for begin in range(0, len(dois), REFERENCE_BATCH):
            cur.execute(REFERENCE_SQL, (dois[begin : begin + REFERENCE_BATCH],))
            for row in cur:
                doi = row.pop("doi")
                title = row["container_title"]
                row["container_title"] = " ".join(title.split()) if title else None
                answers[doi] = row
            _log(f"  {min(begin + REFERENCE_BATCH, len(dois))}/{len(dois)}")
    return answers, snapshot


def cmd_reference(args: argparse.Namespace) -> None:
    """Look up the Crossref answer for every DOI of the test set."""
    dois = list(dict.fromkeys(row["doi"] for row in _read_jsonl(Path(args.testset))))
    answers, snapshot = _crossref_answers(sorted({doi.lower() for doi in dois}))
    rows = [{"doi": doi, "crossref": answers.get(doi.lower())} for doi in dois]
    _write_jsonl(Path(args.output), rows)
    found = sum(row["crossref"] is not None for row in rows)
    _log(f"{found} of {len(rows)} DOIs found in {snapshot} -> {args.output}")


# --------------------------------------------------------------------- measure


def _matched_venue(data: dict[str, Any]) -> tuple[str | None, list[str]]:
    """Return name and ISSNs of the venue a backend matched.

    Cached list backends report their cache row as ``source_data``; others
    (e.g. doaj) report prefixed fields such as ``doaj_title``/``doaj_issn``.
    """
    row = data.get("source_data") or {}
    if row:
        name = row.get("display_name") or row.get("journal_name")
        issns = {row.get("issn"), row.get("eissn")}
    else:
        name = next((v for k, v in data.items() if k.endswith("_title")), None)
        issns = {v for k, v in data.items() if k.endswith(("_issn", "_eissn"))}
    return (str(name) if name else None), sorted(str(i) for i in issns if i)


async def _assess(venue: str, venue_type: str | None) -> dict[str, Any]:
    from aletheia_probe.dispatcher import query_dispatcher
    from aletheia_probe.models import VenueType
    from aletheia_probe.normalizer import input_normalizer

    query = input_normalizer.normalize(venue)
    if venue_type:
        query.venue_type = VenueType(venue_type)
    result = await query_dispatcher.assess_journal(query)

    matches = []
    for backend in result.backend_results:
        name = backend.backend_name
        if backend.status.value != "found" or name in NON_VENUE_BACKENDS:
            continue
        if name.endswith(HEURISTIC_BACKEND_SUFFIX):
            continue
        name_found, issns = _matched_venue(backend.data)
        matches.append(
            {
                "backend": name,
                "assessment": str(
                    getattr(backend.assessment, "value", backend.assessment)
                ),
                "name": name_found,
                "issn": issns,
            }
        )
    return {
        "verdict": str(getattr(result.assessment, "value", result.assessment)),
        "acronym_expanded_from": getattr(result, "acronym_expanded_from", None),
        "matches": matches,
    }


def _judge(answer: dict[str, Any] | None, assessed: dict[str, Any]) -> str:
    """Classify one result against the Crossref answer.

    correct / wrong:  decided by ISSN (journals): the DOI's ISSNs and the
        other ISSNs of its journal title (``title_issns``).
    plausible / doubtful: names only (proceedings rarely have an ISSN);
        decided by word overlap with the proceedings title or event name.
    not_found: no curated list matched the venue name.
    no_reference: Crossref does not know the DOI.
    """
    if answer is None:
        return "no_reference"
    matches = assessed["matches"]
    if not matches:
        return "not_found"

    reference_issns = set(answer.get("issn") or [])
    match_issns = {issn for match in matches for issn in match["issn"]}
    if reference_issns and match_issns:
        title_issns = set(answer.get("title_issns") or [])
        return "correct" if (reference_issns | title_issns) & match_issns else "wrong"

    references = [answer.get("container_title"), answer.get("event_name")]
    best = max(
        (_similarity(match["name"], ref) for match in matches for ref in references),
        default=0.0,
    )
    if best >= 0.5:
        return "plausible"
    # A match by acronym (e.g. DBLP's "IJCNN (1)") against the acronym of
    # the event ("IJCNN", "CCS '23") or one in parentheses in its name.
    acronyms = _acronyms(
        " ".join(r for r in [*references, answer.get("event_acronym")] if r)
    )
    for match in matches:
        words = re.findall(r"[A-Za-z][A-Za-z0-9-]*", match["name"] or "")
        if len(words) == 1 and words[0].upper() in acronyms:
            return "plausible"
    return "doubtful"


def _acronyms(text: str) -> set[str]:
    """Upper-case words of an event name: "CCS '23", "(IJCNN)", "TPS-ISA"."""
    return {w.upper() for w in re.findall(r"\b[A-Z][A-Z0-9-]{1,}[A-Z0-9]\b", text)}


def cmd_measure(args: argparse.Namespace) -> None:
    """Assess each venue name (name only) and judge it against Crossref."""
    answers = {row["doi"]: row["crossref"] for row in _read_jsonl(Path(args.reference))}
    testset = list(_read_jsonl(Path(args.testset)))

    if not args.with_api:
        _use_cached_backends_only()

    rows = []
    for index, entry in enumerate(testset, start=1):
        if entry["doi"] not in answers:
            continue
        assessed = asyncio.run(_assess(entry["venue"], entry.get("venue_type")))
        answer = answers[entry["doi"]]
        rows.append(
            {
                "venue": entry["venue"],
                "doi": entry["doi"],
                "occurrences": entry.get("occurrences", 1),
                "reference": answer,
                **assessed,
                "judgement": _judge(answer, assessed),
            }
        )
        if index % 25 == 0:
            _log(f"  {index}/{len(testset)}")

    _write_jsonl(Path(args.output), rows)
    _print_summary(rows)


def _use_cached_backends_only() -> None:
    """Skip every live API query: faster, and repeatable.

    Disables the API backends and the dispatcher's ISSN lookup by name in
    OpenAlex, whose answers would also be written to the cache and change
    later runs. The `doaj` backend queries the synced DOAJ data instead of
    the DOAJ API (`DOAJ_MODE=local`).
    """
    os.environ["DOAJ_MODE"] = "local"
    from aletheia_probe.backends.base import ApiBackendWithCache
    from aletheia_probe.dispatcher import query_dispatcher

    original = query_dispatcher._get_enabled_backends

    def cached_only() -> list[Any]:
        return [b for b in original() if not isinstance(b, ApiBackendWithCache)]

    async def no_openalex(_query: Any) -> None:
        return None

    query_dispatcher._get_enabled_backends = cached_only  # type: ignore[method-assign]
    query_dispatcher._resolve_identifiers_from_openalex = no_openalex  # type: ignore[method-assign,assignment]


def _print_summary(rows: list[dict[str, Any]]) -> None:
    counts = Counter(row["judgement"] for row in rows)
    weighted: Counter[str] = Counter()
    for row in rows:
        weighted[row["judgement"]] += row["occurrences"]
    total, total_weighted = sum(counts.values()), sum(weighted.values())
    print(f"{'judgement':<14}{'venue strings':>15}{'citations':>12}")
    for judgement in (
        "correct", "plausible", "doubtful", "wrong", "not_found", "no_reference"
    ):  # fmt: skip
        print(
            f"{judgement:<14}{counts[judgement]:>8} {100 * counts[judgement] / max(total, 1):5.1f}%"
            f"{weighted[judgement]:>7} {100 * weighted[judgement] / max(total_weighted, 1):5.1f}%"
        )


# --------------------------------------------------------------------- compare


def cmd_compare(args: argparse.Namespace) -> None:
    """Show which venue strings changed their judgement between two runs."""
    before = {row["venue"]: row for row in _read_jsonl(Path(args.before))}
    after = {row["venue"]: row for row in _read_jsonl(Path(args.after))}
    transitions: Counter[tuple[str, str]] = Counter()
    for venue in sorted(before.keys() & after.keys()):
        old, new = before[venue]["judgement"], after[venue]["judgement"]
        if old != new:
            transitions[(old, new)] += 1
            if args.verbose:
                print(f"{old:>12} -> {new:<12} {venue}")
    for (old, new), count in transitions.most_common():
        print(f"{count:6}  {old} -> {new}")
    print("after:")
    _print_summary(list(after.values()))


# ------------------------------------------------------------------------ main


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    select = sub.add_parser("select", help=cmd_select.__doc__)
    select.add_argument("inputs", nargs="+", help=".bib/.jsonl files or directories")
    select.add_argument("-o", "--output", default="venue-testset.jsonl")
    select.add_argument("--limit", type=int, default=1000, help="venue strings")
    select.add_argument("--seed", type=int, default=2026)
    select.set_defaults(func=cmd_select)

    reference = sub.add_parser("reference", help=cmd_reference.__doc__)
    reference.add_argument("testset")
    reference.add_argument("-o", "--output", default="venue-reference.jsonl")
    reference.set_defaults(func=cmd_reference)

    measure = sub.add_parser("measure", help=cmd_measure.__doc__)
    measure.add_argument("testset")
    measure.add_argument("--reference", default="venue-reference.jsonl")
    measure.add_argument("-o", "--output", default="venue-results.jsonl")
    measure.add_argument(
        "--with-api", action="store_true", help="also query the live API backends"
    )
    measure.set_defaults(func=cmd_measure)

    compare = sub.add_parser("compare", help=cmd_compare.__doc__)
    compare.add_argument("before")
    compare.add_argument("after")
    compare.add_argument("-v", "--verbose", action="store_true")
    compare.set_defaults(func=cmd_compare)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
