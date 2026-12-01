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
  "processing_time": 1.23
}
```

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

The tool looks for configuration files in this order:
1. File specified by `--config` option
2. `.aletheia-probe/config.yaml`
3. `./config/config.yaml`
4. `~/.config/aletheia-probe/config.yaml`
5. `/etc/aletheia-probe/config.yaml`

### Basic Configuration

Create `./.aletheia-probe/config.yaml`:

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
    config:
      gitlab_base_url: "https://gitlab.com"
      project_id: "your_project_id"
```

## Venue Acronym Management

The venue acronym expansion system automatically expands abbreviations for journals and conferences to their full names during assessment. This improves matching accuracy when processing bibliographic data where venues may be referenced by common acronyms like "ICSE" (International Conference on Software Engineering), "JMLR" (Journal of Machine Learning Research), or "NIPS" (Neural Information Processing Systems).

### How Acronym Expansion Works

When you query a journal or conference name, the system automatically:

1. **Detects acronyms**: Identifies when input appears to be an acronym (short, mostly uppercase)
2. **Database lookup**: Searches the local acronym database for known expansions
3. **Expands for matching**: Uses the full conference name for better backend matching
4. **Preserves original**: Tracks the original acronym in `acronym_expanded_from` field

The acronym database is only changed by explicit commands (`acronym sync`, `acronym import`, `acronym add`, `acronym clear`); an assessment never writes to it, so the same dataset always gives the same results.

**Example workflow:**
```bash
# User queries an acronym
aletheia-probe conference "ICSE"

# System automatically expands to "International Conference on Software Engineering"
# Backend searches use the full name for better results
# Output shows: acronym_expanded_from: "ICSE"
```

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

3. **One acronym path for all commands**
   - `journal`, `conference` and `bibtex` assess a venue string the same way.
   - If the first result is `UNKNOWN` or not confident, the name is looked up in the acronym table (acronym, variant, then ISSN) and assessed once more with the expanded name; the more confident result is kept.
   - `--no-acronyms` turns this retry off; `--confidence-min` sets the minimum acronym dataset confidence for it.

4. **ISSN enrichment and verification**
   - Crossref/OpenAlex checks are always attempted during normalization/lookup enrichment.
   - External API failures are non-fatal (execution continues), but unresolved ISSN mappings are not promoted to strong candidates.

### Automatic vs Manual Acronym Management

**Automatic expansion** happens during assessment:
- Input normalization checks if query looks like an acronym
- Local database provides expansions for better matching
- The acronym table is only read; assessments never add mappings

**Manual management** allows database control:
- Pre-populate common acronyms for your field
- Correct automatic mappings
- Add institution-specific abbreviations
- View and clear stored mappings

### Benefits

- **Better Matching**: Full names improve backend search accuracy
- **Standardization**: Consistent conference naming across bibliographic data
- **Automation**: Reduces manual effort in processing conference references
- **Transparency**: Original acronyms preserved in assessment results

### Available Commands

The `aletheia-probe acronym` command group provides the following subcommands for managing venue acronyms (both journals and conferences):

#### Show Database Status

```bash
# Check if acronym database has entries
aletheia-probe acronym status
```

Displays basic information about the acronym database, including total count of stored mappings.

#### Display Statistics

```bash
# Show detailed database statistics
aletheia-probe acronym stats
```

Provides detailed statistics including:
- Total number of acronym mappings
- Most recently used acronym
- Oldest entry in database
- Usage timestamps

#### List All Mappings

```bash
# List all acronym mappings
aletheia-probe acronym list

# List with pagination
aletheia-probe acronym list --limit 10
aletheia-probe acronym list --limit 20 --offset 50
```

Shows all stored acronym mappings with details:
- Acronym and full conference name
- Source of the mapping (automatic detection vs. manual entry)
- Creation and last-used timestamps
- Normalized name for internal processing

#### Add Manual Mapping

```bash
# Add a new conference acronym mapping
aletheia-probe acronym add "ICSE" "International Conference on Software Engineering" --entity-type conference

# Add a journal acronym mapping
aletheia-probe acronym add "JMLR" "Journal of Machine Learning Research" --entity-type journal

# Add with custom source attribution
aletheia-probe acronym add "NIPS" "Neural Information Processing Systems" --entity-type conference --source "manual-2024"
```

Manually adds acronym mappings to the database. The `--entity-type` parameter is required and specifies the type of venue:
- `journal` - For journal acronyms
- `conference` - For conferences, workshops, symposia, and proceedings
- Other VenueType values as needed

Useful for:
- Pre-populating common acronyms
- Correcting automatic mappings
- Adding institution-specific acronyms
- Distinguishing between journals and conferences with the same acronym

#### Clear Database

```bash
# Clear all mappings (with confirmation prompt)
aletheia-probe acronym clear

# Clear without confirmation prompt
aletheia-probe acronym clear --confirm
```

Removes all acronym mappings from the database. Use with caution as this action cannot be undone.

### Usage Examples

**Building an acronym database:**
```bash
# Start with empty database
aletheia-probe acronym status

# Add common computer science conferences
aletheia-probe acronym add "ICSE" "International Conference on Software Engineering" --entity-type conference
aletheia-probe acronym add "FSE" "Foundations of Software Engineering" --entity-type conference
aletheia-probe acronym add "ASE" "Automated Software Engineering" --entity-type conference

# Add journal acronyms
aletheia-probe acronym add "JMLR" "Journal of Machine Learning Research" --entity-type journal
aletheia-probe acronym add "PLOS" "Public Library of Science" --entity-type journal

# Check what was added
aletheia-probe acronym list --limit 10

# View statistics
aletheia-probe acronym stats
```

**Managing existing mappings:**
```bash
# See current database size
aletheia-probe acronym status

# List recent entries
aletheia-probe acronym list --limit 10

# Clear outdated mappings if needed
aletheia-probe acronym clear --confirm
```

### Integration with Assessment

The acronym database integrates automatically with journal assessment workflows. When processing bibliographic data, the tool uses stored mappings to expand conference acronyms, improving the accuracy of conference name matching and assessment.

For implementation details, see `src/aletheia_probe/cli.py`.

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

2. **Crossref API** (real-time)
   - Queries Crossref metadata for retraction notices
   - Looks for 'update-by' and 'update-to' fields
   - Used as fallback when local database doesn't have the article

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
- Log file analysis (`.aletheia-probe/aletheia-probe.log` in current directory)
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
