# User Guide

This comprehensive guide covers all aspects of using the Journal Assessment Tool for evaluating academic journals.

## Table of Contents

1. [Overview](#overview)
2. [Installation and Quick Start](#installation-and-quick-start)
3. [Command Line Usage](#command-line-usage)
4. [Output Formats](#output-formats)
5. [Understanding Results](#understanding-results)
6. [Configuration](#configuration)
7. [Venue Acronym Management](#venue-acronym-management)
8. [Article Retraction Checking](#article-retraction-checking)
9. [Data Sources](#data-sources)
10. [Best Practices](#best-practices)
11. [Troubleshooting](#troubleshooting)

## Overview

The Journal Assessment Tool helps researchers and institutions evaluate whether academic journals are legitimate or potentially predatory by checking multiple authoritative data sources and providing confidence-scored assessments.

### Key Features

- **Multi-source verification**: Combines DOAJ, Beall's List, Retraction Watch, and institutional data
- **BibTeX batch processing**: Assess entire bibliographies from BibTeX files with automated exit codes
- **Article retraction checking**: Identifies retracted publications by DOI with detailed statistics
- **Conference acronym expansion**: Automatically expands abbreviations like "ICSE" to full conference names
- **Intelligent matching**: Handles name variations, ISSNs, and publisher information
- **Confidence scoring**: Provides probabilistic assessments with clear reasoning
- **Fast performance**: Local caching reduces API calls and improves speed
- **Flexible output**: JSON, YAML, or human-readable formats

## Installation and Quick Start

For installation instructions and basic usage examples, see:
- **[Quick Start Guide](quick-start.md)** - Complete installation and setup instructions for all platforms
- **[System Requirements](quick-start.md#system-requirements)** - Platform-specific dependency installation

## Command Line Usage

### Basic Commands

```bash
# Single journal assessment
aletheia-probe journal "Journal Name"

# BibTeX file assessment
aletheia-probe bibtex references.bib

# Multiple formats
aletheia-probe journal --format json "Journal Name"
aletheia-probe bibtex --format json references.bib
```

### BibTeX Batch Assessment

The tool can process entire BibTeX files, making it ideal for checking manuscript bibliographies, research databases, or academic collections.

#### Why Assess BibTeX Files?
Aletheia-Probe helps answer a critical question for researchers: **Are the journal entries in my bibtex file valid?**

#### Basic BibTeX Commands

```bash
# Assess all journals in a BibTeX file
aletheia-probe bibtex my_references.bib

# JSON output for integration with other tools
aletheia-probe bibtex --format json my_references.bib
```

#### Exit Code Behavior

The BibTeX command returns specific exit codes for automation:

- **Exit code 0**: No predatory journals found (safe to proceed)
- **Exit code 1**: Predatory journals detected (action required)

#### Integration Examples

**In shell scripts:**
```bash
if aletheia-probe bibtex references.bib; then
    echo "✅ Bibliography is clean - proceeding with submission"
else
    echo "❌ Predatory journals found - please review bibliography"
    exit 1
fi
```

**In CI/CD pipelines:**
```yaml
# GitHub Actions example
- name: Check Bibliography
  run: |
    aletheia-probe bibtex manuscript/references.bib
```

**In Makefiles:**
```makefile
check-refs:
	aletheia-probe bibtex references.bib || (echo "Bibliography check failed" && exit 1)

submit: check-refs
	# Proceed with submission only if bibliography is clean
	submit-manuscript.sh
```

#### Handling Malformed BibTeX Files

When working with BibTeX files from various sources, you may encounter files with non-standard formatting or syntax issues. The `--relax-bibtex` flag enables relaxed parsing mode to handle these cases:

```bash
# Enable relaxed parsing for malformed BibTeX files
aletheia-probe bibtex --relax-bibtex references.bib

# Combine with other options
aletheia-probe bibtex --relax-bibtex --format json references.bib
```

**When to use `--relax-bibtex`:**
- Processing BibTeX files from different bibliography managers
- Handling files with non-standard formatting
- Working with legacy or auto-generated BibTeX files
- Troubleshooting parsing errors

This flag allows the parser to be more forgiving of common BibTeX syntax issues while still extracting journal information for assessment. See `src/aletheia_probe/cli.py` for implementation details.

#### BibTeX Output Examples

**Text format:**
```
BibTeX Assessment Summary
========================================
File: references.bib
Total entries processed: 25
Processing time: 12.3s

Assessment Results:
  Predatory journals: 2
  Legitimate journals: 18
  Insufficient data: 5

⚠️  WARNING: Predatory journals detected!

Detailed Results:
----------------------------------------
❌ International Journal of Computer Science Issues (predatory, confidence: 1.00)
    • Classified as predatory based on 2 source(s)
    • algerian_ministry: predatory (confidence: 0.90)
✅ Nature (legitimate, confidence: 0.85)
    • Classified as legitimate based on 1 source(s)
    • 📊 153 retraction(s): 0.034% rate (within normal range)
```

**JSON format for automation:**
```json
{
  "file_path": "references.bib",
  "total_entries": 25,
  "predatory_count": 2,
  "legitimate_count": 18,
  "insufficient_data_count": 5,
  "has_predatory_journals": true,
  "processing_time": 12.34,
  "assessment_results": [
    {
      "entry": {
        "key": "smith2023",
        "journal_name": "Nature",
        "entry_type": "article",
        "title": "Recent Advances in AI"
      },
      "assessment": {
        "assessment": "legitimate",
        "confidence": 0.85,
        "reasoning": ["Found in DOAJ with verified information"]
      }
    }
  ]
}
```

### Advanced Options

```bash
# Verbose output with detailed backend information
aletheia-probe journal --verbose "Journal Name"

# Different output format
aletheia-probe journal --format json "Journal Name"
```

### Batch Processing

#### BibTeX Files (Recommended)

```bash
# Assess entire bibliography
aletheia-probe bibtex references.bib

# Multiple BibTeX files
for file in *.bib; do aletheia-probe bibtex "$file"; done

# Save results
aletheia-probe bibtex --format json references.bib > assessment_results.json
```

#### Normalized JSON Lines Input

Bibliographies that were extracted outside the tool (for example from arXiv
source archives) can be assessed from two JSON Lines files,
`submissions.jsonl` and `entries.jsonl`, in a directory. The format is
described in [input-format.md](input-format.md). The `json` command has a `collect` phase that fills the caches and an `assess`
phase that writes the results, both with checkpoint and resume.
As in `bibtex`, the backends get the venue name, the venue type and the
ISSNs of the entry's `issn` field; entries with the same venue name, venue
type and ISSNs are assessed once. `doi` and `url` are not passed, since no
backend reads them.

```bash
# Warm up the caches, then write one JSONL file per bibliography file
aletheia-probe json --mode collect data/2601/
aletheia-probe json --mode assess --output-dir results/2601/ data/2601/
```

Each mode keeps its checkpoint in a state file of its own,
`<state dir>/json-eval-collect-state.json` and
`<state dir>/json-eval-assess-state.json`; `--state-file` names another one.
With `--resume` (the default) a run continues from its file, so the state file
of one run must not be given to a run on other input.

The input files are written by two standalone commands of the package
`aletheia_refparse`:

```bash
# A directory of .bib files (searched recursively); each file is one submission
ap-bib2json bibs/ --out data/bibs/

# arXiv source tars; see arxiv2json.md
ap-arxiv2json extract --input tars/2601/ --out data/2601/
```

`ap-bib2json` gives each `.bib` file the path relative to the directory, without
`.bib`, as its `arxiv_id`. A `.bib` file has no TeX source, so no entry is
cited (`cited` false); do not use `--cited-only` on such input.

`aletheia-probe summarize RESULTS_DIR --output DIR` counts the records of an
assess run: states, final assessments, predatory and hijacked list matches,
matches per list and strategy, ISSN origins and venue tables, in total and per
result file. The counts are defined in [summarize.md](summarize.md).

For long runs, `aletheia-probe --log-level info json ...` keeps the DEBUG
messages out of the log file and makes the run faster (see
[troubleshooting](troubleshooting.md)).

One process uses one CPU core. With `--workers N`,
N processes assess the bibliography files in parallel, each one file at a time
with `--max-concurrency` entries; `--max-parallel-files` then has no effect.
The main process keeps the state file, so `--resume` works as before; a file
that was interrupted in a worker starts again from its last saved progress, and
its records already written are not written twice. The results do not depend on
the number of workers. Each worker writes its own log file,
`aletheia-probe.worker<N>.log` next to `aletheia-probe.log`.

```bash
aletheia-probe --log-level info json --mode assess --workers 16 \
    --output-dir results/2601/ data/2601/
```

Each worker opens its own connections to the local platforms
(`OPENALEX_MODE=local` and so on). Their adapters keep a connection pool per
process, set by `OPENALEX_PG_POOL_MAX`, `CROSSREF_PG_POOL_MAX` and
`OPENCITATIONS_PG_POOL_MAX` (10 each by default). The number of workers times
the pool size must stay below the `max_connections` of each PostgreSQL server
(100 by default); otherwise the workers wait for a connection that never comes.
With `--max-concurrency 4`, a pool of 4 per process is enough.

All workers write their assessment results to the cache. The SQLite cache
lets one process write at a time; with many workers the cache can be put on
a PostgreSQL server instead (`cache.backend: postgresql`, see
[PostgreSQL cache](postgresql-cache.md)).

Each line is classified like the BibTeX entry it describes: same venue
fields, preprint check and LaTeX cleanup, and `--require-identifier` works as
for BibTeX. Entries from biblatex `.bbl` files have an entry type and are
classified like BibTeX entries. Entries from `\bibitem` text and
`thebibliography` have none: they are read as journal articles when their
journal comes from markup or a journal macro, and get state
`unsupported_type` otherwise. A line with `duplicate_of` set is not assessed
and gets state `duplicate`. With `--cited-only` a line that is not cited
(`cited` false) is not assessed either and gets state `not_cited`; its record
is still written. The tool checks `schema_version` and stops
on a version it does not know, before it processes any entry. Each output
record has the assessment of the entry and also `arxiv_id`,
`source_file`, `cited`, `only_nocite`, `cite_count` and `duplicate_of` of its
entry, `entry_type_inferred`
(true for such a `\bibitem` entry read as an article) and `venue_origin`
(the `field_origin` of the field the venue name came from, see
[input format](input-format.md)).

#### Text Lists (Alternative)

```bash
# Process multiple journals from command line
echo "Journal of AI\nNature\nPredatory Journal" | xargs -I {} aletheia-probe journal "{}"

# From file
cat journals.txt | xargs -I {} aletheia-probe journal --format json "{}" > results.json
```

### Data Management

#### Syncing Backend Data

Update local cache with fresh data from configured backends:

```bash
# Sync all backends
aletheia-probe sync

# Sync specific backends only
aletheia-probe sync scopus
aletheia-probe sync bealls doaj

# Force sync even if data appears fresh
aletheia-probe sync --force
```

**Backend filtering** allows selective synchronization of data sources rather than updating all backends. This is useful for:
- Testing specific backend configurations
- Reducing sync time when only certain data needs updating
- Troubleshooting individual backend connections

To see available backend names, use `aletheia-probe status`. For implementation details, see `src/aletheia_probe/cli.py`.

#### Clearing the Cache

Remove all cached assessment results to force fresh queries:

```bash
# Clear cache with confirmation prompt
aletheia-probe clear-cache

# Clear cache without confirmation (for automation)
aletheia-probe clear-cache --confirm
```

The `--confirm` flag skips the interactive confirmation prompt, making it suitable for:
- Automated scripts and workflows
- CI/CD pipelines
- Scheduled maintenance tasks
- Non-interactive environments

**Note:** Clearing the cache does not remove backend data from sync operations, only assessment result caches.

#### Configuration

```bash
# Show configuration
aletheia-probe config
```

## Output Formats

### Text Format (Default)

Human-readable output suitable for terminal use:

```
Journal: PLOS ONE
Assessment: legitimate
Confidence: 0.88
Overall Score: 0.85

Sources:
  ✓ DOAJ: Found (confidence: 0.90)
  ✗ Beall's List: Not found
  ✓ Retraction Watch: Low retraction rate (confidence: 0.85)

Reasoning:
  • Listed in DOAJ directory with verified information
  • Retraction rate below 0.5% threshold
  • Established peer review process
```

When a list holds the venue, the output names each matching list entry with
what identifies it (ISSN, publisher, URL), how the name was matched, and all
entries of a list that match. Lists can hold different venues of the same
name; the entries show which one a list means:

```
Conference: International Conference on Machine Learning
Assessment: LEGITIMATE
List Matches (3):
  • core_conferences (legitimate, matched by normalized_name, confidence 0.95):
      International Conference on Machine Learning (https://portal.core.edu.au/conf-ranks/)
  • dblp_venues (legitimate, matched by normalized_name, confidence 0.95):
      International Conference on Machine Learning (https://dblp.org/db/conf/icml/)
  • kscien_predatory_conferences (predatory, matched by normalized_name, confidence 0.95):
      International Conference on Machine Learning (https://machinelearning.cmesociety.com/)
```

`bibtex --verbose` shows the same section below each entry.

### JSON Format

Structured data suitable for programmatic processing:

```json
{
  "input_query": "PLOS ONE",
  "assessment": "legitimate",
  "confidence": 0.88,
  "overall_score": 0.85,
  "backend_results": [
    {
      "backend_name": "DOAJ",
      "status": "found",
      "confidence": 0.90,
      "assessment": "legitimate",
      "data": {
        "issn": "1932-6203",
        "publisher": "Public Library of Science"
      },
      "response_time": 0.45
    }
  ],
  "metadata": {
    "name": "PLOS ONE",
    "issn": "1932-6203",
    "publisher": "Public Library of Science",
    "open_access": true
  },
  "reasoning": [
    "Listed in DOAJ directory with verified information",
    "Retraction rate below 0.5% threshold"
  ],
  "timestamp": "2024-11-08T12:30:45Z",
  "processing_time": 1.23,
  "list_matches": [
    {
      "backend_name": "doaj",
      "list_type": "legitimate",
      "evidence_type": "legitimate_list",
      "strategy": "normalized_name",
      "confidence": 1.0,
      "entries": [
        {
          "name": "PLoS ONE",
          "issn": null,
          "eissn": "1932-6203",
          "publisher": "Public Library of Science (PLoS)",
          "urls": ["https://journals.plos.org/plosone/"]
        }
      ]
    }
  ]
}
```

`list_matches` has one item for each list (`evidence_type` `predatory_list`
or `legitimate_list`) that holds the venue. `strategy` says how it was
matched: `issn` (an ISSN of the citation or of its DOI), `name_issn` (an
ISSN the tool found through the venue name, so the name is the only
evidence), `normalized_name` (exact name), `venue_key` (name without
edition, year and acronym) or `aliases` (shortened forms of the name).
A `name_issn` match has at most the confidence of a name match (0.95), not
the 1.0 of an ISSN match. The same applies to `successful_strategy` in
`backend_results`.
`entries` lists every entry of that list the lookup matched. A list says the
same about all of its entries and counts as one vote, however many entries
match; the order of the entries has no meaning. The same field is in the
records of `json`.

## Understanding Results

### Assessment Categories

- **`legitimate`**: Journal appears to be legitimate based on available evidence
- **`predatory`**: Journal shows characteristics of predatory practices
- **`insufficient_data`**: Not enough information to make confident assessment

### Confidence Scores

Confidence scores range from 0.0 to 1.0:

- **0.8-1.0**: High confidence - strong evidence available
- **0.6-0.8**: Moderate confidence - good evidence but some uncertainty
- **0.3-0.6**: Low confidence - limited evidence available
- **0.0-0.3**: Very low confidence - insufficient data

### Overall Score

The overall score combines individual backend results weighted by:
- Backend reliability and coverage
- Agreement between sources
- Quality of evidence found

### Reasoning

Each assessment includes human-readable explanations of:
- Which sources were checked
- What evidence was found (or not found)
- Why the assessment was made
- Any caveats or limitations

## Configuration

### Default Configuration

The tool works out of the box with sensible defaults. Configuration is optional for customization.

You can view and create the initial configuration using

```bash
aletheia-probe config
```

and overwrite only those parameters you want to change.

### Configuration File Locations

The tool reads the file given with `--config`, otherwise `config.yaml` in the
configuration directory (Linux: `~/.config/aletheia-probe/`; macOS:
`~/Library/Application Support/aletheia-probe/`; Windows:
`%LOCALAPPDATA%\aletheia-probe\`). If `ALETHEIA_PROBE_HOME` is set, all files
of the tool, including `config.yaml`, are in that directory. See
[Files and Directories](configuration.md#files-and-directories).

### Basic Configuration

Create `~/.config/aletheia-probe/config.yaml`:

```yaml
# Backend configuration
backends:
  doaj:
    enabled: true
    weight: 1.0
    timeout: 10

  bealls:
    enabled: true
    weight: 0.8
    timeout: 5

  crossref_analyzer:
    enabled: true
    weight: 1.0
    timeout: 15
    email: "your.email@institution.org"  # Optional for API identification

  openalex_analyzer:
    enabled: true
    weight: 1.0
    timeout: 15
    email: "your.email@institution.org"  # Optional for API identification

  retraction_watch:
    enabled: true
    weight: 0.7
    timeout: 15

# Assessment thresholds
heuristics:
  confidence_threshold: 0.6
  unknown_threshold: 0.3
  backend_agreement_bonus: 0.2

# Output preferences
output:
  format: json
  verbose: false
  include_raw_data: false

# Cache settings
cache:
  auto_sync: true
  cleanup_disabled: true
  update_threshold_days: 7
```

### API Email Configuration

Some backends (crossref_analyzer, openalex_analyzer, cross_validator) require email addresses for API identification. This follows "polite pool" access patterns to get better rate limits and support.

**Important**: Use a valid email address. The email is sent only in the User-Agent header for API identification - no emails are sent to this address.

### Backend-Specific Settings

Each backend can be configured individually:

```yaml
backends:
  doaj:
    enabled: true
    weight: 1.0
    timeout: 10

  crossref_analyzer:
    enabled: true
    weight: 1.0
    timeout: 15
    email: "research.team@university.edu"  # Optional for API identification
    config:
      cache_ttl_hours: 72  # Extended cache for institutional use

  openalex_analyzer:
    enabled: true
    weight: 1.0
    timeout: 15
    email: "research.team@university.edu"  # Optional for API identification

  retraction_watch:
    enabled: true
    weight: 0.7
    timeout: 15
```

## Venue Acronym Management

Citations often name a venue only by its acronym ("ICSE", "JMLR") or by
another name than the one a data source uses. The acronym database maps
acronyms and venue names to the venues they stand for, so that such inputs
can still be matched.

### The dataset

The database is filled from a dataset built with `ap-acronym` from open
bibliographic data (see [Building acronym datasets](acronym-dataset-builder.md)).
An acronym keeps **all** venues it stands for, each with its evidence per
source; "CCS", for example, stands for the ACM Conference on Computer and
Communications Security and for several smaller venues. Every venue also
keeps the venue keys of all its names and its ISSNs.

The database is only changed by `acronym import`, `acronym sync` and
`acronym clear`; an assessment never writes to it, so the same dataset
always gives the same results.

### How it is used

- If the first result of `journal`, `conference` or `bibtex` is `UNKNOWN`
  or not confident, the input is looked up in the acronym database (as an
  acronym, as another name of a venue, then by ISSN) and assessed once more
  with the venue's name; the more confident result is kept.
- The venue type (journal or conference) is a preference: venues of the
  requested type are considered first, all venues of the acronym only if it
  has none of that type.
- A bare acronym ("ICML") is resolved only if all of these hold:
  - one venue has at least 95% of the evidence of the acronym's venues;
  - that venue has records from at least two sources of the dataset;
  - no predatory list uses the acronym for another venue (predatory
    conferences copy well-known acronyms). The acronym is taken from the
    listed name, e.g. "Acta Advances in Agricultural Sciences (AAAS)".

  The result then has its confidence lowered by 10% and its reasoning says
  which venue the acronym was resolved to. Otherwise the reasoning says why
  it was not, e.g. `Acronym 'CCS' is ambiguous: 'ACM Conference on Computer
  and Communications Security' (dblp, openalex; 85%); ...`.
- Another name of a venue or an ISSN identifies the venue; the venue with
  the most evidence among the matches is used.
- `--no-acronyms` turns this retry off.
- `lookup journal|conference` shows the acronym candidates with their share
  of the evidence as confidence.

### Commands

```bash
# Counts of acronyms, venues, name keys and ISSNs
aletheia-probe acronym status

# Import a dataset file built with ap-acronym (adds to the stored venues)
aletheia-probe acronym import acronyms.json
aletheia-probe acronym import acronyms.json --no-merge   # replace everything

# Download the dataset of the latest release of
# sustainet-guardian/venue-acronyms-2026 (or of another repository)
aletheia-probe acronym sync
aletheia-probe acronym sync --repo owner/name

# Delete all venues
aletheia-probe acronym clear --confirm
```

A venue already stored for the same acronym and name is replaced on
import. Files in other formats (e.g. the 2025 `venue-acronyms` dataset) are
rejected.

### Normalization Gate And Conflict Handling

The assessment pipeline now uses one normalized input object (`normalized_venue`) as the backend contract.

Key behavior:

1. **Strict name matching for lookup validation**
   - Name checks use full normalized title comparison.
   - Broad token-based heuristics are not used for final agreement decisions.

2. **Name + identifier consistency gate**
   - If input contains both a name and ISSN/eISSN, identifiers must resolve to the same venue.
   - Mismatches are treated as hard conflicts.
   - In hard conflict cases, result is `INSUFFICIENT_DATA` and no backend assessment is accepted.

3. **ISSN enrichment and verification**
   - Crossref/OpenAlex checks are always attempted during normalization/lookup enrichment.
   - External API failures are non-fatal (execution continues), but unresolved ISSN mappings are not promoted to strong candidates.
   - An ISSN resolved by name through OpenAlex is used for that assessment only and never written to the cache, so the result of an input does not depend on earlier assessments.
   - Every ISSN given to the backends carries its origin: `citation`, `doi` or `name` (found through the venue name, by the lookup, by the identifier claims of cached list entries, or by OpenAlex). A match through an ISSN of origin `name` is reported as `name_issn` and scored as a name match. The records of `json` list the ISSNs with their origin in `issn_origins`; their `issn` and `eissn` fields hold the values of the entry only.

4. **Venue of the cited DOI** (`bibtex`, `json`)
   - For a journal entry with a DOI, the tool asks OpenAlex for the venue of the cited work (up to 50 DOIs per request), and Crossref for DOIs that OpenAlex does not know or knows only in a repository such as arXiv. `OPENALEX_MODE` and `CROSSREF_MODE` select the API or the local platform.
   - The ISSNs of that venue are passed to the backends like an ISSN of the entry, so an entry whose venue name does not resolve can still be assessed by its DOI.
   - If the venue name resolves to a venue whose ISSNs share none with the DOI's venue, the assessment is blocked (`INSUFFICIENT_DATA`) with the reason "DOI venue mismatch" and the result has `doi_venue_conflict` set: either the citation names the wrong venue or the DOI belongs to another journal (e.g. a hijacked journal).
   - Conference entries are left out: the DOI of a proceedings paper often names a book series (e.g. LNCS), not the conference.
   - Answers are cached in the `doi_venues` table (180 days; 30 days for DOIs that no source knows).

5. **Cited work of a negative-list hit by name** (`bibtex`, `json`, `mass-eval`)
   - A venue name on a negative list can also be the name of a legitimate venue (the conference "ICML" of the KSCIEN predatory conference list and the International Conference on Machine Learning). When a predatory or hijacked list matches the venue by its name (any strategy except `issn` and `eissn`), the tool looks up the cited work in the publications of the DBLP dump: by its normalized title, confirmed by the surname of the first author when both are known; without an exact title, by first author, year (±1) and a title similarity of at least 0.9. CoRR (arXiv) records do not count. LaTeX accents of the citation (`Doll\'{a}r`) count as the letters they stand for.
   - If DBLP holds the cited work, the entry is assessed again: the hit becomes `not_found`, and its `data.cited_work` names the DBLP records with `outcome: name_collision`; the reasoning says so.
   - If the Crossref publisher of the DOI of these records names the host of a URL of the list entry (a word of at least four letters that is not generic such as "press" or "science"), the list may mean exactly that venue: the hit is kept and marked with `outcome: contradiction`.
   - A list of conferences (`kscien_predatory_conferences`) that matches by name a cited venue of type journal does not mean that journal: many of its conferences carry the plain name of a field ("Radiology", "Neurology"). The hit becomes `not_found` before any work is looked up, and its `data.venue_type_mismatch` gives both types (`{"listed": "conference", "cited": "journal"}`); the reasoning says so. A hit by `issn` or `eissn` stays.
   - The records of `json` and `mass-eval` give the found work in `cited_work`. The publications are the cache table `dblp_works` (in the SQLite cache or on the PostgreSQL server, like the other cache tables), written by `aletheia-probe sync dblp_venues`; while it is empty, no work is looked up and a warning says so.

## Article Retraction Checking

The article retraction checking system identifies retracted academic publications by their DOI and integrates retraction data into assessment results. This helps users identify potentially problematic articles in their bibliographies and provides journal-level retraction statistics as quality indicators.

### What Retraction Checking Does

The system performs two levels of retraction analysis:

1. **Article-level checking**: Identifies individual retracted articles by DOI
2. **Journal-level statistics**: Calculates retraction rates and risk levels for journals

When processing BibTeX files, any articles with DOIs are automatically checked against retraction databases. Retracted articles are flagged with clear warnings and detailed retraction information.

### How It Works

#### Data Sources (Three-Tier Lookup)

The system checks multiple sources in priority order:

1. **Local Retraction Watch Database** (fastest)
   - Pre-populated from Retraction Watch CSV dataset during sync
   - Contains ~50,000+ retracted articles indexed by DOI
   - Checked first for immediate results

2. **Crossref** (API or local platform)
   - Reads the update relations of the work: `updated-by` (the work was retracted) and `update-to` (the work is a retraction notice)
   - A cited retraction notice is not a retracted article: it is not counted, and the result names the retracted work (`retraction_type` `retraction_notice`, `retraction_doi`)
   - Used as fallback when local database doesn't have the article
   - `CROSSREF_MODE=local` reads them from the local Crossref platform (`get_work_updates` of the adapter) instead of the API

3. **Intelligent Caching**
   - 30-day cache for all retraction checks
   - Negative results (non-retracted) also cached
   - Prevents redundant API calls

#### Retraction Detection Process

```bash
# For each article with a DOI:
1. Check cache (30-day TTL) → Return if found
2. Check local database → Cache result if retracted
3. Query Crossref API → Cache result if retracted
4. Cache negative result → Mark as not retracted
```

### Retraction Information Provided

For retracted articles, the system provides:

- **Retraction status**: Whether the article has been retracted
- **Retraction type**: Misconduct, error, plagiarism, etc.
- **Retraction date**: When the retraction was issued
- **Retraction DOI**: DOI of the retraction notice (if available)
- **Retraction reason**: Human-readable explanation
- **Source**: Where the retraction data was found

### Journal-Level Retraction Statistics

The system calculates comprehensive statistics for journals:

#### Risk Level Classification

Risk levels are calculated using rate-based thresholds when publication data is available, otherwise absolute count thresholds:

**Rate-Based Risk Levels** (preferred):

| Level | Overall Rate | Recent Rate | Meaning |
|-------|--------------|-------------|---------|
| **critical** | ≥3.0% | ≥4.0% | Very high (25x+ normal rate) |
| **high** | ≥1.5% | ≥2.5% | High (10x+ normal rate) |
| **moderate** | ≥0.8% | ≥1.2% | Concerning (5x+ normal rate) |
| **low** | ≥0.1% | ≥0.2% | Elevated (2-3x normal rate) |
| **note** | <0.1% | <0.2% | Within normal range |
| **none** | 0 | 0 | No retractions |

The recent rate only counts for venues with at least 10 recent publications.
Below that, a single retraction would already give a very high recent rate
(1 of 1 recent publications = 100%), so only the overall rate applies.

**Count-Based Fallback** (when publication data unavailable):

| Level | Total Count | Recent Count |
|-------|------------|--------------|
| **critical** | ≥21 | ≥10 |
| **high** | ≥11 | ≥5 |
| **moderate** | ≥6 | ≥3 |
| **low** | ≥2 | ≥2 |

The count-based levels cannot tell a small venue from a large one whose
publication volume is unknown: 25 retractions are many for a venue with
2,000 articles and few for one with 100,000. These levels are marked in the
reasoning ("by count; publication volume unknown") and with
`risk_basis: "count"` in the backend data (`"rate"` for rate-based levels).

**Baseline for comparison**: Research literature average is 0.02-0.04% retraction rate (1 per 2,500-5,000 articles).

#### Statistics Meaning

- **total_retractions**: Cumulative retracted articles (all time)
- **recent_retractions**: Retractions in last 2 years (quality trend)
- **very_recent_retractions**: Retractions in last 1 year (current trend)
- **retraction_rate**: Percentage of all articles retracted
- **recent_retraction_rate**: Percentage of recent articles retracted

### Retraction Information in Output

#### BibTeX Assessment Output

Retracted articles are clearly marked in batch assessments:

```
❌ Journal Name (predatory, confidence: 0.85) 🚫 RETRACTED
    🚫 RETRACTED: type=misconduct, date=2023-01-15
       Reason: Data fabrication and falsification
```

#### Journal Assessment Output

Journal-level retraction risk appears in reasoning:

```
⚠️ CRITICAL retraction risk: 45 retractions (18 recent) = 1.23% rate (3,654 publications)
⚠️ Moderate retraction risk: 8 retractions (2 recent) = 0.15% rate (5,300 publications)
📊 3 retraction(s): 0.05% rate (within normal range for 6,000 publications)
```

#### Summary Statistics

For BibTeX files, summary includes:
- Count of retracted articles found
- Number of articles checked (those with DOIs)
- Example: "3 retracted articles found (of 47 articles with DOIs checked)"

### Integration with Assessment Results

**BibtexEntry fields**:
- `is_retracted`: Boolean flag indicating retraction status
- `retraction_info`: Complete retraction details if retracted

**BibtexAssessmentResult fields**:
- `retracted_articles_count`: Number of retracted articles found
- `articles_checked_for_retraction`: Number of articles with DOIs

**Journal assessment**:
- Retraction statistics influence confidence scores
- High retraction rates trigger warnings in reasoning
- Risk level affects overall journal assessment

### Data Management

Retraction data is kept current through:

- **Weekly sync**: Updates local Retraction Watch database
- **On-demand queries**: Real-time Crossref API checks
- **Intelligent caching**: Reduces API load while maintaining accuracy

For implementation details, see `src/aletheia_probe/article_retraction_checker.py` and `src/aletheia_probe/backends/retraction_watch.py`.

## Data Sources

### DOAJ (Directory of Open Access Journals)

**Purpose**: Identifies legitimate open access journals
**Coverage**: 22,000+ journals with verified information
**Data**: Journal metadata, publisher verification, quality standards

**What it checks**:
- Journal is listed in DOAJ directory
- Publisher information is verified
- Meets DOAJ quality criteria

### Beall's List Archives

**Purpose**: Historical database of potentially predatory journals
**Coverage**: Archives of Beall's original list and updates
**Data**: Journal names, publisher names, identifying characteristics

**What it checks**:
- Journal appears on predatory lists
- Publisher has history of questionable practices
- Pattern matching with known predatory characteristics

### Retraction Watch

**Purpose**: Quality assessment via retraction analysis
**Coverage**: Global retraction data across disciplines
**Data**: Retraction rates, patterns, journal performance metrics

**What it checks**:
- Journal's retraction rate compared to field average
- Pattern of retractions (legitimate vs. misconduct)
- Overall journal quality indicators

### Institutional Lists

**Purpose**: Custom whitelists/blacklists from institutions
**Coverage**: Institution-specific approved/disapproved journals
**Data**: Local policies, regional preferences, subject-specific lists

**What it checks**:
- Institutional approval status
- Regional or disciplinary considerations
- Local policy compliance

## Best Practices

### For Researchers

1. **Use BibTeX for multiple journals**: Batch process entire bibliographies for efficiency
2. **Use ISSN when available**: More accurate than name matching
3. **Check during writing**: Assess journals as you add references, not just at submission
4. **Consider context**: Factor in your field and institution
5. **Verify results**: Use tool output as guidance, not absolute truth
6. **Integrate with workflow**: Use exit codes in scripts for automated checking
7. **Report issues**: Help improve accuracy by reporting problems

### For Institutions

1. **Deploy BibTeX checking**: Integrate into submission systems and review processes
2. **Configure backends**: Enable relevant sources for your needs
3. **Set appropriate thresholds**: Adjust confidence levels for your policies
4. **Regular updates**: Keep data sources current with sync commands
5. **Policy integration**: Use tool results within broader evaluation frameworks
6. **Automated workflows**: Use exit codes for systematic bibliography validation
7. **Training**: Ensure users understand tool limitations and proper usage

### For Assessment Accuracy

1. **Provide complete information**: Include ISSN, full journal name
2. **Check spelling**: Ensure journal names are spelled correctly
3. **Use official names**: Use journal's official title, not abbreviations
4. **Consider timing**: New journals may not be in indexes yet
5. **Validate edge cases**: Manually verify uncertain results

## Troubleshooting

For detailed troubleshooting information, see the **[Troubleshooting Guide](troubleshooting.md)** which covers:

- Installation and setup issues
- Data sync problems (including Git dependency issues)
- Assessment and cache issues
- Log file analysis (`aletheia-probe.log` in the log directory, Linux: `~/.local/state/aletheia-probe/log/`)
- Bug reporting guidelines

### Custom Backends

Extend the tool with custom data sources by implementing the Backend interface. See the source code in `src/backends/` for implementation examples.

### Integration with Workflows

The tool can be integrated into:
- Manuscript submission systems
- Institutional repository workflows
- Grant application review processes
- Academic policy enforcement systems

See the examples in `examples/` directory for programmatic integration examples.
