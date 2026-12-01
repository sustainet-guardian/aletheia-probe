# Building acronym datasets (`ap-acronym`)

`ap-acronym` builds venue acronym datasets from open bibliographic data. It
is installed with aletheia-probe but is a separate tool: aletheia-probe
itself only reads a finished dataset (`aletheia-probe acronym import` /
`sync`).

The sources meet only while building, never during an assessment.

## Steps

```bash
# 1. Extract evidence: a source names an acronym and a venue together
ap-acronym extract dblp dblp.xml.gz -o dblp.jsonl
ap-acronym extract openalex openalex-sources/ -o openalex.jsonl

# 2. Build a dataset; --license keeps only evidence under that license
ap-acronym build dblp.jsonl openalex.jsonl --license CC0-1.0 -o dataset.json

# 3. Review report: ambiguity and disagreement between sources
ap-acronym report dataset.json --acronym CCS --acronym ICML -o report.md
```

## Sources

| source | input | license | evidence |
|---|---|---|---|
| `dblp` | the DBLP XML dump `dblp.xml.gz` | CC0 1.0 | a proceedings volume whose title contains its booktitle acronym ("…, CCS 2023, …") next to the conference name; counted per volume, linked per DBLP series |
| `openalex` | the `sources` entity of the OpenAlex snapshot (`s3://openalex/data/jsonl/sources/`, gzipped JSON lines) | CC0 1.0 | a journal or conference source with an acronym in a name ("… (EMNLP)") or as an alternate title ("PRD"); counted per source, linked per source id |

Each evidence line carries its source and license, so one build can produce
a public dataset (`--license CC0-1.0`) and a research dataset (all
licenses) from the same evidence, and a source can be removed again later.

## How venues are formed

Within one acronym, names are grouped into venues:

- names with the same `venue_key` (aletheia-probe's matching key) are one
  venue, so editions fall together;
- names given by the same source record (a DBLP series, an OpenAlex
  source) are one venue, even if their keys differ.

Nothing is selected or discarded: an acronym keeps all its venues, each
with its evidence per source. Resolving an acronym is left to the
consumer.

## Dataset format

```json
{
  "format": "aletheia-acronyms",
  "schema_version": 1,
  "licenses": ["CC0-1.0"],
  "sources": {"dblp": {"license": "CC0-1.0", "evidence": 16210}},
  "acronyms": [
    {
      "acronym": "CCS",
      "venues": [
        {
          "name": "ACM Conference on Computer and Communications Security",
          "keys": ["acm conference on computer and communications security"],
          "names": ["…"],
          "entity_types": {"conference": 20},
          "issns": [],
          "evidence": {"dblp": {"records": 1, "count": 20}}
        }
      ]
    }
  ]
}
```

`count` is the number of volumes (DBLP) or sources (OpenAlex), `records`
the number of distinct series or sources. Venues are ordered by evidence.

`aletheia-probe acronym import` reads this format and stores every venue
with its keys, ISSNs and evidence.
