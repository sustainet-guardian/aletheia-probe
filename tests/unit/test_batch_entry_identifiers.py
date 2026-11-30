# SPDX-License-Identifier: MIT
"""Tests that a BibTeX entry's url, doi and issn reach the backends."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from aletheia_probe.article_retraction_checker import ArticleRetractionResult
from aletheia_probe.batch_assessor import BibtexBatchAssessor
from aletheia_probe.enums import AssessmentType
from aletheia_probe.models import AssessmentResult, BibtexEntry, VenueType
from aletheia_probe.normalizer import input_normalizer


def _entry(**fields: str) -> BibtexEntry:
    return BibtexEntry(
        key="k", journal_name="Journal of Testing", entry_type="article", **fields
    )


def _assessment() -> AssessmentResult:
    return AssessmentResult(
        input_query="test",
        assessment=AssessmentType.LEGITIMATE.value,
        confidence=0.9,
        overall_score=0.9,
        backend_results=[],
        metadata=None,
        reasoning=["Test"],
        processing_time=0.1,
        venue_type=VenueType.JOURNAL,
    )


class TestAddEntryIdentifiers:
    """Tests for BibtexBatchAssessor._add_entry_identifiers."""

    def test_url_and_doi_are_set(self) -> None:
        query = input_normalizer.normalize("Journal of Testing")
        BibtexBatchAssessor._add_entry_identifiers(
            query, _entry(url=" https://example.org/a/1 ", doi="10.1234/abc")
        )
        assert query.url == "https://example.org/a/1"
        assert query.doi == "10.1234/abc"

    def test_empty_fields_stay_none(self) -> None:
        query = input_normalizer.normalize("Journal of Testing")
        BibtexBatchAssessor._add_entry_identifiers(query, _entry(url="  ", doi=""))
        assert query.url is None
        assert query.doi is None

    def test_issn_field_fills_issn_and_eissn(self) -> None:
        query = input_normalizer.normalize("Journal of Testing")
        BibtexBatchAssessor._add_entry_identifiers(
            query, _entry(issn="0028-0836, 1476-4687")
        )
        assert query.normalized_venue is not None
        assert query.normalized_venue.issn == "0028-0836"
        assert query.normalized_venue.eissn == "1476-4687"
        # The dispatcher rebuilds the venue from the input identifiers.
        assert query.normalized_venue.input_identifiers == {
            "issn": "0028-0836",
            "eissn": "1476-4687",
        }

    def test_issn_in_name_takes_precedence(self) -> None:
        query = input_normalizer.normalize("Journal of Testing ISSN 1234-5679")
        BibtexBatchAssessor._add_entry_identifiers(query, _entry(issn="0028-0836"))
        assert query.normalized_venue is not None
        assert query.normalized_venue.issn == "1234-5679"
        assert query.normalized_venue.eissn == "0028-0836"

    def test_invalid_issn_is_ignored(self) -> None:
        query = input_normalizer.normalize("Journal of Testing")
        BibtexBatchAssessor._add_entry_identifiers(query, _entry(issn="n/a"))
        assert query.normalized_venue is not None
        assert query.normalized_venue.issn is None


class TestBatchPassesIdentifiers:
    """End-to-end: identifiers reach the dispatcher and split the venue cache."""

    @pytest.mark.asyncio
    async def test_identifiers_reach_dispatcher(self, tmp_path: Path) -> None:
        bibtex = """
@article{a1,
    title={First},
    journal={Nature},
    doi={10.1038/one},
    url={https://www.nature.com/articles/one},
    issn={0028-0836},
    year={2023}
}

@article{a2,
    title={Second},
    journal={Nature},
    doi={10.1038/two},
    year={2023}
}

@article{a3,
    title={Third},
    journal={Nature},
    doi={10.1038/two},
    year={2023}
}
"""
        file_path = tmp_path / "ids.bib"
        file_path.write_text(bibtex)

        with (
            patch("aletheia_probe.batch_assessor.query_dispatcher") as dispatcher,
            patch(
                "aletheia_probe.batch_assessor.ArticleRetractionChecker"
            ) as checker_class,
        ):
            dispatcher.assess_journal = AsyncMock(return_value=_assessment())
            checker_class.return_value.check_doi = AsyncMock(
                return_value=ArticleRetractionResult(doi="x", is_retracted=False)
            )

            result = await BibtexBatchAssessor.assess_bibtex_file(file_path)

        assert result.total_entries == 3
        # a2 and a3 share all identifiers; a1 differs.
        assert dispatcher.assess_journal.call_count == 2
        queries = {
            call.args[0].doi: call.args[0]
            for call in dispatcher.assess_journal.call_args_list
        }
        assert set(queries) == {"10.1038/one", "10.1038/two"}
        first = queries["10.1038/one"]
        assert first.url == "https://www.nature.com/articles/one"
        assert first.normalized_venue.issn == "0028-0836"
        assert queries["10.1038/two"].url is None
