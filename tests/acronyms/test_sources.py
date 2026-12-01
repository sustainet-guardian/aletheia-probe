# SPDX-License-Identifier: MIT
"""Evidence extraction from DBLP and OpenAlex (synthetic records only)."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from aletheia_acronyms.evidence import Evidence
from aletheia_acronyms.sources import dblp, openalex


@pytest.mark.parametrize(
    ("title", "acronym", "name"),
    [
        (
            "Proceedings of the 41th Design Automation Conference, DAC 2004, "
            "San Diego, CA, USA, June 7-11, 2004",
            "DAC",
            "Proceedings of the 41th Design Automation Conference",
        ),
        (
            "WEBIST 2011, Proceedings of the 7th International Conference on Web "
            "Information Systems and Technologies, Noordwijkerhout, The Netherlands",
            "WEBIST",
            "Proceedings of the 7th International Conference on Web Information "
            "Systems and Technologies",
        ),
        (
            "CCS '21: 2021 ACM SIGSAC Conference on Computer and Communications "
            "Security, Virtual Event, Republic of Korea, November 15 - 19, 2021",
            "CCS",
            "CCS '21: 2021 ACM SIGSAC Conference on Computer and Communications "
            "Security",
        ),
        (
            "28th Annual IEEE Conference on Local Computer Networks (LCN 2003), "
            "The Conference on Leading Edge and Practical Computer Networking",
            "LCN",
            "28th Annual IEEE Conference on Local Computer Networks (LCN 2003)",
        ),
        # A name containing a comma is kept whole
        (
            "Asilomar Conference on Signals, Systems and Computers, ACSSC 2012, "
            "Pacific Grove, CA, USA",
            "ACSSC",
            "Asilomar Conference on Signals, Systems and Computers",
        ),
        (
            "Proceedings of the Ninth International Workshop on Natural Language "
            "Processing for Social Media, SocialNLP@NAACL 2021, Online, June 10, 2021",
            "SocialNLP",
            "Proceedings of the Ninth International Workshop on Natural Language "
            "Processing for Social Media",
        ),
    ],
)
def test_dblp_name_for_acronym(title: str, acronym: str, name: str) -> None:
    assert dblp.name_for_acronym(title, acronym) == name


@pytest.mark.parametrize(
    ("title", "acronym"),
    [
        # The acronym does not occur in the title: no pair
        (
            "Engineering Psychology and Cognitive Ergonomics - 22nd International "
            "Conference, EPCE 2025, Held as Part of the 27th HCI International "
            "Conference, HCII 2025",
            "HCI",
        ),
        # Only a place follows "ACR YEAR" at the start
        ("AFRICON 2007, Pointe aux Piments, Mauritius", "AFRICON"),
        # Only the kind of event precedes "ACR YEAR"
        ("10th International Conference, ACG 2003, Graz, Austria", "ACG"),
        # The acronym only occurs inside the name
        (
            "Proceedings of the ACM SIGCOMM 2010 Conference on Applications, "
            "Technologies, Architectures, and Protocols for Computer Communications",
            "SIGCOMM",
        ),
    ],
)
def test_dblp_skips_titles_without_the_acronym(title: str, acronym: str) -> None:
    assert dblp.name_for_acronym(title, acronym) is None


def _write_dblp_dump(path: Path) -> None:
    records = [
        (
            "conf/ccs/2021",
            "CCS",
            "CCS '21: 2021 ACM SIGSAC Conference on Computer "
            "and Communications Security, Virtual Event, Republic of Korea",
        ),
        (
            "conf/ccs/2023",
            "CCS",
            "Proceedings of the 2023 ACM SIGSAC Conference on "
            "Computer and Communications Security, CCS 2023, Copenhagen, Denmark",
        ),
        (
            "conf/ica3pp/2020-2",
            "ICA3PP (2)",
            "Algorithms and Architectures for "
            "Parallel Processing - 20th International Conference, ICA3PP 2020, "
            "New York City, NY, USA",
        ),
        # Not an acronym booktitle
        (
            "conf/aaaiss/2005-1",
            "AAAI Spring Symposium: AI Technologies",
            "AI Technologies, Papers from the 2005 AAAI Spring Symposium",
        ),
        # Not a conference
        ("books/x/y", "XYZ", "Something, XYZ 2001"),
    ]
    lines = ['<?xml version="1.0" encoding="ISO-8859-1"?>', "<dblp>"]
    for key, booktitle, title in records:
        lines += [
            f'<proceedings mdate="2024-01-01" key="{key}">',
            f"<title>{title.replace('&', '&amp;')}</title>",
            f"<booktitle>{booktitle}</booktitle>",
            "</proceedings>",
        ]
    lines.append("</dblp>")
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def test_dblp_extract(tmp_path: Path) -> None:
    dump = tmp_path / "dblp.xml.gz"
    _write_dblp_dump(dump)

    evidence = list(dblp.extract(dump))

    assert {(e.acronym, e.record) for e in evidence} == {
        ("CCS", "conf/ccs"),
        ("ICA3PP", "conf/ica3pp"),
    }
    assert all(e.license == "CC0-1.0" and e.source == "dblp" for e in evidence)
    assert all(e.entity_type == "conference" for e in evidence)


def test_openalex_evidence_for_source() -> None:
    source = {
        "id": "https://openalex.org/S4210238307",
        "display_name": "Physical review. D/Physical review. D.",
        "alternate_titles": ["PRD", "Physical Review D"],
        "type": "journal",
    }
    evidence = openalex.evidence_for_source(source)

    # The source counts once; the second name only links its key.
    assert evidence == [
        Evidence("PRD", name, "journal", "openalex", "CC0-1.0", "S4210238307", count)
        for name, count in [
            ("Physical review. D/Physical review. D.", 1),
            ("Physical Review D", 0),
        ]
    ]


def test_openalex_parenthesized_words_are_no_acronyms() -> None:
    """ "(Online)", "(Print)", "(Paris)" are not acronyms."""
    source = {
        "id": "S3",
        "display_name": "Journal of Testing (Online)",
        "alternate_titles": [
            "Journal of Testing (Paris)",
            "Journal of Testing (Print)",
        ],
        "type": "journal",
    }
    assert openalex.evidence_for_source(source) == []


def test_openalex_trailing_acronym_and_skipped_types() -> None:
    conference = {
        "id": "https://openalex.org/S4363608991",
        "display_name": "Conference on Empirical Methods in Natural Language "
        "Processing (EMNLP)",
        "alternate_titles": [],
        "type": "conference",
    }
    repository = {"id": "S1", "display_name": "arXiv (ARXIV)", "type": "repository"}

    assert [
        (e.acronym, e.entity_type) for e in openalex.evidence_for_source(conference)
    ] == [("EMNLP", "conference")]
    assert openalex.evidence_for_source(repository) == []


def test_openalex_extract_reads_snapshot_dir(tmp_path: Path) -> None:
    part = tmp_path / "updated_date=2026-10-14" / "part_0000.gz"
    part.parent.mkdir()
    with gzip.open(part, "wt", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "id": "https://openalex.org/S2",
                    "display_name": "Journal of Testing",
                    "alternate_titles": ["JOT"],
                    "type": "journal",
                }
            )
            + "\n"
        )
    assert [e.acronym for e in openalex.extract(tmp_path)] == ["JOT"]


def test_openalex_issns_go_with_the_counted_name() -> None:
    source = {
        "id": "https://openalex.org/S5",
        "display_name": "ACM Transactions on Sensor Networks",
        "alternate_titles": ["TOSN", "ACM Trans. Sens. Netw."],
        "issn": ["1550-4867", "1550-4859"],
        "type": "journal",
    }
    evidence = openalex.evidence_for_source(source)
    assert [(e.name, e.issns) for e in evidence] == [
        ("ACM Transactions on Sensor Networks", ("1550-4859", "1550-4867")),
        ("ACM Trans. Sens. Netw.", ()),
    ]
