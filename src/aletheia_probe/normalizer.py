# SPDX-License-Identifier: MIT
"""Input normalization and validation for journal names and identifiers."""

import html
import re
import unicodedata
from typing import NamedTuple

from .enums import IssnOrigin
from .logging_config import get_detail_logger
from .models import NormalizedVenueInput, QueryInput, VenueType


# Normalization and Validation constants
MAX_INPUT_LENGTH: int = 1000
ACRONYM_UPPERCASE_THRESHOLD: float = 0.5
MIN_ACRONYM_MAPPING_LENGTH_MULTIPLIER: int = 2
MIN_ACRONYM_LENGTH: int = 2
MAX_ACRONYM_LENGTH: int = 20
MAX_STANDALONE_ACRONYM_LENGTH: int = 10

# Conference name normalization and comparison
MIN_CONFERENCE_NAME_LENGTH_FOR_SUBSTRING_MATCH: int = 10

# Prefix strings for normalization
PREFIX_JOURNAL_OF: str = "Journal of "
JOURNAL_OF_PREFIX_LENGTH: int = len(PREFIX_JOURNAL_OF)
PREFIX_THE: str = "The "
THE_PREFIX_LENGTH: int = len(PREFIX_THE)
PREFIX_PROCEEDINGS_OF: str = "Proceedings of "
PROCEEDINGS_OF_PREFIX_LENGTH: int = len(PREFIX_PROCEEDINGS_OF)

# Text cleaning patterns
NORMALIZER_CLEANUP_PATTERNS: list[tuple[str, str]] = [
    (r"[^\w\s\-&().,:]", " "),  # Replace special characters with space
    (r"\s+", " "),  # Multiple whitespace to single space
    (r"\s*:\s*", ": "),  # Normalize colons
    (r"\s*-\s*", " - "),  # Normalize dashes
    (r"\s*&\s*", " & "),  # Normalize ampersands
]

# Common acronyms that should remain uppercase
COMMON_ACRONYMS: set[str] = {
    "IEEE",
    "ACM",
    "SIGCOMM",
    "SIGCHI",
    "SIGKDD",
    "SIGMOD",
    "SIGPLAN",
    "VLDB",
    "ICML",
    "NIPS",
    "NEURIPS",
    "ICLR",
    "AAAI",
    "IJCAI",
    "CIKM",
    "WWW",
    "KDD",
    "ICDM",
    "SDM",
    "PAKDD",
    "ECML",
    "PKDD",
    "CLOUD",
    "NASA",
    "NIH",
    "NSF",
    "DARPA",
    "NIST",
    "ISO",
    "IEC",
    "ITU",
    "RFC",
    "HTTP",
    "TCP",
    "IP",
    "UDP",
    "DNS",
    "SSL",
    "TLS",
    "AI",
    "ML",
    "NLP",
    "CV",
    "HCI",
    "DB",
    "OS",
    "SE",
    "PL",
    "UK",
    "USA",
    "US",
    "EU",
    "UN",
    "WHO",
    "NATO",
}

# Edge-case abbreviations that cannot be learned automatically
# (because the abbreviated form is not a prefix of the expanded form,
# or they are acronyms rather than prefix abbreviations)
# All other abbreviations are learned dynamically and stored in the database.
COMMON_ABBREVIATIONS: dict[str, str] = {
    "Jrnl": "Journal",  # Not a prefix - can't be learned
    "Intl": "International",  # Not a prefix - can't be learned
    "intl.": "international",  # Not a prefix - can't be learned
    "AI": "Artificial Intelligence",  # Acronym - can't be learned as prefix
}

# Keywords that indicate metadata, not acronyms
ACRONYM_SKIP_KEYWORDS: set[str] = {
    "issn",
    "isbn",
    "doi",
    "online",
    "print",
    "invited",
    "accepted",
    "to appear",
}


class InputNormalizer:
    """Normalizes and validates journal names and identifiers."""

    def __init__(self) -> None:
        self.detail_logger = get_detail_logger()
        # Common journal name cleaning patterns
        self.cleanup_patterns = NORMALIZER_CLEANUP_PATTERNS

        # Common acronyms that should remain uppercase
        self.acronyms = COMMON_ACRONYMS

        # Common abbreviation expansions
        self.abbreviations = COMMON_ABBREVIATIONS

        # ISSN pattern
        self.issn_pattern = re.compile(r"\b(\d{4})-?(\d{3}[\dX])\b")

        # DOI pattern
        self.doi_pattern = re.compile(r"\b10\.\d{4,}[^\s]*\b")

        # Acronym pattern for extraction from parentheses
        self.acronym_pattern = re.compile(
            rf"^[A-Z][A-Za-z0-9'\-]{{{MIN_ACRONYM_LENGTH - 1},{MAX_ACRONYM_LENGTH - 1}}}$"
        )

    def extract_conference_series(self, conference_name: str) -> str | None:
        """Extract conference series name by removing years and ordinals.

        This is a public interface for extracting the base series name from
        conference names that include years or ordinal numbers.

        Args:
            conference_name: Full conference name (may include year/ordinal)

        Returns:
            Conference series name if extractable, None otherwise

        Examples:
            >>> normalizer = InputNormalizer()
            >>> normalizer.extract_conference_series("34th ICML 2024")
            "ICML"
            >>> normalizer.extract_conference_series("2023 IEEE CVPR")
            "IEEE CVPR"
        """
        if not conference_name or not isinstance(conference_name, str):
            return None

        try:
            return self._extract_conference_series(conference_name.strip())
        except (AttributeError, ValueError, TypeError) as e:
            # Gracefully handle type errors and value errors in series extraction
            self.detail_logger.debug(
                f"Failed to extract conference series from '{conference_name}': {e}"
            )
            return None

    def normalize(self, raw_input: str) -> QueryInput:
        """Normalize input and extract identifiers.

        Args:
            raw_input: Raw user input string

        Returns:
            QueryInput with normalized data and extracted identifiers
        """
        if not raw_input or not raw_input.strip():
            raise ValueError("Input cannot be empty")

        if len(raw_input) > MAX_INPUT_LENGTH:
            raise ValueError(f"Input too long (maximum {MAX_INPUT_LENGTH} characters)")

        # Extract identifiers first
        identifiers = self._extract_identifiers(raw_input)

        # Extract conference/journal acronyms from parentheses before cleaning
        extracted_acronyms = self._extract_acronyms(raw_input)

        # Extract acronym mappings from parenthetical references for caller to persist
        # e.g., "International Conference on Machine Learning (ICML)" -> extract ICML mapping
        acronym_mappings = self._extract_acronym_mappings_from_text(
            raw_input, extracted_acronyms
        )

        # Clean and normalize the text
        normalized = self._clean_text(raw_input)

        # NOTE: Abbreviation expansion is disabled here.
        # The learned abbreviation system often selects incorrect expansions due to lack of context
        # (e.g., "proc." → "processing" instead of "proceedings" for academic venues).
        # Abbreviation expansion is now handled by LLM post-processing which can use context
        # to disambiguate correctly. The abbreviation learning infrastructure remains active
        # to collect data that can be used by the LLM pipeline.
        # normalized = self._expand_abbreviations(normalized)

        # Strip trailing parenthetical acronyms BEFORE lowercasing
        # This ensures the normalized name doesn't include the acronym itself
        # e.g., "Conference on Artificial Intelligence (AAAI)" -> "Conference on Artificial Intelligence"
        normalized = self._strip_parenthetical_acronym(normalized)

        # Lowercase after stripping acronyms
        normalized = normalize_case(normalized)

        # Generate aliases
        aliases = self._generate_aliases(normalized)

        # Add extracted acronyms to aliases for better matching
        aliases.extend(extracted_acronyms)

        # Remove duplicates while preserving order
        seen: set[str] = set()
        unique_aliases: list[str] = []
        for alias in aliases:
            if alias not in seen:
                seen.add(alias)
                unique_aliases.append(alias)
        aliases = unique_aliases

        return QueryInput(
            raw_input=raw_input.strip(),
            extracted_acronym_mappings=acronym_mappings,
            normalized_venue=NormalizedVenueInput(
                original_text=raw_input.strip(),
                name=normalized,
                issn=identifiers.get("issn"),
                eissn=identifiers.get("eissn"),
                venue_type=VenueType.UNKNOWN,
                aliases=aliases,
                input_identifiers=identifiers,
                identifier_origins={
                    identifiers[slot]: IssnOrigin.CITATION
                    for slot in ("issn", "eissn")
                    if identifiers.get(slot)
                },
            ),
        )

    def _extract_identifiers(self, text: str) -> dict[str, str]:
        """Extract ISSN, DOI, and other identifiers from text."""
        identifiers = {}

        # Extract ISSN
        issn_matches = self.issn_pattern.findall(text)
        if issn_matches:
            # Take the first ISSN found
            issn = f"{issn_matches[0][0]}-{issn_matches[0][1]}"
            identifiers["issn"] = issn

        # Extract DOI
        doi_matches = self.doi_pattern.findall(text)
        if doi_matches:
            identifiers["doi"] = doi_matches[0]

        return identifiers

    def _is_valid_acronym_format(self, text: str) -> bool:
        """Check if text has a valid acronym format (mostly uppercase).

        Args:
            text: Text to check

        Returns:
            True if valid acronym format
        """
        # Calculate proportion of uppercase letters
        alpha_chars = [c for c in text if c.isalpha()]
        if not alpha_chars:
            return False

        uppercase_ratio = sum(1 for c in alpha_chars if c.isupper()) / len(alpha_chars)

        # Must be at least ACRONYM_UPPERCASE_THRESHOLD to be considered an acronym
        return uppercase_ratio >= ACRONYM_UPPERCASE_THRESHOLD

    def _extract_acronyms(self, text: str) -> list[str]:
        """Extract conference/journal acronyms from parentheses for use as aliases.

        Conference acronyms are typically uppercase letters, possibly with numbers,
        and appear in parentheses (e.g., CVPR, NeurIPS, ICCV, 3DV).

        Examples:
            "IEEE Conference on Computer Vision (CVPR)" -> ["CVPR"]
            "Neural Information Processing Systems (NeurIPS)" -> ["NeurIPS"]
            "Conference (ISSN: 1234-5679)" -> []  # Not an acronym

        Args:
            text: Input text that may contain parenthesized acronyms

        Returns:
            List of extracted acronyms
        """
        acronyms = []

        # Find all content within parentheses
        pattern = r"\(([^)]+)\)"
        matches = re.findall(pattern, text)

        for content in matches:
            content = content.strip()

            # Skip if contains certain keywords that indicate metadata, not acronyms
            if any(keyword in content.lower() for keyword in ACRONYM_SKIP_KEYWORDS):
                continue

            # Check if content looks like a conference/journal acronym:
            # - Primarily uppercase letters (allow some lowercase for mixed cases like NeurIPS)
            # - May contain numbers (e.g., 3DV, CVPR'23)
            # - May contain apostrophes for year indicators (e.g., CVPR'23)
            # - May contain hyphens (e.g., AAAI-23)
            # - Typically short (2-20 characters)
            # - Must start with uppercase letter
            # - No spaces, colons, or special punctuation

            # Pattern: starts with uppercase, contains mostly uppercase letters/numbers,
            # may have apostrophes, hyphens, or few lowercase letters
            if self.acronym_pattern.match(content):
                # Additional check: should have a good proportion of uppercase letters
                # to avoid catching things like "(Online)" or "(Invited)"
                if self._is_valid_acronym_format(content):
                    acronyms.append(content)

        return acronyms

    def _clean_text(self, text: str) -> str:
        """Clean and normalize text using regex patterns."""
        # Decode HTML entities first
        text = html.unescape(text)
        # Remove identifiers from text for name normalization
        text = self.issn_pattern.sub("", text)
        text = self.doi_pattern.sub("", text)

        # Remove content within brackets and parentheses that could interfere with matching
        text = self._remove_bracketed_content(text)

        # Apply cleanup patterns
        for pattern, replacement in self.cleanup_patterns:
            text = re.sub(pattern, replacement, text)

        return text.strip()

    def _remove_bracketed_content(self, text: str) -> str:
        """Remove content within brackets and parentheses that could interfere with journal matching.

        Examples:
            "Journal of Science (ISSN: 1234-5679)" -> "Journal of Science"
            "{{IEEE}} Conference on {{Cloud Computing}} ({{CLOUD}})" -> "IEEE Conference on Cloud Computing"
            "Advances in Neural Information Processing Systems (NeurIPS)" -> "Advances in Neural Information Processing Systems"

        Args:
            text: Input text that may contain bracketed content

        Returns:
            Text with bracketed content removed and whitespace normalized
        """
        # Remove nested curly braces (BibTeX formatting) - handle multiple levels
        # This handles cases like {{IEEE}} -> IEEE
        while re.search(r"\{[^{}]*\}", text):
            text = re.sub(r"\{([^{}]*)\}", r"\1", text)

        # Remove content within square brackets [...]
        # This handles abbreviations and annotations like [2023], [Online]
        text = re.sub(r"\[[^\]]*\]", "", text)

        # Remove content within parentheses (...)
        # This handles journal/conference abbreviations like (NeurIPS), (CLOUD)
        text = re.sub(r"\([^)]*\)", "", text)

        # Clean up multiple spaces left by bracket removal
        text = re.sub(r"\s+", " ", text)

        return text.strip()

    def _generate_aliases(self, normalized_name: str) -> list[str]:
        """Generate common aliases for the journal/conference name."""
        aliases = []

        # Add version without "Journal of" prefix
        if normalized_name.lower().startswith(PREFIX_JOURNAL_OF.lower()):
            aliases.append(normalized_name[JOURNAL_OF_PREFIX_LENGTH:])

        # Add version without "The" prefix
        if normalized_name.lower().startswith(PREFIX_THE.lower()):
            aliases.append(normalized_name[THE_PREFIX_LENGTH:])

        # Add version without "Proceedings of" prefix (for conferences)
        if normalized_name.lower().startswith(PREFIX_PROCEEDINGS_OF.lower()):
            aliases.append(normalized_name[PROCEEDINGS_OF_PREFIX_LENGTH:])

        # Add conference series name (strip year/ordinal patterns)
        series_name = self._extract_conference_series(normalized_name)
        if series_name and series_name != normalized_name:
            aliases.append(series_name)

        # Add version with abbreviated journal words
        abbreviated = self._create_abbreviated_version(normalized_name)
        if abbreviated != normalized_name:
            aliases.append(abbreviated)

        # Remove duplicates and empty strings
        # In order of generation: the aliases are part of the query identity
        # (cache keys) and of the records; the order of a set changes from
        # process to process (#1272).
        aliases = list(
            dict.fromkeys(alias.strip() for alias in aliases if alias.strip())
        )

        return aliases

    def _create_abbreviated_version(self, text: str) -> str:
        """Create abbreviated version by reversing some expansions."""
        # Reverse some common expansions for alias generation
        reverse_abbreviations = {v: k for k, v in self.abbreviations.items()}

        words = text.split()
        abbreviated_words = []

        for word in words:
            if word in reverse_abbreviations:
                abbreviated_words.append(reverse_abbreviations[word])
            else:
                abbreviated_words.append(word)

        return " ".join(abbreviated_words)

    def _strip_parenthetical_acronym(self, text: str) -> str:
        """Remove trailing parenthetical acronyms from venue names.

        When venue names contain acronyms in parentheses (e.g., "Network Traffic
        Measurement and Analysis Conference (TMA)"), the parenthetical part should
        be stripped from the normalized name to avoid confusion and ensure the
        acronym is properly separated from the full name.

        Args:
            text: Venue name that may end with (ACRONYM)

        Returns:
            Text with trailing parenthetical acronym removed

        Examples:
            "conference on artificial intelligence (AAAI)" -> "conference on artificial intelligence"
            "network traffic measurement (TMA)" -> "network traffic measurement"
            "ieee conference (no acronym here)" -> "ieee conference (no acronym here)"
        """
        # Match trailing parenthetical content that looks like an acronym
        # Pattern: one or more uppercase words/abbreviations in parentheses at the end
        pattern = r"\s*\([A-Z][A-Za-z0-9'\-\s]{0,30}\)\s*$"
        return re.sub(pattern, "", text).strip()

    def _extract_conference_series(self, text: str) -> str | None:
        """Extract conference series name by removing years and ordinals.

        Examples:
            "2018 IEEE 11th International Conference on Cloud Computing (CLOUD)" -> "IEEE International Conference on Cloud Computing"
            "Proceedings of Semantic Web Information Management on Semantic Web Information Management" -> "Semantic Web Information Management on Semantic Web Information Management"

        Args:
            text: Conference name text

        Returns:
            Conference series name if extractable, None otherwise
        """
        # Pattern to match year at start or in conference name (e.g., "2018", "2018/19")
        year_pattern = r"\b(19|20)\d{2}(/\d{2})?\b"

        # Pattern to match ordinals (e.g., "11th", "1st", "2nd", "3rd")
        ordinal_pattern = r"\b\d+(st|nd|rd|th)\b"

        # Pattern to match spelled-out ordinals (e.g., "first", "second", "third")
        spelled_ordinal_pattern = (
            r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
            r"eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|"
            r"seventeenth|eighteenth|nineteenth|twentieth|"
            r"twenty-first|twenty-second|twenty-third|twenty-fourth|twenty-fifth|"
            r"twenty-sixth|twenty-seventh|twenty-eighth|twenty-ninth|thirtieth|"
            r"thirty-first|thirty-second|thirty-third|thirty-fourth|thirty-fifth|"
            r"thirty-sixth|thirty-seventh|thirty-eighth|thirty-ninth|fortieth|fiftieth|sixtieth)\b"
        )

        # Pattern to match embedded year markers (French/other languages: "28e", "29e", "1re", "2ème")
        embedded_year_pattern = r"\b\d{1,2}(e|re|ème|è)\b"

        # Pattern to match edition markers
        edition_pattern = r"\b(edition|ed\.)\s+\d{4}\b|\b\d{4}\s+(edition|ed\.)\b"

        # Pattern to match "Proceedings of" prefix
        proceedings_pattern = r"^proceedings\s+of\s+"

        # Remove patterns
        series = text
        series = re.sub(year_pattern, "", series, flags=re.IGNORECASE)
        series = re.sub(ordinal_pattern, "", series, flags=re.IGNORECASE)
        series = re.sub(spelled_ordinal_pattern, "", series, flags=re.IGNORECASE)
        series = re.sub(embedded_year_pattern, "", series, flags=re.IGNORECASE)
        series = re.sub(edition_pattern, "", series, flags=re.IGNORECASE)
        series = re.sub(proceedings_pattern, "", series, flags=re.IGNORECASE)

        # Strip trailing parenthetical acronyms (e.g., "(TMA)", "(AAAI)")
        series = self._strip_parenthetical_acronym(series)

        # Clean up extra whitespace
        series = re.sub(r"\s+", " ", series).strip()

        # Only return if we actually removed something
        if series != text and series:
            return series

        return None

    def _is_standalone_acronym(self, text: str) -> bool:
        """Check if input looks like a standalone acronym.

        Args:
            text: Input text to check

        Returns:
            True if text appears to be an acronym (short, mostly uppercase)
        """
        # Must be reasonably short
        if len(text) < MIN_ACRONYM_LENGTH or len(text) > MAX_STANDALONE_ACRONYM_LENGTH:
            return False

        # Remove common punctuation/symbols for checking
        clean_text = text.replace("&", "").replace("'", "").replace("-", "").strip()

        return self._is_valid_acronym_format(clean_text)

    def _extract_acronym_mappings_from_text(
        self, text: str, extracted_acronyms: list[str]
    ) -> dict[str, str]:
        """Extract acronym mappings when text contains both full name and acronym.

        For example: "International Conference on Machine Learning (ICML)"
        will return: {"ICML": "International Conference on Machine Learning"}

        Args:
            text: Original text that may contain acronyms in parentheses
            extracted_acronyms: List of acronyms extracted from the text

        Returns:
            Dictionary mapping acronyms to their full names
        """
        mappings: dict[str, str] = {}

        if not extracted_acronyms:
            return mappings

        # For each acronym, try to extract the full name before the parentheses
        for acronym in extracted_acronyms:
            # Find the acronym in parentheses
            pattern = rf"\(([^)]*{re.escape(acronym)}[^)]*)\)"
            match = re.search(pattern, text)

            if match:
                # Extract text before the parentheses
                # Get the position of the match
                match_start = match.start()

                # Get text before the acronym
                text_before = text[:match_start].strip()

                if text_before:
                    # Clean up the text (remove extra whitespace, quotes, etc.)
                    full_name = text_before.strip("'\"").strip()

                    # Only include if we have a reasonable full name (longer than the acronym)
                    if (
                        full_name
                        and len(full_name)
                        > len(acronym) * MIN_ACRONYM_MAPPING_LENGTH_MULTIPLIER
                    ):
                        mappings[acronym] = full_name

        return mappings


class VenueKey(NamedTuple):
    """Edition-independent lookup key of a venue name (see `venue_key`)."""

    key: str
    acronym: str | None


_SPELLED_ORDINALS = (
    "first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    "eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|"
    "eighteenth|nineteenth|twentieth|thirtieth|fortieth|fiftieth|sixtieth|"
    "seventieth|eightieth|ninetieth|hundredth"
)
# "CCS '23:", "SIGMOD 2022:", "KDD'24:" - an acronym and optional year before a colon
_KEY_PREFIX_ACRONYM = re.compile(
    r"^\s*([A-Z][A-Za-z0-9&/+\-]*[A-Z0-9])\s*['`’]?\s*\d{0,4}\s*:\s*"
)
# "... (TMA)", "... (RANLP 2019)", "... (ACL`05)"
_KEY_TRAILING_ACRONYM = re.compile(r"\s*\(([A-Z][A-Za-z0-9&/+'`’\- ]{0,30})\)\s*$")
_KEY_BARE_ACRONYM = re.compile(r"^[A-Z][A-Za-z0-9&/+'\-]*$")
_KEY_SUBSTITUTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[‐-―\-_/]"), " "),
    (re.compile(r"\b(19|20)\d{2}\b"), " "),
    (re.compile(r"\b\d+(st|nd|rd|th|e|re|eme)\b"), " "),
    # "Thirty-Eighth": the hyphen is a space by now
    (
        re.compile(
            r"\b((twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\s+)?"
            rf"({_SPELLED_ORDINALS})\b"
        ),
        " ",
    ),
    (re.compile(r"\b(part|vol|volume|no)\.?\s+([ivxlc]+|\d+)\b"), " "),
    (re.compile(r"[^\w\s]"), " "),
    (re.compile(r"^\s*the\s+"), ""),
    (re.compile(r"\s+"), " "),
]
# "proceedings of the ..." after the substitutions above (punctuation is gone)
_KEY_PROCEEDINGS_PREFIX = re.compile(r"^(in )?(proceedings|proc)( of)?( the)? (.+)$")


def _without_proceedings_prefix(key: str) -> str:
    """Drop "Proceedings of (the)" unless only one word would remain.

    "Proceedings of the 2023 ACM Conference on X" names an edition of
    "ACM Conference on X". With one word left, the prefix is part of a title
    ("Proceedings of Science", "Proceedings of the IEEE"): it is kept, in
    one spelling, so that such a title does not get the key of another
    venue ("Science", "IEEE").
    """
    match = _KEY_PROCEEDINGS_PREFIX.match(key)
    if not match:
        return key
    rest = match.group(5)
    if len(rest.split()) >= 2:
        return rest
    return f"proceedings of {rest}"


def _acronym_core(text: str) -> str:
    """Drop a trailing year or edition number from an acronym ("RANLP 2019")."""
    return re.sub(r"[\s'`’\-]*\d+$", "", text).strip()


def venue_key(name: str) -> VenueKey:
    """Return the edition-independent lookup key of a venue name.

    The key is the same for a venue's editions and the usual citation forms:
    it is lowercase and ASCII-folded, drops "Proceedings of (the)" (unless
    only one word would remain), years,
    ordinals, "Part/Volume N", content in brackets and punctuation, and
    separates a leading acronym prefix ("CCS '23:") or a trailing acronym in
    parentheses. That acronym is returned separately and is not part of the
    key. The function is applied to data source names at sync time and to
    the input at query time.

    A bare acronym ("NAT", "NeurIPS") has an empty key: it is not a name.

    Examples:
        "CCS '23: Proceedings of the 2023 ACM Conference on Computer and
        Communications Security" -> ("acm conference on computer and
        communications security", "CCS")
        "61st Annual Meeting of the Association for Computational Linguistics
        (Volume 1: Long Papers)" -> ("annual meeting of the association for
        computational linguistics", None)
    """
    text = html.unescape(name).strip()
    while re.search(r"\{[^{}]*\}", text):
        text = re.sub(r"\{([^{}]*)\}", r"\1", text)
    text = text.replace("\\&", "&").strip()

    if _KEY_BARE_ACRONYM.match(text) and sum(c.isupper() for c in text) >= 2:
        return VenueKey("", text)

    acronym: str | None = None
    prefix = _KEY_PREFIX_ACRONYM.match(text)
    if prefix and sum(c.isupper() for c in prefix.group(1)) >= 2:
        acronym = prefix.group(1)
        text = text[prefix.end() :]
    trailing = _KEY_TRAILING_ACRONYM.search(text)
    if trailing:
        acronym = acronym or _acronym_core(trailing.group(1)) or None
        text = text[: trailing.start()]

    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("&", " and ")
    for pattern, replacement in _KEY_SUBSTITUTIONS:
        text = pattern.sub(replacement, text)
    return VenueKey(_without_proceedings_prefix(text.strip()), acronym)


def normalize_case(text: str) -> str:
    """Normalize case using title case with special handling for acronyms.

    Args:
        text: Text to normalize

    Returns:
        Text with normalized case (title case with special acronym handling)
    """
    words = text.split()
    normalized_words = []

    for i, word in enumerate(words):
        # Check if word is a known acronym (case-insensitive)
        if word.upper() in COMMON_ACRONYMS:
            normalized_words.append(word.upper())
        # Keep certain words lowercase unless at start
        elif i > 0 and word.lower() in [
            "of",
            "and",
            "or",
            "the",
            "in",
            "on",
            "at",
            "to",
            "for",
            "with",
        ]:
            normalized_words.append(word.lower())
        else:
            # Title case
            normalized_words.append(word.capitalize())

    return " ".join(normalized_words)


# Global normalizer instance
input_normalizer = InputNormalizer()
