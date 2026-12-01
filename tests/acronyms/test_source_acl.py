# SPDX-License-Identifier: MIT
"""Evidence extraction from the ACL Anthology (synthetic records only)."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from aletheia_acronyms.evidence import Evidence
from aletheia_acronyms.sources import acl


VENUES = {
    "acl": {
        "acronym": "ACL",
        "name": "Annual Meeting of the Association for Computational Linguistics",
        "oldstyle_letter": "P",
    },
    "tacl": {
        "acronym": "TACL",
        "name": "Transactions of the Association for Computational Linguistics",
        "oldstyle_letter": "Q",
        "type": "journal",
    },
    "ws": {
        "acronym": "WS",
        "name": "Other Workshops and Events",
        "oldstyle_letter": "W",
    },
    "findings": {"acronym": "Findings", "name": "Findings of the Association"},
}

BIBTEX = """
@proceedings{acl-2023-long,
    title = "Proceedings of the 61st Annual Meeting of the {A}ssociation for
      {C}omputational {L}inguistics (Volume 1: Long Papers)",
    url = "https://aclanthology.org/2023.acl-long.0/",
}
@inproceedings{a-2023-paper,
    title = "A Paper",
    booktitle = "Proceedings of the 61st Annual Meeting of the {A}ssociation for
      {C}omputational {L}inguistics (Volume 1: Long Papers)",
    url = "https://aclanthology.org/2023.acl-long.1/",
}
@proceedings{acl-2023-short,
    title = "Proceedings of the 61st Annual Meeting of the {A}ssociation for
      {C}omputational {L}inguistics (Volume 2: Short Papers)",
    url = "https://aclanthology.org/2023.acl-short.0/",
}
@inproceedings{old-1,
    title = "An Old Paper",
    booktitle = "Proceedings of the 55th Annual Meeting of the Association for
      Computational Linguistics (Volume 1: Long Papers)",
    url = "https://aclanthology.org/P17-1001",
}
@article{t-2023-1,
    title = "A Journal Paper",
    journal = "Transactions of the Association for Computational Linguistics",
    url = "https://aclanthology.org/2023.tacl-1.5/",
}
@inproceedings{w-2019-1,
    title = "A Workshop Paper",
    booktitle = "Proceedings of the Workshop on Something Else",
    url = "https://aclanthology.org/W19-9001",
}
"""


@pytest.mark.parametrize(
    ("url", "volume"),
    [
        ("https://aclanthology.org/2023.acl-long.0/", ("acl", "2023.acl-long")),
        ("https://aclanthology.org/2023.tacl-1.5/", ("tacl", "2023.tacl-1")),
        ("https://aclanthology.org/P17-1001", ("acl", "P17-1")),
        ("https://aclanthology.org/Z17-1001", None),
        ("https://example.org/paper", None),
    ],
)
def test_volume_of(url: str, volume: tuple[str, str] | None) -> None:
    assert acl.volume_of(url, {"P": "acl"}) == volume


def test_evidence_counts_volumes_and_links_volume_titles() -> None:
    evidence = acl.evidence_for_venues(VENUES, BIBTEX)
    common = {"source": "acl", "license": "CC-BY-4.0"}
    assert evidence == [
        Evidence(
            acronym="ACL",
            name="Annual Meeting of the Association for Computational Linguistics",
            entity_type="conference",
            record="acl:acl",
            count=3,
            **common,
        ),
        *(
            Evidence(
                acronym="ACL",
                name=f"Proceedings of the {title}",
                entity_type="conference",
                record="acl:acl",
                count=0,
                **common,
            )
            for title in (
                "61st Annual Meeting of the Association for Computational "
                "Linguistics (Volume 1: Long Papers)",
                "61st Annual Meeting of the Association for Computational "
                "Linguistics (Volume 2: Short Papers)",
                "55th Annual Meeting of the Association for Computational "
                "Linguistics (Volume 1: Long Papers)",
            )
        ),
        Evidence(
            acronym="TACL",
            name="Transactions of the Association for Computational Linguistics",
            entity_type="journal",
            record="acl:tacl",
            count=1,
            **common,
        ),
    ]


def test_extract_reads_both_files(tmp_path: Path) -> None:
    (tmp_path / acl.VENUES_FILE).write_text(json.dumps(VENUES), encoding="utf-8")
    with gzip.open(tmp_path / acl.BIBTEX_FILE, "wt", encoding="utf-8") as f:
        f.write(BIBTEX)
    assert [e.acronym for e in acl.extract(tmp_path) if e.count] == ["ACL", "TACL"]
