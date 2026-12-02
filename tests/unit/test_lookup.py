# SPDX-License-Identifier: MIT
"""Tests for the venue lookup service."""

from unittest.mock import Mock, patch

from aletheia_probe.cache import AcronymVenue, IdentifierClaims
from aletheia_probe.lookup import VenueLookupService
from aletheia_probe.models import VenueType


def _claims(issn: str | None = None, eissn: str | None = None) -> IdentifierClaims:
    """Build consistent single-source identifier claims for mocks."""
    return IdentifierClaims(
        normalized_name="test",
        issns={issn: ["test_source"]} if issn else {},
        eissns={eissn: ["test_source"]} if eissn else {},
        source_count=1 if issn or eissn else 0,
    )


def _idle_acronym_cache() -> Mock:
    """Acronym cache mock that resolves nothing."""
    acronym_cache = Mock()
    acronym_cache.venues_for_acronym.return_value = []
    acronym_cache.venues_for_name.return_value = []
    acronym_cache.venues_for_issn.return_value = []
    return acronym_cache


def _venue(
    name: str, acronym: str, entity_type: str, issns: tuple[str, ...] = ()
) -> AcronymVenue:
    return AcronymVenue(
        acronym=acronym,
        name=name,
        entity_type=entity_type,
        entity_types={entity_type: 1},
        evidence={
            "dblp": {"records": 1, "count": 1},
            "openalex": {"records": 1, "count": 1},
        },
        weight=2,
        issns=issns,
        keys=(),
    )


class TestVenueLookupService:
    """Test cases for local lookup behavior."""

    def test_lookup_collects_cache_and_variant_candidates(self):
        """Collect normalized names and identifiers from local cache sources."""
        acronym_cache = Mock()
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []
        journal_cache.has_venue_key.return_value = False

        journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims(
            issn="0028-0836", eissn="1476-4687"
        )
        journal_cache.search_journals.return_value = [
            {"display_name": "Nature", "issn": "0028-0836", "eissn": "1476-4687"}
        ]

        nature = _venue("nature", "NAT", "journal", ("0028-0836",))
        acronym_cache.venues_for_acronym.return_value = []
        acronym_cache.venues_for_name.return_value = [nature]
        acronym_cache.venues_for_issn.return_value = [nature]

        service = VenueLookupService(
            acronym_cache=acronym_cache,
            journal_cache=journal_cache,
        )
        result = service.lookup("Nature 0028-0836", VenueType.JOURNAL)

        assert result.issn_valid is True
        assert "nature" in result.normalized_names
        assert "0028-0836" in result.issns
        assert "1476-4687" in result.eissns
        assert any(c.source == "journal_cache_exact" for c in result.candidates)
        assert any(c.source == "acronym_variant" for c in result.candidates)
        assert any(c.source == "acronym_issn" for c in result.candidates)

    def test_lookup_resolves_standalone_conference_acronym(self):
        """Resolve standalone acronym candidates for conference lookup."""
        acronym_cache = Mock()
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []

        journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims()
        journal_cache.search_journals.return_value = []

        acronym_cache.venues_for_acronym.return_value = [
            _venue("international conference on machine learning", "ICML", "conference")
        ]
        acronym_cache.venues_for_name.return_value = []
        acronym_cache.venues_for_issn.return_value = []

        service = VenueLookupService(
            acronym_cache=acronym_cache,
            journal_cache=journal_cache,
        )
        result = service.lookup("ICML", VenueType.CONFERENCE)

        assert "international conference on machine learning" in result.normalized_names
        assert any(c.source == "acronym_exact" for c in result.candidates)

    def test_lookup_standalone_acronym_uses_exact_resolved_name_only(self):
        """Resolve acronym via canonical title without broad cache search."""
        acronym_cache = Mock()
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []

        journal_cache.get_identifier_claims_by_normalized_name.side_effect = (
            lambda name: (
                _claims(issn="0219-5259", eissn="1793-6802")
                if name == "advances in complex systems"
                else _claims()
            )
        )
        acronym_cache.venues_for_acronym.return_value = [
            _venue("advances in complex systems", "ACS", "journal")
        ]
        acronym_cache.venues_for_name.return_value = []
        acronym_cache.venues_for_issn.return_value = []

        service = VenueLookupService(
            acronym_cache=acronym_cache,
            journal_cache=journal_cache,
        )
        result = service.lookup("ACS", VenueType.JOURNAL)

        journal_cache.search_journals.assert_not_called()
        assert "advances in complex systems" in result.normalized_names
        assert "0219-5259" in result.issns
        assert "1793-6802" in result.eissns

    def test_lookup_reverse_identifier_resolves_name(self):
        """Resolve a venue name from ISSN-only input via journal cache."""
        acronym_cache = Mock()
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []

        journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims()
        journal_cache.search_journals.side_effect = (
            lambda normalized_name=None, issn=None: (
                [
                    {
                        "display_name": "Advances in Complex Systems",
                        "issn": "0219-5259",
                        "eissn": "1793-6802",
                    }
                ]
                if issn == "0219-5259"
                else []
            )
        )

        acronym_cache.venues_for_acronym.return_value = []
        acronym_cache.venues_for_name.return_value = []
        acronym_cache.venues_for_issn.return_value = []

        service = VenueLookupService(
            acronym_cache=acronym_cache,
            journal_cache=journal_cache,
        )
        result = service.lookup("0219-5259", VenueType.JOURNAL)

        assert result.issn_valid is True
        assert "advances in complex systems" in result.normalized_names
        assert "0219-5259" in result.issns
        assert "1793-6802" in result.eissns
        assert any(
            c.source == "journal_cache_identifier_reverse" for c in result.candidates
        )

    def test_lookup_with_name_and_identifier_uses_identifier_reverse_only(self):
        """Mixed name+identifier input should resolve names from identifier reverse lookup."""
        acronym_cache = Mock()
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []

        journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims()
        journal_cache.search_journals.side_effect = (
            lambda normalized_name=None, issn=None: (
                [
                    {
                        "display_name": "Nature",
                        "issn": "0028-0836",
                        "eissn": "1476-4687",
                    }
                ]
                if issn == "1550-445X"
                else []
            )
        )

        acronym_cache.venues_for_acronym.return_value = []
        acronym_cache.venues_for_name.return_value = []
        acronym_cache.venues_for_issn.return_value = []

        service = VenueLookupService(
            acronym_cache=acronym_cache,
            journal_cache=journal_cache,
        )
        service.lookup("Nature 1550-445X", VenueType.JOURNAL)

        assert len(journal_cache.search_journals.call_args_list) == 1
        reverse_lookup_call = journal_cache.search_journals.call_args_list[0]
        assert reverse_lookup_call.kwargs.get("issn") == "1550-445X"
        assert reverse_lookup_call.kwargs.get("normalized_name") is None

    def test_lookup_with_name_only_does_not_use_partial_cache_search(self):
        """Use exact title lookup only for name-based input."""
        acronym_cache = Mock()
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []

        journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims(
            issn="0028-0836", eissn="1476-4687"
        )
        journal_cache.search_journals.return_value = [
            {
                "display_name": "capitalism, nature, socialism",
                "issn": "1045-5752",
                "eissn": "1548-3290",
            }
        ]

        acronym_cache.venues_for_acronym.return_value = []
        acronym_cache.venues_for_name.return_value = []
        acronym_cache.venues_for_issn.return_value = []

        service = VenueLookupService(
            acronym_cache=acronym_cache,
            journal_cache=journal_cache,
        )
        result = service.lookup("Nature", VenueType.JOURNAL)

        assert "nature" in result.normalized_names
        assert "0028-0836" in result.issns
        assert "1476-4687" in result.eissns
        assert all(c.source != "journal_cache_search" for c in result.candidates)
        journal_cache.search_journals.assert_not_called()

    def test_lookup_conflicting_identifier_claims_are_not_used(self):
        """Sources disagreeing on a name's ISSN yield no identifiers and a warning."""
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []
        journal_cache.get_identifier_claims_by_normalized_name.return_value = (
            IdentifierClaims(
                normalized_name="shared name",
                issns={
                    "0028-0836": ["legit_list"],
                    "1234-5679": ["predatory_list"],
                },
                source_count=2,
            )
        )
        journal_cache.search_journals.return_value = []

        service = VenueLookupService(
            acronym_cache=_idle_acronym_cache(),
            journal_cache=journal_cache,
        )
        with patch("aletheia_probe.lookup.status_logger") as status_logger:
            result = service.lookup("Shared Name", VenueType.JOURNAL)

        assert result.issns == []
        assert all(c.source != "journal_cache_exact" for c in result.candidates)
        status_logger.warning.assert_called_once()
        message = status_logger.warning.call_args.args[0]
        assert "disagree" in message
        assert "legit_list" in message
        assert "predatory_list" in message

    def test_lookup_reverse_identifier_warns_on_different_names(self):
        """One ISSN listed under different names by several sources is warned."""
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []
        journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims()
        journal_cache.search_journals.return_value = [
            {
                "display_name": "Real Journal",
                "issn": "0219-5259",
                "source_assessments": "legitimate:doaj",
            },
            {
                "display_name": "Other Journal",
                "issn": "0219-5259",
                "source_assessments": "predatory:bealls",
            },
        ]

        service = VenueLookupService(
            acronym_cache=_idle_acronym_cache(),
            journal_cache=journal_cache,
        )
        with patch("aletheia_probe.lookup.status_logger") as status_logger:
            result = service.lookup("0219-5259", VenueType.JOURNAL)

        assert "real journal" in result.normalized_names
        assert "other journal" in result.normalized_names
        status_logger.warning.assert_called_once()
        message = status_logger.warning.call_args.args[0]
        assert "2 different names" in message
        assert "legitimate:doaj" in message
        assert "predatory:bealls" in message

    def test_lookup_reverse_identifier_same_name_from_several_sources(self):
        """Several sources listing an ISSN under one name is not a warning."""
        journal_cache = Mock()
        journal_cache.venues_with_acronym.return_value = []
        journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims()
        journal_cache.search_journals.return_value = [
            {
                "display_name": "Real Journal",
                "issn": "0219-5259",
                "source_assessments": f"legitimate:source_{i}",
            }
            for i in range(7)
        ]

        service = VenueLookupService(
            acronym_cache=_idle_acronym_cache(),
            journal_cache=journal_cache,
        )
        with patch("aletheia_probe.lookup.status_logger") as status_logger:
            result = service.lookup("0219-5259", VenueType.JOURNAL)

        assert "real journal" in result.normalized_names
        status_logger.warning.assert_not_called()


def test_name_known_to_the_lists_is_not_resolved_by_the_acronym_dataset() -> None:
    """A listed name keeps its venue: the dataset's alternate name is not used (#1191)."""
    acronym_cache = _idle_acronym_cache()
    acronym_cache.venues_for_name.return_value = [
        _venue("Physical Review A", "PRA", "journal", ("2469-9926",))
    ]
    journal_cache = Mock()
    journal_cache.venues_with_acronym.return_value = []
    journal_cache.get_identifier_claims_by_normalized_name.return_value = _claims()
    journal_cache.has_venue_key.return_value = True

    result = VenueLookupService(acronym_cache, journal_cache).lookup(
        "Physical Review", VenueType.JOURNAL
    )

    assert result.issns == []
    assert not any(c.source == "acronym_variant" for c in result.candidates)
    acronym_cache.venues_for_name.assert_not_called()
