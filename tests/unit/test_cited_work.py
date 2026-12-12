# SPDX-License-Identifier: MIT
"""A negative-list hit by venue name is checked against the cited work (#1309)."""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from defusedxml import ElementTree as DefusedET

from aletheia_probe import cited_work as cited_work_module
from aletheia_probe.batch_assessor import BibtexBatchAssessor
from aletheia_probe.cache.dblp_works_cache import DblpWorksCache
from aletheia_probe.cited_work import (
    CONTRADICTION,
    NAME_COLLISION,
    CitedWorkResolver,
    cited_work_reasons,
    has_name_hit,
    mark_cited_work,
    publisher_runs_site,
)
from aletheia_probe.dblp_works import (
    DblpWork,
    DblpWorksIndex,
    DblpWorksWriter,
    author_key,
    first_author,
    normalize_title,
    strip_latex,
)
from aletheia_probe.enums import AssessmentType
from aletheia_probe.fallback_chain import FallbackStrategy, QueryFallbackChain
from aletheia_probe.models import (
    AssessmentResult,
    BackendResult,
    BackendStatus,
    BibtexEntry,
    CitedWork,
    QueryInput,
    VenueType,
)


ICML = CitedWork(
    dblp_keys=["conf/icml/Doe24"],
    venue_keys=["conf/icml"],
    publishers=["PMLR"],
)


def _hit(
    strategy: FallbackStrategy,
    evidence_type: str = "predatory_list",
    urls: list[str] | None = None,
) -> BackendResult:
    chain = QueryFallbackChain([])
    chain.log_attempt(strategy, True)
    return BackendResult(
        backend_name="kscien_predatory_conferences",
        status=BackendStatus.FOUND,
        confidence=0.9,
        assessment=AssessmentType.PREDATORY,
        response_time=0.0,
        evidence_type=evidence_type,
        fallback_chain=chain,
        data={"candidates": [{"name": "ICML", "urls": urls or ["https://waset.org"]}]},
    )


def _query(cited: CitedWork | None = ICML) -> QueryInput:
    return QueryInput(raw_input="ICML", cited_work=cited)


def test_name_hit_is_discarded_when_dblp_holds_the_cited_work() -> None:
    result = mark_cited_work(_hit(FallbackStrategy.VENUE_KEY), _query())

    assert result.status == BackendStatus.NOT_FOUND
    assert result.assessment is None
    assert result.data["cited_work"]["outcome"] == NAME_COLLISION
    assert result.data["cited_work"]["dblp_keys"] == ["conf/icml/Doe24"]
    assert cited_work_reasons([result]) == [
        "kscien_predatory_conferences: name match discarded, the cited work "
        "is in dblp (conf/icml/Doe24)"
    ]


def test_hit_stays_marked_when_the_publisher_runs_the_listed_site() -> None:
    cited = CitedWork(
        dblp_keys=["conf/dbkda/X10"],
        venue_keys=["conf/dbkda"],
        publishers=["IEEE", "IARIA XPS Press"],
    )
    hit = _hit(FallbackStrategy.NORMALIZED_NAME, urls=["http://www.iaria.org/"])

    result = mark_cited_work(hit, _query(cited))

    assert result.status == BackendStatus.FOUND
    assert result.assessment == AssessmentType.PREDATORY
    assert result.data["cited_work"]["outcome"] == CONTRADICTION


@pytest.mark.parametrize(
    "hit, cited",
    [
        (_hit(FallbackStrategy.ISSN), ICML),
        (_hit(FallbackStrategy.EISSN), ICML),
        (_hit(FallbackStrategy.NORMALIZED_NAME, "legitimate_list"), ICML),
        (_hit(FallbackStrategy.NORMALIZED_NAME), None),
    ],
)
def test_other_results_are_left_alone(
    hit: BackendResult, cited: CitedWork | None
) -> None:
    assert mark_cited_work(hit, _query(cited)) is hit


def test_issn_found_through_the_name_counts_as_a_name_hit() -> None:
    assert mark_cited_work(_hit(FallbackStrategy.NAME_ISSN), _query()).status == (
        BackendStatus.NOT_FOUND
    )


@pytest.mark.parametrize(
    "publishers, urls, expected",
    [
        (["IARIA XPS Press"], ["https://www.iaria.org/conferences.html"], True),
        (["Springer Science and Business Media LLC"], ["link.springer.com"], True),
        # Generic and short words do not identify a publisher.
        (["Science Publishing Group"], ["https://www.sciencepublishing.net"], False),
        (["ACM"], ["https://acm-conference.org"], False),
        (["PMLR"], [], False),
    ],
)
def test_publisher_runs_site(
    publishers: list[str], urls: list[str], expected: bool
) -> None:
    assert publisher_runs_site(publishers, urls) is expected


def test_backend_results_are_shared_without_the_cited_work() -> None:
    """Backends do not read the cited work; assessments depend on it."""
    plain, with_work = _query(None), _query()

    assert plain.identity() == with_work.identity()
    assert plain.assessment_identity() != with_work.assessment_identity()


def _record(xml: str) -> Any:
    return DefusedET.fromstring(xml)


@pytest.fixture
def index() -> DblpWorksIndex:
    writer = DblpWorksWriter(DblpWorksCache())
    for xml in (
        '<inproceedings key="conf/icml/Doe24"><author>Jane Doe 0001</author>'
        "<title>Deep Learning of Things.</title><year>2024</year>"
        "<ee>https://doi.org/10.5555/X</ee></inproceedings>",
        '<inproceedings key="conf/nips/Roe24"><author>Rick Roe</author>'
        "<title>Deep Learning of Things.</title><year>2024</year></inproceedings>",
        '<article key="journals/corr/abs-1"><author>Ann Poe</author>'
        "<title>Only on arXiv.</title><year>2023</year></article>",
        '<inproceedings key="conf/icml/DollarRB07"><author>Piotr Doll&#225;r</author>'
        "<title>Non-isometric manifold learning: analysis and an algorithm.</title>"
        "<year>2007</year></inproceedings>",
    ):
        elem = _record(xml)
        writer.add(elem.tag, elem)
    writer.finish()
    return DblpWorksIndex()


def test_exact_title_is_confirmed_by_the_first_author(index: DblpWorksIndex) -> None:
    works = index.find("Deep {L}earning of Things", "Doe, Jane and Roe, Rick", "2019")

    assert works == [DblpWork("conf/icml/Doe24", "conf/icml", 2024, "10.5555/x")]


def test_without_an_author_every_exact_title_counts(index: DblpWorksIndex) -> None:
    assert len(index.find("Deep Learning of Things", None, None)) == 2


def test_similar_title_needs_author_and_year(index: DblpWorksIndex) -> None:
    title = "Deep Learning of Thing"
    assert index.find(title, "Jane Doe", "2025") == [
        DblpWork("conf/icml/Doe24", "conf/icml", 2024, "10.5555/x")
    ]
    assert index.find(title, "Jane Doe", "2022") == []
    assert index.find(title, None, "2024") == []


@pytest.mark.parametrize(
    "authors",
    [
        "Doll\\'{a}r, Piotr and Rabaud, Vincent",
        "Doll{\\'a}r, Piotr and Rabaud, Vincent",
        "Piotr Doll\\'ar and Vincent Rabaud",
        "Dollár, Piotr",
    ],
)
def test_first_author_with_a_latex_accent_confirms_the_title(
    index: DblpWorksIndex, authors: str
) -> None:
    works = index.find(
        "Non-isometric manifold learning: analysis and an algorithm", authors, "2007"
    )

    assert [work.key for work in works] == ["conf/icml/DollarRB07"]


@pytest.mark.parametrize(
    "authors, key",
    [
        ("Doe, Jane and Roe, Rick", "doe"),
        ("Doe, Jane; Roe, Rick", "doe"),
        ("{Geoffrey E. Hinton}; {A. Krizhevsky}; {S. Wang}", "hinton"),
        ("Geoffrey E. Hinton and A. Krizhevsky", "hinton"),
        ("Plato", "plato"),
    ],
)
def test_first_author_of_both_list_forms(authors: str, key: str) -> None:
    assert author_key(first_author(authors)) == key


def test_latex_accents_become_letters() -> None:
    assert strip_latex('K{\\"u}hne') == "Kühne"
    assert strip_latex("Meil{\\u{a}}") == "Meilă"
    assert strip_latex("Mart{\\'{i}}nez-Mu{\\~{n}}oz") == "Martínez-Muñoz"
    assert strip_latex("S{\\o}rensen") == "Sørensen"
    assert strip_latex("Erd\\H{o}s") == "Erdős"
    assert strip_latex("{B}ayes \\emph{nets} $x$").split() == ["Bayes", "nets", "x"]
    assert author_key(first_author("Bul{\\`o}, Samuel Rota and Porzi")) == "bulo"


def test_corr_is_not_indexed(index: DblpWorksIndex) -> None:
    assert index.find("Only on arXiv", "Ann Poe", "2023") == []


def test_keys_as_in_the_openalex_platform() -> None:
    assert normalize_title("H<sub>2</sub>O &amp; Straße — Café") == "h2o strasse cafe"
    assert author_key("van der Berg, Jan") == "berg"
    assert author_key("Martin Luther King Jr.") == "king"


async def test_resolver_adds_the_publishers_of_the_dois(
    index: DblpWorksIndex,
) -> None:
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.get_works_by_dois.return_value = [{"DOI": "10.5555/X", "publisher": "PMLR"}]
    with patch.object(cited_work_module, "create_crossref_client", return_value=client):
        cited = await CitedWorkResolver(index).resolve(
            "Deep Learning of Things", "Jane Doe", "2024"
        )

    assert cited == ICML.model_copy(update={"dblp_keys": ["conf/icml/Doe24"]})
    client.get_works_by_dois.assert_awaited_once_with(["10.5555/x"])


async def test_resolver_without_publications_finds_nothing() -> None:
    resolver = CitedWorkResolver(DblpWorksIndex())

    assert await resolver.resolve("Deep Learning of Things", None, None) is None


def test_concurrent_lookups(index: DblpWorksIndex) -> None:
    """Lookups from several threads at once (#1311)."""
    expected = [DblpWork("conf/icml/Doe24", "conf/icml", 2024, "10.5555/x")]
    with ThreadPoolExecutor(8) as pool:
        results = list(
            pool.map(
                lambda _: index.find("Deep Learning of Things", "Jane Doe", "2024"),
                range(400),
            )
        )
    assert all(result == expected for result in results)


async def test_concurrent_resolves(index: DblpWorksIndex) -> None:
    """Many entries of one process resolve at once (#1311)."""
    resolver = CitedWorkResolver(index)
    with patch.object(resolver, "_publishers_of", AsyncMock(return_value=[])):
        results = await asyncio.gather(
            *(
                resolver.resolve("Deep Learning of Things", "Jane Doe", "2024")
                for _ in range(200)
            )
        )
    assert all(
        result is not None and result.dblp_keys == ["conf/icml/Doe24"]
        for result in results
    )


def _assessment(results: list[BackendResult]) -> AssessmentResult:
    return AssessmentResult(
        input_query="ICML",
        assessment=AssessmentType.PREDATORY,
        confidence=0.9,
        overall_score=0.9,
        backend_results=results,
        processing_time=0.0,
    )


async def test_bibtex_entry_with_a_name_hit_is_assessed_with_the_cited_work() -> None:
    first = _assessment([_hit(FallbackStrategy.VENUE_KEY)])
    second = _assessment([])
    resolver = Mock(spec=CitedWorkResolver)
    resolver.resolve = AsyncMock(return_value=ICML)
    entry = BibtexEntry(
        key="doe24",
        journal_name="ICML",
        entry_type="inproceedings",
        venue_type=VenueType.CONFERENCE,
        title="Deep Learning of Things",
        authors="Jane Doe",
        year="2024",
    )
    assess = AsyncMock(side_effect=[first, second])
    logger = logging.getLogger("test")
    with patch("aletheia_probe.batch_assessor.query_dispatcher") as dispatcher:
        dispatcher.assess_journal = assess
        result = await BibtexBatchAssessor._process_single_entry(
            entry, Mock(), {}, Mock(), 1, 1, logger, logger, None, resolver
        )

    assert has_name_hit(first)
    assert result is second
    resolver.resolve.assert_awaited_once_with(
        "Deep Learning of Things", "Jane Doe", "2024"
    )
    assert assess.await_args_list[1].args[0].cited_work == ICML


def test_mass_eval_shares_an_assessment_only_for_the_same_cited_work() -> None:
    from aletheia_probe.cli_logic.mass_eval import _dedupe_key

    assert _dedupe_key(_query(None)) != _dedupe_key(_query())
    assert _dedupe_key(_query()) == _dedupe_key(_query(ICML.model_copy()))
