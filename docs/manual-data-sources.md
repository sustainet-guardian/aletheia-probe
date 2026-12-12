# Manually Provided Data Sources

Most backends fetch their data automatically during `aletheia-probe sync`.
Three backends instead read a **file that you download yourself**, because
their providers do not offer a stable, directly downloadable URL.

Each one looks for its file in a fixed directory (see
[Files and Directories](configuration.md#files-and-directories); with
`ALETHEIA_PROBE_HOME` set, all of them are under that directory), and only
accepts filenames matching a fixed pattern. If no matching file is found, the backend is skipped during
sync with a message such as:

```
doaj: No DOAJ journal list found in /home/user/.local/share/aletheia-probe/doaj
```

| Backend | Place file in (Linux) | Filename must match | Adds |
|---------|---------------|---------------------|------|
| `scopus` | `~/.local/share/aletheia-probe/scopus/` (data directory) | `ext_list_*.xlsx` | ~30,000 indexed journals |
| `doaj` | `~/.local/share/aletheia-probe/doaj/` (data directory) | `doaj_journalcsv_*.csv` | ~23,000 open-access journals |
| `dblp_venues` | `~/.cache/aletheia-probe/dblp/` (download directory) | `dblp.xml.gz` (exact name) | CS conference and journal venues |

If several matching files are present, the most recently modified one is used.

---

## Scopus journal list

**Adds** over 30,000 active subscription journals from the major publishers
(Elsevier, Springer, Wiley, …) — the broadest source of `legitimate`
classifications for paywalled journals, which DOAJ does not cover.

1. Download the spreadsheet, either
   - the current list from Elsevier: "Download the Source title list" on
     <https://www.elsevier.com/products/scopus/content> (e.g.
     `ext_list_Oct_2026.xlsx`), or
   - the October 2024 list from
     [researchgate.net](https://www.researchgate.net/publication/384898389_Last_Update_of_Scopus_Indexed_Journal's_List_-_October_2024)
2. Place it in `scopus/` of the data directory, keeping the `ext_list_` prefix:

   ```bash
   mkdir -p ~/.local/share/aletheia-probe/scopus/
   cp ~/Downloads/ext_list_Oct_2026.xlsx ~/.local/share/aletheia-probe/scopus/
   ```

3. Run `aletheia-probe sync scopus`

---

## DOAJ journal list

**Adds** ~23,000 vetted open-access journals — the strongest single signal for
a `legitimate` classification.

1. Download the journals CSV from <https://doaj.org/csv>
2. Place it in `doaj/` of the data directory under its downloaded name:

   ```bash
   mkdir -p ~/.local/share/aletheia-probe/doaj/
   cp ~/Downloads/doaj_journalcsv_20260810_2320_utf8.csv ~/.local/share/aletheia-probe/doaj/
   ```

   Both of DOAJ's naming schemes are accepted — the current
   `doaj_journalcsv_*.csv` and the older `journalcsv__doaj_*.csv` — so no
   renaming is needed. Any other name (e.g. `doaj.csv`) is ignored.

3. Run `aletheia-probe sync doaj`

This file also enables fully offline DOAJ lookups — see
[Local DOAJ Backend](local-doaj-backend.md).

---

## DBLP venue dump

**Adds** computer-science conference and journal venue series, used for
acronym-based venue expansion (e.g. resolving `NeurIPS` or `ICSE` to a venue).

1. Download `dblp.xml.gz` (about 1.1 GB) from <https://dblp.org/xml/>.
   dblp.org has rejected command-line downloads in the past; if `curl` or
   `wget` does not return a gzip file, download it in a browser instead:

   ```bash
   curl -L -o dblp.xml.gz https://dblp.org/xml/dblp.xml.gz
   gzip -t dblp.xml.gz   # verify the download
   ```
2. Place it in `dblp/` of the download directory under its exact name:

   ```bash
   mkdir -p ~/.cache/aletheia-probe/dblp/
   cp ~/Downloads/dblp.xml.gz ~/.cache/aletheia-probe/dblp/
   ```

3. Run `aletheia-probe sync dblp_venues`. DBLP is a large dataset and is not
   part of a plain `aletheia-probe sync`; name it explicitly or pass
   `--include-large-datasets`.

Parsing the dump takes several minutes and prints progress. It also writes
the publications of DBLP (about 7.8 million, outside CoRR) to the cache table
`dblp_works`, by which a negative-list hit on a venue name is checked against
the cited work. A source that is up to date is parsed again if that table is
empty. If the file is
missing, sync will attempt a download and fail with
`Error - Not a gzipped file`.

If you host the dump internally, point the tool at your mirror instead and
sync will download it automatically — in `~/.config/aletheia-probe/config.yaml`:

```yaml
data_source_urls:
  dblp_xml_dump_url: "https://your-mirror.example.org/dblp.xml.gz"
```

---

## Verifying that a file was picked up

```bash
aletheia-probe sync doaj
```

A successful sync names the file it used:

```
doaj: Found journal list: doaj_journalcsv_20260810_2320_utf8.csv
doaj: Processed 23294 journals
```

In `aletheia-probe status`, `✅` only means the backend is enabled, and
`cached` is the backend *type*, not a data state. The data state follows as
`📊 has data (N entries)` or `📭 no data`:

```
✅ doaj        (enabled, cached, mode=remote) 📊 has data (23,072 entries) (updated: ...)
✅ dblp_venues (enabled, cached) 📭 no data
```

---

## Keeping the data fresh

Re-running sync within 30 days of the last successful update is a no-op.
After replacing a file with a newer download, force the update:

```bash
aletheia-probe sync doaj --force
```
