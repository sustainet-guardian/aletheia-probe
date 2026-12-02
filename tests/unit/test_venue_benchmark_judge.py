# SPDX-License-Identifier: MIT
"""Judgement of the venue benchmark (scripts/venue_resolution_benchmark.py)."""

import runpy
from pathlib import Path
from typing import Any

import pytest


SCRIPT = Path(__file__).parents[2] / "scripts" / "venue_resolution_benchmark.py"
judge = runpy.run_path(str(SCRIPT))["_judge"]


def match(name: str, *issns: str) -> dict[str, Any]:
    return {
        "backend": "scopus",
        "assessment": "legitimate",
        "name": name,
        "issn": list(issns),
    }


@pytest.mark.parametrize(
    ("matches", "judgement"),
    [
        # Same ISSN
        ([match("Physical Review B", "1098-0121")], "correct"),
        # Current ISSN of the same journal: the DOI predates the change (#1179)
        ([match("Physical Review B", "2469-9950", "2469-9969")], "plausible"),
        # Other ISSN and another title
        ([match("Physical Review X", "2160-3308")], "wrong"),
        ([], "not_found"),
    ],
)
def test_issn_and_title(matches: list[dict[str, Any]], judgement: str) -> None:
    answer = {
        "issn": ["1098-0121", "1550-235X"],
        "container_title": "Physical Review B",
    }
    assert judge(answer, {"matches": matches}) == judgement


def test_unknown_doi() -> None:
    assert judge(None, {"matches": []}) == "no_reference"
