# ap-arxiv2json: arXiv source archives to the input format

`ap-arxiv2json` reads arXiv source tars (the monthly `arXiv_src_YYMM_NNN.tar`
files of arXiv's bulk data) and writes the input format of `aletheia-probe
json` (`submissions.jsonl` and `entries.jsonl`, schema version 5, see
[input-format.md](input-format.md)). It is part of the package
`aletheia_refparse` and needs only that package and `pybtex`, so it can be
installed with `pip install --no-deps` plus `pybtex`.

```bash
# One directory of tars and/or slim files
ap-arxiv2json extract --input TARS --out OUT [--texmeta] [--citations] [--limit N]

# Merge the outputs of several extract runs (e.g. one per tar)
ap-arxiv2json merge MERGED OUT1 OUT2 ...

aletheia-probe json --mode collect MERGED
aletheia-probe json --mode assess --output-dir RESULTS MERGED
```

`extract` writes `submissions.jsonl`, `entries.jsonl` and `summary.json`.
With `--texmeta` and `--citations` it also writes `texmeta.jsonl` and
`citations.jsonl`, two files that `aletheia-probe` does not read (see below).
The output is sorted: submissions and texmeta by `arxiv_id`, entries by
`(arxiv_id, source_file, key)`, citations by `(arxiv_id, key)`. `merge` relies
on this and gives the same files as one `extract` run over all inputs.

Every line carries `extractor_version` (currently `schema5-0.8.3`). It changes
only when the output changes.

## Slim files

A slim file (`<tar name>.slim.jsonl.xz`) holds, for every submission of a
tar, what the extractor needs: name, size and SHA-256 of the member, the
number and size of all its files, and the content of its `.tex`, `.bib`,
`.bbl`, `.sty` and `.cls` files (as Latin-1 text, which keeps every byte).
Figures and other files are left out, so a slim file is about a tenth of the
tar. `extract` gives the same output for a tar and for its slim file.

`aletheia_refparse/arxiv/member.py` reads tar members and writes and reads
slim files. It uses the Python standard library only, so a download machine
can make slim files without the tool installed: copy that one file there and
record the commit and SHA-256 of the copy.

## Counts per submission (`submissions.jsonl`)

| Field | Meaning |
|---|---|
| `main_tex` | file name of the main file, or `null` |
| `main_tex_candidates` | all files with `\begin{document}` |
| `title_raw` | content of `\title{...}` in the main file, LaTeX as in the source |
| `title_plain` | `title_raw` without LaTeX commands |
| `flags.nocite_star` | `true` if `\nocite{*}` occurs |
| `source_kind` | `bbl`, `bib`, `both` or `none` (which bibliography files there are) |
| `bibtex_files` | `.bib` files with at least one entry |
| `bibitem_files` | `.bbl` or `.tex` bibliographies with at least one entry |
| `empty_bibtex_files`, `empty_bibitem_files` | bibliography files without any entry |
| `macro_only_bibtex_files`, `macro_only_bibitem_files` | bibliography files with macros only (e.g. `@string`) and no entry; always 0 for `\bibitem` |
| `non_bibtex_files`, `non_bibitem_files` | files with a bibliography extension that cannot be read, by kind |
| `flags.multi_bibtex`, `flags.multi_bibitem` | more than one such file has entries |
| `bibtex_entries_raw` | all entries of all `.bib` files, before merging duplicate keys |
| `bibitem_entries_raw` | all `\bibitem` entries (`.bbl`, and `thebibliography` in `.tex`), before merging |
| `bibtex_entries_max_per_file`, `bibitem_entries_max_per_file` | largest number of entries in one file of that kind |
| `cited_entries` | cited entries after merging: cited and `duplicate_of` empty |
| `duplicate_entries` | lines whose key is already in another line of the submission (`duplicate_of` set) |
| `cited_keys` | distinct keys in citation commands (after reading `\input` files) |
| `nocite_keys` | distinct keys in `\nocite` (without `*`) |
| `keys_missing_entry` | cited keys that no bibliography file has |
| `bbl_only_keys` | keys in a `.bbl` that no citation command names |
| `bbl_only_keys_nocite` | of these, named in `\nocite` |
| `bbl_only_keys_other` | of these, not explained by `\nocite` |
| `bbl_precision`, `bbl_recall` | extracted keys against the `.bbl` (only if there is one) |
| `entries_with_doi`, `entries_with_issn` | entries with a `doi` or `issn` field |
| `entry_types` | count per BibTeX entry type |

The main file is a file that no other file includes and that reaches a
`\begin{document}`. If there are several, the only one with `\title` wins;
otherwise there is none, and all files count. Submissions that are not TeX
(PDF only, unreadable) get a line with `counts` null.

**Citation commands:** a fixed list in `aletheia_refparse/citations.py`:
`\cite` and its variants (`\citep`, `\citet`, `\citealp`, `\citeauthor`,
`\citeyear`, `\citenum`, `\citetitle` and others) and the biblatex commands
(`\textcite`, `\parencite`, `\autocite`, `\footcite`, `\supercite`,
`\fullcite`, `\smartcite` and others). Formatting commands of bibliography
styles (`\citenamefont`, `\citefield`) do not count, and neither do keys with
`#` (macro parameters). Commented-out lines do not count. `\nocite{...}` is
counted separately.

**Unreadable bibliography file:** a `.bib` or `.bbl` file that the reader
cannot process.

**Precision and recall against the `.bbl`:** E = keys that are cited or named
in `\nocite`, B = keys of the `.bbl` (also an inline `thebibliography`).
Precision = |E ∩ B| / |E|, recall = |E ∩ B| / |B|. Without a `.bbl` both are
empty.

## Duplicate keys

If a key is in several lines of a submission (in a `.bib` and a `.bbl`, in two
`.bib` files or twice in one `.bbl`), exactly one line counts. The others name
the file of that line in `duplicate_of`.

The line that counts is the first by: file kind (`.bib` before
`bbl_biblatex`, `bbl_amsrefs`, `bbl_bibitem`, `tex_bibitem`); among `.bib`
files the order of `\bibliography{...}` or `\addbibresource` in the main file
(BibTeX and biber use the first definition), then the file name; within a
file, the first line. Keys are compared exactly. `duplicate_entries` counts
lines, not keys: a key with three lines has two duplicates.

`cite_count` in `entries.jsonl` is the number of citation commands that name
the key (a key twice in one command counts once; `\nocite` does not count),
0 for entries that are not cited.

A `.bbl` that holds BibTeX text is read as BibTeX, unless the submission has a
`.bib` file: then it is a copy, is not read, and is listed in
`skipped_bbl_bibtex`.

## texmeta.jsonl (`--texmeta`)

One line per submission (also PDF and unreadable ones, then `document` is
null):

- `member_bytes`: bytes of the member in the tar (compressed). `archive_files`,
  `archive_bytes`: files and bytes (uncompressed) in the member, all files
  including figures.
- `document.tex_bytes`: bytes of the `.tex` files used (`tex_files_used`).
- Body: the main file from `\begin{document}` to `\end{document}` (an
  occurrence inside a macro definition such as
  `\newcommand{\bd}{\begin{document}}` does not count) and all other used
  files; without a main file, all used files. Comments are removed.
  `body_chars`: characters of the body. `body_words`: words (runs of letters,
  also non-Latin) after removing `thebibliography`, formulas (`$…$`, `\[…\]`,
  `\(…\)`, equation, align, gather, multline, eqnarray, flalign), the
  arguments of commands without running text (citations, references, labels,
  files, URLs, begin/end) and command names. Digits do not count.
- `documentclass`: the first `\documentclass` (main file first), name and
  options. `packages`: every `\usepackage` in order, one item per package
  name, with options (at most 300). `bibliographystyles`: all
  `\bibliographystyle`. `language_commands`: `\setmainlanguage`,
  `\setdefaultlanguage`, `\selectlanguage`; a babel language is in the options
  of the package.
- `structure` (in the body): `figures`, `tables`, `equations`, `theorems`,
  `algorithms` (environments, also starred), `chapters`, `sections`,
  `subsections`, `includegraphics`, `footnotes` (commands).
- `cite_commands`: count per citation command (without star), also commands
  whose keys have no entry.
- `bibliography_files`: for each bibliography file (also skipped BibTeX
  copies) `kind`, `bytes` and `head` (the first 300 characters).

## citations.jsonl (`--citations`)

One line per cited key of a submission:

- `has_entry`: the key has an entry in a bibliography file.
- `cite_count` as in `entries.jsonl`. `group_min`: the smallest number of keys
  in a command that names the key (1 = cited alone at least once).
- `first_position`: position of the first citation in the body, 0 to 1, with
  the `\input` files read in place (`\input`, `\include`, `\subfile`, also
  starred and with names without braces).
- `first_section`: heading of the last `\chapter` or `\section` (also starred)
  before the first citation, at most 200 characters. Null means that no such
  heading comes before this citation: the document has none (only
  `\subsection`, `\paragraph` or own commands), or the citation comes before
  it (abstract, introduction without `\section`). Null is not an error.

## Known limits

- `\input` through a macro with a parameter is not resolved.
- Citation commands that are not in the list are not counted, above all
  authors' own macros.
- If the only TeX file is an empty template, the submission has a main file
  and a document class, but `body_words` is 0.
