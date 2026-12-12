# SPDX-License-Identifier: MIT
"""Core data models for the journal assessment tool."""

import json
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from .enums import AssessmentType, EvidenceType, IssnOrigin
from .fallback_chain import FallbackStrategy, QueryFallbackChain
from .utils.dead_code import code_is_used
from .validation import validate_email as _validate_email


class VenueType(str, Enum):
    """Types of academic venues for publication classification."""

    JOURNAL = "journal"
    CONFERENCE = "conference"
    WORKSHOP = "workshop"
    SYMPOSIUM = "symposium"
    PROCEEDINGS = "proceedings"
    BOOK = "book"
    PREPRINT = "preprint"
    UNKNOWN = "unknown"


# Centralized venue type emoji mapping
VENUE_TYPE_EMOJI: dict[VenueType, str] = {
    VenueType.JOURNAL: "📄",
    VenueType.CONFERENCE: "🎤",
    VenueType.WORKSHOP: "🔧",
    VenueType.SYMPOSIUM: "🎪",
    VenueType.PROCEEDINGS: "📑",
    VenueType.BOOK: "📚",
    VenueType.PREPRINT: "📝",
    VenueType.UNKNOWN: "❓",
}


class BackendStatus(str, Enum):
    """Status of a backend query result."""

    FOUND = "found"
    NOT_FOUND = "not_found"
    ERROR = "error"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"


class DoiVenue(BaseModel):
    """The venue that a source gives for a DOI."""

    doi: str = Field(..., description="Normalized DOI (lower case, no prefix)")
    venue_name: str | None = Field(None, description="Venue name of the work")
    issns: list[str] = Field(default_factory=list, description="ISSNs of the venue")
    source: str = Field(..., description="Source of the answer (openalex, crossref)")


class CitedWork(BaseModel):
    """The cited work, found in the dblp dump by title and first author (#1309)."""

    dblp_keys: list[str] = Field(
        ..., description="Keys of the dblp records that match the cited work"
    )
    venue_keys: list[str] = Field(
        default_factory=list, description="dblp venues of these records"
    )
    publishers: list[str] = Field(
        default_factory=list,
        description="Publishers (Crossref) of the DOIs of these records",
    )


class NormalizedVenueInput(BaseModel):
    """Minimal normalization payload passed to backends."""

    original_text: str = Field(..., description="Original query input string")
    name: str | None = Field(None, description="Normalized venue name")
    acronym: str | None = Field(
        None, description="Detected or expanded acronym, if available"
    )
    issn: str | None = Field(None, description="Resolved print ISSN")
    eissn: str | None = Field(None, description="Resolved electronic ISSN")
    venue_type: VenueType = Field(..., description="Requested/detected venue type")
    aliases: list[str] = Field(default_factory=list, description="Known aliases")
    input_identifiers: dict[str, str] = Field(
        default_factory=dict, description="Identifiers extracted directly from input"
    )
    doi_venue_conflict: bool = Field(
        False,
        description="The ISSNs of the cited work's DOI do not match the venue name",
    )
    identifier_origins: dict[str, IssnOrigin] = Field(
        default_factory=dict,
        description="Origin of each ISSN of the query, keyed by the ISSN",
    )


class QueryInput(BaseModel):
    """Input query data for journal assessment."""

    raw_input: str = Field(..., description="Original user input")
    acronym_expanded_from: str | None = Field(
        None, description="Original acronym if expansion was applied"
    )
    venue_type: VenueType = Field(
        VenueType.UNKNOWN, description="Detected venue type (journal, conference, etc.)"
    )
    extracted_acronym_mappings: dict[str, str] = Field(
        default_factory=dict,
        description="Acronym to full name mappings extracted during normalization",
    )
    normalized_venue: NormalizedVenueInput | None = Field(
        None,
        description="Structured normalization payload passed to backends",
    )
    # Identifiers of the cited article itself (not of the venue), e.g. from a
    # BibTeX entry. Backends may use them for article-specific evidence.
    url: str | None = Field(None, description="URL of the cited article")
    doi: str | None = Field(None, description="DOI of the cited article")
    doi_venue: DoiVenue | None = Field(
        None,
        description="Venue of the cited article according to its DOI; its "
        "ISSNs are part of the input identifiers",
    )
    cited_work: CitedWork | None = Field(
        None,
        description="The cited article as found in dblp; a negative list that "
        "matched the venue by name only is then checked against it (#1309)",
    )

    def identity(self) -> str:
        """Everything of the query that can change a backend result, as canonical JSON.

        Equal strings mean equal queries, so a backend result may be shared or
        cached under it. Includes the order of the ISSN slots and the venue of
        the DOI; leaves out the DOI of that venue lookup and its source, which
        no backend reads (they would make every cited work its own key). The
        cited work is left out too: the dispatcher checks the backend results
        against it (see ``assessment_identity``).
        """
        data = self.model_dump(
            mode="json",
            exclude={"doi_venue": {"doi", "source"}, "cited_work": True},
        )
        return json.dumps(data, sort_keys=True, ensure_ascii=False)

    def assessment_identity(self) -> str:
        """Everything of the query that can change an assessment, as canonical JSON.

        ``identity`` and the cited work, under which an assessment may be
        shared.
        """
        cited = self.cited_work.model_dump(mode="json") if self.cited_work else None
        return json.dumps(
            {"query": self.identity(), "cited_work": cited},
            sort_keys=True,
            ensure_ascii=False,
        )


class BackendResult(BaseModel):
    """Result from a single backend query."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    backend_name: str = Field(..., description="Name of the backend")
    status: BackendStatus = Field(..., description="Query result status")
    confidence: float = Field(
        ..., ge=0.0, le=1.0, description="Confidence score 0.0-1.0"
    )
    assessment: AssessmentType | None = Field(
        None, description="Assessment type (predatory, legitimate, suspicious, unknown)"
    )
    data: dict[str, Any] = Field(
        default_factory=dict, description="Backend-specific raw data"
    )
    sources: list[str] = Field(
        default_factory=list, description="URLs, list names, etc."
    )
    error_message: str | None = Field(
        None, description="Error details if status is ERROR"
    )
    response_time: float = Field(..., description="Query response time in seconds")
    cached: bool = Field(False, description="Whether result was retrieved from cache")
    execution_time_ms: float | None = Field(
        None, description="Backend execution time in milliseconds"
    )
    evidence_type: str | None = Field(
        None,
        description="Type of evidence: predatory_list, legitimate_list, or heuristic",
    )
    fallback_chain: QueryFallbackChain = Field(
        ..., description="Fallback chain used for this query"
    )
    successful_strategy: FallbackStrategy | None = Field(
        None, description="Strategy that successfully found the result"
    )

    @model_validator(mode="after")
    def extract_successful_strategy(self) -> "BackendResult":
        """Extract successful strategy from chain."""
        if self.fallback_chain:
            self.successful_strategy = self.fallback_chain.get_successful_strategy()
        return self


LIST_EVIDENCE_TYPES = (
    EvidenceType.PREDATORY_LIST.value,
    EvidenceType.LEGITIMATE_LIST.value,
)


class ListMatchEntry(BaseModel):
    """One entry of a list that a lookup matched."""

    name: str = Field(..., description="Name of the entry as the list gives it")
    issn: str | None = Field(None, description="Print ISSN of the entry")
    eissn: str | None = Field(None, description="Electronic ISSN of the entry")
    publisher: str | None = Field(None, description="Publisher of the entry")
    urls: list[str] = Field(default_factory=list, description="URLs of the entry")

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "ListMatchEntry":
        """Build an entry from a journal row of the cache."""
        return cls(
            name=str(row.get("display_name") or row.get("journal_name") or ""),
            issn=row.get("issn"),
            eissn=row.get("eissn"),
            publisher=row.get("publisher"),
            urls=list(row.get("urls") or []),
        )


class ListMatch(BaseModel):
    """The entries one list holds under the looked-up venue."""

    backend_name: str = Field(..., description="Name of the list backend")
    list_type: AssessmentType | None = Field(
        None, description="What the list says about its entries"
    )
    evidence_type: str = Field(..., description="predatory_list or legitimate_list")
    strategy: str | None = Field(
        None,
        description="How the venue was matched: a FallbackStrategy value "
        "(issn, normalized_name, venue_key, aliases, ...)",
    )
    confidence: float = Field(..., description="Confidence of the match")
    entries: list[ListMatchEntry] = Field(
        default_factory=list,
        description="Every entry of the list the lookup matched. The list says "
        "the same about all of them and counts as one vote; their order has "
        "no meaning",
    )

    @classmethod
    def from_backend_result(cls, result: "BackendResult") -> "ListMatch | None":
        """The list match of a backend result, None if it is no list hit."""
        if (
            result.status != BackendStatus.FOUND
            or result.evidence_type not in LIST_EVIDENCE_TYPES
        ):
            return None
        candidates = result.data.get("candidates")
        source_data = result.data.get("source_data")
        if candidates is not None:
            entries = [ListMatchEntry.model_validate(entry) for entry in candidates]
        elif isinstance(source_data, dict):
            entries = [ListMatchEntry.from_row(source_data)]
        else:
            entries = []
        return cls(
            backend_name=result.backend_name,
            list_type=result.assessment,
            evidence_type=str(result.evidence_type),
            strategy=(
                result.successful_strategy.value if result.successful_strategy else None
            ),
            confidence=result.confidence,
            entries=entries,
        )


class JournalMetadata(BaseModel):
    """Metadata about a journal."""

    name: str = Field(..., description="Journal name")
    issn: str | None = Field(None, description="Print ISSN")
    eissn: str | None = Field(None, description="Electronic ISSN")
    publisher: str | None = Field(None, description="Publisher name")
    subject_areas: list[str] = Field(default_factory=list, description="Subject areas")
    founding_year: int | None = Field(None, description="Year journal was founded")
    country: str | None = Field(None, description="Country of publication")
    language: list[str] = Field(
        default_factory=list, description="Publication languages"
    )
    open_access: bool | None = Field(None, description="Is open access journal")
    peer_reviewed: bool | None = Field(None, description="Is peer reviewed")


class AssessmentResult(BaseModel):
    """Final assessment result for a journal query."""

    input_query: str = Field(..., description="Original query string")
    assessment: AssessmentType = Field(
        ...,
        description="Assessment type (predatory, legitimate, suspicious, insufficient_data)",
    )
    confidence: float = Field(
        ..., ge=0.0, le=1.0, description="Overall confidence score"
    )
    overall_score: float = Field(..., description="Aggregated assessment score")
    backend_results: list[BackendResult] = Field(
        default_factory=list, description="Individual backend results"
    )
    metadata: JournalMetadata | None = Field(
        None, description="Journal metadata if available"
    )
    reasoning: list[str] = Field(
        default_factory=list, description="Human-readable explanations"
    )
    timestamp: datetime = Field(
        default_factory=datetime.now, description="Assessment timestamp"
    )
    processing_time: float = Field(..., description="Total processing time in seconds")
    acronym_expanded_from: str | None = Field(
        None, description="Original acronym if expansion was applied during assessment"
    )
    acronym_expansion_used: bool = Field(
        False, description="Whether acronym expansion was used to get results"
    )
    venue_type: VenueType = Field(
        VenueType.UNKNOWN, description="Detected venue type (journal, conference, etc.)"
    )
    doi_venue_conflict: bool = Field(
        False,
        description="The DOI of the cited article belongs to another venue "
        "than the venue name (the assessment is blocked)",
    )
    issn_origins: dict[str, IssnOrigin] = Field(
        default_factory=dict,
        description="The ISSNs the backends were given, each with its origin",
    )

    # mypy rejects decorators above @property; pydantic documents this pattern
    @computed_field  # type: ignore[prop-decorator]
    @property
    def list_matches(self) -> list[ListMatch]:
        """Every list that holds the venue, with all entries it matched."""
        matches = (
            ListMatch.from_backend_result(result) for result in self.backend_results
        )
        return [match for match in matches if match is not None]


class ConfigBackend(BaseModel):
    """Configuration for a backend."""

    name: str = Field(..., description="Backend name")
    enabled: bool = Field(True, description="Is backend enabled")
    weight: float = Field(1.0, ge=0.0, description="Weight in final assessment")
    timeout: int = Field(10, gt=0, description="Timeout in seconds")
    rate_limit: int | None = Field(None, description="Rate limit requests per minute")
    email: str | None = Field(
        None, description="Email address for API identification (Crossref, OpenAlex)"
    )
    config: dict[str, Any] = Field(
        default_factory=dict, description="Backend-specific settings"
    )

    @code_is_used
    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str | None) -> str | None:
        """Validate email format."""
        if v is None:
            return v

        return _validate_email(v)


class BibtexEntry(BaseModel):
    """Represents a journal or conference entry extracted from a BibTeX file."""

    key: str = Field(..., description="BibTeX entry key")
    journal_name: str = Field("", description="Extracted journal or conference name")
    venue_field: str | None = Field(
        None,
        description="Field the venue name was taken from (journal, journaltitle, "
        "series, booktitle or organization)",
    )
    entry_type: str = Field(
        ..., description="BibTeX entry type (article, inproceedings, etc.)"
    )
    venue_type: VenueType = Field(
        VenueType.UNKNOWN, description="Detected venue type (journal, conference, etc.)"
    )
    title: str | None = Field(None, description="Paper/article title")
    authors: str | None = Field(None, description="Authors")
    year: str | None = Field(None, description="Publication year")
    doi: str | None = Field(None, description="DOI")
    isbn: str | None = Field(None, description="ISBN")
    issn: str | None = Field(None, description="ISSN")
    url: str | None = Field(None, description="URL")
    publisher: str | None = Field(None, description="Publisher")
    booktitle: str | None = Field(
        None, description="Conference name from booktitle field"
    )
    series: str | None = Field(None, description="Conference series")
    organization: str | None = Field(None, description="Conference organization")
    raw_entry: Any = Field(None, description="Raw BibTeX entry object")
    # Article retraction information
    is_retracted: bool = Field(False, description="Whether the article is retracted")
    retraction_info: dict[str, Any] | None = Field(
        None, description="Retraction details if article is retracted"
    )
    state: str = Field(
        "assessed",
        description="Processing state: assessed | no_venue | unsupported_type | preprint | no_identifier | parse_error | duplicate | not_cited",
    )
    state_reason: str | None = Field(
        None, description="Human-readable reason for non-assessed state"
    )


class BibtexAssessmentResult(BaseModel):
    """Result of assessing all journals and conferences in a BibTeX file."""

    file_path: str = Field(..., description="Path to the assessed BibTeX file")
    total_entries: int = Field(..., description="Total number of entries processed")
    entries_with_journals: int = Field(
        ..., description="Number of entries with identifiable journals"
    )
    preprint_entries_count: int = Field(
        0,
        description="Number of entries identified as legitimate preprints (arXiv, bioRxiv, SSRN, etc.)",
    )
    skipped_entries_count: int = Field(
        0, description="Number of entries skipped for other reasons"
    )
    assessment_results: list[tuple[BibtexEntry, AssessmentResult]] = Field(
        default_factory=list, description="List of (entry, assessment) pairs"
    )
    predatory_count: int = Field(
        0, description="Number of entries with predatory journals/conferences"
    )
    legitimate_count: int = Field(
        0, description="Number of entries with legitimate journals/conferences"
    )
    insufficient_data_count: int = Field(
        0, description="Number of entries with insufficient data"
    )
    suspicious_count: int = Field(
        0, description="Number of entries with suspicious journals/conferences"
    )
    # Conference-specific counters
    conference_entries: int = Field(
        0,
        description="Number of conference entries (inproceedings, conference, proceedings)",
    )
    conference_predatory: int = Field(0, description="Number of predatory conferences")
    conference_legitimate: int = Field(
        0, description="Number of legitimate conferences"
    )
    conference_suspicious: int = Field(
        0, description="Number of suspicious conferences"
    )
    # Journal-specific counters
    journal_entries: int = Field(
        0, description="Number of journal entries (article, etc.)"
    )
    journal_predatory: int = Field(0, description="Number of predatory journals")
    journal_legitimate: int = Field(0, description="Number of legitimate journals")
    journal_suspicious: int = Field(0, description="Number of suspicious journals")
    has_predatory_journals: bool = Field(
        False, description="Whether any predatory journals/conferences were found"
    )
    # Venue type counters
    venue_type_counts: dict[VenueType, int] = Field(
        default_factory=dict, description="Count of entries by venue type"
    )
    # Article retraction counters
    retracted_articles_count: int = Field(
        0, description="Number of retracted articles found"
    )
    articles_checked_for_retraction: int = Field(
        0, description="Number of articles checked for retraction (had DOIs)"
    )
    processing_time: float = Field(..., description="Total processing time in seconds")


class AcronymMapping(BaseModel):
    """Represents a single acronym to venue name mapping."""

    acronym: str = Field(..., description="The acronym (e.g., 'ICML', 'JMLR')")
    venue_name: str = Field(..., description="The full venue name")
    normalized_name: str = Field(..., description="The normalized venue name")
    entity_type: str = Field(
        ..., description="VenueType value (e.g., 'journal', 'conference')"
    )


class VenueWithCount(BaseModel):
    """Represents a venue name with its occurrence count."""

    venue_name: str = Field(..., description="The venue name")
    count: int = Field(..., description="Number of occurrences in the file")


class AcronymConflict(BaseModel):
    """Represents a conflict where an acronym maps to multiple venues."""

    acronym: str = Field(..., description="The conflicting acronym")
    entity_type: str = Field(..., description="VenueType value")
    venues: list[VenueWithCount] = Field(
        ..., description="List of conflicting venues with occurrence counts"
    )


class VenueAcronym(BaseModel):
    """Canonical venue entry imported from the venue-acronyms-2025 pipeline."""

    id: int | None = Field(None, description="Database ID")
    acronym: str = Field(..., description="The acronym (e.g., 'ICML', 'JMLR')")
    entity_type: str = Field(
        ..., description="VenueType value (e.g., 'journal', 'conference')"
    )
    canonical: str = Field(..., description="Canonical fully-expanded lowercase name")
    confidence_score: float = Field(
        0.0, ge=0.0, le=1.0, description="LLM consensus confidence (0.0-1.0)"
    )
    issn: list[str] = Field(default_factory=list, description="Known ISSNs")
    variants: list[str] = Field(
        default_factory=list, description="All observed name variants"
    )
    source_file: str | None = Field(
        None, description="Source acronyms-YYYY-MM.json filename"
    )
    imported_at: datetime | None = Field(None, description="Import timestamp")


class AcronymCollectionResult(BaseModel):
    """Result of collecting acronyms from a BibTeX file."""

    file_path: str = Field(..., description="Path to the processed BibTeX file")
    total_processed: int = Field(..., description="Total number of entries processed")
    new_acronyms: list[AcronymMapping] = Field(
        default_factory=list, description="New acronym mappings to be added"
    )
    existing_acronyms: list[AcronymMapping] = Field(
        default_factory=list, description="Acronym mappings already in database"
    )
    conflicts: list[AcronymConflict] = Field(
        default_factory=list, description="Acronyms with conflicting mappings"
    )
    skipped: int = Field(0, description="Number of entries without acronyms")
    existing_count: int = Field(0, description="Number of acronyms already in database")
