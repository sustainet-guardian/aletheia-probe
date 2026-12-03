# SPDX-License-Identifier: MIT
"""BibTeX parsing utilities for journal assessment."""

import re
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path

from pybtex import errors as pybtex_errors  # type: ignore
from pybtex.database import (  # type: ignore
    BibliographyData,
    Entry,
    InvalidNameString,
    Person,
    parse_file,
    report_error,
    scan_bibtex_string,
    split_tex_string,
)
from pybtex.scanner import PybtexError, PybtexSyntaxError  # type: ignore

from .acronym_resolution import AcronymResolver
from .logging_config import get_detail_logger, get_status_logger
from .models import BibtexEntry, VenueType


# ---------------------------------------------------------------------------
# Monkey-patch for pybtex bug: Person._parse_string contains a nested
# function `find_pos` that returns `i + 1` after a for-loop.  When the
# input list is empty the loop variable `i` is never assigned, causing an
# UnboundLocalError on Python 3.12+.  The correct return value when no
# predicate match is found is len(lst).
#
# Upstream report: https://codeberg.org/pybtex/pybtex/issues/25
# Fixed in pybtex: not yet released as of 0.25.1
# ---------------------------------------------------------------------------
def _patched_parse_string(self: Person, name: str) -> None:
    """Replacement for Person._parse_string with find_pos bug fixed."""

    def process_first_middle(parts: list[str]) -> None:
        try:
            self.first_names.append(parts[0])
            self.middle_names.extend(parts[1:])
        except IndexError:
            pass

    def process_von_last(parts: list[str]) -> None:
        von_last = parts[:-1]
        definitely_not_von = parts[-1:]
        if von_last:
            von, last = rsplit_at(von_last, is_von_name)
            self.prelast_names.extend(von)
            self.last_names.extend(last)
        self.last_names.extend(definitely_not_von)

    def find_pos(lst: list[str], pred: object) -> int:
        # Fixed: original returns `i + 1` but `i` is unbound when lst is
        # empty.  Return len(lst) to indicate "no match found".
        for i, item in enumerate(lst):
            if pred(item):  # type: ignore[operator]
                return i
        return len(lst)

    def split_at(lst: list[str], pred: object) -> tuple[list[str], list[str]]:
        pos = find_pos(lst, pred)
        return lst[:pos], lst[pos:]

    def rsplit_at(lst: list[str], pred: object) -> tuple[list[str], list[str]]:
        rpos = find_pos(list(reversed(lst)), pred)
        pos = len(lst) - rpos
        return lst[:pos], lst[pos:]

    def is_von_name(string: str) -> bool:
        if string[0].isupper():
            return False
        if string[0].islower():
            return True
        for char, brace_level in scan_bibtex_string(string):
            if brace_level == 0 and char.isalpha():
                return bool(char.islower())
            if brace_level == 1 and char.startswith("\\"):
                return _special_char_islower(char)
        return False

    def _special_char_islower(special_char: str) -> bool:
        control_sequence = True
        for char in special_char[1:]:
            if control_sequence:
                if not char.isalpha():
                    control_sequence = False
            else:
                if char.isalpha():
                    return char.islower()
        return False

    parts = split_tex_string(name, ",")
    if len(parts) > 3:
        report_error(InvalidNameString(name))
        last_parts = parts[2:]
        parts = parts[:2] + [" ".join(last_parts)]

    if len(parts) == 3:
        process_von_last(split_tex_string(parts[0]))
        self.lineage_names.extend(split_tex_string(parts[1]))
        process_first_middle(split_tex_string(parts[2]))
    elif len(parts) == 2:
        process_von_last(split_tex_string(parts[0]))
        process_first_middle(split_tex_string(parts[1]))
    elif len(parts) == 1:
        parts = split_tex_string(name)
        first_middle, von_last = split_at(parts, is_von_name)
        if not von_last and first_middle:
            last = first_middle.pop()
            von_last.append(last)
        process_first_middle(first_middle)
        process_von_last(von_last)
    else:
        raise ValueError(name)


Person._parse_string = _patched_parse_string


detail_logger = get_detail_logger()
status_logger = get_status_logger()


# Comprehensive patterns for arXiv (all variants from real-world data)
ARXIV_PREPRINT_PATTERNS: list[str] = [
    # Standard arXiv patterns
    r"arxiv\s*preprint\s*(?:arxiv\s*:)?\s*\d{4}\.\d{5}(?:v\d+)?",  # arXiv preprint arXiv:XXXX.XXXXX
    r"arxiv\s*preprint\s*:?\s*\d{4}\.\d{5}(?:v\d+)?",  # ArXivPreprint:2510.09378
    r"arxiv\s*e-?prints?",  # ArXiv e-prints, ArXive-prints
    r"arxiv:\d{4}\.\d{5}(?:v\d+)?",  # bare arXiv identifier
    r"arxiv:\w+\.\w+(?:v\d+)?",  # arXiv:cs.AI/9901001 (old style)
    r"eprint:\s*arxiv",  # for entries where eprint field is "eprint = {arXiv}"
    # ArXiv with classifications and institutional info
    r"arxiv\s*\[[^\]]+\]",  # arXiv with subject classification (e.g., "arXiv [cs.LG]")
    r"arxiv\s*\([^)]*\)",  # arXiv with parenthetical info (e.g., "arXiv (Cornell University)")
    # Common variants found in real bibliographies
    r"\barxive?\s*preprints?\b",  # ArXivpreprint, ArXivepreprint
    r"\barxive?\b",  # Just "ArXiv" or "ArXive" as word boundary
    r"^arxive?$",  # Just "ArXiv" or "ArXive" as whole field
    r"^arxive?\s*preprints?",  # ArXiv preprint at start
    r"arxive?\s*preprints?\s*$",  # ArXiv preprint at end
]

# Patterns for other legitimate preprint repositories
OTHER_PREPRINT_PATTERNS: list[str] = [
    # bioRxiv - biology preprints
    r"biorxiv",
    r"bio\s*rxiv",
    r"www\.biorxiv\.org",
    r"doi\.org/10\.1101/",
    # SSRN - social sciences preprints
    r"ssrn\s*electronic\s*journal",
    r"social\s*science\s*research\s*network",
    r"ssrn\.com",
    r"\bssrn\b",
    # medRxiv - medical preprints
    r"medrxiv",
    r"med\s*rxiv",
    r"www\.medrxiv\.org",
    # Zenodo - multidisciplinary repository
    r"\bzenodo\b",
    r"zenodo\.org",
    r"doi\.org/10\.5281/zenodo",
    # Other legitimate preprint repositories
    r"psyarxiv",  # Psychology preprints
    r"socarxiv",  # Social sciences preprints
    r"eartharxiv",  # Earth sciences preprints
    r"engrxiv",  # Engineering preprints
    r"techrxiv",  # IEEE preprints
    r"preprints\.org",  # MDPI preprints
    r"research\s*square",  # Research Square preprints
    r"researchsquare\.com",
    r"osf\.io/preprints",  # Open Science Framework preprints
    r"chemrxiv",  # Chemistry preprints
    r"authorea\.com",  # Authorea preprints platform
]

# Pre-compiled single regex combining all preprint patterns for fast matching.
# Using one alternation is far cheaper than iterating and calling re.search per pattern.
_ALL_PREPRINT_RE: re.Pattern[str] = re.compile(
    "|".join(ARXIV_PREPRINT_PATTERNS + OTHER_PREPRINT_PATTERNS),
    re.IGNORECASE,
)

# Pre-compiled venue-type patterns for _detect_venue_type (rebuilt per-call otherwise).
_SYMPOSIUM_RE: re.Pattern[str] = re.compile(
    r"\bsymposium\b"
    r"|\bsymposia\b"
    r"|\d+(?:st|nd|rd|th)\s+.*\s+symposium\b"
    r"|symposium\s+on\b"
    r"|international\s+symposium\b"
    r"|annual\s+symposium\b",
    re.IGNORECASE,
)
_WORKSHOP_RE: re.Pattern[str] = re.compile(
    r"\bworkshop\b"
    r"|\bworkshops\b"
    r"|\d+(?:st|nd|rd|th)\s+.*\s+workshop\b"
    r"|workshop\s+on\b"
    r"|\bws\b"
    r"|international\s+workshop\b",
    re.IGNORECASE,
)
_CONFERENCE_RE: re.Pattern[str] = re.compile(
    r"\bconference\b"
    r"|\bconf\b"
    r"|proceedings\s+of\b"
    r"|international\s+conference\b"
    r"|annual\s+conference\b"
    r"|\bacm\s+.+\s+conference\b"
    r"|\bieee\s+.+\s+conference\b"
    r"|\b(?:sigchi|sigcomm|sigmod|sigkdd|icml|nips|iclr|aaai|ijcai)\b"
    r"|\b(?:cvpr|iccv|eccv|neurips|icassp|interspeech)\b",
    re.IGNORECASE,
)
_JOURNAL_RE: re.Pattern[str] = re.compile(
    r"\bjournal\b"
    r"|\btransactions\b"
    r"|\bletters\b"
    r"|\breview\b"
    r"|\bannals\b"
    r"|\barchives\b"
    r"|\bbulletin\b"
    r"|\bmagazine\b"
    r"|ieee\s+transactions\b"
    r"|acm\s+transactions\b"
    r"|journal\s+of\b"
    r"|international\s+journal\b"
    r"|european\s+journal\b"
    r"|american\s+journal\b",
    re.IGNORECASE,
)


# LaTeX accent commands: accent -> (base char -> accented char)
_LATEX_ACCENTS: dict[str, dict[str, str]] = {
    "^": {  # Circumflex
        "a": "â",
        "e": "ê",
        "i": "î",
        "o": "ô",
        "u": "û",
        "A": "Â",
        "E": "Ê",
        "I": "Î",
        "O": "Ô",
        "U": "Û",
    },
    "'": {  # Acute
        "a": "á",
        "e": "é",
        "i": "í",
        "o": "ó",
        "u": "ú",
        "A": "Á",
        "E": "É",
        "I": "Í",
        "O": "Ó",
        "U": "Ú",
        "c": "ć",
        "n": "ń",
        "s": "ś",
        "z": "ź",
    },
    "`": {  # Grave
        "a": "à",
        "e": "è",
        "i": "ì",
        "o": "ò",
        "u": "ù",
        "A": "À",
        "E": "È",
        "I": "Ì",
        "O": "Ò",
        "U": "Ù",
    },
    "~": {  # Tilde
        "a": "ã",
        "n": "ñ",
        "o": "õ",
        "A": "Ã",
        "N": "Ñ",
        "O": "Õ",
    },
    '"': {  # Umlaut/diaeresis
        "a": "ä",
        "e": "ë",
        "i": "ï",
        "o": "ö",
        "u": "ü",
        "A": "Ä",
        "E": "Ë",
        "I": "Ï",
        "O": "Ö",
        "U": "Ü",
    },
    "c": {  # Cedilla
        "c": "ç",
        "C": "Ç",
    },
}


def _build_latex_accent_substitutions() -> tuple[tuple[re.Pattern[str], str], ...]:
    """Compile the accent patterns once, in the order they are applied."""
    substitutions: list[tuple[re.Pattern[str], str]] = []
    for accent, char_map in _LATEX_ACCENTS.items():
        for base_char, accented_char in char_map.items():
            # Braced and non-braced forms, with one or two backslashes:
            # \^{e}, \^e, \\^{e}, \\^e
            for pattern in (
                rf"\\{re.escape(accent)}{{{base_char}}}",
                rf"\\{re.escape(accent)}{base_char}",
                rf"\\\\{re.escape(accent)}{{{base_char}}}",
                rf"\\\\{re.escape(accent)}{base_char}",
            ):
                substitutions.append((re.compile(pattern), accented_char))
    return tuple(substitutions)


_LATEX_ACCENT_SUBSTITUTIONS = _build_latex_accent_substitutions()


class BibtexParser:
    """Parser for BibTeX files to extract journal information."""

    @staticmethod
    @contextmanager
    def _configure_pybtex(relax_parsing: bool) -> Generator[None, None, None]:
        """Configure pybtex parsing mode and restore original settings after use.

        Args:
            relax_parsing: If True, enable lenient parsing mode

        Yields:
            None
        """
        original_strict_mode = pybtex_errors.strict
        try:
            if relax_parsing:
                detail_logger.debug("Enabling relaxed BibTeX parsing mode")
                pybtex_errors.set_strict_mode(False)
            else:
                detail_logger.debug("Using strict BibTeX parsing mode")
                pybtex_errors.set_strict_mode(True)
            yield
        finally:
            # Restore original strict mode setting
            pybtex_errors.set_strict_mode(original_strict_mode)

    @staticmethod
    def _process_all_entries(
        bib_data: BibliographyData, max_workers: int
    ) -> list[BibtexEntry]:
        """Process all BibTeX entries in parallel and return all with state set.

        Args:
            bib_data: Parsed bibliography data
            max_workers: Maximum number of parallel workers

        Returns:
            List of BibtexEntry objects, one per input entry, with state set to
            one of: assessed, preprint, no_venue, unsupported_type, parse_error
        """
        all_entries: list[BibtexEntry] = []

        # Process all entries in parallel for improved performance
        entries_list = list(bib_data.entries.items())
        detail_logger.debug(
            f"Processing {len(entries_list)} entries with {max_workers} workers"
        )

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # Submit all entry processing tasks
            future_to_entry = {
                executor.submit(
                    BibtexParser._process_single_entry, entry_key, entry
                ): entry_key
                for entry_key, entry in entries_list
            }

            # Collect results as they complete
            for future in as_completed(future_to_entry):
                entry_key = future_to_entry[future]
                try:
                    bibtex_entry = future.result()
                    all_entries.append(bibtex_entry)
                    if bibtex_entry.state == "preprint":
                        detail_logger.debug(f"Preprint entry: {entry_key}")
                except Exception as e:
                    status_logger.warning(f"Error processing entry '{entry_key}': {e}")
                    all_entries.append(
                        BibtexEntry(
                            key=entry_key,
                            entry_type="unknown",
                            state="parse_error",
                            state_reason=str(e),
                        )
                    )

        return all_entries

    @staticmethod
    def _log_parsing_results(
        file_path: Path,
        encoding_description: str,
        all_entries: list[BibtexEntry],
    ) -> None:
        """Log the results of BibTeX parsing.

        Args:
            file_path: Path to the parsed file
            encoding_description: Description of encoding used
            all_entries: All BibtexEntry objects (with state set)
        """
        assessed = sum(1 for e in all_entries if e.state == "assessed")
        preprint_count = sum(1 for e in all_entries if e.state == "preprint")
        skipped_count = sum(
            1 for e in all_entries if e.state not in ("assessed", "preprint")
        )

        detail_logger.debug(
            f"Successfully parsed {assessed} assessed entries from {file_path.name} "
            f"with {encoding_description}"
        )

        if preprint_count > 0:
            detail_logger.debug(
                f"Skipped {preprint_count} preprint(s) from legitimate repositories - not publication venues"
            )

        if skipped_count > 0:
            detail_logger.debug(
                f"Skipped {skipped_count} other entries (unsupported type, no venue, or parse error)"
            )

    @staticmethod
    def _parse_with_encoding_fallback(
        file_path: Path, max_workers: int
    ) -> list[BibtexEntry]:
        """Parse a BibTeX file with encoding fallback strategies.

        Args:
            file_path: Path to the BibTeX file
            max_workers: Maximum number of parallel workers

        Returns:
            List of all BibtexEntry objects (one per input entry, with state set)

        Raises:
            ValueError: If the file has invalid BibTeX syntax or parsing fails
            UnicodeDecodeError: If the file encoding is unsupported
            PermissionError: If the file cannot be read
        """
        # Try different encoding strategies
        # Note: Latin-1 and cp1252 accept all byte values, so they effectively
        # never raise UnicodeDecodeError
        encoding_strategies = [
            ("utf-8", "UTF-8"),
            ("latin-1", "Latin-1"),
            ("cp1252", "Windows-1252"),
        ]

        last_error = None

        for encoding, description in encoding_strategies:
            try:
                detail_logger.debug(
                    f"Attempting to parse {file_path.name} with {description}"
                )

                bib_data = parse_file(str(file_path), encoding=encoding)

                # Process all entries in parallel
                all_entries = BibtexParser._process_all_entries(bib_data, max_workers)

                # Log parsing results
                BibtexParser._log_parsing_results(file_path, description, all_entries)

                return all_entries

            except UnicodeDecodeError as e:
                last_error = e
                detail_logger.debug(
                    f"{description} decoding failed for {file_path.name}: {e}"
                )
                continue

            except PybtexSyntaxError as e:
                # Syntax errors are not encoding-related, so don't try other encodings
                raise ValueError(
                    f"Invalid BibTeX syntax in {file_path.name}: {e}"
                ) from e

            except PermissionError as e:
                raise PermissionError(f"Cannot read {file_path}: {e}") from e

            except PybtexError as e:
                last_error = e
                detail_logger.debug(
                    f"PyBTeX error with {description} for {file_path.name}: {e}"
                )
                continue

        # If we get here, all encoding strategies failed
        if last_error:
            if isinstance(last_error, UnicodeDecodeError):
                raise UnicodeDecodeError(
                    "utf-8",
                    b"",
                    0,
                    1,
                    f"Could not decode {file_path.name} with any supported encoding "
                    f"(tried UTF-8, Latin-1, Windows-1252).",
                ) from last_error
            else:
                raise ValueError(
                    f"Error parsing BibTeX file {file_path.name}: {last_error}"
                ) from last_error
        else:
            raise ValueError(f"Unknown error parsing BibTeX file {file_path.name}")

    @staticmethod
    def _validate_file_path(file_path: Path) -> None:
        """Validate that the file path exists and is a file.

        Args:
            file_path: Path to validate

        Raises:
            FileNotFoundError: If the BibTeX file doesn't exist
            ValueError: If the path is not a file
        """
        if not file_path.exists():
            raise FileNotFoundError(f"BibTeX file not found: {file_path}")

        if not file_path.is_file():
            raise ValueError(f"Path is not a file: {file_path}")

    @staticmethod
    def _apply_identifier_rule(entry: BibtexEntry) -> BibtexEntry:
        """Mark an assessable entry without DOI and ISSN as ``no_identifier``.

        Such an entry is identified only by its venue name, which is not
        reliable enough for a verdict. Only used when ``require_identifier`` is set.
        """
        if entry.state != "assessed" or entry.doi or entry.issn:
            return entry
        return entry.model_copy(
            update={
                "state": "no_identifier",
                "state_reason": "No DOI or ISSN; the venue name alone is not assessed",
            }
        )

    @staticmethod
    def classify_entry(
        entry_key: str, entry: Entry, require_identifier: bool = False
    ) -> BibtexEntry:
        """Classify one pybtex entry the same way as an entry of a BibTeX file.

        Used for input that is not read from a BibTeX file but describes the
        same fields. The returned entry has no ``raw_entry``.

        Args:
            entry_key: The entry key
            entry: The pybtex entry
            require_identifier: Apply the identifier rule (see
                ``parse_bibtex_file_all``)

        Returns:
            BibtexEntry with state set
        """
        try:
            result = BibtexParser._process_single_entry(entry_key, entry)
        except Exception as e:
            result = BibtexEntry(
                key=entry_key,
                entry_type=getattr(entry, "type", "unknown"),
                state="parse_error",
                state_reason=str(e),
            )
        if require_identifier:
            result = BibtexParser._apply_identifier_rule(result)
        return result.model_copy(update={"raw_entry": None})

    @staticmethod
    def parse_bibtex_file_all(
        file_path: Path,
        relax_parsing: bool = False,
        max_workers: int = 12,
        require_identifier: bool = False,
    ) -> list[BibtexEntry]:
        """Parse a BibTeX file and return ALL entries with state set.

        Returns one BibtexEntry per input BibTeX entry. Each entry's ``state``
        field indicates how it was classified:
        - ``assessed``       — venue extracted; ready for backend assessment
        - ``preprint``       — detected as arXiv/bioRxiv/similar preprint
        - ``no_venue``       — supported type but no venue name found
        - ``unsupported_type`` — entry type not supported (e.g. @book)
        - ``no_identifier``  — only with require_identifier: venue found, but no DOI or ISSN
        - ``parse_error``    — unexpected error during field extraction

        Args:
            file_path: Path to the BibTeX file
            relax_parsing: If True, enable lenient parsing mode
            max_workers: Maximum number of parallel workers (default: 12)
            require_identifier: If True, an entry without DOI and ISSN gets
                state ``no_identifier`` and is not assessed by venue name.
                Default False keeps the previous behaviour.

        Returns:
            List of BibtexEntry objects, one per input BibTeX entry

        Raises:
            FileNotFoundError: If the BibTeX file doesn't exist
            ValueError: If the file has invalid BibTeX syntax
            UnicodeDecodeError: If the file encoding is unsupported
            PermissionError: If the file cannot be read
        """
        BibtexParser._validate_file_path(file_path)
        with BibtexParser._configure_pybtex(relax_parsing):
            all_entries = BibtexParser._parse_with_encoding_fallback(
                file_path, max_workers
            )
        if require_identifier:
            all_entries = [BibtexParser._apply_identifier_rule(e) for e in all_entries]
        return all_entries

    @staticmethod
    def parse_bibtex_file(
        file_path: Path,
        relax_parsing: bool = False,
        max_workers: int = 12,
        require_identifier: bool = False,
    ) -> tuple[list[BibtexEntry], int, int]:
        """Parse a BibTeX file and extract assessed journal entries.

        This method tries multiple encoding strategies to maximize the number
        of successfully parsed entries, even in files with mixed encodings.
        All entries are processed in parallel for improved performance.

        Args:
            file_path: Path to the BibTeX file
            relax_parsing: If True, enable lenient parsing mode to handle
                         malformed BibTeX files (e.g., duplicate keys, syntax errors)
            max_workers: Maximum number of parallel workers for entry processing (default: 12)

        Returns:
            A tuple containing:
            - List of assessed BibtexEntry objects (state == "assessed")
            - Number of entries skipped (no_venue, unsupported_type, parse_error)
            - Number of preprint entries detected and skipped

        Raises:
            FileNotFoundError: If the BibTeX file doesn't exist
            ValueError: If the file has invalid BibTeX syntax
            UnicodeDecodeError: If the file encoding is unsupported
            PermissionError: If the file cannot be read
        """
        all_entries = BibtexParser.parse_bibtex_file_all(
            file_path, relax_parsing, max_workers, require_identifier
        )
        assessed = [e for e in all_entries if e.state == "assessed"]
        skipped = sum(1 for e in all_entries if e.state not in ("assessed", "preprint"))
        preprints = sum(1 for e in all_entries if e.state == "preprint")
        return assessed, skipped, preprints

    @staticmethod
    def _process_single_entry(entry_key: str, entry: Entry) -> BibtexEntry:
        """Process a single BibTeX entry and return a BibtexEntry with appropriate state.

        Args:
            entry_key: The BibTeX entry key
            entry: The BibTeX entry object

        Returns:
            BibtexEntry with state set to one of: assessed, preprint, no_venue,
            unsupported_type, parse_error

        Raises:
            Exception: For any processing errors that need to be handled by caller
        """
        # First, check for preprint entries to correctly categorize them
        if BibtexParser._is_preprint_entry(entry):
            return BibtexEntry(
                key=entry_key,
                entry_type=entry.type,
                title=BibtexParser._get_field_safely(entry, "title"),
                state="preprint",
                state_reason="Preprint from arXiv or similar repository",
            )

        return BibtexParser._process_entry_safely(entry_key, entry)

    @staticmethod
    def _process_entry_safely(entry_key: str, entry: Entry) -> BibtexEntry:
        """Process a single BibTeX entry with error handling for individual fields."""
        try:
            _conference_types = {"inproceedings", "conference", "proceedings"}
            _journal_types = {"article", "periodical", "suppperiodical"}
            entry_type_lower = entry.type.lower()
            no_venue_reason: str = "No venue name could be extracted"

            venue: tuple[str, str] | None
            if entry_type_lower in _conference_types:
                venue = BibtexParser._extract_conference_name(entry)
                no_venue_reason = "No booktitle/title field found in conference entry"
            elif entry_type_lower in _journal_types:
                venue = BibtexParser._extract_journal_name(entry)
                no_venue_reason = "No journal/journaltitle field found in journal entry"
            else:
                return BibtexEntry(
                    key=entry_key,
                    entry_type=entry.type,
                    title=BibtexParser._get_field_safely(entry, "title"),
                    state="unsupported_type",
                    state_reason=f"Entry type '{entry.type}' is not supported for venue analysis",
                )

            if not venue:
                detail_logger.debug(
                    f"Entry '{entry_key}' has no venue name: {no_venue_reason}"
                )
                return BibtexEntry(
                    key=entry_key,
                    entry_type=entry.type,
                    title=BibtexParser._get_field_safely(entry, "title"),
                    state="no_venue",
                    state_reason=no_venue_reason,
                )

            venue_name, venue_field = venue
            # Detect venue type
            venue_type = BibtexParser._detect_venue_type(entry, venue_name)

            return BibtexEntry(
                key=entry_key,
                journal_name=venue_name,
                venue_field=venue_field,
                entry_type=entry.type,
                venue_type=venue_type,
                title=BibtexParser._get_field_safely(entry, "title"),
                authors=BibtexParser._extract_authors_safely(entry),
                year=BibtexParser._get_field_safely(entry, "year"),
                doi=BibtexParser._get_field_safely(entry, "doi"),
                isbn=BibtexParser._get_field_safely(entry, "isbn"),
                issn=BibtexParser._get_field_safely(entry, "issn"),
                url=BibtexParser._get_field_safely(entry, "url"),
                publisher=BibtexParser._get_field_safely(entry, "publisher"),
                booktitle=BibtexParser._get_field_safely(entry, "booktitle"),
                series=BibtexParser._get_field_safely(entry, "series"),
                organization=BibtexParser._get_field_safely(entry, "organization"),
                raw_entry=entry,
                state="assessed",
            )
        except (KeyError, AttributeError, ValueError, TypeError) as e:
            detail_logger.debug(f"Error processing entry {entry_key}: {e}")
            return BibtexEntry(
                key=entry_key,
                entry_type=getattr(entry, "type", "unknown"),
                state="parse_error",
                state_reason=str(e),
            )

    @staticmethod
    def _extract_journal_name(entry: Entry) -> tuple[str, str] | None:
        """Extract journal name from a BibTeX entry.

        Only extracts journal names from entry types that represent journal publications.
        Conference papers, books, and other non-journal publications are skipped.

        Args:
            entry: BibTeX entry

        Returns:
            (journal name, field it was taken from) if found, None otherwise
        """
        # Entry types that should have journals (actual journal publications)
        journal_entry_types = {
            "article",  # Journal article
            "periodical",  # Complete issue of a periodical
            "suppperiodical",  # Supplemental material in a periodical
        }

        # Skip non-journal entry types (conferences, books, etc.)
        if entry.type.lower() not in journal_entry_types:
            return None

        # For journal entry types, check appropriate fields ONLY
        # DO NOT extract from publisher, address, organization, note, or institution fields
        journal_fields = ["journal", "journaltitle"]

        for field in journal_fields:
            journal_name = BibtexParser._get_field_safely(entry, field)
            if journal_name:
                return journal_name, field

        return None

    @staticmethod
    def _extract_conference_name(entry: Entry) -> tuple[str, str] | None:
        """Extract conference name from a BibTeX @inproceedings entry.

        Prioritizes series name over full booktitle. The name is returned as
        written; edition-independent matching ("Proceedings of the 2023 X"
        vs "X") is done by the backends via ``normalizer.venue_key``, the
        same way for BibTeX and command line input.

        Args:
            entry: BibTeX entry

        Returns:
            (conference name, field it was taken from) if found, None otherwise
        """
        # Priority 1: Try series field first (most reliable for recurring conferences)
        series = BibtexParser._get_field_safely(entry, "series")
        if series:
            # Remove common artifacts (quotes, extra spaces)
            series = series.strip("'\"").strip()
            if series:
                return series, "series"

        # Priority 2: Try to extract from booktitle
        booktitle = BibtexParser._get_field_safely(entry, "booktitle")
        if booktitle:
            booktitle = re.sub(r"\s+", " ", booktitle).strip()
            if booktitle:
                return booktitle, "booktitle"

        # Priority 3: Fallback to organization
        organization = BibtexParser._get_field_safely(entry, "organization")
        if organization:
            organization = re.sub(r"\s+", " ", organization).strip()
            if organization:
                return organization, "organization"

        return None

    @staticmethod
    def _extract_authors_safely(entry: Entry) -> str | None:
        """Extract author information from a BibTeX entry with error handling.

        Args:
            entry: BibTeX entry

        Returns:
            Formatted author string if found, None otherwise
        """
        try:
            # Check if entry has persons attribute and author data
            # Note: pybtex stores authors in entry.persons, NOT entry.fields
            if hasattr(entry, "persons") and "author" in entry.persons:
                try:
                    # Convert pybtex Person objects to string
                    persons = entry.persons.get("author", [])
                    if persons:
                        authors = []
                        for person in persons:
                            try:
                                # Format: "Last, First" or just the string representation
                                author_str = str(person)
                                authors.append(author_str)
                            except (UnicodeDecodeError, UnicodeEncodeError) as e:
                                detail_logger.debug(
                                    f"Encoding error in author field: {e}"
                                )
                                # Try to get a safe representation
                                author_str = repr(person)
                                authors.append(author_str)
                        return "; ".join(authors)
                except (AttributeError, KeyError, UnicodeError):
                    pass

            # Fallback to raw field value
            return BibtexParser._get_field_safely(entry, "author")
        except (KeyError, AttributeError, ValueError, TypeError) as e:
            detail_logger.debug(f"Error extracting authors: {e}")
            return None

    @staticmethod
    def _get_field_safely(entry: Entry, field_name: str) -> str | None:
        """Get a field value from a BibTeX entry with error handling.

        Args:
            entry: BibTeX entry
            field_name: Name of the field to extract

        Returns:
            Field value if found, None otherwise
        """
        try:
            if field_name in entry.fields:
                value = entry.fields[field_name]
                # Clean up common BibTeX formatting
                if isinstance(value, str):
                    try:
                        # Remove nested curly braces (BibTeX formatting)
                        cleaned = BibtexParser._remove_nested_braces(value)
                        return cleaned if cleaned else None
                    except (UnicodeDecodeError, UnicodeEncodeError) as e:
                        detail_logger.debug(
                            f"Encoding error in field '{field_name}': {e}"
                        )
                        # Try to get a safe representation
                        try:
                            # Attempt to encode/decode safely
                            safe_value = value.encode("utf-8", errors="replace").decode(
                                "utf-8"
                            )
                            cleaned = safe_value.strip("{}").strip()
                            return cleaned if cleaned else None
                        except (UnicodeError, AttributeError, ValueError):
                            # Last resort: return a safe representation
                            return repr(value).strip("'\"")
            return None
        except (KeyError, AttributeError, ValueError, TypeError) as e:
            detail_logger.debug(f"Error getting field '{field_name}': {e}")
            return None

    @staticmethod
    def _strip_latex_formatting_commands(value: str) -> str:
        """Strip LaTeX formatting commands while preserving their content.

        Removes LaTeX commands like \\textcolor{blue}{content} and \\textbf{content}
        while keeping the actual content. Also removes LaTeX math mode content.

        Args:
            value: BibTeX field value that may contain LaTeX formatting commands

        Returns:
            Value with LaTeX formatting commands stripped, content preserved

        Examples:
            "\\textcolor{blue}{IEEE Conference}" -> "IEEE Conference"
            "\\textbf{Important}" -> "Important"
            "\\emph{emphasized text}" -> "emphasized text"
            "8$^{th}$ Workshop" -> "8th Workshop"
            "$\\text{8}^\\text{th}$" -> "8th"
        """
        # First, handle LaTeX math mode ordinals like $\text{8}^\text{th}$ or $8^{th}$
        # Extract the number and ordinal suffix, discard the rest
        # Pattern: $\text{N}^\text{th}$ or $N^{th}$ or similar
        ordinal_pattern = r"\$\\?t?e?x?t?\{?(\d+)\}?\^\\?t?e?x?t?\{?(st|nd|rd|th)\}?\$"
        value = re.sub(ordinal_pattern, r"\1\2", value, flags=re.IGNORECASE)

        # Handle ordinal suffix in math mode without number: 8$^{th}$ -> 8th
        suffix_only_pattern = r"\$\^\\?t?e?x?t?\{?(st|nd|rd|th)\}?\$"
        value = re.sub(suffix_only_pattern, r"\1", value, flags=re.IGNORECASE)

        # Remove any remaining LaTeX math mode content ($...$)
        # This handles cases like $\alpha$ or other math symbols
        value = re.sub(r"\$[^$]*\$", "", value)

        # Handle commands with two arguments: \command{arg1}{arg2} -> arg2
        # This handles \textcolor{blue}{content}, \colorbox{color}{content}, etc.
        # Use non-greedy matching and handle nested braces
        two_arg_pattern = (
            r"\\(?:textcolor|colorbox|fcolorbox|hyperref)\s*\{[^{}]*\}\s*\{([^{}]*)\}"
        )
        while re.search(two_arg_pattern, value):
            value = re.sub(two_arg_pattern, r"\1", value)

        # Handle commands with one argument: \command{arg} -> arg
        # This handles \textbf{}, \textit{}, \emph{}, \underline{}, etc.
        one_arg_commands = [
            "textbf",
            "textit",
            "texttt",
            "textrm",
            "textsf",
            "textsc",
            "emph",
            "underline",
            "sout",
            "uline",
            "uwave",
            "bfseries",
            "itshape",
            "mbox",
            "hbox",
            "vbox",
        ]
        one_arg_pattern = r"\\(?:" + "|".join(one_arg_commands) + r")\s*\{([^{}]*)\}"
        while re.search(one_arg_pattern, value):
            value = re.sub(one_arg_pattern, r"\1", value)

        return value

    @staticmethod
    def _convert_latex_accents(value: str) -> str:
        """Convert LaTeX accent commands to Unicode characters.

        LaTeX uses accent commands like \\^{e}, \\'{a}, etc. These should
        be converted to their Unicode equivalents (ê, á, etc.).

        Args:
            value: Text with potential LaTeX accent commands

        Returns:
            Text with Unicode accent characters

        Examples:
            "intelig\\^{e}ncia" -> "inteligência"
            "caf\\'e" -> "café"
            "na\\"ive" -> "naïve"
        """
        # Every accent command starts with a backslash.
        if "\\" not in value:
            return value
        for pattern, accented_char in _LATEX_ACCENT_SUBSTITUTIONS:
            value = pattern.sub(accented_char, value)
        return value

    @staticmethod
    def _clean_latex_escapes(value: str) -> str:
        """Clean LaTeX escape sequences from BibTeX field values.

        BibTeX files often contain LaTeX escape sequences like \\& or \\'
        that need to be converted to their actual characters for proper
        database matching and display.

        Args:
            value: BibTeX field value that may contain LaTeX escape sequences

        Returns:
            Value with LaTeX escape sequences converted to actual characters

        Examples:
            "Computers \\& Security" -> "Computers & Security"
            "Journal of \\"Research\\"" -> 'Journal of "Research"'
            "Test\\_Case" -> "Test_Case"
        """
        # Map of LaTeX escape sequences to their actual characters
        # Handle both single and double backslash patterns
        escape_mappings = [
            (r"\\\\&", "&"),  # Double backslash (raw string in files)
            (r"\\&", "&"),  # Single backslash
            (r"\\\\'", "'"),
            (r"\\'", "'"),
            (r'\\\\"', '"'),
            (r'\\"', '"'),
            (r"\\\\{", "{"),
            (r"\\{", "{"),
            (r"\\\\}", "}"),
            (r"\\}", "}"),
            (r"\\\\\$", "$"),
            (r"\\\$", "$"),
            (r"\\\\%", "%"),
            (r"\\%", "%"),
            (r"\\\\#", "#"),
            (r"\\#", "#"),
            (r"\\\\_", "_"),
            (r"\\_", "_"),
            # LaTeX space commands
            (r"\\\\ ", " "),  # Double backslash + space (forced space)
            (r"\\ ", " "),  # Single backslash + space (forced space)
        ]

        # Apply all escape sequence replacements
        for pattern, replacement in escape_mappings:
            value = re.sub(pattern, replacement, value)

        # Replace LaTeX non-breaking space (~) with regular space
        value = value.replace("~", " ")

        # Clean up multiple spaces
        value = re.sub(r"\s+", " ", value)

        return value.strip()

    @staticmethod
    def _expand_latex_journal_macros(value: str) -> str:
        """Expand LaTeX journal macros using the acronym cache.

        Many astronomy and physics BibTeX files use LaTeX macros for journal names
        (e.g., \\pasp, \\apj, \\mnras). This method converts them to uppercase
        acronyms and looks them up in the cache to get the full journal name.

        Args:
            value: BibTeX field value that may contain LaTeX journal macros

        Returns:
            Value with LaTeX journal macros expanded when possible

        Examples:
            "\\pasp" -> "PASP" -> (lookup in cache) -> "Publications of..."
            "\\ieee" -> "IEEE" -> (lookup in cache) -> full name or "IEEE"
            "\\unknownmacro" -> "UNKNOWNMACRO" (or removed if not in cache)
        """
        # Find all LaTeX commands (backslash followed by letters)
        latex_command_pattern = r"\\([a-zA-Z]+)"

        def replace_macro(match: re.Match[str]) -> str:
            macro_name = match.group(1)  # Get the name without backslash
            acronym = macro_name.upper()  # Convert to uppercase (e.g., pasp -> PASP)

            # Resolve the acronym with the acronym dataset (for journals)
            venue = AcronymResolver().resolve_acronym(acronym, "journal").venue
            full_name = venue.name if venue else None

            if full_name:
                # Preserve original macro acronym while appending resolved title.
                # Keeps provenance explicit and aligns with tests expecting macro token.
                return f"{acronym} ({full_name})"
            else:
                # If not in cache, just return the uppercase acronym
                # This is better than keeping the backslash
                return acronym

        # Replace all LaTeX commands with their expansions
        value = re.sub(latex_command_pattern, replace_macro, value)

        return value

    @staticmethod
    def _remove_nested_braces(value: str) -> str:
        """Remove nested curly braces and clean LaTeX escapes from BibTeX field values.

        BibTeX often uses nested braces like {{IEEE}} or {{{CLOUD}}} for formatting,
        and LaTeX escape sequences like \\& for special characters.
        This method removes all levels of curly braces and converts escape sequences.

        Args:
            value: BibTeX field value that may contain nested braces and escapes

        Returns:
            Value with all curly braces removed and LaTeX escapes cleaned

        Examples:
            "{{IEEE}} Conference" -> "IEEE Conference"
            "{{{CLOUD}}}" -> "CLOUD"
            "Computers \\& Security" -> "Computers & Security"
            "Normal text" -> "Normal text"
            "\\pasp" -> "PASP" (or full name if in cache)
            "\\textcolor{blue}{IEEE Conference}" -> "IEEE Conference"
            "intelig\\^{e}ncia" -> "inteligência"
        """
        # First, convert LaTeX accents to Unicode (must happen before escape cleaning)
        value = BibtexParser._convert_latex_accents(value)

        # Then, strip LaTeX formatting commands (e.g., \textcolor{blue}{text} -> text)
        # This must happen before brace removal to preserve the structure
        value = BibtexParser._strip_latex_formatting_commands(value)

        # Then, expand LaTeX journal macros (e.g., \pasp -> PASP or full name)
        value = BibtexParser._expand_latex_journal_macros(value)

        # Then, clean LaTeX escape sequences
        value = BibtexParser._clean_latex_escapes(value)

        # Finally, remove nested curly braces iteratively until none remain
        # This handles multiple levels like {{{text}}} -> {{text}} -> {text} -> text
        while re.search(r"\{[^{}]*\}", value):
            value = re.sub(r"\{([^{}]*)\}", r"\1", value)

        return value.strip()

    @staticmethod
    def _get_preprint_check_content(entry: Entry) -> str:
        """Extract and combine relevant fields for preprint pattern matching.

        Args:
            entry: BibTeX entry object.

        Returns:
            Lowercase string combining all relevant fields for pattern matching.
        """
        fields_to_check = [
            BibtexParser._get_field_safely(entry, "journal"),
            BibtexParser._get_field_safely(entry, "booktitle"),
            BibtexParser._get_field_safely(entry, "eprint"),
            BibtexParser._get_field_safely(entry, "url"),
            BibtexParser._get_field_safely(entry, "title"),
            BibtexParser._get_field_safely(entry, "publisher"),
            BibtexParser._get_field_safely(entry, "howpublished"),
        ]
        return " ".join([f.lower() for f in fields_to_check if f is not None])

    @staticmethod
    def _is_arxiv_entry(entry: Entry) -> bool:
        """Check if entry is from arXiv preprint repository.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is from arXiv, False otherwise.
        """
        checked_content = BibtexParser._get_preprint_check_content(entry)
        for pattern in ARXIV_PREPRINT_PATTERNS:
            if re.search(pattern, checked_content, re.IGNORECASE):
                detail_logger.debug(
                    f"Detected arXiv pattern '{pattern}' in entry: {entry.key}"
                )
                return True
        return False

    @staticmethod
    def _is_biorxiv_entry(entry: Entry) -> bool:
        """Check if entry is from bioRxiv preprint repository.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is from bioRxiv, False otherwise.
        """
        biorxiv_patterns = [
            r"biorxiv",
            r"bio\s*rxiv",
            r"www\.biorxiv\.org",
            r"doi\.org/10\.1101/",
        ]
        checked_content = BibtexParser._get_preprint_check_content(entry)
        for pattern in biorxiv_patterns:
            if re.search(pattern, checked_content, re.IGNORECASE):
                detail_logger.debug(
                    f"Detected bioRxiv pattern '{pattern}' in entry: {entry.key}"
                )
                return True
        return False

    @staticmethod
    def _is_ssrn_entry(entry: Entry) -> bool:
        """Check if entry is from SSRN preprint repository.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is from SSRN, False otherwise.
        """
        ssrn_patterns = [
            r"ssrn\s*electronic\s*journal",
            r"social\s*science\s*research\s*network",
            r"ssrn\.com",
            r"\bssrn\b",
        ]
        checked_content = BibtexParser._get_preprint_check_content(entry)
        for pattern in ssrn_patterns:
            if re.search(pattern, checked_content, re.IGNORECASE):
                detail_logger.debug(
                    f"Detected SSRN pattern '{pattern}' in entry: {entry.key}"
                )
                return True
        return False

    @staticmethod
    def _is_medrxiv_entry(entry: Entry) -> bool:
        """Check if entry is from medRxiv preprint repository.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is from medRxiv, False otherwise.
        """
        medrxiv_patterns = [
            r"medrxiv",
            r"med\s*rxiv",
            r"www\.medrxiv\.org",
        ]
        checked_content = BibtexParser._get_preprint_check_content(entry)
        for pattern in medrxiv_patterns:
            if re.search(pattern, checked_content, re.IGNORECASE):
                detail_logger.debug(
                    f"Detected medRxiv pattern '{pattern}' in entry: {entry.key}"
                )
                return True
        return False

    @staticmethod
    def _is_zenodo_entry(entry: Entry) -> bool:
        """Check if entry is from Zenodo preprint repository.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is from Zenodo, False otherwise.
        """
        zenodo_patterns = [
            r"\bzenodo\b",
            r"zenodo\.org",
            r"doi\.org/10\.5281/zenodo",
        ]
        checked_content = BibtexParser._get_preprint_check_content(entry)
        for pattern in zenodo_patterns:
            if re.search(pattern, checked_content, re.IGNORECASE):
                detail_logger.debug(
                    f"Detected Zenodo pattern '{pattern}' in entry: {entry.key}"
                )
                return True
        return False

    @staticmethod
    def _is_other_rxiv_preprint_entry(entry: Entry) -> bool:
        """Check if entry is from other *rxiv preprint repositories.

        Checks for psyarxiv, socarxiv, eartharxiv, engrxiv, techrxiv, chemrxiv.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is from an *rxiv repository, False otherwise.
        """
        rxiv_patterns = [
            r"psyarxiv",
            r"socarxiv",
            r"eartharxiv",
            r"engrxiv",
            r"techrxiv",
            r"chemrxiv",
        ]
        checked_content = BibtexParser._get_preprint_check_content(entry)
        for pattern in rxiv_patterns:
            if re.search(pattern, checked_content, re.IGNORECASE):
                detail_logger.debug(
                    f"Detected *rxiv pattern '{pattern}' in entry: {entry.key}"
                )
                return True
        return False

    @staticmethod
    def _is_other_preprint_repository_entry(entry: Entry) -> bool:
        """Check if entry is from other preprint repositories.

        Checks for preprints.org, Research Square, OSF preprints, and authorea.com.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is from a recognized preprint repository, False otherwise.
        """
        other_patterns = [
            r"preprints\.org",
            r"research\s*square",
            r"researchsquare\.com",
            r"osf\.io/preprints",
            r"authorea\.com",
        ]
        checked_content = BibtexParser._get_preprint_check_content(entry)
        for pattern in other_patterns:
            if re.search(pattern, checked_content, re.IGNORECASE):
                detail_logger.debug(
                    f"Detected preprint repository pattern '{pattern}' in entry: {entry.key}"
                )
                return True
        return False

    @staticmethod
    def _is_preprint_entry(entry: Entry) -> bool:
        """Detects if a BibTeX entry is a preprint from a legitimate repository.

        Checks the 'journal', 'booktitle', 'eprint', 'url', and 'title' fields
        for patterns from legitimate preprint repositories to prevent false positives.

        Args:
            entry: BibTeX entry object.

        Returns:
            True if the entry is identified as a legitimate preprint, False otherwise.
        """
        checked_content = BibtexParser._get_preprint_check_content(entry)
        if _ALL_PREPRINT_RE.search(checked_content):
            detail_logger.debug(f"Detected preprint pattern in entry: {entry.key}")
            return True
        return False

    @staticmethod
    def _detect_venue_type(entry: Entry, venue_name: str) -> VenueType:
        """Detect the type of venue based on BibTeX entry and venue name patterns.

        This method classifies venues into journals, conferences, workshops, symposiums,
        etc., based on naming patterns and BibTeX entry types.

        Args:
            entry: BibTeX entry object
            venue_name: Extracted venue name

        Returns:
            VenueType enum value representing the detected venue type

        Examples:
            "4th Deep Learning and Security Workshop" -> VenueType.WORKSHOP
            "30th USENIX Security Symposium" -> VenueType.SYMPOSIUM
            "IEEE Transactions on Neural Networks" -> VenueType.JOURNAL
            "Proceedings of the IEEE conference on computer vision" -> VenueType.CONFERENCE
        """
        # Convert venue name to lowercase for case-insensitive matching
        venue_name_lower = venue_name.lower()
        entry_type_lower = entry.type.lower()

        # Symposium patterns (check first since they should have highest priority)
        if _SYMPOSIUM_RE.search(venue_name_lower):
            return VenueType.SYMPOSIUM

        # Workshop patterns (check before conference since workshops often contain "conference")
        if _WORKSHOP_RE.search(venue_name_lower):
            return VenueType.WORKSHOP

        # Conference patterns (check after workshop/symposium)
        if entry_type_lower in ["inproceedings", "conference", "proceedings"]:
            if _CONFERENCE_RE.search(venue_name_lower):
                return VenueType.CONFERENCE

            # If it's a conference-type entry but no conference patterns, might be proceedings
            if "proceedings" in venue_name_lower:
                return VenueType.PROCEEDINGS

            return VenueType.CONFERENCE

        # Check for journal entry types
        if entry_type_lower in ["article", "periodical", "suppperiodical"]:
            if _JOURNAL_RE.search(venue_name_lower):
                return VenueType.JOURNAL
            # Default to journal for article-type entries
            return VenueType.JOURNAL

        # Book patterns
        if entry_type_lower in ["book", "inbook", "incollection", "booklet"]:
            return VenueType.BOOK

        # Check for other venue type patterns regardless of entry type
        if _JOURNAL_RE.search(venue_name_lower):
            return VenueType.JOURNAL

        # If no patterns match, return UNKNOWN
        detail_logger.debug(
            f"No venue type pattern matched for '{venue_name}' (entry type: {entry.type})"
        )
        return VenueType.UNKNOWN
