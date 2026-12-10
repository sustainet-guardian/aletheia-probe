# SPDX-License-Identifier: MIT
"""Read a BibTeX file into normalized records.

Fields are taken as they are in the file. Only LaTeX markup that is trivially
removable is cleaned (braces, a few escapes, whitespace). Venue normalization
for matching is not done here; that is the job of the assessment tool.

A file that cannot be parsed raises an error. It is never skipped silently.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from pybtex import errors as pybtex_errors  # type: ignore
from pybtex.database import parse_string  # type: ignore
from pybtex.scanner import PybtexError  # type: ignore

from .bibtex_fields import entry_texts, entry_type, field_values, string_macros
from .identity import identity_basis
from .record import Entry, SourceRecord, sha256_of_bytes


PARSER_VERSION = "0.2.3"

_FIELDS = (
    "journal",
    "booktitle",
    "title",
    "year",
    "doi",
    "issn",
    "url",
    "publisher",
)

_ESCAPES = {"\\&": "&", "\\%": "%", "\\_": "_", "\\$": "$", "\\#": "#"}
# Line break (\\) and control space (\ ) are a space; applied before _ESCAPES.
_SPACES_RE = re.compile(r"\\\\(?:\[[^\]]*\])?|\\ ")
# Text symbols (written {\textbackslash} or \textbackslash{} in BibTeX).
_SYMBOLS_RE = re.compile(
    r"\\(textbackslash|textbar|textquotesingle|textendash|textemdash)"
    r"(?![A-Za-z])(?:\{\})?"
)
_MAX_PASSES = 5
_SYMBOLS = {
    "textbackslash": "\\",
    "textbar": "|",
    "textquotesingle": "'",
    "textendash": "\u2013",
    "textemdash": "\u2014",
}

# Accent commands: symbol accents (\"u) and letter accents (\v{s}, \c c).
_SYMBOL_ACCENTS = {
    '"': "\u0308",
    "'": "\u0301",
    "`": "\u0300",
    "^": "\u0302",
    "~": "\u0303",
    "=": "\u0304",
    ".": "\u0307",
}
_LETTER_ACCENTS = {
    "u": "\u0306",
    "v": "\u030c",
    "H": "\u030b",
    "c": "\u0327",
    "k": "\u0328",
    "r": "\u030a",
    "d": "\u0323",
    "b": "\u0331",
}
_ACCENT_RE = re.compile(
    r"\\(?:(?P<sym>[\"'`^~=.])|(?P<let>[uvHckrdb])(?=[\s{]))"
    r"\s*(?:\{\s*(?P<braced>\\[ij]|\\?[A-Za-z])\s*\}|(?P<bare>\\[ij]|[A-Za-z]))"
)
# Letters without an accent: \ss, \o, \ae and so on.
_SPECIAL_LETTERS = {
    "ss": "ß",
    "o": "ø",
    "O": "Ø",
    "ae": "æ",
    "AE": "Æ",
    "oe": "œ",
    "OE": "Œ",
    "aa": "å",
    "AA": "Å",
    "l": "ł",
    "L": "Ł",
    # Dotless i and j: a name means the plain letter (with an accent they
    # are handled by _ACCENT_RE).
    "i": "i",
    "j": "j",
}
# TeX drops the space after a control word: fr\\aa n is "från".
_SPECIAL_RE = re.compile(
    r"\\(" + "|".join(_SPECIAL_LETTERS) + r")(?![A-Za-z])(?P<space> (?=[A-Za-z]))?"
)
# A control word followed by a brace group, such as \emph{x} or \href{u}{t}.
_COMMAND_RE = re.compile(r"\\([A-Za-z]+)\s*(?=\{)")
# LaTeX commands whose last argument is the printed text.
_TEXT_COMMANDS = frozenset(
    {
        "emph", "textit", "textbf", "textsl", "textsc", "textup", "textmd",
        "textrm", "textsf", "texttt", "textnormal", "text", "underline",
        "uline", "uwave", "sout", "mbox", "hbox", "fbox", "makebox",
        "textsuperscript", "textsubscript", "mathrm", "mathit", "mathbf",
        "mathsf", "mathtt", "mathnormal", "ensuremath", "rm", "it", "bf",
        "sl", "sc", "tt", "em", "sf", "url", "nolinkurl", "href", "hyperref",
        "textcolor", "colorbox", "fcolorbox", "bibinfo", "texorpdfstring",
        "protect", "noopsort", "relax",
    }
)  # fmt: skip
# LaTeX commands whose arguments are not text (a colour, a length).
_NON_TEXT_COMMANDS = frozenset({"color", "hspace", "vspace", "hskip", "vskip"})
# Number of braced arguments of these commands where it is not one.
_ARGUMENT_COUNT = {
    "href": 2,
    "textcolor": 2,
    "colorbox": 2,
    "bibinfo": 2,
    "texorpdfstring": 2,
    "fcolorbox": 3,
}


def _special_letter(match: re.Match[str]) -> str:
    """Replace a special letter command that is part of a word.

    A command that stands alone, such as the whole value \\aa, is left as a
    macro: astronomy bibliographies use \\aa for a journal, not for å.
    """
    if match.group("space"):
        # The dropped space joins the letter to the next word.
        return _SPECIAL_LETTERS[match.group(1)]
    text = match.string
    before = text[: match.start()].rstrip("{")
    after = re.sub(r"^(?:\{\}|\})+", "", text[match.end() :])
    if (before and before[-1].isalpha()) or (after and after[0].isalpha()):
        return _SPECIAL_LETTERS[match.group(1)]
    return match.group(0)


def _accented(match: re.Match[str]) -> str:
    base = match.group("braced") or match.group("bare")
    base = {"\\i": "i", "\\j": "j"}.get(base, base)
    if len(base) != 1:
        return match.group(0)
    accent = (
        _SYMBOL_ACCENTS.get(match.group("sym") or "")
        or _LETTER_ACCENTS[match.group("let")]
    )
    return unicodedata.normalize("NFC", base + accent)


def _brace_group_end(text: str, start: int) -> int | None:
    """Return the index after the brace group that opens at start, or None."""
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return None


def _command_arguments(text: str) -> str:
    """Replace each command with braced arguments by text.

    Removing only the braces would join the command name to its argument
    (\\emph{talk} would become \\emphtalk). A LaTeX text command gives the text
    of its last argument (\\emph{talk}, \\href{url}{text},
    \\bibinfo{journal}{name}); a command whose arguments are not text
    (\\color{red}, \\hspace{1pt}) goes. Any other command is taken for a macro
    of the document: it stays, separated from the text of its arguments
    (\\FOCS{1997} becomes \\FOCS 1997). A command with an empty first argument,
    such as \\apj{}, stays a macro.
    """
    out: list[str] = []
    pos = 0
    for match in _COMMAND_RE.finditer(text):
        if match.start() < pos:
            continue
        name = match.group(1)
        known = name in _TEXT_COMMANDS or name in _NON_TEXT_COMMANDS
        # A known command takes its number of arguments, with spaces allowed
        # between them as in TeX; a macro of the document takes the groups
        # that follow it directly.
        limit = _ARGUMENT_COUNT.get(name, 1) if known else None
        groups: list[str] = []
        end = match.end()
        while end < len(text) and text[end] == "{":
            group_end = _brace_group_end(text, end)
            if group_end is None:
                break
            groups.append(text[end + 1 : group_end - 1])
            end = group_end
            if limit is not None and len(groups) == limit:
                break
            gap = re.match(r"\s*(?=\{)", text[end:]) if known else None
            if gap is not None:
                end += gap.end()
        if not groups or not groups[0].strip():
            continue
        if limit is not None and len(groups) < limit:
            continue
        out.append(text[pos : match.start()])
        if name in _TEXT_COMMANDS:
            out.append(_command_arguments(groups[-1]))
        elif name not in _NON_TEXT_COMMANDS:
            arguments = " ".join(_command_arguments(group) for group in groups)
            out.append(f"\\{name} {arguments}")
        pos = end
    out.append(text[pos:])
    return "".join(out)


def clean_latex(value: str) -> str:
    """Remove LaTeX markup that has a plain-text form, and braces.

    Accent commands (for example \\"u, \\'\\i, \\c{c}) become the accented
    letter. Special letters (\\ss, \\o, \\ae, a dotless \\i) inside a word,
    simple escapes (\\&, \\%), line breaks, control spaces and the symbols
    \\textbackslash, \\textbar, \\textquotesingle, \\textendash, \\textemdash
    are replaced. Commands with
    braced arguments are handled by _command_arguments. Other macros are left
    as they are.

    Args:
        value: The raw field value as written in the file.

    Returns:
        The cleaned value with whitespace collapsed. Cleaning it again
        gives the same value.
    """
    # A value exported with escaped LaTeX ({\textbackslash}{\&}) holds new
    # markup after one pass; repeat until nothing changes, so that cleaning a
    # cleaned value changes nothing.
    text = value
    for _ in range(_MAX_PASSES):
        cleaned = _clean_once(text)
        if cleaned == text:
            break
        text = cleaned
    return text


def _clean_once(value: str) -> str:
    """One pass of clean_latex."""
    text = _ACCENT_RE.sub(_accented, value)
    text = _SPECIAL_RE.sub(_special_letter, text)
    text = _SYMBOLS_RE.sub(lambda m: _SYMBOLS[m.group(1)], text)
    text = _command_arguments(text)
    text = _SPACES_RE.sub(" ", text)
    for escaped, plain in _ESCAPES.items():
        text = text.replace(escaped, plain)
    text = text.replace("~", " ").replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", text).strip()


def _field(entry: Any, name: str) -> str | None:
    raw = entry.fields.get(name)
    if raw is None:
        return None
    cleaned = clean_latex(str(raw))
    return cleaned or None


def _authors(entry: Any) -> str | None:
    persons = entry.persons.get("author")
    if not persons:
        return None
    return " and ".join(str(person) for person in persons) or None


def _entry_from_bibtex(entry: Any, key: str, source_file: str, sha: str) -> Entry:
    fields: dict[str, str | None] = {name: _field(entry, name) for name in _FIELDS}
    fields["authors"] = _authors(entry)
    eprint = _field(entry, "eprint")
    prefix = _field(entry, "archiveprefix")
    arxiv_id = eprint if eprint and prefix and prefix.lower() == "arxiv" else None
    fields["arxiv_id"] = arxiv_id

    origin: dict[str, str] = {
        name: ("structured" if value is not None else "absent")
        for name, value in fields.items()
    }
    return Entry(
        key=key,
        source_kind="bib",
        source_file=source_file,
        source_sha256=sha,
        entry_type=str(entry.type).lower(),
        fields=fields,
        field_origin=origin,
        identity_basis=identity_basis(
            doi=fields.get("doi"),
            issn=fields.get("issn"),
            arxiv_id=arxiv_id,
            venue_name=fields.get("journal") or fields.get("booktitle"),
        ),
    )


def decode_bibtex(data: bytes) -> str:
    """Decode a BibTeX file: UTF-8 first, then Windows-1252, which never fails.

    Many older bibliographies are Windows-1252 (e.g. 0x91 is a typographic quote).
    The fallback is fixed, so the result does not depend on the machine.
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _parse(data: bytes, strict: bool) -> Any:
    original = pybtex_errors.strict
    pybtex_errors.set_strict_mode(strict)
    try:
        return parse_string(decode_bibtex(data), bib_format="bibtex")
    finally:
        pybtex_errors.set_strict_mode(original)


def parse_bib_file(path: Path, *, allow_relaxed: bool = True) -> SourceRecord:
    """Parse one BibTeX file.

    The file is first read strictly. If that fails and `allow_relaxed` is True,
    it is read in pybtex's relaxed mode, and the record is marked
    `parse_mode="relaxed"` with the reason in `parse_note`. Relaxed mode recovers
    from syntax errors silently (pybtex only prints a warning), so entries can be
    merged or lost. The mark makes such files visible in the output.

    Args:
        path: Path of the `.bib` file.
        allow_relaxed: If False, a file that is not strictly valid raises an error.

    Returns:
        A SourceRecord with one Entry per BibTeX entry, in file order.

    Raises:
        OSError: If the file cannot be read.
        pybtex.scanner.PybtexError: If the file cannot be parsed (strictly, or
            relaxed when that is allowed).
    """
    data = path.read_bytes()
    return parse_bibtex_bytes(
        data, path.name, sha256_of_bytes(data), allow_relaxed=allow_relaxed
    )


def parse_bibtex_bytes(
    data: bytes,
    source_file: str,
    sha: str,
    *,
    allow_relaxed: bool = True,
    extraction_method: str = "bib",
) -> SourceRecord:
    """Parse BibTeX data that is already read from a file.

    Used by `parse_bib_file` and by the readers of other formats that are
    converted to BibTeX first (see `amsrefs`). The rules are the same as for
    `parse_bib_file`.

    Args:
        data: The BibTeX text as bytes.
        source_file: File name stored in each entry.
        sha: SHA-256 stored in each entry (of the file the data came from).
        allow_relaxed: See `parse_bib_file`.
        extraction_method: Value stored in the record, e.g. "bib" or "amsrefs".

    Returns:
        A SourceRecord with one Entry per BibTeX entry, in file order.

    Raises:
        pybtex.scanner.PybtexError: If the data cannot be parsed.
    """
    note: str | None = None
    try:
        bib = _parse(data, strict=True)
        mode = "strict"
    except PybtexError as error:
        if not allow_relaxed:
            raise
        note = f"strict parse failed: {type(error).__name__}: {error}"
        bib = _parse(data, strict=False)
        mode = "relaxed"
    record = SourceRecord(
        extraction_method=extraction_method,
        parser_version=PARSER_VERSION,
        parse_mode=mode,
        parse_note=note,
    )
    text = decode_bibtex(data)
    raw_texts = entry_texts(text)
    macros = string_macros(text)
    for key, entry in bib.entries.items():
        built = _entry_from_bibtex(entry, key, source_file, sha)
        raw = raw_texts.get(key)
        if raw is not None:
            # pybtex keeps text before a second "@" in the type; the raw text does not.
            built.entry_type = entry_type(raw) or built.entry_type
            _mark_macro_origins(built, field_values(raw, macros))
        record.entries.append(built)
    return record


def _mark_macro_origins(
    entry: Entry, raw_fields: dict[str, tuple[str | None, str]]
) -> None:
    """Set origin "macro" for a field whose value came through a @string macro."""
    for name, (_, how) in raw_fields.items():
        if how == "macro" and entry.fields.get(name) is not None:
            entry.field_origin[name] = "macro"
