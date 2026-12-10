# Counting results (`aletheia-probe summarize`)

`aletheia-probe summarize` counts the records that `aletheia-probe json --mode
assess` writes, so that totals over a run come from the tool and follow one
documented definition.

```bash
aletheia-probe json --mode assess --output-dir results/2601/ data/2601/
aletheia-probe summarize results/2601/ --output summary/2601/ --workers 16
```

It writes two files:

- `summary.json`: the counts over all records.
- `per_file.jsonl`: the same counts for each result file, one line per file,
  with `file`, `arxiv_id` and `source_file`. A result file holds the entries of
  one bibliography file of one submission.

The tool counts only what the records hold. Groups that need other data, such
as the arXiv subject of a submission, are made by the user: map `arxiv_id` to
a group and add up the `per_file` lines of the group. A submission with at
least one entry of a kind is a submission with a `per_file` line in which
that count is not zero.

The records must contain `list_matches`, which the tool writes since #1276
(after release 0.10.0). An assessed record without it is an error: its list matches
cannot be counted.

A line that is not JSON is counted in `bad_lines` and skipped: a file that is
still being written can end in a partial line. A finished run has
`bad_lines` 0. A record whose `record_id` occurs earlier in the same file is
counted in `duplicate_records` and skipped.

## Counts

`records` counts every record. `state` counts the records by state, for
example `assessed`, `not_cited`, `duplicate`, `unsupported_type`, `preprint`,
`no_venue` or `no_identifier`. `venue_origin` counts every record by state and
by the origin of its venue name (see [input format](input-format.md)).
`cite_count` counts the cited records (`cited` true) by `cite_count` and by
outcome: the final assessment for an assessed record, otherwise its state.

All other counts are over the assessed records (`state` `assessed`):

| Name | Counts |
|---|---|
| `final_assessment` | records by final assessment |
| `has_conflict` | records with votes for both predatory and legitimate |
| `list_match` | per negative list type (`predatory`, `hijacked`): records with and without a match on a list of that type; a match is `identifier` if one of them has strategy `issn` or `eissn`, otherwise `name_only` |
| `list_matches` | list matches by list, list type, strategy and final assessment of the record |
| `list_combinations` | records with a match on a negative list, by the set of negative lists that match |
| `list_match_confidence` | list matches by list, strategy and confidence (rounded to two places) |
| `backends` | backend results by backend, status and assessment |
| `issn_origins` | records by the set of origins of the ISSNs the backends got (`citation`, `doi`, `name`; empty: no ISSN) |
| `doi_venue` | records by final assessment, whether the venue of the cited DOI is known, and whether it conflicts with the venue name |
| `identifiers` | records by whether the entry gives an ISSN (`issn` or `eissn` field) and a DOI |

Each of these is a list of rows: the key fields and `n`, largest `n` first.

### Predatory and hijacked list match

A record has a **predatory list match** if at least one of its list matches
(`list_matches`) is on a list of type `predatory`, and a **hijacked list
match** if one is on a list of type `hijacked`. These are the only negative
list types. A list match means that the venue name or an ISSN of the entry is
on the list; it is not a verdict. The final assessment weighs all lists and
other sources, so many records with a list match are assessed `legitimate` or
`unknown`.

The counts replace the term "broad" of the arXiv 2025 study, which counted
records with a non-empty `predatory_list_hits`. That field holds only lists
whose result is `predatory`, so the hijacked lists were not part of it. The new
names say what is counted: a match on a list, not a citation of a predatory
venue.

`identifier` and `name_only` tell how the match was made. Strategy `issn` or
`eissn` matches an ISSN of the citation or of its DOI. `normalized_name`,
`venue_key`, `aliases` and `name_issn` (an ISSN the tool found through the
venue name) rest on the name alone.

## Venue tables

`venues` has one table per class, over the assessed records:

| Class | Records |
|---|---|
| `predatory` | final assessment `predatory` |
| `predatory_list_match` | a predatory list match |
| `hijacked_list_match` | a hijacked list match |
| `suspicious` | final assessment `suspicious` |

A row has the venue name in lower case with single spaces (`venue`), its most
frequent spelling (`spelling`), the number of records (`entries`) and of result
files with at least one such record (`files`). The tables are complete. In
`per_file.jsonl` a table maps the venue to its number of records.

## Classes of a single record

Scripts that group records by data the tool does not have, such as the place
of a citation in the text, can use the same definitions:

```python
from aletheia_probe.cli_logic.summarize import record_classes

classes = record_classes(record)  # one record of json --mode assess
classes.predatory_list_match      # "identifier", "name_only" or None
classes.hijacked_list_match       # the same for hijacked lists
classes.negative_lists            # sorted names of the matching negative lists
classes.predatory, classes.suspicious
classes.venue_classes()           # the venue tables the record is counted in
```

A record that is not assessed has no class.
