# SPDX-License-Identifier: MIT
"""Build the normalized input format (schema version 5) from arXiv source tars.

For every submission (one member of a tar, a gzipped tar of sources or a single
gzipped file) this writes:
  - one line to submissions.jsonl (main file, title, flags, counts, hashes);
  - one line per bibliography entry to entries.jsonl (fields cited and only_nocite,
    fields, raw text).
These two files are the input format of aletheia-probe (docs/input-format.md).
Two more files, which the tool does not read, are written on request:
  - texmeta.jsonl: one line per submission (archive size, length of the text,
    document class, packages, bibliography styles, structure counts, citation
    commands, size and first characters of each bibliography file);
  - citations.jsonl: one line per cited key of a submission (number of commands,
    smallest group, position and section of the first citation).

The citation rules are in aletheia_refparse.citations; the readers are in
aletheia_refparse. Counts are defined in docs/arxiv2json.md. Submissions that are
not TeX (PDF only, unreadable) get a line with counts null.

Outputs in the output directory:
    submissions.jsonl, entries.jsonl, summary.json, and on request texmeta.jsonl
    and citations.jsonl
"""

from __future__ import annotations

import collections
import hashlib
import itertools
import json
import re
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aletheia_refparse.amsrefs import has_biblist_environment, parse_amsrefs_file
from aletheia_refparse.bibitem import (
    PARSER_VERSION,
    has_bibitem_environment,
    parse_bibitem_file,
)
from aletheia_refparse.biblatex import parse_biblatex_file
from aletheia_refparse.bibtex import decode_bibtex, parse_bib_file
from aletheia_refparse.bibtex_fields import entry_texts, field_values, string_macros
from aletheia_refparse.citations import TexAnalysis, analyze, strip_comments
from aletheia_refparse.record import Entry, SourceRecord

from .member import SLIM_SUFFIX, read_member, read_slim
from .texmeta import document_meta, file_head


EXTRACTOR_VERSION = "schema5-0.8.4"
SCHEMA_VERSION = "5"
# Fields read from the BibTeX text and added to every entry (Schema 3).
EXTRA_BIB_FIELDS = (
    "author",
    "archiveprefix",
    "eprint",
    "howpublished",
    "isbn",
    "journaltitle",
    "organization",
    "series",
)
_BBL_ENTRY = re.compile(r"\\entry\{([^}]+)\}")
_BIBLIOGRAPHY_CMD = re.compile(r"\\bibliography\{([^}]*)\}")
_ADDBIBRESOURCE_CMD = re.compile(
    r"\\(?:addbibresource|bibliography)(?:\[[^\]]*\])?\{([^}]*)\}"
)
# Which line of a key counts if a submission has several (see mark_duplicates):
# a .bib file first, because its fields are structured.
KIND_RANK = {
    "bib": 0,
    "bbl_biblatex": 1,
    "bbl_amsrefs": 2,
    "bbl_bibitem": 3,
    "tex_bibitem": 4,
}
_STRING_START = re.compile(r"@\s*string\s*[({]", re.IGNORECASE)


# The files of a submission that the extractor reads.
READ = (".tex", ".bib", ".bbl")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bbl_raw_texts(text: str) -> dict[str, str]:
    """Map each biblatex .bbl key to its \\entry ... \\endentry text."""
    out: dict[str, str] = {}
    for match in _BBL_ENTRY.finditer(text):
        end = text.find("\\endentry", match.end())
        if end != -1:
            out.setdefault(
                match.group(1), text[match.start() : end + len("\\endentry")]
            )
    return out


def _kind(name: str, data: bytes, has_bib: bool = False) -> str | None:
    """Return the kind of a bibliography file, or None if it is not one.

    A `.bbl` that holds BibTeX text is read as BibTeX, unless the submission has a
    `.bib` file: then it is a copy of the `.bib` and its entries would be counted
    twice. Such a file is returned as "bbl_bibtex_copy" and is not read.
    """
    lower = name.lower()
    if lower.endswith(".bib"):
        return "bib"
    if lower.endswith(".bbl"):
        if b"biblatex bbl format" in data[:400]:
            return "bbl_biblatex"
        text = decode_bibtex(data)
        if text.lstrip().startswith("@"):
            return "bbl_bibtex_copy" if has_bib else "bib"
        return "bbl_amsrefs" if has_biblist_environment(text) else "bbl_bibitem"
    # A commented-out environment does not count (the tool strips comments first).
    if lower.endswith(".tex") and has_bibitem_environment(decode_bibtex(data)):
        return "tex_bibitem"
    return None


def _read_bibliography(path: Path, kind: str) -> SourceRecord:
    if kind == "bib":
        return parse_bib_file(path)
    if kind == "bbl_biblatex":
        return parse_biblatex_file(path)
    if kind == "bbl_amsrefs":
        return parse_amsrefs_file(path)
    return parse_bibitem_file(path)


def _raw_texts(kind: str, text: str) -> dict[str, str]:
    """Raw text per key, computed once per file (bibitem entries carry their own)."""
    if kind == "bib":
        return entry_texts(text)
    if kind == "bbl_biblatex":
        return bbl_raw_texts(text)
    return {}


def string_blocks(text: str) -> list[str]:
    """Return the raw text of each @string definition, from "@string" to its closing brace."""
    blocks: list[str] = []
    for match in _STRING_START.finditer(text):
        opener = match.end() - 1
        closer = "}" if text[opener] == "{" else ")"
        depth = 0
        for index in range(opener, len(text)):
            char = text[index]
            if char == text[opener]:
                depth += 1
            elif char == closer:
                depth -= 1
                if depth == 0:
                    blocks.append(text[match.start() : index + 1])
                    break
    return blocks


def bibliography_order(
    main_text: str | None, tex_texts: list[str], bib_names: list[str]
) -> list[str]:
    """Return the bib files named by \\bibliography, in the order BibTeX reads them.

    BibTeX reads the files of one \\bibliography command one after the other, so a
    @string macro is visible only in files that come after its definition. The main
    TeX file is used if it names the bibliography; otherwise all TeX files are searched.
    """
    texts = [main_text] if main_text is not None else tex_texts
    order: list[str] = []
    for text in texts:
        for match in _BIBLIOGRAPHY_CMD.finditer(strip_comments(text)):
            for name in (part.strip() for part in match.group(1).split(",")):
                if not name:
                    continue
                wanted = name if name.lower().endswith(".bib") else f"{name}.bib"
                for bib in bib_names:
                    if (bib == wanted or Path(bib).name == wanted) and bib not in order:
                        order.append(bib)
        if order:
            break
    return order


def resource_order(
    main_text: str | None, tex_texts: list[str], bib_names: list[str]
) -> list[str]:
    """Return the bib files named by \\bibliography or \\addbibresource, in order.

    BibTeX and biber use the first definition of a key, so this order decides which
    line of a key counts (see mark_duplicates). The main TeX file is used if it
    names a bibliography; otherwise all TeX files are searched.
    """
    texts = [main_text] if main_text is not None else tex_texts
    order: list[str] = []
    for text in texts:
        for match in _ADDBIBRESOURCE_CMD.finditer(strip_comments(text)):
            for name in (part.strip() for part in match.group(1).split(",")):
                if not name:
                    continue
                wanted = name if name.lower().endswith(".bib") else f"{name}.bib"
                for bib in bib_names:
                    if (bib == wanted or Path(bib).name == wanted) and bib not in order:
                        order.append(bib)
        if order:
            break
    return order


def mark_duplicates(
    entries: list[dict[str, Any]], kinds: dict[str, str], order: list[str]
) -> int:
    """Set duplicate_of on every line of a key except the one that counts.

    The line that counts is the first by: file kind (KIND_RANK, .bib first), position
    of a .bib file in the bibliography order (files not named come after, by name),
    file name, position in the file. `entries` is in file order. Returns the number
    of lines marked.
    """
    position = {name: i for i, name in enumerate(order)}
    best: dict[str, tuple[tuple[int, int, str, int], str]] = {}
    for index, entry in enumerate(entries):
        name = entry["source_file"]
        rank = (KIND_RANK[kinds[name]], position.get(name, len(order)), name, index)
        current = best.get(entry["key"])
        if current is None or rank < current[0]:
            best[entry["key"]] = (rank, name)
    marked = 0
    for index, entry in enumerate(entries):
        rank, name = best[entry["key"]]
        if rank[3] == index:
            entry["duplicate_of"] = None
        else:
            entry["duplicate_of"] = name
            marked += 1
    return marked


def macro_prelude(name: str, order: list[str], bib_texts: dict[str, str]) -> str:
    """Return the @string definitions of the files read before `name` (empty if none)."""
    if name not in order:
        return ""
    blocks: list[str] = []
    for earlier in order[: order.index(name)]:
        blocks.extend(string_blocks(bib_texts[earlier]))
    return "\n".join(blocks) + "\n" if blocks else ""


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 6) if den else None


def process_submission(
    arxiv_id: str, archive: str, record: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """Return the submission line, its entry lines, its texmeta line and its citation lines.

    record is a submission as read by member.read_member or member.read_slim.
    """
    sub: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "arxiv_id": arxiv_id,
        "source_archive": archive,
        "source_member": record["member"],
        "source_member_sha256": record["member_sha256"],
        "extractor_version": EXTRACTOR_VERSION,
        "error": None,
    }
    meta: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "arxiv_id": arxiv_id,
        "extractor_version": EXTRACTOR_VERSION,
        "member_bytes": record["member_bytes"],
        "archive_files": record["archive_files"],
        "archive_bytes": record["archive_bytes"],
        "document": None,
        "cite_commands": {},
        "bibliography_files": [],
    }
    if record["pdf"]:
        return _not_tex(sub, "pdf_only"), [], meta, []
    if record["error"] is not None:
        sub["error"] = record["error"]
        return _not_tex(sub, "unreadable"), [], meta, []
    files = {n: d for n, d in record["files"].items() if n.lower().endswith(READ)}
    if not files:
        return _not_tex(sub, "no_sources"), [], meta, []

    tex = {
        name: decode_bibtex(data)
        for name, data in files.items()
        if name.lower().endswith(".tex")
    }
    analysis: TexAnalysis = analyze(tex)
    file_hashes = {name: sha256(data) for name, data in files.items()}

    bibs: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    bib_texts = {
        name: decode_bibtex(data)
        for name, data in files.items()
        if name.lower().endswith(".bib")
    }
    order = bibliography_order(
        tex.get(analysis.main_tex) if analysis.main_tex else None,
        list(tex.values()),
        list(bib_texts),
    )
    skipped: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for index, (name, data) in enumerate(sorted(files.items())):
            kind = _kind(name, data, has_bib=bool(bib_texts))
            if kind is None:
                continue
            if kind == "bbl_bibtex_copy":
                skipped.append(name)
                continue
            path = Path(tmp) / f"{index}_{Path(name).name}"
            text = decode_bibtex(data)
            # A bib file reads the @string macros of the files before it (see bibliography_order).
            prelude = macro_prelude(name, order, bib_texts) if kind == "bib" else ""
            if kind in ("bbl_bibitem", "tex_bibitem"):
                path.write_bytes(text.encode("utf-8"))
            elif prelude:
                path.write_bytes((prelude + text).encode("utf-8"))
            else:
                path.write_bytes(data)
            info: dict[str, Any] = {
                "file": name,
                "kind": kind,
                "entries": 0,
                "error": None,
                "macro_only": False,
            }
            try:
                parsed = _read_bibliography(path, kind)
            except Exception as error:  # an unreadable file is counted, not dropped
                info["error"] = f"{type(error).__name__}: {str(error)[:200]}"
                bibs.append(info)
                continue
            info["entries"] = len(parsed.entries)
            if not parsed.entries and kind == "bib":
                info["macro_only"] = bool(
                    re.search(r"@\s*(string|preamble)\b", text, re.IGNORECASE)
                )
            info["parse_mode"] = parsed.parse_mode
            bibs.append(info)
            raw_map = _raw_texts(kind, text)
            macros = string_macros(prelude + text) if kind == "bib" else {}
            for entry in parsed.entries:
                entries.append(
                    _entry_line(arxiv_id, name, entry, raw_map, analysis, macros, kind)
                )

    kinds = {b["file"]: b["kind"] for b in bibs}
    duplicates = mark_duplicates(
        entries,
        kinds,
        resource_order(
            tex.get(analysis.main_tex) if analysis.main_tex else None,
            list(tex.values()),
            list(bib_texts),
        ),
    )
    source_kinds = {b["kind"] for b in bibs if b["error"] is None}
    has_bib = "bib" in source_kinds
    has_bbl = bool(source_kinds - {"bib"})
    sub.update(
        _submission_fields(
            analysis, files, bibs, entries, has_bib, has_bbl, file_hashes
        )
    )
    sub["counts"]["duplicate_entries"] = duplicates
    sub["counts"]["cited_entries"] = sum(
        1 for e in entries if e["cited"] and e["duplicate_of"] is None
    )
    sub["files"] = [
        {
            "file": b["file"],
            "kind": b["kind"],
            "entries": b["entries"],
            "error": b["error"],
        }
        for b in bibs
    ]
    sub["skipped_bbl_bibtex"] = skipped
    tex_bytes = {name: len(data) for name, data in files.items() if name in tex}
    meta["document"] = document_meta(
        tex, tex_bytes, analysis.main_tex, analysis.files_used
    )
    meta["cite_commands"] = dict(sorted(analysis.cite_commands.items()))
    meta["bibliography_files"] = [
        {
            "file": name,
            "kind": kinds.get(name, "bbl_bibtex_copy"),
            "bytes": len(files[name]),
            "head": file_head(decode_bibtex(files[name])),
        }
        for name in sorted(set(kinds) | set(skipped))
    ]
    return (
        sub,
        entries,
        meta,
        citation_lines(arxiv_id, analysis, {e["key"] for e in entries}),
    )


def citation_lines(
    arxiv_id: str, analysis: TexAnalysis, entry_keys: set[str]
) -> list[dict[str, Any]]:
    """One line per cited key: how and where it is cited."""
    return [
        {
            "schema_version": SCHEMA_VERSION,
            "arxiv_id": arxiv_id,
            "key": key,
            "has_entry": key in entry_keys,
            "cite_count": analysis.cite_counts[key],
            "group_min": analysis.cite_group_min[key],
            "first_position": analysis.first_cite_position[key],
            "first_section": analysis.first_cite_section[key],
        }
        for key in sorted(analysis.cited_keys)
    ]


def _entry_line(
    arxiv_id: str,
    source_file: str,
    entry: Entry,
    raw_map: dict[str, str],
    analysis: TexAnalysis,
    macros: dict[str, str],
    kind: str,
) -> dict[str, Any]:
    raw = entry.raw_text or raw_map.get(entry.key)
    cited = entry.key in analysis.cited_keys
    # The BibTeX-only fields are read from BibTeX files only (null for .bbl files).
    raw_fields = field_values(raw, macros) if (kind == "bib" and raw) else {}
    fields = dict(entry.fields)
    origin = dict(entry.field_origin)
    for name in EXTRA_BIB_FIELDS:
        value, how = raw_fields.get(name, (None, "absent"))
        fields[name] = value
        origin[name] = how
    return {
        "schema_version": SCHEMA_VERSION,
        "arxiv_id": arxiv_id,
        "source_file": source_file,
        "key": entry.key,
        "cited": cited,
        "only_nocite": (not cited) and entry.key in analysis.nocite_keys,
        "cite_count": analysis.cite_counts.get(entry.key, 0),
        "duplicate_of": None,  # set by mark_duplicates
        "entry_type": entry.entry_type,
        "fields": fields,
        "field_origin": origin,
        "identity_basis": entry.identity_basis,
        "raw_text": raw,
    }


def _submission_fields(
    analysis: TexAnalysis,
    files: dict[str, bytes],
    bibs: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    has_bib: bool,
    has_bbl: bool,
    file_hashes: dict[str, str],
) -> dict[str, Any]:
    ok = [b for b in bibs if b["error"] is None]
    bibtex_files = {b["file"] for b in ok if b["kind"] == "bib"}
    keys_all = {e["key"] for e in entries}
    bbl_keys = {
        e["key"] for e in entries if e["source_file"].lower().endswith((".bbl", ".tex"))
    }
    extracted = analysis.cited_keys | analysis.nocite_keys
    bbl_matched = len(extracted & bbl_keys)
    bbl_only = bbl_keys - analysis.cited_keys
    bbl_only_nocite = bbl_only & analysis.nocite_keys
    types: collections.Counter[str] = collections.Counter(
        str(e["entry_type"]) for e in entries if e["entry_type"] is not None
    )
    counts: dict[str, Any] = {
        "bibtex_files": sum(1 for b in ok if b["kind"] == "bib" and b["entries"] > 0),
        "bibitem_files": sum(1 for b in ok if b["kind"] != "bib" and b["entries"] > 0),
        "empty_bibtex_files": sum(
            1
            for b in ok
            if b["kind"] == "bib" and b["entries"] == 0 and not b["macro_only"]
        ),
        "empty_bibitem_files": sum(
            1 for b in ok if b["kind"] != "bib" and b["entries"] == 0
        ),
        "macro_only_bibtex_files": sum(
            1 for b in ok if b["kind"] == "bib" and b["macro_only"]
        ),
        "macro_only_bibitem_files": sum(
            1 for b in ok if b["kind"] != "bib" and b["macro_only"]
        ),
        "non_bibtex_files": sum(
            1 for b in bibs if b["error"] is not None and b["kind"] == "bib"
        ),
        "non_bibitem_files": sum(
            1 for b in bibs if b["error"] is not None and b["kind"] != "bib"
        ),
        # Two counters: BibTeX (.bib) and \bibitem (.bbl, and thebibliography in .tex).
        "bibtex_entries_raw": sum(
            1 for e in entries if e["source_file"] in bibtex_files
        ),
        "bibitem_entries_raw": sum(
            1 for e in entries if e["source_file"] not in bibtex_files
        ),
        "bibtex_entries_max_per_file": max(
            (b["entries"] for b in ok if b["kind"] == "bib"), default=0
        ),
        "bibitem_entries_max_per_file": max(
            (b["entries"] for b in ok if b["kind"] != "bib"), default=0
        ),
        "cited_keys": len(analysis.cited_keys),
        "nocite_keys": len(analysis.nocite_keys),
        "keys_missing_entry": len(analysis.cited_keys - keys_all),
        "bbl_keys": len(bbl_keys),
        "bbl_only_keys": len(bbl_only),
        "bbl_only_keys_nocite": len(bbl_only_nocite),
        "bbl_only_keys_other": len(bbl_only - bbl_only_nocite),
        # Precision: extracted keys that the .bbl also has. Recall: .bbl keys the
        # extraction also finds. Both are None without a .bbl (see docs/arxiv2json.md).
        "bbl_precision": _rate(bbl_matched, len(extracted)) if bbl_keys else None,
        "bbl_recall": _rate(bbl_matched, len(bbl_keys)) if bbl_keys else None,
        "entries_with_doi": sum(1 for e in entries if e["fields"].get("doi")),
        "entries_with_issn": sum(1 for e in entries if e["fields"].get("issn")),
        "entry_types": dict(sorted(types.items())),
    }
    source_kind = (
        "both"
        if has_bib and has_bbl
        else "bib"
        if has_bib
        else "bbl"
        if has_bbl
        else "none"
    )
    return {
        "main_tex": analysis.main_tex,
        "main_tex_candidates": analysis.main_tex_candidates,
        "title_raw": analysis.title_raw,
        "title_plain": analysis.title_plain,
        "flags": {
            "nocite_star": analysis.nocite_star,
            "multi_begin_document": len(analysis.main_tex_candidates) > 1,
            "multi_bibtex": counts["bibtex_files"] > 1,
            "multi_bibitem": counts["bibitem_files"] > 1,
        },
        "source_kind": source_kind,
        "member_class": "tex",
        "counts": counts,
        "file_sha256": file_hashes,
        "parser_version": PARSER_VERSION,
        "tex_files_used": analysis.files_used,
    }


def _not_tex(sub: dict[str, Any], member_class: str) -> dict[str, Any]:
    sub.update(
        member_class=member_class,
        main_tex=None,
        main_tex_candidates=[],
        title_raw=None,
        title_plain=None,
        flags={
            "nocite_star": False,
            "multi_begin_document": False,
            "multi_bibtex": False,
            "multi_bibitem": False,
        },
        source_kind="none",
        counts=None,
        file_sha256={},
        parser_version=PARSER_VERSION,
        tex_files_used=[],
        files=[],
        skipped_bbl_bibtex=[],
    )
    return sub


def arxiv_id_of(member_name: str) -> str:
    arxiv_id = member_name[:-3] if member_name.endswith(".gz") else member_name
    return arxiv_id[:-4] if arxiv_id.endswith(".pdf") else arxiv_id


def _write(handle: Any, lines: list[dict[str, Any]]) -> None:
    for line in lines:
        handle.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")


def inputs_of(directory: Path) -> list[tuple[str, str, Callable[[], dict[str, Any]]]]:
    """(arXiv ID, tar name, loader) for every submission in the tars and slim files.

    A tar is read when a submission is processed; a slim file is loaded as a whole.
    """
    found: list[tuple[str, str, Callable[[], dict[str, Any]]]] = []
    for path in sorted(directory.glob("*.tar")):
        archive = tarfile.open(path, mode="r:")  # closed when the process ends
        for member in archive.getmembers():
            if member.isfile():
                name = Path(member.name).name

                def load(
                    a: tarfile.TarFile = archive,
                    m: tarfile.TarInfo = member,
                    n: str = name,
                ) -> dict[str, Any]:
                    handle = a.extractfile(m)
                    assert handle is not None  # noqa: S101 - m is a file
                    return read_member(n, handle.read())

                found.append((arxiv_id_of(name), path.name, load))
    for path in sorted(directory.glob(f"*{SLIM_SUFFIX}")):
        for record in read_slim(path):

            def loaded(r: dict[str, Any] = record) -> dict[str, Any]:
                return r

            found.append((arxiv_id_of(record["member"]), record["archive"], loaded))
    return found


def run(
    tars_dir: Path,
    out_dir: Path,
    limit: int | None = None,
    texmeta: bool = False,
    citations: bool = False,
) -> dict[str, Any]:
    """Extract all tars and slim files of a directory.

    The submissions are processed in the order of their arXiv ID and written at once.
    The files are sorted: submissions and texmeta by arxiv_id, entries by (arxiv_id,
    source_file, key), citations by (arxiv_id, key). merge.merge relies on this.

    Args:
        tars_dir: directory with arXiv source tars and/or slim files
        out_dir: output directory
        limit: stop after this many submissions (testing)
        texmeta: also write texmeta.jsonl
        citations: also write citations.jsonl
    """
    members = inputs_of(tars_dir)
    if limit is not None:
        members = sorted(members, key=lambda m: m[0])[:limit]
    return write_outputs(members, out_dir, texmeta=texmeta, citations=citations)


def write_outputs(
    members: list[tuple[str, str, Callable[[], dict[str, Any]]]],
    out_dir: Path,
    texmeta: bool = False,
    citations: bool = False,
) -> dict[str, Any]:
    """Process submissions and write the output files and summary.json.

    Args:
        members: (ID, archive name, loader) per submission; the loader returns a
            record as made by member.read_member
        out_dir: output directory
        texmeta: also write texmeta.jsonl
        citations: also write citations.jsonl
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    members = sorted(members, key=lambda m: m[0])  # stable: equal IDs keep input order
    counts: collections.Counter[str] = collections.Counter()
    member_class: collections.Counter[str] = collections.Counter()
    names = (
        ("submissions", "entries")
        + (("texmeta",) if texmeta else ())
        + (("citations",) if citations else ())
    )
    handles = {n: (out_dir / f"{n}.jsonl").open("w", encoding="utf-8") for n in names}
    try:
        for arxiv_id, group in itertools.groupby(members, key=lambda m: m[0]):
            subs: list[dict[str, Any]] = []
            entries: list[dict[str, Any]] = []
            metas: list[dict[str, Any]] = []
            citation_list: list[dict[str, Any]] = []
            for _, tar_name, load in group:
                sub, sub_entries, meta, sub_citations = process_submission(
                    arxiv_id, tar_name, load()
                )
                subs.append(sub)
                entries.extend(sub_entries)
                metas.append(meta)
                citation_list.extend(sub_citations)
            entries.sort(key=lambda e: (e["source_file"], e["key"]))
            citation_list.sort(key=lambda c: c["key"])
            _write(handles["submissions"], subs)
            _write(handles["entries"], entries)
            if texmeta:
                _write(handles["texmeta"], metas)
            if citations:
                _write(handles["citations"], citation_list)
            counts.update(
                submissions=len(subs),
                entries=len(entries),
                citations=len(citation_list),
            )
            for sub in subs:
                member_class[sub["member_class"]] += 1
                counts["with_main_tex"] += bool(sub.get("main_tex"))
                counts["without_main_tex"] += sub[
                    "member_class"
                ] == "tex" and not sub.get("main_tex")
                counts["nocite_star"] += bool(
                    (sub.get("flags") or {}).get("nocite_star")
                )
            if subs and counts["submissions"] % 200 == 0:
                sys.stderr.write(
                    f"{time.strftime('%H:%M:%S')} {counts['submissions']} of {len(members)}\n"
                )
                sys.stderr.flush()
    finally:
        for output in handles.values():
            output.close()
    summary = {
        "schema_version": SCHEMA_VERSION,
        "extractor_version": EXTRACTOR_VERSION,
        **{
            key: counts[key]
            for key in (
                "submissions",
                "entries",
                "citations",
                "with_main_tex",
                "without_main_tex",
                "nocite_star",
            )
        },
        "member_class": dict(member_class),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    return summary
