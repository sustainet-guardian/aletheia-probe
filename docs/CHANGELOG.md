# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `aletheia-probe summarize` counts the records of `json --mode assess`: states, final assessments, conflicts, predatory and hijacked list matches (through an identifier or the name only), matches per list by strategy and verdict, combinations of lists, confidence of list matches, backend results, ISSN origins, DOI venues, identifiers, `cite_count`, `venue_origin` and complete venue tables. It writes the totals (`summary.json`) and the same counts per result file (`per_file.jsonl`), so groups such as an arXiv subject are sums of `per_file` lines. Before, every total was computed by a script outside the tool, with its own definitions. "Predatory list match" and "hijacked list match" replace the term "broad" of the arXiv 2025 study, which was easily read as "cites a predatory venue"; on the develop set the predatory list matches are the same 964 records as "broad", and 7 of the 10 hijacked list matches were not part of it. The definitions are in `docs/summarize.md`; `record_classes()` gives the classes of a single record to scripts that group records by other data (#1279) It refuses records written before `list_matches` existed (#1276), whose list matches it would count as none.
- `ap-bib2json` converts `.bib` files, or directories of them, into the input format of `aletheia-probe json` (schema version 5), one submission per file. Before, a directory of `.bib` files could be assessed with `mass-eval` only, not with `json`. The entries are read by the same code as in `ap-arxiv2json`, so both commands give the same entry lines for a `.bib` file (#1282).
- `ap-arxiv2json` converts arXiv source tars, or slim files made from them, into the input format of `aletheia-probe json` (`submissions.jsonl` and `entries.jsonl`, schema version 5); `--texmeta` and `--citations` also write `texmeta.jsonl` and `citations.jsonl`, and `ap-arxiv2json merge` merges the outputs of several tars. Before, the extractor was a set of scripts in the repository of the arXiv study (`build_schema2.py`, `member.py`, `texmeta.py`, `merge_chunks.py`), so the format was specified here but produced elsewhere. The code moved unchanged (extractor `schema5-0.8.2`): on the first 10 tars of 2601 and the 120 tars of the development set (odd months 2016–2025) all output files are byte-identical to the scripts' output. It is in the package `aletheia_refparse` and needs only `pybtex`; `aletheia_refparse/arxiv/member.py` uses the standard library only, so a download machine can make slim files without the tool installed. The counting rules are in `docs/arxiv2json.md` (#1283).
- Assessment results name every list entry a venue matched (`list_matches` in the JSON output of `journal`, `conference` and `bibtex` and in the records of `json` and `mass-eval`; a "List Matches" section in the text output, in `bibtex` with `--verbose`). Each item gives the list, what the list says (`list_type`, e.g. `predatory`, `hijacked`, `legitimate`), how the name was matched (`issn`, `normalized_name`, `venue_key`, `aliases`) and the matched entries with name, ISSN, eISSN, publisher and URLs. When a lookup matches several entries of one list, all of them are listed; before, the first was used and the others appeared only in a log warning. Lists can hold different venues of the same name: "International Conference on Machine Learning" matches DBLP (dblp.org/db/conf/icml/), CORE and an entry of the KSCIEN predatory conference list (machinelearning.cmesociety.com), and "PODS '22: International Conference on Management of Data" matches three DBLP venues (PODS, DaMoN, COMAD) by venue key. The assessment itself does not change (#1276).
- The cache can be kept on a PostgreSQL server instead of the SQLite file: `cache.backend: postgresql` (or `ALETHEIA_PROBE_CACHE_BACKEND=postgresql`), the connection string in `ALETHEIA_PROBE_CACHE_PG_DSN`, and the driver from the new `postgresql` extra. SQLite stays the default, and without the setting nothing changes. SQLite lets one process write at a time, and with `--workers N` all workers write assessment results to the cache. The tool creates its tables on the server on first use. Each process keeps `cache.pg_pool_size` connections (default 4) and prepares each statement once per connection. On 1,000 submissions of the arXiv 2601 test data (478,936 entries, `--cited-only`, 16 workers), `json --mode assess` took 70 s instead of 103 s from the same cache content, with the same assessments. `db migrate` and `db reset` work on the SQLite file only. Server requirements are in `docs/postgresql-cache.md` (#1268).
- `json` and `mass-eval` have a new option `--workers N`: N processes assess the bibliography files in parallel, each one file at a time; before, a run used one CPU core. The main process keeps the state file and merges each file's progress and counters when its worker returns it, so `--resume` works as before; a file interrupted in a worker starts again from its last saved progress, and records already written are not written twice. Each worker writes its own log file, `aletheia-probe.worker<N>.log` next to `aletheia-probe.log`, rotated like it (sending the records to the main process cost more CPU time than the assessment). On 1,000 submissions of the arXiv 2601 test data (478,936 entries, `--cited-only`, `--log-level info`, local OpenAlex/Crossref/OpenCitations) `json --mode assess` takes 404 s with one process, 154 s with 8, 86 s with 16 and 80 s with 32 workers, with the same records. Each worker has its own connection pools to the local platforms; the number of workers times the pool size (`OPENALEX_PG_POOL_MAX` etc., 10 by default) must stay below each server's `max_connections` (#1264).
- Global option `--log-level` (`debug`, `info`, `warning`; default `debug`) for the log file. The file used to get every DEBUG message, several per entry; in `json` and `mass-eval` runs building and writing them took about a third of the CPU time. On 150 submissions of the arXiv 2601 test data (94,335 entries, `--cited-only`), `json --mode assess` with `--log-level info` takes 124 s instead of 149 s, the log file has 91,433 instead of 471,418 lines, and the records are the same. The console output does not change (#1262).
- `json --cited-only` leaves out the entries that are not cited: such a line gets state `not_cited`, is not assessed (and not collected) and its record is still written, so the output has one record per line. In the arXiv test data of January 2026, 2,574,922 of 3,075,108 lines (84%) are not cited, 1,971,288 of them in 32 files with more than 5,000 entries (#1243).
- `aletheia_refparse.citations.analyze` now gives details about the citation commands: for each cited key the smallest number of keys in a command that names it (`cite_group_min`), the position of its first citation in the document body (`first_cite_position`, 0 to 1, `\input` files read in place) and the `\chapter` or `\section` heading above that citation (`first_cite_section`); and for the submission the number of uses of each command name (`cite_commands`, also commands without a key that has an entry). These values can only be measured from the TeX source (#1251).
- `aletheia_refparse.citations.analyze` now counts, for each cited key, the citation commands that name it (`TexAnalysis.cite_counts`). A key named twice in one command counts once; commented-out citations and `\nocite` do not count. The arXiv preprocessing needs this count per entry, and it can only be measured from the TeX source (#1241).
- The DOI of a cited journal article now identifies its venue (`bibtex`, `mass-eval`, `json`): OpenAlex is asked in batches of 50 DOIs, Crossref for DOIs that OpenAlex does not know or knows only in a repository such as arXiv; `OPENALEX_MODE` and `CROSSREF_MODE` select API or local platform (the local adapters need a `get_works_by_dois` method; without it the source is skipped with one warning). The venue's ISSNs reach the backends like an ISSN of the entry, so an entry whose venue name does not resolve can be assessed by its DOI. If the venue name resolves to a venue that shares no ISSN with the DOI's venue, the assessment is blocked with "DOI venue mismatch", and `doi_venue_conflict` is set in the result and in `mass-eval`/`json` records, which also carry `doi_venue`. Conference entries are left out (a proceedings DOI often names a book series such as LNCS). Answers are cached in the new `doi_venues` table (schema version 9; delete the cache database and sync again). On a sample of 17,898 journal entries with a DOI from the arXiv 2601 test data (local OpenAlex snapshot 2026-10-14), 17,581 (98.2%) get a venue with ISSN from OpenAlex; of the 4,397 entries that also give an ISSN, 45 (1.0%) share none with the DOI's venue, mostly translated or renamed journals ("Zeitschrift für Physik" → "The European Physical Journal A", Russian journals and their English editions) (#1157).
- Added the `json` command, which assesses normalized bibliography records (`submissions.jsonl` and `entries.jsonl`, schema version 4, see `docs/input-format.md`) like `mass-eval` assesses `.bib` files: `collect` and `assess` phases with checkpoint and resume, one output file per bibliography file of a submission. Each line is classified by the same code as a BibTeX entry; on 24,296 `.bib` entries of the arXiv 2601 test data that pybtex reads strictly from their raw text, state and venue name agree with the BibTeX path in all but 15 entries, where the preprocessing already changed the field. An unknown `schema_version` stops the run before any entry is processed. Output records also carry `arxiv_id`, `source_file`, `cited` and `only_nocite` (#1156).
- Added the ACL Anthology as an `ap-acronym` source (`ap-acronym extract acl`): the venue series of its `venues.json` with their acronyms and full names, counted per volume of the BibTeX export, with the volume titles as further names. The anthology is CC BY 4.0, so this evidence is for research datasets only; `build --license CC0-1.0` leaves it out. It gives 519 venues; ACL, EMNLP, COLING, LREC and EACL then have evidence from three sources, NAACL and TACL from two.
- Added `ap-acronym`, a separate tool for building venue acronym datasets from open data (`docs/acronym-dataset-builder.md`). It extracts evidence that a source names an acronym together with a venue, from the DBLP dump and the OpenAlex sources snapshot (both CC0), and builds a dataset that keeps every venue of an acronym with its evidence per source; editions fall together through `venue_key`. Every evidence line carries its license, so a public (CC0 only) and a research dataset come from the same evidence. A report lists ambiguous acronyms and acronyms whose sources name different venues. On the DBLP dump downloaded 2026-11-29 and the OpenAlex snapshot 2026-10-14 it yields 23,523 acronyms with 30,717 venues; 3,710 acronyms have more than one venue.
- Added `scripts/venue_resolution_benchmark.py`, which measures how well venue names alone resolve to the right venue. The reference answer comes from each entry's DOI via Crossref, so no hand-maintained answer list is needed; it is the baseline for the venue-name and acronym work (#1136–#1139, #1148, #1160).
- Added CryptoBib as a legitimate-list backend (`cryptobib`) for cryptography venues: the volume names of the venue series it curates are synced weekly, in all four of its abbreviation levels. Before, only 81 of the 1,395 full CryptoBib venue names (5.8%) matched any legitimate list; CRYPTO, EUROCRYPT, CHES, CCS, NDSS and STOC among 51 of 62 series matched none (#1106).
- Added DOAJ's change log of journals withdrawn for not adhering to best practice as a quality indicator (`doaj_withdrawn`). It does not vote: a match by ISSN is reported in the reasoning, together with "listed in DOAJ again" when DOAJ lists the journal today. The arXiv 2025 evaluation showed that as a predatory-list vote this source would override 2,543 legitimate verdicts, and that 16% of the withdrawn journals are reinstated (#1143).
- Added the ACL Anthology as a legitimate-list backend (`acl_anthology`): the titles of all proceedings volumes, the journals and the venue series of the anthology are synced weekly from its BibTeX export and venue list. In the arXiv 2025 evaluation this source would have moved 66,144 cited references from `unknown` to `legitimate` without contradicting any existing verdict (#1103).

### Changed

- The UGC-CARE cloned journal lists (`ugc_care_cloned`, `ugc_care_cloned_group2`) have list type `hijacked` instead of `predatory`. A cloned entry carries the title and ISSN of the original journal, so a citation of the original matched the list as a predatory venue: in the arXiv 2601 test data, 4 records of the regular Journal of Systems Engineering and Electronics (ISSN 1004-4132) were assessed `predatory` mainly through this list. Like the KSCIEN hijacked journal list, a match is now reported in `list_matches` and counted by `summarize` as a hijacked list match, but it is no vote for `predatory`. With #1299, those 4 records are `legitimate`. (#1298).
- A match through an ISSN that the tool found through the venue name is now reported with the strategy `name_issn` (in `successful_strategy` and `list_matches[].strategy`) and scored as a name match: its confidence is at most 0.95, the confidence of a normalized-name match, instead of 1.0. Before, such a match was reported as `issn`, the same as a match through an ISSN of the citation or of its DOI, so a count of matches by strategy took a name match for an ISSN match, and every backend that matched the ISSN counted it with full confidence. Each ISSN of a query now carries its origin (`citation`, `doi` or `name`); the records of `json` list them in the new field `issn_origins`. `issn` and `eissn` of a record now hold the values of the entry only; before, they were filled from Crossref or OpenAlex data when the entry had none (#1281).
- The `mass-eval` command is removed. It assessed `.bib` files with the same code as `json`, but with its own options and documentation. `.bib` files are now converted with `ap-bib2json` and assessed with `json`: on 40 real `.bib` files from 2601, the two ways gave the same 6,395 records and the same verdict for 5,019 of the 5,020 assessed entries; the one difference comes from reading the venue name, where `ap-bib2json` resolves `{\'\i}`. `json` has the options of `mass-eval` except `--relax-bibtex`, which only concerned parsing. The default file names of `json` are unchanged (its collect dedupe file is still called `mass-eval-collect-cache.keys`), so `json` runs resume as before. The shared engine stays in `cli_logic/mass_eval.py` (#1285).
- The standalone commands `bib2jsonl`, `bibitem2jsonl` and `bbl2jsonl` are now `ap-bib2jsonl`, `ap-bibitem2jsonl` and `ap-bbl2jsonl`, like `ap-acronym`: every standalone tool of aletheia-probe starts with `ap-`, so the names show where a command comes from and do not clash with commands of other packages. The old names are gone (#1284).
- The cache code no longer uses SQL that only SQLite understands (`INSERT OR REPLACE`, `INSERT OR IGNORE`, `lastrowid`, `GROUP BY` with columns outside the group). An upsert now updates the row in place and resets the columns `INSERT OR REPLACE` reset, so the stored values are the same. The names and name keys of a journal found in a list (`all_names`, `name_keys` in `source_data`) are now sorted; before, their order followed the query plan. A search by venue key uses `UNION` instead of `OR`, so PostgreSQL uses both indexes there (0.4 ms instead of 117 ms per search) (#1268).
- `json` and `mass-eval` (`--mode assess`) write their output records in batches: the records are buffered and written together with each checkpoint, and in between once 1,000 are pending, one write per output file. Before, each record was handed to a thread that opened the output file, appended one line and closed it again, which kept the event loop busy. The state file is still written only after the records it counts. On 150 submissions of the arXiv 2601 test data (94,335 entries, `--cited-only`), `json --mode assess` takes 78–85 s instead of 148–150 s with the same records (#1263).
- The normalized input is now schema version 5 (`docs/input-format.md`); `json` rejects version 4. Each line of `entries.jsonl` carries `duplicate_of` and `cite_count`. When a key has several lines in one submission (for example in a `.bib` and its `.bbl`), exactly one counts and the others name its file in `duplicate_of`; `json` does not assess such a line, gives it state `duplicate` and writes the record. `cite_count` (citation commands that name the key) and `duplicate_of` are copied to the output records. `submissions.jsonl` documents `skipped_bbl_bibtex`. Before, both lines were assessed: in the arXiv test data 53,758 keys in 1,082 submissions of January 2026 (10.7% of the cited entries) and 38.0% of the cited entries of January 2025 were counted twice (#1242).
- `json` now assesses `\bibitem` entries (`entry_type` null) as journal articles when their `journal` comes from markup or a journal macro (`field_origin` `markup` or `macro`); before, every entry without entry type got `unsupported_type`. Output records also carry `entry_type_inferred` and `venue_origin`, the `field_origin` of the field the venue name was taken from, so that an analysis can count these entries separately. In the arXiv 2601 test data (schema4b) 37,585 such lines (36,548 cited, 7.3% of all cited lines) were not assessed; now 35,970 are assessed, 1,384 are preprints and 231 need a current cache for their acronym. Lines without such a journal stay `unsupported_type` (128,102 in 2601) (#1215).
- A venue with predatory and legitimate evidence of exactly equal weight is now `suspicious` ("predatory and legitimate evidence of equal weight") instead of `legitimate` with the reason "stronger legitimate evidence". Example: "International Conference on Machine Learning" with only the cached backends, where `core_conferences` (legitimate) and `kscien_predatory_conferences` (predatory, a conference of the same name) both match with 0.95; with OpenAlex online it stays `legitimate`. In the arXiv 2601 test data, 17,844 of 2,688,220 entries with a venue name (3,381 cited) have a venue key that both a predatory and a legitimate list contain; the most frequent are "International Conference on Natural Language Processing", "International Conference on Machine Learning" and "International Conference on Software Engineering", each matched by `kscien_predatory_conferences` and one legitimate list (#1161).
- Reading BibTeX fields is about 5 times faster: the LaTeX accent patterns are compiled once instead of about 230 times per field value, and a value without a backslash skips them. On 3,000 entries of the arXiv 2601 test data, classification took 3.8 s instead of 19.3 s (about 1.3 ms instead of 6 ms per entry); on 464,384 field values the result is unchanged. This affects `bibtex`, `mass-eval` and `json` (#1206).
- The tool keeps its files in the user directories of the operating system instead of `.aletheia-probe/` in the current working directory, so running it from another directory no longer uses another, empty cache. On Linux: configuration in `~/.config/aletheia-probe/`, cache database and the DOAJ and Scopus files in `~/.local/share/aletheia-probe/`, the DBLP dump in `~/.cache/aletheia-probe/`, logs in `~/.local/state/aletheia-probe/log/` and `mass-eval`/`json` state in `~/.local/state/aletheia-probe/`; macOS and Windows use their own user directories (via `platformdirs`, a new dependency). If `ALETHEIA_PROBE_HOME` is set, all files are in that one directory, with the layout of the former `.aletheia-probe/`. `config.yaml` is read only from the configuration directory or from `--config`; the working directory, `./config/` and `/etc/aletheia-probe/` are no longer searched. See `docs/configuration.md#files-and-directories` (#1173).
- Changed the venue benchmark (`scripts/venue_resolution_benchmark.py`) to take its reference answers from a local database of the Crossref public data file instead of the Crossref API: `reference` looks up all DOIs of a test set in batches (1,000 DOIs in under 10 s instead of at least 17 min at one API request per second) from one fixed snapshot (March 2026), so test sets can be larger and the answers no longer change between runs. Each answer also lists the other ISSNs of its journal title, those under which the same publisher published works whose most frequent container title is the same; a match with one of them is `correct`. This replaces the `venue_key` rule for journals that changed their ISSN (#1179): Physical Review A, B, D and E and Journal of Geophysical Research: Solid Earth are now `correct` instead of `plausible`, and a match with another ISSN is `wrong` even under the same title. In test set 2601, 3 venue strings become `correct`; 4 NAACL 2019 venue strings become `doubtful`, because the snapshot has their proceedings title cut to "Proceedings of the 2019 Conference of the North"; 1 DOI is not in the snapshot. `reference --cache` and `--mailto` are replaced by `-o`; `reference` needs `psycopg`.
- The acronym database now holds every venue an acronym stands for, as built by `ap-acronym`: each venue with its evidence per source, the venue keys of all its names and its ISSNs. Before, it held exactly one name per acronym and venue type, so a dataset could not express that "CCS" stands for several venues, and other names of a venue matched only in exactly the stored spelling; they now match by `venue_key`. `lookup` reports a venue's share of the evidence as confidence.
- `acronym import` and `acronym sync` read only the `ap-acronym` dataset format and reject other files, including the 2025 `venue-acronyms` dataset. `acronym sync` downloads the latest release of `sustainet-guardian/venue-acronyms-2026` unless `--repo` names another repository.
- Removed `--confidence-min` from `journal`, `conference`, `lookup journal` and `lookup conference`: it filtered on the per-entry confidence of the 2025 dataset, which the new format does not have.

### Fixed

- The cited-work check (#1309) now takes the surname from the first author also when the tool's author list is joined with "; " (as `BibtexEntry.authors` is) and the first name has no comma: `{Geoffrey E. Hinton}; {A. Krizhevsky}; {S. Wang}` gave the key `wang`, so the DBLP work "Transforming Auto-Encoders" was rejected and the hit of the KSCIEN conference list on ICANN stayed (#1317).
- The cited-work check (#1309) now confirms an exact title in DBLP also when the first author of the citation is written with LaTeX accents: `Doll\'{a}r, Piotr` gave the surname key `ar` instead of `dollar` and `K{\"u}hne` gave `uhne`, so the DBLP work was rejected and the negative-list hit stayed. LaTeX accents and special letters of the cited title and authors now become Unicode letters (via `latexcodec`, already a dependency of `pybtex` and now listed itself) before the keys are built. On arXiv 2601, 20 of the 470 cited entries that kept a predatory-list hit had such a DBLP work, all papers of the International Conference on Machine Learning matched to the KSCIEN conference list (#1313).
- A hit of the KSCIEN predatory conference list by venue name no longer counts for a cited journal of the same name: many of its conferences carry the plain name of a field ("Radiology", "Neurology", "Food Chemistry"; "Neuroscience" matched "Journal of Neuroscience" by alias), and journals of that name were counted as citations of a predatory venue. When the list matches by name and the tool types the cited venue as a journal, the hit is discarded and reported in `data.venue_type_mismatch` of the backend result. On the judged negative-list pairs of the arXiv development set (judged before the rule) it discards 107 and 96 entries, all citing another venue than the listed one, and loses none of the 92 and 65 entries that cite the listed venue. On arXiv 2601, 215 of the 470 cited entries that kept a predatory-list hit after the cited-work check are such journals; all of them were assessed `legitimate` (#1314).
- The DBLP publications of the cited-work check (#1309) are a table of the cache (`dblp_works`, schema version 10), on the configured cache backend, instead of a separate SQLite file `works.sqlite` next to the dump. The separate file was used also with the cache on PostgreSQL, and all lookups of a process shared one connection from several threads: on arXiv 2601 (`json --mode assess --workers 16 --max-concurrency 4`) 42 of 11,831 files failed with `bad parameter or other API misuse` or a `TypeError`, and after 3,071,269 records all workers hung. The lookups now go through the cache connections (one per thread with SQLite, the pool with PostgreSQL). The table is written in batches of 100,000 rows; if the dump cannot be read to the end, it is emptied. A cache of schema 9 has to be created again (`sync`); `aletheia-probe sync dblp_venues` fills the table (#1311).
- A venue name on a negative list that is also the name of a legitimate venue no longer makes a citation of that venue a list hit: entries citing papers of the International Conference on Machine Learning matched the conference "ICML" of the KSCIEN predatory conference list. When a predatory or hijacked list matches a venue by its name only, the tool now looks up the cited work by title and first author in the publications of the DBLP dump (outside CoRR). If DBLP holds it, the hit is discarded and reported as `name_collision` in `data.cited_work` of the backend result; if the Crossref publisher of the work runs the listed site, the hit is kept and marked as `contradiction`. The records of `json` and `mass-eval` give the found work in `cited_work`. On the judged negative-list pairs of the arXiv development set (develop half: 206 pairs, 925 entries; check half: 200 pairs, 958 entries, judged before the rule was applied) the rule discards 716 and 729 entries, of which 715 and 727 cite another venue than the listed one, and loses 1 of 92 and 0 of 65 entries that cite the listed venue. `aletheia-probe sync dblp_venues` writes the publications to the cache table `dblp_works`; a re-sync is needed. The publisher lookup needs `aletheia-crossref-provider` 0.1.2 with `CROSSREF_MODE=local` (#1309).
- With the SQLite cache, the backends' cache reads and writes ran in the event loop: while one waited for the database lock (up to 30 s), no other entry of the process made progress and no timeout fired. They now run in a cache thread per process, each thread with its own SQLite connection. With the PostgreSQL cache they run directly as before, because there is no lock to wait for and the hand-over to a thread cost more than it saved. On 1,000 submissions of the arXiv 2601 test data (478,936 entries, 16 workers) the records are the same and `json --mode assess` takes the same time (SQLite 91 s and 85 s against 102 s and 82 s before, PostgreSQL 69 s against 70 s) (#1269).
- Two `json --mode assess` runs of the same input on the same cache wrote different records: the cross-validations of a backend result and the reasoning came in another order, the aliases of a venue name too (and with them the cache key, so a cached result was found in one run and not in the other), and a successful fallback attempt held the found data with the time of the lookup in `query_value`. The order of the cross-validation pairs and of the aliases is now fixed, and a successful attempt has no `query_value`; the found data are in the backend result. Left are the fields that describe the run, see [research-applications.md](research-applications.md) (#1272).
- `sync` writes to the cache only through its DB writer: the registration of a source, the update log and the cleanup of disabled backends now run in the writer's queue, and the cleanup of expired cache entries after the writer has finished. Before, these writes collided with the writer's transactions on the SQLite write lock: in a full `sync --force --include-large-datasets` the writes of `doaj` and `retraction_watch` failed with "database is locked", and the sources kept their old data (#1302).
- `sync` reports a source as updated only after its records are written. Before, the result was set when the records were queued, so a source whose write failed was reported as e.g. `Updated 23672 records`; it is now reported as failed, and its update log says so instead of staying `in_progress` (#1303).
- `sync` fetches each source on an event loop of its own in a worker thread. Most sources parse their download synchronously inside their coroutine; on the event loop of the sync this stopped the downloads of all other sources, which ran into their timeouts (in a full `sync --include-large-datasets` with asyncio debug mode, steps of up to 20.7 s, and `algerian_ministry` timed out twice). The lock that keeps the KSCIEN sources from querying the REST API at the same time now works across threads (#1240).
- `json --mode assess` after a finished `json --mode collect` stopped with "State mode mismatch: requested 'assess', state has 'collect'": both modes used the same default state file. Each mode now has its own, `<state dir>/json-eval-collect-state.json` and `<state dir>/json-eval-assess-state.json`; an old `json-eval-state.json` is no longer read (#1238).
- The UGC-CARE clone pages give the language of each journal after its title, and the parser took it into the name: every entry of `ugc_care_cloned`, `ugc_care_cloned_group2`, `ugc_care_included_from_clone_group1` and `ugc_care_included_from_clone_group2` ended in e.g. ` Language : English`, so these lists never matched by name, only through an ISSN. The title now ends before the language note. Entries of the same original with several clones now share one name, so the included lists have 116 and 170 instead of 137 and 197 distinct journals (#1299).
- `aletheia-probe bibtex` and `mass-eval` read LaTeX in `.bib` fields with the same cleanup as `aletheia_refparse` (`clean_latex`), which `ap-arxiv2json` and `ap-bib2json` use for the input of `json`; the tool's own accent, escape and formatting rules are gone, and only math mode and the expansion of the macros that are left stay in the tool. Before, the two paths gave different venue names for the same field, and the BibTeX path wrote commands it did not know as upper-case macros joined to their argument (`\href{url}{Nature}` gave `HREFurlNature`, `\url{x}` gave `URLx`, `{\i}` gave `I`, `{\textbackslash}apj` gave `TEXTBACKSLASHapj`). The shared cleanup now also knows: LaTeX text commands take their fixed number of arguments and give the last one (`\emph{X} {Y}` gives `X Y`); `\color`, `\hspace` and `\vspace` go with their argument; any other command with an argument stays as a macro apart from it (`\FOCS{1997}` gives `\FOCS 1997`, which the tool reads as the acronym FOCS); a special letter such as `\aa` stays a macro unless it is part of a word (astronomy bibliographies use `\aa` for A&A), and the space after it is dropped as in TeX (`fr\aa n` gives `från`); line breaks, control spaces and `\textbackslash`, `\textbar`, `\textquotesingle`, `\textendash`, `\textemdash`; and cleaning repeats until nothing changes, so values exported with escaped LaTeX (`{\textbackslash}{\&}`) give `&` and a cleaned value stays as it is. On the 2,706,394 `journal` and `booktitle` values of the `.bib` entries of the arXiv 2601 test data, the BibTeX path and the `json` path now give the same name for every value (before: 1,729 differed), and 1,760 values of the BibTeX path change. `\"` before a letter is an umlaut as in LaTeX (`\"Research` gave `"Research`). Parser versions: BibTeX 0.2.3, `\bibitem` 0.4.7; extractor `schema5-0.8.4` (#1296, #1297).

- `aletheia_refparse` (and so `ap-arxiv2json` and `ap-bib2json`) no longer joins a LaTeX command to its braced argument when it removes braces: a command with braced arguments is replaced by the text of its last argument, so `\emph{talk}` gives `talk` and `\href{url}{Nature}` gives `Nature`, where `\emphtalk` and `\hrefurlNature` were written before. `aletheia-probe json` took such joined tokens for journal macros and wrote them in upper case (`EMPHTALK`). A command with an empty argument such as `\apj{}` stays a macro. A dotless `{\i}` or `{\j}` without an accent now becomes `i` or `j`; it stayed a macro (`Astronom\ia`), which `json` read as the macro `\ia`. On the bibliography files of the arXiv 2601 test data, 1,097 `journal` and `booktitle` values in 114 submissions change, 529 of them with `\href` and 218 with `\url`. Parser versions: BibTeX 0.2.2, `\bibitem` 0.4.6; extractor `schema5-0.8.3` (#1289, #1290).

- `aletheia_refparse.citations.analyze` chooses the main TeX file better: a candidate is a file that no other file includes and that reaches a `\begin{document}`, also in an included template file. Before, such a submission had the template as its only candidate and no citation was counted. The title is also taken from included files. A `\label{}` in a `\chapter` or `\section` heading no longer appears in `first_cite_section`. The commands `\onlinecite`, `\shortcite`, `\citeA`, `\citeNP`, `\citeN` and `\citen` of common packages are counted as citations.
- The backend results in the records of `mass-eval` and `json --mode assess` can be read back as `BackendResult` again: the fallback strategies (`fallback_chain.strategies`, `fallback_chain.attempts[].strategy`, `successful_strategy`) are written as their values (`"issn"`) instead of `"FallbackStrategy.ISSN"` (#1253).
- `mass-eval` and `json` wrote only one record when a key occurred twice with the same venue in one bibliography file: the record id `<file>::<key>::<venue>` was the same, and records are deduplicated by id. The id is now `<file>::<position>::<key>`, one per entry. In the arXiv test data of January 2026, 151 records in 36 files were missing (3,075,108 entries processed, 3,074,957 records written) (#1247).
- The `File completed` status log line of `mass-eval` and `json` now counts only the entries and records of its own file. Before, `entries_processed`, `records_written` and `collect_cache_hits` were differences of the run-wide counters and included the files processed in parallel at the same time (#1248).
- `sync` no longer lets downloads time out while it writes a large source: the database writes run in a worker thread instead of blocking the event loop. Before, writing Retraction Watch and Scopus (35 s) made `predatoryjournals` and `ugc_care_cloned` fail with `TimeoutError` in a full sync (#1237).
- The article retraction check no longer reports a cited retraction notice (Crossref `update-to`) as a retracted article: `bibtex` does not count it, logs "Retraction notice of <DOI>" and keeps the retracted work in `retraction_info` (`retraction_type` `retraction_notice`, `retraction_doi`). In the arXiv 2601 test data 2 of the 17 DOIs with a retraction relation are notices (#1235).
- `sync` now runs `ANALYZE` after writing, so the cache database has query planner statistics. Without them a name lookup in a list backend read all journals of the source (18 ms instead of 0.23 ms on Scopus); `json --mode assess` on 1,610 entries of the arXiv 2601 test data took about 73 s instead of 16 s, with identical results. An existing cache gets the statistics with its next sync (#1231).
- The article retraction check of `bibtex` now honours `CROSSREF_MODE`: with `CROSSREF_MODE=local` it reads `updated-by` and `update-to` from the local Crossref platform (adapter method `get_work_updates`, aletheia-probe-crossref-platform#2) instead of sending every DOI to the API (#1233).
- Fixed `mass-eval` and `json` assessing a venue by its name alone: the ISSNs of an entry's `issn` field now reach the backends as in `bibtex` (#1151), so the same `.bib` file no longer gets different verdicts in `bibtex` and `mass-eval`. Entries are deduplicated by venue name, venue type and ISSNs; in the arXiv 2601 test data (schema4b), 101,447 assessed entries have an ISSN, and the number of distinct assessments grows from 85,767 to 96,744. `doi` and `url` are still not passed, since no backend reads them (#1221).
- Removed backend `config` options from `docs/configuration.md` and `docs/user-guide.md` that no code reads (DOAJ `api_base_url`, `search_fields`, `require_seal`; Beall's List `list_sources`, `match_threshold`; Retraction Watch `gitlab_base_url`, `project_id`, `retraction_threshold`, `min_publications`; Algerian Ministry `whitelist_file`, `blacklist_file`, `category_weights`). Setting them had no effect. The DOAJ section now documents `cache_ttl_hours`, the option it reads (#1184).
- Fixed `dblp_venues` storing at most the first two names it met per conference series, mostly acronyms or the title of one edition, so that a conference was not found by its full name: CCS had only `CCS`, ICSE `ICSE` and `ICSE (Companion Volume)`, and `conf/sp` only `IEEE Symposium on Security and Privacy Workshops`. Each series now keeps all booktitles of its records and the full names that its proceedings titles give for their acronym (the rule `ap-acronym` uses, now in `aletheia_probe.venue_names`), one spelling per venue key. On the DBLP dump of 2026-11-29 the conference names grow from 8,237 to 21,311 for 4,244 series, and the series with only acronyms fall from 414 to 207; CCS, ICSE, KDD, ICML, CVPR and the IEEE Symposium on Security and Privacy now have their full name among them. A re-sync of `dblp_venues` is needed (#1137).
- Fixed `venue_key` giving the journal *Proceedings of Science* the key of *Science* (and *Proceedings of the IEEE* that of *IEEE*), so that every backend matching by key took one for the other; with `DOAJ_MODE=local` the venue string `Science` matched the DOAJ record *Proceedings of Science*. "Proceedings of (the)" is now dropped only when at least two words remain; otherwise it stays in the key, in one spelling (`Proc. IEEE` and `Proceedings of the IEEE` both give `proceedings of ieee`). The prefix is now also dropped after "The" and in the form "Proceedings.", which changes the key of 170 of the cached venues (143 of them NLM conference titles such as "Proceedings. International Conference on Image Processing"). In the venue benchmark (test sets 2501 and 2601) the only change is `ArabicNLP 2023`: it now resolves through its acronym to "Arabic Natural Language Processing Conference" instead of "Proceedings of ArabicNLP 2023", same verdict. Stored keys change, so a re-sync is needed (#1187).
- Fixed the `acl_anthology` source keeping only one volume title per proceedings: the volumes of one proceedings ("… (Volume 1: Long Papers)", "… (Volume 2: Short Papers)") have the same normalized name, and the cache keeps one entry per normalized name, so the others were dropped. They are now one entry, with the other titles as names of type `alias` and the URLs of all volumes. In the anthology export of 2026-12-02 this keeps 85 volume titles of 48 proceedings that were lost before. Sources can now give other full names of an entry as `aliases`; the sync stores them like `abbreviations`, with their venue key (#1168).
- Fixed the `algerian` source syncing a part of the Algerian Ministry list as the whole list: a journal or publisher PDF of the year's archive that failed to parse was skipped, and the entries of the other PDFs were written as the complete list. The year's list is now returned only with every PDF; if a PDF fails or has no entries, the sync reports a failure and keeps the cached list instead of falling back to an older year's list. The fallback to an older year remains for a year without archive (#1197).
- Fixed the `predatoryjournals` source syncing one of its two Google Sheets (journals, publishers) as the whole list when the other failed: a timeout, a network error, an HTTP status other than 200 or an undiscoverable sheet URL gave an empty sheet, and a CSV error a partly read one. The list is now returned only with both sheets; if a sheet fails or has no entries, the sync reports a failure and keeps the cached list (#1196).
- Fixed the `bealls` source syncing a part of Beall's list as the whole list: when one of its two pages (publishers, standalone journals) failed, the entries of the other page were written as the complete list (on 2026-12-01 a timeout gave 1,348 instead of 2,857 entries). The list is now returned only with every page; if a page fails, returns an HTTP status other than 200 or has no entries, the sync reports a failure and keeps the cached list (#1167).
- Fixed assessments depending on earlier assessments on the same machine: an ISSN resolved by name through OpenAlex was stored in the journal cache (data source `identifier_enrichment_openalex`), and later assessments read it as a cached identifier claim, even with OpenAlex lookups disabled. The resolved ISSN is now used for the current assessment only; `JournalCache.upsert_journal_identifiers` and the `identifier_enrichment_openalex` source are removed. Caches written before keep such rows until they are rebuilt (#1165).
- Fixed `pubmed_nlm` giving every journal the NLM Catalog confidence (0.50), also MEDLINE journals (0.65): the MEDLINE flag lived in the entry's `metadata`, which the cache does not store, so a cached match never carried it. A source can now set an `assessment_confidence` per entry; it is stored as `source_assessments.confidence` and returned with each match. `pubmed_nlm` sets 0.65 for MEDLINE and 0.50 for NLM Catalog journals, and its backend returns the stored value (#1190).
- Fixed the venue lookup replacing a listed journal with another venue of the acronym dataset: a name was resolved through the dataset even when the lists knew it, and a dataset venue carries every alternate name a single record gave it. "Physical Review" thus took the 7 ISSNs of Physical Review A (whose OpenAlex record names it "Physical review."), and `pubmed_nlm` matched *Physical review. A, General physics* by ISSN instead of *The Physical review*. A name whose `venue_key` a journal of any list has, as its name or another name, is now matched there only; the acronym dataset resolves names the lists do not know. In the venue benchmark this changes "Physical Review" from `wrong` to `correct` in both test sets and nothing else (#1191).
- Fixed journals cited by their abbreviated title ("Phys. Rev. Lett.", "Astrophys. J.", "Nat. Commun.") not being found: the `pubmed_nlm` source read the NLM title abbreviation (`MedAbbr`) but the cache never stored it, and the ISO 4 abbreviation (`IsoAbbr`) was not read. Both are now stored as names of type `abbreviation` and matched by their `venue_key`, like the journal title (confidence 0.85, the venue-key match). Every journal name in `journal_names` now carries its `venue_key` (schema v8; the cache is rebuilt by `sync`). In the venue benchmark (test set 2601) 44 of the 108 venue strings not found before resolve to the right journal (`correct` 8.4% → 13.5% of citations, `not_found` 16.0% → 10.6%); 3 resolve to another journal: "Phys. Rev." and "Phys.Rev." (cited for Physical Review D) find The Physical Review, and "Phys. Rev. C" is cited for an article of Chinese Physics C (#1169).
- Fixed the venue benchmark (`scripts/venue_resolution_benchmark.py`) querying the live DOAJ API in its cached-only `measure` mode: the `doaj` backend is a cached backend that delegates every query to the DOAJ API unless `DOAJ_MODE=local` is set, so it was not skipped with the API backends, and results depended on the API's state at measurement time. `measure` now sets `DOAJ_MODE=local`, so `doaj` answers from the synced DOAJ data. On test set 2601 the judgements stay the same (#1183).
- Fixed the venue benchmark (`scripts/venue_resolution_benchmark.py`) judging the right journal as `wrong` when the journal changed its ISSN: lists carry the current ISSN, while the DOIs of older articles keep the old one (Physical Review A, B, D and E, Journal of Geophysical Research: Solid Earth). A match whose ISSNs differ from the DOI's but whose name has the same `venue_key` as the DOI's journal title now counts as `plausible`, the judgement for matches decided by name. In test sets 2501 and 2601 this changes exactly these 3 venue strings each, from `wrong` to `plausible` (#1179).
- Fixed the remote DOAJ backend voting `legitimate` for another journal whose title only resembled the query: its FUZZY_NAME strategy accepted any title of DOAJ's full-text search that contained the query or was contained in it (confidence 0.7), or shared enough words with it. In the venue benchmark (test set 2601) 17 of its 19 approximate matches were another journal, e.g. "JHEP" → "JHEP Reports", "Nature" → "Nature-Nurture Journal of Psychology", "Biometrika" → "Jurnal Biometrika dan Kependudukan". DOAJ now accepts the same matches as the cached backends: ISSN (print or electronic), exact title, exact alias or the same `venue_key`. The unused FUZZY_NAME, SUBSTRING_MATCH and WORD_SIMILARITY fallback strategies and their confidence levels are removed (#1178).
- Fixed importing `aletheia_probe` creating the cache database in the current directory: the module-level `query_dispatcher` opened the journal and acronym caches, and `cache_sync_manager` (imported by the CLI) three more caches to register their cleanup. Every import, including `ap-acronym`, which never uses the cache, therefore left a `.aletheia-probe/cache.db` behind, and an outdated cache in the current directory made the import fail with a schema version error. The caches are now opened on first use (#1174).
- Fixed acronyms resolving to an arbitrary or wrong venue: the venue type acted as a hard filter, so a venue typed differently in the dataset was never used (AAAI, ICML and ICLR were typed `journal` in the 2025 dataset), and when a name belonged to several acronyms one was taken in table order ("IEEE/CVF Conference on Computer Vision and Pattern Recognition" gave the unknown `CCVPR` instead of `CVPR`). The venue type is now a preference, and the venue with the most evidence is taken for a name. A bare acronym is resolved only if one venue has at least 95% of the evidence, records from at least two sources, and no predatory list uses the acronym for another venue; such a result has its confidence lowered by 10%. The reasoning says to which venue an acronym was resolved, or why it was not ("ambiguous: A (dblp, openalex; 85%); B ..."). All acronym resolution (dispatcher retry, `lookup`, BibTeX journal macros) goes through one module, `acronym_resolution` (#1138, #1139).
- Fixed the venue key keeping the tens of compound spelled ordinals: "Thirty-Eighth AAAI Conference on Artificial Intelligence" gave "thirty aaai conference on artificial intelligence", so editions numbered from twenty-first on did not share the key of the venue. "Twenty-first" to "ninety-ninth" are now removed as a whole (follow-up to #1136, #1148).
- Fixed `journal`/`conference` and `bibtex` resolving the same venue string differently: the two commands expanded acronyms in two separate implementations. `journal`/`conference` built several candidate queries in advance (acronym, variant and ISSN forms, the latter checked against Crossref), assessed each of them with all backends and then selected one; `bibtex` retried once with an expansion from the acronym table, only when the first result was `unknown` or not confident. Both now use the dispatcher's retry, so a name costs at most two backend rounds. `--no-acronyms` and `--confidence-min` now control that retry; the "Tried Candidates" section of the text output and `candidate_assessments` in the JSON output are gone (#1160).
- Fixed venue names matching only in the exact form a data source stores them, and differently for BibTeX and command line input: the BibTeX parser dropped a leading "Proceedings of (the)", `journal`/`conference` kept it, and years, ordinals, "Volume N" and acronym prefixes such as "CCS '23:" were kept by both, so e.g. "Proceedings of the 2023 ACM Conference on Computer and Communications Security" did not find the CORE entry "ACM Conference on Computer and Communications Security". Every cached entry now carries an edition-independent venue key (`normalizer.venue_key`), computed at sync time from the source's name; the cached backends search it right after the exact name and before the aliases, use the entry closest to the input among the editions sharing the key, and report confidence 0.85 instead of 0.95. A bare acronym has no key and is never matched this way. Input names are passed on as written for both paths, and `acl_anthology` and `cryptobib` no longer store every name twice (#1136, #1148).
- Fixed the website of DOAJ journals never reaching the cache: the DOAJ source read the `Journal URL` column into metadata, which is not persisted, so the 23,448 legitimate DOAJ journals had no website in `journal_urls`. These URLs are the original journals' domains needed to tell a hijacked journal's clone from the original (#1105).
- Fixed assessments changing the acronym table: the dispatcher's acronym fallback, the `journal`/`conference` candidate workflow, the OpenAlex backend and `mass_eval` stored acronym mappings observed at runtime (from inputs such as "Name (ACR)" and from OpenAlex names). Results therefore depended on which venues had been assessed before, and the mappings came from unchecked input. Assessments now only read the acronym table; it changes only through `acronym sync`, `acronym import` and `acronym clear` (#1159).
- Fixed the `url`, `doi` and `issn` fields of BibTeX entries never reaching the backends: only the venue name was normalized and passed on, so an ISSN given in its own field was ignored for matching, and no backend could use article-specific evidence such as the domain of a known journal clone. The query now carries the entry's URL and DOI, and ISSNs from the `issn` field are used like an ISSN given in the venue name: they are matched against the lists, and an ISSN that contradicts the identifiers known for the venue name is reported as an input mismatch (`insufficient_data`) instead of being ignored. Entries of the same venue still share one assessment only when these identifiers are equal as well (#1151).
- Fixed the PDF parser of `algerian_ministry` mixing up table cells: the header row repeated on every page was appended to the last journal of the page ("African Journal of Biological Sciences N° Les Revues URL"), URLs wrapped onto the next line or split at a space ended up partly in the journal name and were stored truncated, URLs written without a space between them were stored as one, entries whose number stood on a line of its own were merged into the previous entry, and the cover page was stored as a journal. On the 2024 lists, names with a page header drop from 102 to 0, names with URL fragments from 92 to 4, truncated URLs from 60 to 1, and 33 previously merged entries are now separate (#1150).
- Fixed sync never removing entries that a data source no longer delivers: the database writer only inserted and updated rows, so a journal taken off a predatory list kept its `predatory` vote, and one delisted from a legitimate list kept its `legitimate` vote, indefinitely. A sync now deletes the source's rows missing from its latest fetch, together with their names, URLs, assessments and retraction statistics. When a fetch delivers less than half of the source's cached entries, it is treated as incomplete and nothing is removed (#1147).
- Fixed the Retraction Watch risk tier overreacting to small recent samples: the recent retraction rate was used as soon as a venue had one recent publication, so a single retraction could push a venue with an unremarkable lifetime rate into `critical`. The recent rate now only counts from 10 recent publications (the rule applied in the arXiv 2025 evaluation); below that the lifetime rate decides. Levels computed from absolute counts because the publication volume is unknown are now marked as such (`risk_basis` in the backend data, and in the reasoning) (#1104).
- Fixed configuration overrides via environment variables for settings whose section, backend or field name contains an underscore: `ALETHEIA_PROBE_CACHE_UPDATE_THRESHOLD_DAYS` and most other variables were silently ignored, and any `ALETHEIA_PROBE_BACKENDS_...` variable crashed the tool with a validation error. Variable names are now resolved against the actual settings, and a variable that matches no setting is reported as an error. The environment-variable section of the configuration guide described a non-existent `JOURNAL_ASSESS_` prefix and has been rewritten (#1110).
- Fixed the weekly security scan never running its dependency check: `security.yml` called `safety check --json --output safety-report.json`, but `--output` takes a format, not a file name, and conflicts with `--json`. safety aborted with a usage error before scanning, `continue-on-error` hid the failure, and the uploaded reports never contained `safety-report.json`. The report is now written with `--save-json` (#1129).
- Fixed the Retraction Watch backend silently using the first of several cache matches for an ISSN or name: it now logs the same warning listing all matches as the other cached backends (#1130).
- Fixed evidence misattribution between data sources sharing a normalized venue name: the `journals` cache table was unique on `normalized_name` alone, so every source's sync overwrote the shared row's ISSN/eISSN/publisher and name-only watchlists (Beall's, Algerian Ministry, KSCIEN) inherited ISSNs they never verified — turning a name-only match into an apparent exact-ISSN match. Journal rows are now keyed by `(normalized_name, source_id)`, each source keeps its own claim, and ISSNs resolved via OpenAlex are stored under their own data source. Lookups that see several rows always log them; conflicting identifiers (different ISSNs for one name, different names for one ISSN) are reported as a warning and are not used for query enrichment (#1101).
- Fixed `register_data_source` orphaning a source's update history on re-sync: it used `INSERT OR REPLACE`, which deleted and recreated the row on a name conflict, handing it a new `AUTOINCREMENT` id and orphaning every `source_updates` row written under the old one — silently losing update history and defeating the freshness check (#1112).
- Fixed the CI dependency scan failing on the scanner's own dependencies: `safety` pins `filelock<4.0`, so installed alongside the project it held `filelock` on vulnerable versions (13 advisories). `safety` is no longer a dev dependency; `scripts/scan-dependencies.sh` runs it from its own virtual environment against a frozen package list of the project environment.
- Fixed `aletheia-probe status` hiding the data state of empty backends: the `📭 no data` marker could never be printed, so an enabled backend that was never synced looked exactly like a ready one (`✅ name (enabled, cached)`). Backends that sync into the cache now always show `📊 has data (N entries)` or `📭 no data`.
- Fixed sync errors being logged without a reason: updater sources logged caught exceptions as `{e}`, which is empty for e.g. `TimeoutError`, producing lines such as `ugc_care_cloned: Failed to fetch data - `. Error messages now always include the exception type (#1120).
- Fixed every command overwriting the log file: `.aletheia-probe/aletheia-probe.log` was opened with `mode="w"`, so e.g. `aletheia-probe status` after a `sync` deleted the sync's detail log. Each run still starts a new file, but the logs of the five previous runs are kept as `aletheia-probe.log.1` … `.5` (#1121).
- Fixed the Scopus quality flag column not being detected in current Elsevier exports: the mapping required a header containing both "discontinued" and "quality", but `ext_list_Oct_2026.xlsx` names the column `Titles Discontinued by Scopus`, so `quality_flagged` metadata was never set. The column is now matched by "discontinued" alone, which also covers the older header (#1122).

### Removed

- Removed the `predatoryjournals` backend and its data source (predatoryjournals.org). The list is run anonymously and publishes no criteria for listing a journal or publisher; its journals sheet lists the journals of large open-access publishers by name (MDPI titles such as Sensors and Entropy, 181 titles "Frontiers in …"), and its publishers sheet lists MDPI, Frontiers and Hindawi. In the arXiv 2601 test data it matched 3,916 cited entries, 3,822 of which the other backends assessed as `legitimate`; only 100 also matched another predatory list. Since December 2026 the site's domain is for sale (#1273). The settings `data_source_urls.predatory_journals_fallback_url` and `data_source_urls.predatory_publishers_fallback_url` are gone. An existing cache keeps the list's rows: no backend reads them, but the acronym resolution still counts them as predatory listings, and cached assessments still contain the backend's results; delete the cache database and run `aletheia-probe sync` again (#1275).
- Removed the unused modules `abbreviation_learner` and `batch_acronym_processor` and the venue name comparison helpers `normalize_for_comparison`, `are_conference_names_equivalent` and `are_variants_of_same_venue` from `aletheia_probe.normalizer`. Nothing in the tool called them any more since the self-learning (#1159) and the CLI candidate workflow (#1160) were removed; acronym datasets are built with `ap-acronym`, and names are matched by `venue_key`.

### Notes

- **Schema version 7 — cache rebuild required.** `journals` has a new column `venue_acronym`, the acronym that `venue_key` separates from a listed name, filled at sync time. Existing cache databases (schema 6) are rejected; delete the database, run `aletheia-probe sync` and import an acronym dataset again. No data migration is provided.
- **Schema version 6 — cache rebuild required.** Existing cache databases (schema 5) are rejected; delete the database, run `aletheia-probe sync` and import an acronym dataset again. No data migration is provided.
- **Schema version 5 — cache rebuild required.** Existing cache databases (schema 4) are rejected with a message to delete the database and run `aletheia-probe sync` again; no data migration is needed, the sync fills the new `venue_key` column (#1148).
- **Schema version 4 — cache rebuild required.** Existing cache databases (schema 3) are rejected with a message to delete the database and run `aletheia-probe sync` again. No data migration is provided: the merged rows of schema 3 cannot be split back into per-source claims (#1101).
- Databases synced before the #1112 fix may retain a small number of orphaned `source_updates` (and possibly `source_assessments`) rows from sources that were re-synced under the old code. These rows are invisible to every query — all reads join through `data_sources.id` — so they're harmless, not incorrect; the update history they represented is unrecoverable and no action is needed.

## [0.10.0] - 2026-09-10

### Added

- **Local/offline backend modes** — run against a local snapshot instead of a live API:
  - Added DOAJ local mode backed by a user-provided CSV snapshot (#1094)
  - Added `CROSSREF_MODE=local` support via `LocalCrossrefAdapter` (#1095)
  - Added optional local OpenAlex backend via `OPENALEX_MODE=local` (#1071)
  - Added optional OpenCitations adapter mode wiring (#1073)
  - Added runtime mode display for local-capable backends in `status` (#1077, #1096) and in verbose journal output (#1097)
- **New assessment backends**:
  - Added PubMed NLM backend for biomedical journal legitimacy signal (#1072)
  - Added OpenCitations analyzer backend and validators (#1044)
  - Added OpenReview and Wikidata assessments (#1069)
  - Added OpenAlex API key support
- **Mass evaluation workflow**:
  - Added `mass-eval` workflow with concurrent workers and a collect dedupe cache (#1078)
  - Added 1:1 BibTeX entry to JSONL/CSV output via a state field (#1084)
  - Added `condense_mass_eval_jsonl.py` script for CSV export (#1079)
  - Added configurable assessment cache TTL for mass-eval (#1087)
- **Venue normalization**:
  - Added `lookup` command for venue normalization (#1045)
  - Added normalization contract and dispatcher gating (#1047)
  - Added strict lookup consistency checks (#1046)
  - Enforced normalization-only backend inputs with strict conflict handling (#1048)
- **Output**:
  - Enriched `issn`/`eissn` in output from backend-discovered data (#1098)

### Changed

- **Performance**:
  - Parallel file processing and faster BibTeX classification (#1093, #1100)
  - Persistent SQLite connection per cache instance (#1088)
  - In-process journal deduplication for assess mode (#1089)
  - Venue normalized once per `_assess_with_retry` call instead of per retry (#1090)
  - Throttled `_checkpoint_state` to avoid per-entry disk writes (#1086)
- **Logging noise**:
  - Removed high-frequency debug logs from pattern matching, SQLite connection utils, cache init and backend loading (#1074, #1082, #1083)
  - Routed Kscien parse diagnostics to the detail logger (#1066)
- **Internal structure**:
  - Refactored the CLI into decoupled command and logic modules (#1064)
  - Extracted the publication assessment workflow from the CLI (#1057, #1059, #1060)
  - Deduplicated cached backend source wiring (#1067)
  - Reduced inline imports in the cache/backend flow (#1065)
  - Removed legacy `QueryInput` normalization fields (#1049)
- **Tooling and maintenance**:
  - Raised the CI timing budgets that gate releases, which assumed fast upstream APIs: a single live assessment may now take 120s (was 60s) and the example scripts 300s (was 90s)
- **Documentation**:
  - Documented the manually provided data sources (Scopus, DOAJ, DBLP) in a dedicated guide
  - Added future-integration assessments for NLM Catalog and ROR (#1037, #1039, #1041)
  - Reorganized media mentions (#1036, #1085)
  - Documented local import rationale across runtime modules (#1061)
  - Added missing public docstrings in backend/source APIs (#1068)
  - Removed withdrawn JOSS submission materials (#1042)

### Fixed

- **Data source retrieval**:
  - DOAJ journal list is now found under both of DOAJ's CSV export namings; the current `doaj_journalcsv_*.csv` was silently ignored
  - DBLP no longer attempts a download from hosts that disallow automated access, and validates a downloaded dump before it replaces the local cache; previously an anti-bot challenge page was stored as `dblp.xml.gz`
  - Fixed Kscien REST pagination sync
  - Fixed OpenAlex query parameter encoding
  - Venue queries are enriched with reliable OpenAlex ISSNs (#1043)
- **Assessment correctness**:
  - CrossRef coverage fractions are converted to percentage scale before comparison (#1081)
  - Null publisher fields are normalized in cross-validation consistency checks (#1075)
  - One-sided cross-validation is skipped and indicator reasoning cleaned (#1038)
  - Each cross-validation pair is reported once instead of twice (#1109)
  - `clear-cache` now also clears the OpenAlex cache (#1040)
- **Stability**:
  - Queued log records are flushed at exit and DEBUG detail logging restored (#1109)
  - Fixed event-loop blocking and checkpoint corruption in mass_eval
  - Backend instances are cached to prevent file-descriptor exhaustion under load (#1092)
  - Patched pybtex `find_pos` to handle an empty name-parts list (#1091)
  - All HTTP traffic is routed through the proxy when the environment variables are set (#1070)
- **Output formatting**:
  - Removed `record_id` from condensed CSV output (#1099)
  - Floats are rounded to 4 decimal places in CSV output (#1080)

## [0.9.0] - 2026-02-15

### Added

- **Conference data source expansion**:
  - Added `dblp_venues` cached backend with local DBLP XML dump synchronization (#1021)
  - Added CORE conference and journal backends (#1026)
  - Added UGC-CARE discontinued list backends (#1019)
- **Acronym intelligence workflow enhancements**:
  - Added reproducible acronym collection from BibTeX files (#1002)
  - Added acronym variant system with self-learning abbreviations (#1009)
  - Added acronym export/import commands and acronym-level venue lookup support (#1010, #1025)
  - Added support to sync learned acronyms and usage docs (#1011, #1032)
- **Cache robustness**:
  - Added database schema versioning system (#1013)

### Changed

- **Sync behavior**:
  - Excluded DBLP from default sync to avoid unexpected heavy downloads in standard runs (#1030)
- **Tooling and maintenance**:
  - Removed automatic dead code detection workflow (#999)
  - Removed unused RAR tooling from CI (#1020)
- **Documentation updates**:
  - Expanded README usage and media-mentions documentation (#1022, #1032)

### Fixed

- **Assessment and backend correctness**:
  - Fixed Kscien pagination detection and enum handling bug (#1012)
  - Improved retraction nature classification for article-level flags (#1028)
  - Hardened acronym expansion confidence behavior and result transparency (#1031)
- **User-facing reliability**:
  - Cleaned schema mismatch error output to avoid traceback-heavy CLI messages (#1029)
  - Updated database version guidance to steer users to delete+sync remediation (#1027)

## [0.8.0] - 2026-01-08

### Added

#### 🚀 Major Features

- **Dead Code Detection & Quality Improvements**: Implemented weekly automated dead code detection with proper exit codes (#996)
  - GitHub Action integration creates detailed dead code reports every Saturday
  - Revealed and fixed numerous code quality issues through automated detection
  - Enhanced @code_is_used decorator system for flexible dead code management
- **Parallel BibTeX Processing**: Implemented parallel execution for BibTeX files (#792)
  - 2-4x performance improvement for large BibTeX file processing
  - ThreadPoolExecutor-based architecture with configurable workers (default: 12)
  - Smart thresholding with race condition prevention using WAL-mode SQLite
- **Protocol-Based Architecture Overhaul**: Complete architectural refactoring implementing protocol-based backend design (#859)
  - Eliminated dual-registry pattern (UpdateSourceRegistry + DataUpdater singletons)
  - Reduced code complexity significantly (removed ~350 lines of redundant code)
  - Introduced DataSyncCapable protocol for flexible backend sync capability
  - Enhanced maintainability and testability with single source of truth: BackendRegistry
- **Cross-Validation Generalization**: Extended cross-validation support to single-backend scenarios (#944)
  - Moved cross-validation logic to generic orchestration framework for broader applicability
  - Improved assessment accuracy across all backend types
  - Enhanced publisher validation consistency
- **High-Level Architecture Documentation**: Added comprehensive `ARCHITECTURE_OVERVIEW.md` document (#950)
  - Documents core system components, data flow patterns, and design decisions
  - Covers backend categorization and performance characteristics
  - Provides essential onboarding resource for new developers
- **Configuration Parameter Enhancement**: Added `--config` parameter support for flexible configuration management
  - Enhanced command-line interface for better user experience
  - Improved configuration flexibility and deployment options

#### 🔄 Major Refactorings

- **Custom List Complete Refactoring**: **BREAKING CHANGE** - Replaced 'add-list' with 'custom-list' command group (#978)
  - Persistent custom list management with database storage
  - Auto-registration system maintains lists between sessions
  - New subcommands: `add`, `list`, `remove` for comprehensive management
  - Fixed critical design flaw where registrations were lost between sessions

### Changed

#### ⚠️ Breaking Changes

- **Algerian Ministry: RAR → ZIP Migration**: **BREAKING CHANGE** - Transitioned from RAR to ZIP archive format (#931)
  - Improved compatibility and reduced external dependencies
  - Enhanced reliability of data processing pipeline
  - RAR archive support completely removed
- **Backend Architecture Changes**: **BREAKING CHANGE** - Removed UpdateSourceRegistry and DataUpdater classes
  - New DataSyncCapable protocol implementation required for custom backends
  - Eliminated singleton patterns and global state

#### 🛠️ Improvements & Optimizations

- **Backend Standardization**: Systematic 4-phase backend pattern standardization
  - Standardized backend error handling patterns across Phase 2 (#986)
  - Migrated backends to use confidence_utils Phase 3 (#987)
  - Standardized backend patterns Phase 4 (#988)
  - Enhanced error handling consistency across all backends
- **Performance Optimizations**:
  - Optimized ClientSession usage in Crossref backend (#891)
  - Reduced concurrent backends limit from 999 to 15 for enhanced stability
  - Fixed SQLite database lock conflicts during concurrent sync operations
  - Enhanced caching strategies and timeout configurations
- **Automatic Fallback Chain Infrastructure** (#989, #990, #991):
  - Crossref backend: 60+ lines → 15 lines
  - OpenAlex backend: 70+ lines → 25 lines
  - RetractionWatch backend: 45+ lines → 20 lines
  - Added async/sync method detection and enhanced exception handling

### Fixed

#### 🐛 Bug Fixes & Code Quality

- **Deprecation Warning Resolution**: Fixed Python compatibility deprecation warnings (#763)
  - Replaced deprecated `datetime.utcnow()` with timezone-aware `datetime.now(UTC)` (#761)
  - Replaced deprecated SQLite3 datetime adapter with explicit ISO format conversion (#768)
  - Enhanced future Python version compatibility
- **Database & Performance Issues**:
  - Proper closure of SQLite database connections (#758)
  - Database lock conflict resolution during concurrent operations
  - Enhanced cache schema with improved retraction statistics handling
  - Added input validation to KeyValueCache methods
- **Code Quality Enhancements** (118 refactoring commits):
  - Eliminated magic strings/numbers with named constants across multiple modules
  - Replaced magic strings in AlgerianMinistrySource (#966)
  - Replaced magic numbers with EntryType enums in PDF parser (#961)
  - Replaced magic numbers with RiskLevel enum in retraction_watch.py (#846)
  - Enhanced type safety and documentation coverage
- **Backend Error Handling**:
  - Removed broad exception handling in multiple sources (#982, #946, #912)
  - Improved exception specificity across CustomListSource, BeallsListSource, and PredatoryJournalsSource
  - Standardized error handling patterns and improved logging

#### 🎯 Assessment & Query Logic Improvements

- **Cross-Validation & Publisher Logic**:
  - Enabled cross-validation for single-backend scenarios (#944)
  - Moved cross-validation logic to generic orchestration framework (#939)
  - Improved publisher validation consistency (#938)
  - Closed journal size classification gap for 50-99 DOI journals (#889)
- **Data Source Improvements**:
  - Replaced blocking file I/O with async operations in Algerian downloader (#949)
  - Improved Kscien UI elements parsing accuracy (#774)
  - Improved sync logging and skip reasons for backends (#985)
  - Force config reload after backend registration in add-list command (#972)

### Documentation & Testing

#### 📝 Documentation Improvements (47 commits)

- **Comprehensive Docstring Updates**:
  - Added Google-style docstrings to example functions (#958)
  - Added comprehensive docstrings for DOAJ backend complex methods (#867)
  - Enhanced CLI module (#898), Cross validator module (#929), and Kscien helpers (#930)
  - Enhanced updater utility functions (#910) and BeallsListSource (#942)
- **Architecture & Standards**:
  - Enhanced updater module documentation (#905) and updater/core.py (#914)
  - Added testing scope standard to CODING_STANDARDS.md (#965)
  - Documented regex pattern in JournalNameCleaner (#922)
  - Updated database schema documentation

#### 🧪 Testing Infrastructure Expansion (65 commits)

- **Comprehensive Test Coverage Additions**:
  - CustomListSource class (#980)
  - KscienHijackedJournalsSource (#960) and KscienStandaloneJournalsSource (#956)
  - PDF parser (#953) and ArchiveExtractor (#962)
  - Crossref assessment logic (#894) and KscienPublishersBackend (#843)
  - AlgerianMinistryBackend (#839) and PredatoryJournals backend (#831)
- **Test Quality Improvements**:
  - Removed tests for private methods to focus on public APIs
  - Improved test assertion quality with exact value checks
  - Enhanced test assertion quality across multiple test suites

### Performance Metrics

- **2-4x speedup** for large BibTeX file processing through parallel execution
- **~350 lines** of redundant code eliminated through architectural improvements
- **378 total commits** with comprehensive quality improvements since v0.7.0
- **Enhanced stability** through reduced concurrent backend limits and improved error handling
- **Significant complexity reduction** in core backend implementations

## [0.7.0] - 2025-12-11

### Added
- **JOSS Paper**: Complete Journal of Open Source Software submission document (#210)
  - Comprehensive paper for academic publication
  - Bibliography with academic references
  - Automated PDF generation and validation
- **Zenodo DOI Integration**: Added DOI badge for improved citation support (#200)
  - Enhanced academic attribution
  - Improved research reproducibility
  - Better integration with citation managers

### Changed
- **Documentation Completeness**: Comprehensive documentation improvements
  - Backend-specific configuration documentation (#217)
  - Complete enumeration documentation in models.md (#216)
  - High-level Python API documentation (#215)
  - Complete field descriptions in models.md (#214)
  - Backend catalog documentation (#213)
  - Retraction checking and acronym expansion documentation (#212)
  - CLI flags documentation (#211)
  - Conference acronym CLI command documentation (#209)

### Improved
- **Release Infrastructure**: Enhanced for stable releases and academic publishing
  - JOSS-ready documentation structure
  - Automated paper validation in CI/CD
  - Complete API reference documentation
  - Enhanced installation and usage guides

## [0.6.0] - 2025-12-02

### Added
- **Performance Testing Suite**: Mandatory performance testing infrastructure (MVP for #172) (#188)
  - Benchmark tests for critical operations
  - Performance regression detection
  - Automated performance validation in CI/CD pipeline
- **Comprehensive Integration Tests**: Full test coverage for integration scenarios (#170) (#189)
  - End-to-end workflow testing
  - Backend integration validation
  - Realistic usage scenario coverage
- **API Documentation**: Comprehensive documentation for backend developers (#184)
  - Detailed backend architecture documentation
  - Integration guide for new backends
  - API reference and usage examples
- **CITATION.cff**: Citation metadata file for academic references (#160)
  - Standardized citation format
  - Easy integration with reference managers
  - Improved academic attribution support

### Changed
- **JournalEntryData Migration**: Migrated from dataclass to Pydantic BaseModel (#163)
  - Enhanced data validation
  - Better type safety and serialization
  - Improved integration with modern Python tooling
- **CLI Architecture**: Improved maintainability and consistency (#162)
  - More maintainable command structure
  - Consistent error handling across commands
  - Better separation of concerns
- **UpdateSourceRegistry Pattern**: Implemented for better extensibility (#159)
  - More flexible source registration
  - Easier addition of new data sources
  - Improved configuration management
- **Configuration Externalization**: Moved hardcoded values to config.py (#156)
  - Centralized configuration management
  - Easier customization and deployment
  - Better maintainability
- **Async I/O Operations**: Wrapped blocking operations with asyncio.to_thread() (#153)
  - Improved async/await compliance
  - Better performance in concurrent operations
  - Proper non-blocking I/O handling
- **Deduplication Logic**: Centralized across all data sources (#152)
  - Consistent deduplication behavior
  - Reduced code duplication
  - Improved maintainability
- **Type Safety**: Replaced magic strings with AssessmentType enum (#151)
  - Better type checking and IDE support
  - Reduced risk of typos and errors
  - More maintainable code

### Fixed
- **Email Format and User-Agent Validation**: Corrected default formats and improved validation (#182) (#187)
  - Proper email format in API requests
  - Better User-Agent string construction
  - Improved API compatibility
- **Exception Handling**: Complete removal of bare exception handlers (#165, #174, #176)
  - More specific exception catching
  - Better error messages and debugging
  - Strict compliance with coding standards
- **Import Organization**: Moved mid-function imports to top of files (#180)
  - PEP 8 compliance
  - Improved code organization
  - Better static analysis support
- **Example Script Timeout**: Increased from 30 to 90 seconds (#192)
  - More reliable example execution
  - Better handling of slow network conditions
  - Improved user experience with examples
- **Flaky Test Assertions**: Removed timing-dependent test assertions (#183)
  - More reliable test suite
  - Eliminated intermittent test failures
  - Improved CI/CD stability

### Refactored
- **_make_final_assessment Method**: Broke down from 113 to 29 code lines (#181)
  - Improved readability and maintainability
  - Better testability through smaller functions
  - Reduced complexity
- **InputNormalizer Decoupling**: Separated from CacheManager (#158)
  - Better separation of concerns
  - More testable components
  - Improved modularity
- **HybridBackend and Kscien**: Removed redundant code (#154)
  - Cleaner codebase
  - Reduced maintenance burden
  - Improved clarity

### Documentation
- **Security Documentation**: Comprehensive SSL verification fallback documentation (#155)
  - Clear security considerations
  - Fallback behavior explanation
  - Risk mitigation guidance
- **README Improvements**: Reorganized AI-Assisted Development section (#161)
  - Better documentation structure
  - Clearer guidance for contributors
  - Improved accessibility

### Testing & Quality
- **Test Coverage Improvements**: Significant coverage increases across multiple modules
  - article_retraction_checker: 98% coverage (#167) (#179)
  - batch_assessor.py: 9% → 93% coverage (#177)
  - CrossrefAnalyzerBackend: Improved coverage (#196)
  - General test coverage for issue #6 (#195, #197)
- **Parallel Test Execution**: Added parallel testing to speed up quality checks (#186) (#190)
  - Faster CI/CD pipeline
  - Improved developer experience
  - More efficient resource utilization
- **Pytest Warnings**: Removed warnings for non-async test functions (#194)
  - Cleaner test output
  - Better test suite hygiene
  - Improved debugging experience

### Development Workflow
- **Release Preparation**: Infrastructure for first official 1.0.0 release (#191)
  - Version management improvements
  - Release process documentation
  - Quality assurance enhancements

## [0.5.0] - 2025-11-24

### Added
- **Conference Acronym Management**: New `conference-acronym` CLI command group for managing conference acronyms (#101)
  - List, add, update, and delete conference acronyms
  - Support for acronym normalization and equivalence management
  - Integration with self-learning acronym recognition system
- **Venue Type Detection**: Enhanced publication type handling for journals, conferences, and preprints (#100)
  - Automatic detection of publication venue types
  - Specialized assessment paths for different publication categories
  - Improved classification accuracy through type-aware processing
- **ArXiv Preprint Support**: Dedicated handling for arXiv preprints separate from journal/conference assessment (#89)
  - Recognizes arXiv identifiers and URLs
  - Bypasses predatory journal assessment for legitimate preprint servers
  - Maintains assessment quality while reducing false positives
- **Self-Learning Conference Acronym Recognition**: Intelligent acronym matching system (#86)
  - Automatic learning and recognition of conference acronyms
  - Dynamic acronym database updates
  - Improved venue identification through acronym equivalence
- **Post-PR Merge Cleanup Script**: Automated development workflow cleanup (#99)
  - Streamlines post-merge branch cleanup
  - Integrated with development workflow documentation
  - Reduces manual maintenance overhead

### Enhanced
- **Conference Name Normalization**: Comprehensive venue name processing to reduce 'unknown' assessments (#85, #81)
  - Preserves critical acronyms while normalizing variations
  - Handles common conference name patterns and variations
  - Significantly improves venue identification accuracy
- **Case-Insensitive Venue Matching**: Improved matching accuracy through case normalization (#84)
  - Eliminates case-sensitivity issues in venue identification
  - Better handling of mixed-case venue names
  - Consistent matching across different input formats
- **LaTeX Processing**: Enhanced cleaning of LaTeX escape sequences in venue names (#83)
  - Removes LaTeX formatting artifacts from BibTeX entries
  - Improves venue name clarity and matching accuracy
  - Better handling of special characters and formatting
- **OpenAlex Conference Scoring**: Enhanced recognition of high-quality single-year conference instances (#82)
  - Better assessment of conference quality metrics
  - Improved handling of one-time or irregular conferences
  - More nuanced quality scoring for diverse conference patterns
- **Bracket Removal**: Improved journal name processing by removing brackets for better matching (#68)
  - Handles common bracketed additions in venue names
  - Improves matching accuracy by focusing on core venue names
  - Reduces false negatives in venue identification

### Fixed
- **Acronym and Venue Name Normalization**: Improved processing accuracy (#119)
  - More robust acronym processing and normalization
  - Better handling of edge cases in venue name variants
  - Enhanced consistency in acronym recognition
- **Documentation Links**: Fixed broken markdown links across documentation (#118)
  - Comprehensive link validation and repair
  - Improved documentation accessibility and navigation
  - Added automated link checking to prevent future issues
- **Database Isolation**: Test database now properly isolated from production cache (#116)
  - Prevents test data contamination of production cache
  - Ensures clean separation of test and production environments
  - Improves reliability of both testing and production usage
- **Configuration Management**: Corrected tool names in settings and configuration files (#108)
  - Fixed inconsistencies in tool naming conventions
  - Improved configuration accuracy and reliability
  - Better alignment with actual tool implementations
- **CI/CD Pipeline**: Enhanced caching and file handling in GitHub Actions workflows (#96, #93)
  - Replaced manual cache implementations with built-in solutions
  - Fixed glob pattern issues in CI file handling
  - Improved build reliability and performance

### Assessment Quality
- **Suspicious Assessment Category**: New evaluation result for heuristic-only assessments (#66)
  - Provides intermediate assessment category for uncertain cases
  - Better granularity in assessment confidence reporting
  - Helps users understand assessment reliability levels
- **Conference Architecture Refactoring**: Fixed conference misclassification issues (#80)
  - Improved separation between journal and conference assessment paths
  - Better handling of hybrid publication venues
  - More accurate classification of publication types

### Documentation
- **README Enhancements**: Improved documentation with core assessment questions and expectations (#106)
  - Clearer explanation of tool capabilities and limitations
  - Better guidance on expected outcomes and usage
  - Enhanced user understanding of assessment methodology
- **Agent Configuration Unification**: Standardized AI agent configuration through AGENTS.md (#97)
  - Consolidated agent guidelines and best practices
  - Improved consistency across development tools
  - Better integration with AI-assisted development workflows

### Development Workflow
- **Error Handling Improvements**: Enhanced logging and encapsulation for conference processing (#91)
  - Better error reporting and debugging capabilities
  - Improved fault tolerance in conference series processing
  - More informative error messages for troubleshooting

## [0.4.0] - 2025-11-21

### Added
- **Python API Examples**: Comprehensive standalone demonstration scripts in examples/ directory
  - basic_assessment.py: Single journal and batch assessment examples
  - bibtex_processing.py: BibTeX file processing and result aggregation
  - Complete README with setup instructions and usage guidance
- **Relaxed BibTeX Parsing**: Optional --relax-bibtex flag for handling malformed BibTeX files
  - Enables lenient parsing mode for files with common formatting issues
  - Handles too many commas in author lists, repeated entries, and syntax errors
  - Maintains strict parsing as default for quality control
- **Performance Timing Instrumentation**: Per-backend execution timing for performance monitoring
- **Enhanced Caching System**: Multiple performance optimization features
  - Cross Validator results caching to prevent redundant backend queries
  - Retraction Watch backend results caching to prevent redundant API calls
  - Scopus backend queries optimization with functional indexes
  - CachedBackend database query optimization to eliminate O(n) filtering

### Changed
- **Cross Validator Backend Architecture**: Refactored to use HybridBackend pattern
  - Eliminates redundant queries to OpenAlex and Crossref backends
  - Cached queries complete in <50ms vs 400-800ms for fresh queries
  - Cross-validation results cached as complete units with 24-hour TTL

### Fixed
- **Email Configuration**: Resolved backend email configuration issues
- **Cache Flag Propagation**: Fixed cached flag propagation in CrossValidatorBackend
- **Database Performance**: Optimized query patterns across multiple backend implementations

### Performance Improvements
- **Query Optimization**: Significant performance gains through comprehensive caching strategy
- **Database Efficiency**: Functional indexes and optimized filtering reduce query overhead
- **API Call Reduction**: Smart caching prevents redundant external API requests

## [0.3.0] - 2025-11-20

### Added
- **Enhanced Database Schema**: Journal URLs are now extracted and stored in dedicated journal_urls table for improved data structure
- **Comprehensive Development Workflow**: Added detailed development process documentation in AICodingAgent.md
- **Code Quality Standards**: Implemented SPDX license identifiers across all Python files for better compliance

### Changed
- **Backend Naming Convention**: Unified all backend names to consistent lowercase snake_case format
- **Import Organization**: Reorganized import statements across codebase to follow PEP 8 guidelines
- **CI/CD Pipeline**: Enhanced security scanning alignment with release pipeline and optimized PyPI publishing workflow

### Fixed
- **Database Operations**: Fixed URL extraction in AsyncDBWriter to properly populate journal_urls table
- **Configuration Output**: Removed timestamp prefix from config command output to ensure valid YAML format
- **Test Suite**: Eliminated RuntimeWarning about unawaited coroutines in test suite
- **CI Infrastructure**:
  - Removed unnecessary unrar fallback in macOS CI to eliminate warnings
  - Cleaned up unused GitHub Pages deployment configuration
  - Improved security scanning integration

### Removed
- **Legacy Code**: Removed backward compatibility code and comments no longer needed
- **Redundant CI Jobs**: Cleaned up duplicate PyPI publishing jobs from CI configuration

## [0.2.0] - 2025-11-20

### Added
- **Configurable API Email Addresses**: Email addresses for Crossref and OpenAlex APIs are now configurable through YAML configuration
  - Supports proper "polite pool" access patterns for better rate limits
  - Email validation with clear error messages
  - Configuration via `email` parameter in backend settings
  - Affects crossref_analyzer, openalex_analyzer, and cross_validator backends
- **Factory-Based Backend Registry**: Refactored backend registration system to support dynamic configuration
  - Enables runtime backend creation with custom parameters
  - Foundation for future configurable backend parameters
- **Centralized Logging System**: Implemented project-wide standardized logging architecture
  - Automated logging consistency checker (scripts/check-logging.py)
  - Clear separation between technical details and user-facing messages
  - Integrated into quality assurance pipeline

### Changed
- **Backend Architecture**: Moved from singleton backend instances to factory-based creation for configurable backends
- **Logging Infrastructure**: Replaced direct logging.getLogger() calls with centralized project loggers across 12 modules
  - detail_logger: Technical details, debug info, internal processing (file only)
  - status_logger: User-facing progress, status, errors (console + file)
- **Documentation**: Updated configuration examples and user guide to include email configuration
- **API Integration**: Crossref and OpenAlex backends now use configured email addresses in User-Agent headers
- **Security Documentation**: Enhanced security policy with email address privacy considerations

### Fixed
- **Code Quality**: Resolved linting and formatting issues with ruff
- **Type Safety**: Added comprehensive type annotations for new factory methods
- **Email Validation**: Proper validation prevents invalid email formats in configuration
- **Import Sorting**: Fixed import organization across codebase
- **Test Compatibility**: Updated bibtex parser test mocks for new logging system

### Removed
- **Legacy Backend Support**: Cleaned up deprecated singleton backend registration patterns
- **Temporary Test Files**: Removed bot attribution test artifacts

## [0.1.0] - 2025-11-19

Initial release of Aletheia Probe - an automated tool for assessing predatory journals using multiple data sources.

### Added

#### Core Features
- Multi-backend architecture for journal assessment from diverse data sources
- CLI interface with `aletheia-probe` command-line tool
- Intelligent input normalization and validation
- ISSN extraction and validation
- Confidence scoring based on multiple sources
- Assessment aggregation with detailed reasoning
- Local caching system for improved performance
- Configuration management via YAML files

#### Backend Integrations
- **DOAJ Backend**: Queries Directory of Open Access Journals for legitimate journals
- **Beall's List Backend**: Checks against archived predatory journal lists
- **Retraction Watch Backend**: Analyzes journal quality via retraction data
  - ~67,000 retraction records across ~27,000 journals
  - Risk-based assessment (NOTE, LOW, MODERATE, HIGH, CRITICAL)
  - Rate-based and count-based thresholds
- **Algerian Ministry Backend**: Government-verified predatory journal list (~3,300 journals)
  - RAR archive processing
  - PDF text extraction
  - Multilingual support (Arabic, French, English)
- **OpenAlex Integration**: Publication volume data for contextual retraction rates
  - On-demand API calls during assessment
  - 30-day caching
  - 240+ million scholarly works coverage

#### BibTeX Support
- `aletheia-probe bibtex <file.bib>` command for batch assessment of bibliographies
- BibTeX parsing via pybtex library
- Concurrent processing of multiple journal entries
- Exit code integration (returns 1 if predatory journals found, 0 otherwise)
- JSON and text output formats
- CI/CD integration capabilities

#### Output Formats
- JSON format for programmatic processing
- YAML format for human-readable structured output
- Text format with detailed reasoning and confidence scores
- Verbose mode with comprehensive backend results

#### Commands
- `aletheia-probe journal <name>` - Assess a single journal
- `aletheia-probe bibtex <file>` - Batch assess BibTeX bibliography
- `aletheia-probe sync` - Synchronize data from all backends
- `aletheia-probe status` - Check backend and cache status
- `aletheia-probe config` - Display current configuration

#### Database & Caching
- Normalized SQLite database schema
- Deduplication across multiple sources
- Cross-source journal tracking
- Source authority weighting
- Assessment result caching
- Key-value cache for external API data (OpenAlex)
- Article-level retraction cache

#### Technical Features
- Python 3.10+ support (tested on 3.10, 3.11, 3.12, 3.13)
- Async/await support throughout
- Comprehensive type hints with mypy strict checking
- Dual-logger system (detail logger for debugging, status logger for user output)
- Error handling with graceful degradation
- Rate limiting and API throttling
- Retry logic with exponential backoff

#### Code Quality & Development
- Ruff for fast Python linting
- Black for code formatting
- mypy for static type checking
- pytest with async support
- Pre-commit hooks
- GitHub Actions CI/CD pipeline
- Cross-platform testing (Linux, macOS, Windows)
- Code coverage reporting

#### Documentation
- Comprehensive README with quick start guide
- Backend integration documentation (state-based, not process-based)
- Coding standards referencing PEPs
- Logging usage guide
- Dependencies documentation
- Database schema reference
- Development notes and guidelines

### Infrastructure
- MIT License
- PyPI package structure
- GitHub repository with issue templates
- Security scanning (bandit, safety)
- Automated testing and builds
- Cross-platform compatibility (Linux, macOS, Windows)
