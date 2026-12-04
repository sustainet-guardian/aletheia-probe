# SPDX-License-Identifier: MIT
"""Read BibTeX field values from the raw entry text, with their origin.

pybtex resolves @string macros, but it does not say which values came through a
macro, and it drops a field whose macro is not defined. The functions here read
the raw text of an entry, so the origin of each field is known:

  - "structured": literal text (braces, quotes or a plain number);
  - "macro": a @string macro or a month name (jan, feb, ...) was used;
  - "absent" with value None: the value is empty, or a macro is not defined.

A backslash skips the next character, so an escaped quote (\\") does not end a
quoted value. Parts joined with # are concatenated.
"""

from __future__ import annotations

import re


MONTH_MACROS = {
    "jan": "January",
    "feb": "February",
    "mar": "March",
    "apr": "April",
    "may": "May",
    "jun": "June",
    "jul": "July",
    "aug": "August",
    "sep": "September",
    "oct": "October",
    "nov": "November",
    "dec": "December",
}
_ENTRY_TYPE = re.compile(r"@\s*([A-Za-z]+)\s*[({]\s*([^,\s}]+)\s*,", re.IGNORECASE)
_ENTRY_HEAD = re.compile(r"@\w+\s*[{(]\s*[^,\s}]*\s*,")
_STRING_HEAD = re.compile(r"@\s*string\s*[({]\s*", re.IGNORECASE)
_STRING_NAME = re.compile(r"\s*([A-Za-z_][^\s=,{}()\"#]*)\s*=\s*")
_FIELD_HEAD = re.compile(r"\s*,?\s*([A-Za-z][A-Za-z_\-]*)\s*=\s*")
_WORD = re.compile(r"[A-Za-z0-9_:./+-]+")


def entry_texts(text: str) -> dict[str, str]:
    """Map each BibTeX key to its entry text (from @type to the closing brace).

    The first entry with a key wins.
    """
    out: dict[str, str] = {}
    for match in _ENTRY_TYPE.finditer(text):
        depth = 0
        for index in range(match.start(), len(text)):
            char = text[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    out.setdefault(match.group(2), text[match.start() : index + 1])
                    break
    return out


def entry_type(entry_text: str) -> str | None:
    """Return the entry type of an entry text, in lower case, or None.

    The type is the word after the last "@" before the opening brace, as BibTeX
    reads it. Text before that "@" (for example "@ar@article{...}" or "@@ARTICLE{...}")
    is not part of the type.
    """
    match = _ENTRY_TYPE.search(entry_text)
    return match.group(1).lower() if match else None


def _skip_space(text: str, i: int) -> int:
    """Return the index of the first non-space character at or after i."""
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def _read_part(text: str, i: int) -> tuple[str, str, int] | None:
    """Read one part of a value at i: a {group}, a "quoted" string or a word.

    Returns (kind, body, next index), kind being "lit", "num" or "macro".
    """
    n = len(text)
    if i >= n:
        return None
    if text[i] in '{"':
        opener = text[i]
        depth = 0
        k = i + 1 if opener == '"' else i
        while k < n:
            char = text[k]
            if char == "\\":
                k += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0 and opener == "{":
                    return "lit", text[i + 1 : k], k + 1
            elif char == '"' and depth == 0 and opener == '"':
                return "lit", text[i + 1 : k], k + 1
            k += 1
        return None
    word = _WORD.match(text, i)
    if word is None:
        return None
    body = word.group(0)
    return ("num" if body.isdigit() else "macro"), body, word.end()


def _read_value(
    text: str, i: int, macros: dict[str, str]
) -> tuple[str | None, str, int]:
    """Read a value (parts joined by #) at i. Returns (value, origin, next index)."""
    pieces: list[str] = []
    origin = "structured"
    while True:
        i = _skip_space(text, i)
        part = _read_part(text, i)
        if part is None:
            return None, "absent", i + 1
        kind, body, i = part
        if kind == "macro":
            key = body.lower()
            if key in macros:
                pieces.append(macros[key])
            elif key in MONTH_MACROS:
                pieces.append(MONTH_MACROS[key])
            else:
                return None, "absent", i
            origin = "macro"
        else:
            pieces.append(body)
        i = _skip_space(text, i)
        if i < len(text) and text[i] == "#":
            i += 1
            continue
        return "".join(pieces), origin, i


def string_macros(text: str) -> dict[str, str]:
    """Map each @string macro of a BibTeX file (lower case name) to its value."""
    macros: dict[str, str] = {}
    for head in _STRING_HEAD.finditer(text):
        name = _STRING_NAME.match(text, head.end())
        if name is None:
            continue
        value, _, _ = _read_value(text, name.end(), macros)
        if value is not None:
            macros[name.group(1).lower()] = value
    return macros


def field_values(
    entry_text: str, macros: dict[str, str]
) -> dict[str, tuple[str | None, str]]:
    """Map each field of one entry text to (value, origin); the first occurrence wins.

    Field names are lower case. The value is None, with origin "absent", for an
    empty value or an undefined macro.
    """
    out: dict[str, tuple[str | None, str]] = {}
    head = _ENTRY_HEAD.search(entry_text)
    if head is None:
        return out
    i, n = head.end(), len(entry_text)
    while i < n:
        field = _FIELD_HEAD.match(entry_text, i)
        if field is None:
            i += 1
            continue
        value, origin, i = _read_value(entry_text, field.end(), macros)
        name = field.group(1).lower()
        if value is None or value == "":
            out.setdefault(name, (None, "absent"))
        else:
            out.setdefault(name, (value, origin))
    return out
