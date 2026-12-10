# Input format: normalized bibliography records (schema version 5)

This document describes the JSON Lines input that aletheia-probe reads for
bibliography entries that were extracted outside the tool. The tool reads
only the fields listed here. Every field that the BibTeX path of the tool
uses is part of this format.

`ap-arxiv2json` produces the format from arXiv source archives (see
[arxiv2json.md](arxiv2json.md)), `ap-bib2json` from `.bib` files (one
submission per file, see the [user guide](user-guide.md)).

## Files

Two files, both JSON Lines (one JSON object per line, UTF-8):

- `submissions.jsonl`: one line per submission (arXiv identifier)
- `entries.jsonl`: one line per bibliography entry. Entries are linked to
  their submission by `arxiv_id`.

A key that occurs in several bibliography files of one submission appears
once per file. Exactly one of these lines counts; the others name it in
`duplicate_of` (see `entries.jsonl`).

The `json` command reads a directory that contains both files:
`aletheia-probe json --mode assess --output-dir OUT DIR` (see the user guide).

## Versioning

Every line has a `schema_version` field. The current value is `"5"`.

- A reader must check `schema_version` and reject a value it does not know.
- A change that adds, renames or removes a field needs a new
  `schema_version`. Adding a field is a change.

## Common rules

- A field that has no value is `null`. It is never left out.
- `field_origin` tells where a field value comes from. A missing field has
  origin `absent`. In BibTeX, origin `macro` means that the value came through
  a `@string` macro or a month name (`jan`). A macro that is not defined gives
  `null` with origin `absent`, because its value cannot be known.
- Output is deterministic: sorted by `arxiv_id`, then `source_file`, then `key`.

## `submissions.jsonl`

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | `"5"` |
| `arxiv_id` | string | Identifier of the submission, e.g. `2601.23279`. For a PDF-only member the identifier has no `.pdf` suffix. |
| `source_archive` | string | Name of the tar archive that contains the submission |
| `source_member` | string | Name of the member file of the submission, e.g. `2601.23279.gz`, or `2601.00001.pdf` for a PDF-only member (the archive member is not gzipped) |
| `source_member_sha256` | string | SHA-256 of the member file as it is in the archive |
| `main_tex` | string or null | Main TeX file, or `null` |
| `main_tex_candidates` | list of strings | TeX files that no other file includes and that reach a `\begin{document}`, in themselves or in an included file (the document start is often in an included template). If every file is included by another, the files with their own `\begin{document}`. |
| `title_raw` | string or null | Title as written in the source |
| `title_plain` | string or null | Title without LaTeX commands |
| `flags` | object | `nocite_star`, `multi_begin_document`, `multi_bibtex`, `multi_bibitem` (booleans). All `false` if the member has no TeX sources. |
| `source_kind` | string | `bbl`, `bib`, `both` or `none` |
| `counts` | object or null | Counts as defined in the study's counting rules; `null` where not measured |
| `file_sha256` | object | SHA-256 of each source file, keyed by file name |
| `files` | list of objects | One object per bibliography file: `file`, `kind` (`bib`, `bbl_biblatex`, `bbl_amsrefs`, `bbl_bibitem` or `tex_bibitem`), `entries` (count), `error` (string or `null`) |
| `skipped_bbl_bibtex` | list of strings | `.bbl` files that contain BibTeX source (text starts with `@`) and were not read because the submission has a `.bib` file; such a file is a copy. Empty list if there is none, also for members without TeX sources. |
| `tex_files_used` | list of strings | TeX files reached from the main file by `\input`, `\include` or `\subfile`. All TeX files if there is no main file. |
| `extractor_version`, `parser_version` | string | Versions of the extractor and the parser |
| `member_class` | string | `tex`, `pdf_only`, `unreadable` or `no_sources` |
| `error` | string or null | Read error of the member, or `null`. Always present. |

`skipped_bbl_bibtex` is in every line (an empty list if there is none) and explains a
`.bbl` file that is missing from `files`. A
`.bbl` file is a BibTeX copy when its text starts with `@` and the submission
also has a `.bib` file. The entries of the `.bib` file are read instead, so
the copy is not read again. A `.bbl` file that starts with `@` in a submission
without a `.bib` file is read as a BibTeX file, with kind `bib`, and is listed
in `files`.

## `entries.jsonl`

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | `"5"` |
| `arxiv_id` | string | Identifier of the submission (links to `submissions.jsonl`) |
| `source_file` | string | Name of the bibliography file, e.g. `refs.bib` or `main.bbl` |
| `key` | string | Citation key |
| `cited` | boolean | `true` if a citation command names the key |
| `only_nocite` | boolean | `true` if the key is named only by `\nocite` |
| `cite_count` | integer | Number of citation commands that name the key (a key named twice in one command counts once; `\nocite` does not count). `0` if the key is not cited. |
| `duplicate_of` | string or null | `null` for the line of the key that counts. For every other line with the same `arxiv_id` and `key`: the `source_file` of the line that counts (its own file if the key occurs twice in it). |
| `entry_type` | string or null | Entry type in lower case, e.g. `article`. Set for `.bib` entries and for biblatex `.bbl` entries (from `\entry`). `null` for `\bibitem` text and for `thebibliography`. |
| `fields` | object | Field values (see below) |
| `field_origin` | object | Origin of each field: `structured`, `markup`, `macro`, `heuristic`, `pattern` or `absent` |
| `identity_basis` | string | `doi`, `issn`, `arxiv`, `name_only` or `none` |
| `raw_text` | string or null | Raw text of the entry, unchanged |

Which line counts when a key has several lines in one submission: the first
in this order. A `.bib` file comes before every other file, because its fields
are structured; then `bbl_biblatex`, `bbl_amsrefs`, `bbl_bibitem`,
`tex_bibitem`. Among `.bib` files the order of `\bibliography{...}` in the main
file decides (as in BibTeX, which uses the first definition), then the file
name. Within one file the first line counts. Keys are compared exactly.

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

`bbl_amsrefs` is a `.bbl` written by the amsrefs package (`\begin{biblist}` with
one `\bib{key}{type}{...}` command per entry). Each command is read as a BibTeX
entry of the given type. Repeated `author` or `editor` fields are joined with
` and `. A `date` field that starts with a year is read as `year` when the entry
has no `year`. `raw_text` is the original `\bib` command. `extraction_method` is
`amsrefs`.

For entries from `.bbl` and `\bibitem` text (`.bbl` or `thebibliography`) the BibTeX-only fields
(`author`, `journaltitle`, `series`, `organization`, `isbn`, `howpublished`,
`eprint`, `archiveprefix`) are `null`.

Note on values: core fields are cleaned of LaTeX markup when they are
extracted. The cleanup removes braces, `~` and the escapes `\&`, `\%`, `\_`,
`\$`, `\#`; it turns accent commands into the accented letter (for example
`\"u` becomes `ü`, `\'\i` becomes `í`); and it turns `\ss`, `\o`, `\O`,
`\ae`, `\AE`, `\oe`, `\OE`, `\aa`, `\AA`, `\l`, `\L` into the letter they
stand for when they are part of a word (`Preu{\ss}ischen`); alone they stay
macros, because astronomy bibliographies use `\aa` for a journal. A dotless
`\i` or `\j` without an accent becomes `i` or `j`. A line break `\\`, a
control space `\ ` and `\textbackslash`, `\textbar`, `\textquotesingle`
become a space, `\`, `|` and `'`. A LaTeX text command with a braced argument
is replaced by the text of its (last) argument: `\emph{talk}` becomes `talk`,
`\href{url}{text}` becomes `text`. `\color`, `\hspace` and `\vspace` are
removed with their argument. Any other command with a braced argument is taken
for a macro of the document and stays, apart from its argument
(`\FOCS{1997}` becomes `\FOCS 1997`); a command with an empty argument
(`\apj{}`) stays a macro. Other macros stay as they are. The BibTeX-only
fields are raw BibTeX text. The tool reads every field, and `.bib` files in
`bibtex` and `mass-eval`, with the same cleanup (`aletheia_refparse.bibtex.clean_latex`);
it then removes math mode and expands the macros that are left.

`authors` is `null` when the entry has no author names (never an empty string).

For `\bibitem` text, `title` is taken from `\bibinfo{title}{...}` markup
(origin `markup`) and is `null` otherwise. `booktitle` is not extracted and is
`null`. `journal` is taken from markup only (origin `markup` or `macro`): italic
text, `\bibinfo{journal}` or a journal macro such as `\apj`. If none of these
matches, `journal` is `null`. No guessing from the position of the text is done.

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

An entry with `entry_type` null (`\bibitem` text) is read as an `article`
when its `journal` has origin `markup` or `macro`; otherwise it gets state
`unsupported_type`. Its output record has `entry_type_inferred` true.
Every output record has `venue_origin`, the `field_origin` of the field the
venue name was taken from (null if there is none), so that an analysis can
count such entries separately.
