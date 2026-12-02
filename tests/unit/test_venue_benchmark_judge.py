# SPDX-License-Identifier: MIT
"""Judgement and cached-only mode of the venue benchmark
(scripts/venue_resolution_benchmark.py)."""

import os
import runpy
from pathlib import Path
from typing import Any

import pytest


SCRIPT = Path(__file__).parents[2] / "scripts" / "venue_resolution_benchmark.py"
BENCHMARK = runpy.run_path(str(SCRIPT))
judge = BENCHMARK["_judge"]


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
        ([match("Physical Review B", "2469-9950", "2469-9969")], "correct"),
        # Other ISSN, even with the same title
        ([match("Physical Review B", "2160-3308")], "wrong"),
        ([match("Physical Review X", "2160-3308")], "wrong"),
        ([], "not_found"),
    ],
)
def test_issn(matches: list[dict[str, Any]], judgement: str) -> None:
    answer = {
        "issn": ["1098-0121", "1550-235X"],
        "title_issns": ["1098-0121", "1550-235X", "2469-9950", "2469-9969"],
        "container_title": "Physical Review B",
    }
    assert judge(answer, {"matches": matches}) == judgement


def test_unknown_doi() -> None:
    assert judge(None, {"matches": []}) == "no_reference"


def test_cached_only_mode_uses_the_synced_doaj_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aletheia_probe.dispatcher import query_dispatcher

    # Restored after the test: the function patches the global dispatcher
    for name in ("_get_enabled_backends", "_resolve_identifiers_from_openalex"):
        monkeypatch.setattr(query_dispatcher, name, getattr(query_dispatcher, name))
    monkeypatch.setenv("DOAJ_MODE", "remote")

    BENCHMARK["_use_cached_backends_only"]()

    assert os.environ["DOAJ_MODE"] == "local"
