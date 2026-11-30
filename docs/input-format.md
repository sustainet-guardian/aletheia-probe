# Input format: normalized bibliography records (schema version 3)

This document describes the JSON Lines input that aletheia-probe reads for
bibliography entries that were extracted outside the tool. The tool reads
only the fields listed here. Every field that the BibTeX path of the tool
uses is part of this format.

The format is produced by a preprocessing step that reads arXiv source
archives. That step is not part of this repository.

## Files

Two files, both JSON Lines (one JSON object per line, UTF-8):

- `submissions.jsonl`: one line per submission (arXiv identifier)
- `entries.jsonl`: one line per bibliography entry. Entries are linked to
  their submission by `arxiv_id`.

A key that occurs in several bibliography files of one submission appears
once per file. Merging is not part of the format.

## Versioning

Every line has a `schema_version` field. The current value is `"3"`.

- A reader must check `schema_version` and reject a value it does not know.
- A change that adds, renames or removes a field needs a new
  `schema_version`. Adding a field is a change.

## Common rules

- A field that has no value is `null`. It is never left out.
- `field_origin` tells where a field value comes from. A missing field has
  origin `absent`.
- Output is deterministic: sorted by `arxiv_id`, then `source_file`, then `key`.

## `submissions.jsonl`

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | `"3"` |
| `arxiv_id` | string | Identifier of the submission, e.g. `2601.23279` |
| `source_archive` | string | Name of the tar archive that contains the submission |
| `source_member` | string | Name of the member file of the submission, e.g. `2601.23279.gz` |
| `main_tex` | string or null | Main TeX file, or `null` |
| `main_tex_candidates` | list of strings | All TeX files with `\begin{document}` |
| `title_raw` | string or null | Title as written in the source |
| `title_plain` | string or null | Title without LaTeX commands |
| `flags` | object | `nocite_star`, `multi_begin_document`, `multi_bibtex`, `multi_bibitem` (booleans) |
| `source_kind` | string | `bbl`, `bib`, `both` or `none` |
| `counts` | object or null | Counts as defined in the study's counting rules; `null` where not measured |
| `file_sha256` | object | SHA-256 of each source file, keyed by file name |
| `extractor_version`, `parser_version` | string | Versions of the extractor and the parser |
| `member_class` | string | `tex`, `pdf_only`, `unreadable` or `no_sources` |
| `error` | string or null | Only for read errors |

## `entries.jsonl`

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | `"3"` |
| `arxiv_id` | string | Identifier of the submission (links to `submissions.jsonl`) |
| `source_file` | string | Name of the bibliography file, e.g. `refs.bib` or `main.bbl` |
| `key` | string | Citation key |
| `cited` | boolean | `true` if a citation command names the key |
| `only_nocite` | boolean | `true` if the key is named only by `\nocite` |
| `entry_type` | string or null | BibTeX entry type in lower case, e.g. `article`; `null` for entries from `.bbl` and `\bibitem` text |
| `fields` | object | Field values (see below) |
| `field_origin` | object | Origin of each field: `structured`, `markup`, `macro`, `heuristic`, `pattern` or `absent` |
| `identity_basis` | string | `doi`, `issn`, `arxiv`, `name_only` or `none` |
| `raw_text` | string or null | Raw text of the entry, unchanged |

### `fields`

Every key below is present in every entry. A value is `null` if the source
does not give it.

Core fields (from the BibTeX or `\bibitem` text):

- `journal`, `booktitle`, `title`, `year`, `doi`, `issn`, `url`, `publisher`
- `authors`: author names as one string, joined with ` and `
- `arxiv_id`: arXiv identifier derived from the entry

BibTeX fields that the tool reads (added in version 3):

- `author`: the raw `author` field
- `journaltitle`: the raw `journaltitle` field (biblatex)
- `series`, `organization`: conference series and organization
- `isbn`: ISBN
- `howpublished`: used by the preprint check
- `eprint`: used by the preprint check
- `archiveprefix`: not read by the tool; kept for checks in the preprocessing

For entries from `.bbl` and `\bibitem` text (`.bbl` or `thebibliography`) the BibTeX-only fields
(`author`, `journaltitle`, `series`, `organization`, `isbn`, `howpublished`,
`eprint`, `archiveprefix`) are `null`.

Note on values: core fields are cleaned of LaTeX markup when they are
extracted. The BibTeX-only fields are raw BibTeX text. The tool applies its
own LaTeX cleanup when it reads them, as it does for BibTeX input.

## How the tool uses the fields

| Tool use | Field(s) |
|---|---|
| Venue name for journal entries (`article`, `periodical`, `suppperiodical`) | `journal`, then `journaltitle` |
| Venue name for conference entries (`inproceedings`, `conference`, `proceedings`) | `series`, `booktitle`, `organization` |
| Preprint check | `journal`, `booktitle`, `eprint`, `url`, `title`, `publisher`, `howpublished` |
| Identifier rule (`--require-identifier`) | `doi`, `issn` |
| Authors in output | `author` |
| Output metadata | `title`, `year`, `doi`, `issn`, `isbn`, `url`, `publisher`, `booktitle`, `series`, `organization` |

Entry types other than the ones above get state `unsupported_type`.
Entries without a venue name get state `no_venue`.

## Changes

- Version 3: added `author`, `archiveprefix`, `eprint`, `howpublished`,
  `isbn`, `journaltitle`, `organization`, `series` to `fields`. Reason: the
  BibTeX path of the tool reads these fields. Version 3 has not been produced
  before this document was written, so the list was completed in place.
- Version 2 (no longer produced): the same files, without the BibTeX-only
  fields listed above.
