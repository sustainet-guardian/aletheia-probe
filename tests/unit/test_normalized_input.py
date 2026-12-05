# SPDX-License-Identifier: MIT
"""Tests for the reader of normalized bibliography records (schema 4)."""

import json
from pathlib import Path
from typing import Any

import pytest

from aletheia_probe.normalized_input import (
    EntryUnit,
    NormalizedInputError,
    entry_from_record,
    index_entry_units,
    load_unit,
    read_submission_ids,
    read_unit_records,
)


FIELD_NAMES = (
    "journal",
    "booktitle",
    "title",
    "year",
    "doi",
    "issn",
    "url",
    "publisher",
    "authors",
    "arxiv_id",
    "author",
    "journaltitle",
    "series",
    "organization",
    "isbn",
    "howpublished",
    "eprint",
    "archiveprefix",
)


def make_entry(
    arxiv_id: str = "2601.00001",
    source_file: str = "refs.bib",
    key: str = "k",
    entry_type: str | None = "article",
    cited: bool = True,
    **values: str,
) -> dict[str, Any]:
    """Build one entries.jsonl record with all fields (null if not given)."""
    fields = {name: values.get(name) for name in FIELD_NAMES}
    return {
        "schema_version": "5",
        "arxiv_id": arxiv_id,
        "source_file": source_file,
        "key": key,
        "cited": cited,
        "only_nocite": False,
        "cite_count": 1 if cited else 0,
        "duplicate_of": None,
        "entry_type": entry_type,
        "fields": fields,
        "field_origin": {
            name: "absent" if value is None else "structured"
            for name, value in fields.items()
        },
        "identity_basis": "name_only",
        "raw_text": None,
    }


def make_submission(arxiv_id: str) -> dict[str, Any]:
    return {"schema_version": "5", "arxiv_id": arxiv_id}


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> Path:
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )
    return path


class TestSchemaVersion:
    def test_unknown_version_in_submissions_is_rejected(self, tmp_path: Path) -> None:
        record = make_submission("2601.00001") | {"schema_version": "2"}
        path = write_jsonl(tmp_path / "submissions.jsonl", [record])
        with pytest.raises(NormalizedInputError, match="schema_version '2'"):
            read_submission_ids(path)

    def test_previous_version_is_rejected(self, tmp_path: Path) -> None:
        record = make_submission("2601.00001") | {"schema_version": "4"}
        path = write_jsonl(tmp_path / "submissions.jsonl", [record])
        with pytest.raises(NormalizedInputError, match="supported: 5"):
            read_submission_ids(path)

    def test_missing_version_in_entries_is_rejected(self, tmp_path: Path) -> None:
        record = make_entry(journal="J")
        del record["schema_version"]
        path = write_jsonl(tmp_path / "entries.jsonl", [record])
        with pytest.raises(NormalizedInputError, match="schema_version None"):
            index_entry_units(path, {"2601.00001"})

    def test_invalid_json_is_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "entries.jsonl"
        path.write_text("{not json\n", encoding="utf-8")
        with pytest.raises(NormalizedInputError, match="invalid JSON"):
            index_entry_units(path, set())


class TestIndexEntryUnits:
    def test_units_group_consecutive_lines(self, tmp_path: Path) -> None:
        records = [
            make_entry("2601.00001", "a.bib", "k1", journal="J1"),
            make_entry("2601.00001", "a.bib", "k2", journal="J2"),
            make_entry("2601.00001", "b.bbl", "k1", entry_type=None),
            make_entry("2601.00002", "a.bib", "k1", journal="J3"),
        ]
        path = write_jsonl(tmp_path / "entries.jsonl", records)

        units = index_entry_units(path, {"2601.00001", "2601.00002"})

        assert [(u.key, u.line_count) for u in units] == [
            ("2601.00001/a.bib", 2),
            ("2601.00001/b.bbl", 1),
            ("2601.00002/a.bib", 1),
        ]
        assert [r["key"] for r in read_unit_records(path, units[0])] == ["k1", "k2"]
        assert read_unit_records(path, units[2])[0]["fields"]["journal"] == "J3"

    def test_offsets_count_bytes_of_non_ascii_lines(self, tmp_path: Path) -> None:
        records = [
            make_entry("2601.00001", "a.bib", "k1", journal="Zeitschrift für Physik"),
            make_entry("2601.00002", "a.bib", "k1", journal="Ångström"),
        ]
        path = write_jsonl(tmp_path / "entries.jsonl", records)

        units = index_entry_units(path, {"2601.00001", "2601.00002"})

        assert read_unit_records(path, units[1])[0]["fields"]["journal"] == "Ångström"

    def test_unit_split_over_non_consecutive_lines_is_rejected(
        self, tmp_path: Path
    ) -> None:
        records = [
            make_entry("2601.00001", "a.bib", "k1"),
            make_entry("2601.00001", "b.bib", "k1"),
            make_entry("2601.00001", "a.bib", "k2"),
        ]
        path = write_jsonl(tmp_path / "entries.jsonl", records)
        with pytest.raises(NormalizedInputError, match="not on consecutive lines"):
            index_entry_units(path, {"2601.00001"})

    def test_entry_of_unknown_submission_is_rejected(self, tmp_path: Path) -> None:
        path = write_jsonl(tmp_path / "entries.jsonl", [make_entry("2601.00009")])
        with pytest.raises(NormalizedInputError, match="not in submissions"):
            index_entry_units(path, {"2601.00001"})


class TestEntryFromRecord:
    def test_article_uses_journal(self) -> None:
        entry = entry_from_record(
            make_entry(journal="Physical Review B", doi="10.1103/x", year="2001")
        )
        assert entry.state == "assessed"
        assert entry.journal_name == "Physical Review B"
        assert entry.doi == "10.1103/x"
        assert entry.year == "2001"

    def test_article_falls_back_to_journaltitle(self) -> None:
        entry = entry_from_record(make_entry(journaltitle="Nature Physics"))
        assert entry.journal_name == "Nature Physics"

    def test_conference_prefers_series_over_booktitle(self) -> None:
        entry = entry_from_record(
            make_entry(
                entry_type="inproceedings",
                booktitle="Proceedings of the 2023 Conference X",
                series="CONFX",
            )
        )
        assert entry.state == "assessed"
        assert entry.journal_name == "CONFX"
        assert entry.venue_field == "series"
        assert entry.booktitle == "Proceedings of the 2023 Conference X"

    def test_missing_entry_type_is_unsupported(self) -> None:
        entry = entry_from_record(make_entry(entry_type=None, title="T"))
        assert entry.state == "unsupported_type"

    @pytest.mark.parametrize("origin", ["markup", "macro"])
    def test_untyped_entry_with_journal_from_markup_is_article(
        self, origin: str
    ) -> None:
        record = make_entry(entry_type=None, journal="Astrophys. J.")
        record["field_origin"]["journal"] = origin
        entry = entry_from_record(record)
        assert entry.state == "assessed"
        assert entry.entry_type == "article"
        assert entry.journal_name == "Astrophys. J."
        assert entry.venue_field == "journal"

    def test_untyped_entry_with_other_journal_origin_is_unsupported(self) -> None:
        record = make_entry(entry_type=None, journal="Astrophys. J.")
        record["field_origin"]["journal"] = "heuristic"
        assert entry_from_record(record).state == "unsupported_type"

    def test_other_entry_type_is_unsupported(self) -> None:
        entry = entry_from_record(make_entry(entry_type="book", publisher="P"))
        assert entry.state == "unsupported_type"

    def test_journal_entry_without_venue_is_no_venue(self) -> None:
        entry = entry_from_record(make_entry(title="Some title"))
        assert entry.state == "no_venue"

    def test_preprint_check_reads_eprint_and_url(self) -> None:
        entry = entry_from_record(
            make_entry(journal="ArXiv e-prints", eprint="2401.00001")
        )
        assert entry.state == "preprint"

    def test_identifier_rule(self) -> None:
        record = make_entry(journal="Some Journal")
        assert entry_from_record(record).state == "assessed"
        assert entry_from_record(record, require_identifier=True).state == (
            "no_identifier"
        )
        with_issn = make_entry(journal="Some Journal", issn="1234-5678")
        assert entry_from_record(with_issn, require_identifier=True).state == (
            "assessed"
        )

    def test_latex_in_fields_is_cleaned_as_for_bibtex(self) -> None:
        entry = entry_from_record(
            make_entry(journal='Zeitschrift f\\"ur {Naturforschung}')
        )
        assert entry.journal_name == "Zeitschrift für Naturforschung"

    def test_author_with_line_breaks_is_split_like_bibtex(self) -> None:
        entry = entry_from_record(
            make_entry(journal="J", author="Guibin Chen and\n      Dixuan Lin")
        )
        assert entry.authors == "Chen, Guibin; Lin, Dixuan"

    def test_whitespace_in_venue_is_collapsed(self) -> None:
        entry = entry_from_record(make_entry(journal="Physical\n   Review  B"))
        assert entry.journal_name == "Physical Review B"

    def test_fields_not_an_object_is_parse_error(self) -> None:
        record = make_entry()
        record["fields"] = None
        assert entry_from_record(record).state == "parse_error"


def test_load_unit_returns_entries_and_extras(tmp_path: Path) -> None:
    records = [
        make_entry(key="k1", journal="J", cited=True),
        make_entry(key="k2", entry_type=None, cited=False),
    ]
    path = write_jsonl(tmp_path / "entries.jsonl", records)
    unit = EntryUnit("2601.00001", "refs.bib", 0, 2)

    entries, extras = load_unit(path, unit)

    assert [e.state for e in entries] == ["assessed", "unsupported_type"]
    assert all(e.raw_entry is None for e in entries)
    assert extras == [
        {
            "arxiv_id": "2601.00001",
            "source_file": "refs.bib",
            "cited": True,
            "only_nocite": False,
            "cite_count": 1,
            "duplicate_of": None,
            "entry_type_inferred": False,
            "venue_origin": "structured",
        },
        {
            "arxiv_id": "2601.00001",
            "source_file": "refs.bib",
            "cited": False,
            "only_nocite": False,
            "cite_count": 0,
            "duplicate_of": None,
            "entry_type_inferred": False,
            "venue_origin": None,
        },
    ]


def test_extras_of_inferred_article_give_venue_origin(tmp_path: Path) -> None:
    record = make_entry(source_file="main.bbl", entry_type=None, journal="ApJ")
    record["field_origin"]["journal"] = "macro"
    path = write_jsonl(tmp_path / "entries.jsonl", [record])

    entries, extras = load_unit(path, EntryUnit("2601.00001", "main.bbl", 0, 1))

    assert entries[0].state == "assessed"
    assert extras[0]["entry_type_inferred"] is True
    assert extras[0]["venue_origin"] == "macro"


def test_duplicate_line_is_not_classified(tmp_path: Path) -> None:
    record = make_entry(source_file="main.bbl", entry_type=None, journal="ApJ")
    record["duplicate_of"] = "refs.bib"
    path = write_jsonl(tmp_path / "entries.jsonl", [record])

    entries, extras = load_unit(path, EntryUnit("2601.00001", "main.bbl", 0, 1))

    assert entries[0].state == "duplicate"
    assert "refs.bib" in (entries[0].state_reason or "")
    assert extras[0]["duplicate_of"] == "refs.bib"
    assert extras[0]["cite_count"] == 1


def test_uncited_line_is_not_classified_with_cited_only(tmp_path: Path) -> None:
    records = [
        make_entry(key="k1", journal="J", cited=True),
        make_entry(key="k2", journal="J", cited=False),
    ]
    path = write_jsonl(tmp_path / "entries.jsonl", records)
    unit = EntryUnit("2601.00001", "refs.bib", 0, 2)

    entries, extras = load_unit(path, unit, cited_only=True)
    assert [e.state for e in entries] == ["assessed", "not_cited"]
    assert extras[1]["cited"] is False

    entries, _extras = load_unit(path, unit)
    assert [e.state for e in entries] == ["assessed", "assessed"]
