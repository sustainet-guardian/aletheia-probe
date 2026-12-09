# SPDX-License-Identifier: MIT
"""Read one submission of an arXiv source tar, and store it in a slim file.

Standard library only, so that it runs on a bare machine.

A "record" is what the extractor needs of a submission: the name, size and SHA-256
of the member in the tar, the number and size of all its files, and the content of
the text files (KEEP). Figures and other files are left out.

A slim file (<tar name>.slim.jsonl.xz) holds one record per line, in the order of
the tar. File contents are stored as Latin-1 text, which keeps every byte.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import lzma
import tarfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any


# The extractor reads .tex, .bib and .bbl. Style and class files are kept as well:
# authors define commands there, and a later extractor may want to read them.
KEEP = (".tex", ".bib", ".bbl", ".sty", ".cls")
SLIM_SUFFIX = ".slim.jsonl.xz"


def printable(text: str) -> str:
    """Write bytes of a name that are not UTF-8 as %XX; other text is unchanged.

    tarfile returns such bytes as lone surrogates, which cannot be written to a file.
    """
    return "".join(
        f"%{ord(c) - 0xDC00:02X}" if "\udc80" <= c <= "\udcff" else c for c in text
    )


def read_member(name: str, blob: bytes) -> dict[str, Any]:
    """Turn a tar member into a record.

    A member is a PDF, a gzipped tar of sources or a single gzipped file. A single
    gzipped file is stored as "single.tex". archive_files and archive_bytes count
    all files of the member (uncompressed).
    """
    record: dict[str, Any] = {
        "member": name,
        "member_sha256": hashlib.sha256(blob).hexdigest(),
        "member_bytes": len(blob),
        "pdf": blob[:4] == b"%PDF",
        "error": None,
        "archive_files": None,
        "archive_bytes": None,
        "files": {},
    }
    if record["pdf"]:
        return record
    try:
        raw = gzip.decompress(blob)
        files: dict[str, bytes] = {}
        count = size = 0
        if raw[257:262] != b"ustar":
            files, count, size = {"single.tex": raw}, 1, len(raw)
        else:
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
                for info in archive.getmembers():
                    if not info.isfile():
                        continue
                    count += 1
                    size += info.size
                    if info.name.lower().endswith(KEEP):
                        handle = archive.extractfile(info)
                        if handle is not None:
                            files[printable(info.name)] = handle.read()
    except (OSError, tarfile.TarError, EOFError) as error:
        record["error"] = printable(f"{type(error).__name__}: {str(error)[:200]}")
        return record
    record.update(files=files, archive_files=count, archive_bytes=size)
    return record


def tar_members(tar_path: Path) -> Iterator[tuple[str, bytes]]:
    """Name and content of each file in an arXiv source tar, one at a time."""
    with tarfile.open(tar_path, mode="r:") as outer:
        for member in outer:
            if member.isfile():
                handle = outer.extractfile(member)
                if handle is not None:
                    yield Path(member.name).name, handle.read()


def write_slim(path: Path, records: Iterable[dict[str, Any]], archive: str) -> int:
    """Write records to a slim file; return their number."""
    count = 0
    with lzma.open(path, "wt", encoding="utf-8", preset=6) as out:
        for record in records:
            files = {
                name: data.decode("latin-1") for name, data in record["files"].items()
            }
            line = {**record, "archive": archive, "files": files}
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
            count += 1
    return count


def read_slim(path: Path) -> Iterator[dict[str, Any]]:
    # newline="\n": only the line feed ends a record, whatever the file contents are.
    with lzma.open(path, "rt", encoding="utf-8", newline="\n") as handle:
        for line in handle:
            record = json.loads(line)
            record["files"] = {
                name: text.encode("latin-1") for name, text in record["files"].items()
            }
            yield record
