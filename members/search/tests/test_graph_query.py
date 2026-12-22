from datetime import date
from types import SimpleNamespace

import pytest
from neo4j.exceptions import ServiceUnavailable

from members.search import agent
from members.search.tools.graph_query import _PATHS, fetch_path_rows
from members.search.tools.multi_hop import multi_hop_paths
from members.search.tools.resolve_entity import EntityResolver
from members.verify.tools.decide_hold import decide_gate1
from shared.contracts.schemas import Decision, Evidence, RetrievalResult
from shared.llm import LLMUnavailable

RULE = "44조의3①-2"


class FakeDriver:
    """session().run()만 흉내 냅니다. 요청한 성분 ID를 기록합니다."""

    def __init__(self, records=(), error=None):
        self.records, self.error, self.requested = list(records), error, []

    def session(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, ingredient_ids):
        if self.error:
            raise self.error
        self.requested.append(ingredient_ids)
        return [r for r in self.records if r["ingredient_id"] in ingredient_ids]


def _version(effective_from, effective_to=None, work_id="LAW-A-제2조-ALL"):
    return {
        "work_id": work_id,
        "version": {
            "version_id": f"{work_id}-{effective_from:%Y%m%d}",
            "effective_from": effective_from,
            "effective_to": effective_to,
            "text": "조문 본문",
        },
    }


def _record(versions, ingredient_id="ING-000001", **edge):
    return {
        "ingredient_id": ingredient_id,
        "ingredient": {},
        "rule_id": RULE,
        "rule": {"title": "시행규칙 제44조의3 제1항 제2호 (지정)"},
        "edge": {"designated_at": date(2023, 7, 3), **edge},
        "versions": versions,
    }


def _result(records, as_of):
    retrieval = RetrievalResult(
        entities=["ING-000001"],
        match_tier=1,
        chunks=[],
        nodes=[Evidence(evidence_id="ING-000001", source="block_ingredient", text="성분")],
        paths=[],
    )
    rows = fetch_path_rows(FakeDriver(records), retrieval.entities, as_of)
    return multi_hop_paths(retrieval, rows)


def test_query_marks_a_rule_when_any_based_on_article_has_no_version():
    assert "OPTIONAL MATCH (r)-[:BASED_ON]->(cited:Article)" in _PATHS
    assert "OPTIONAL MATCH (a)-[:HAS_VERSION]->(v:ArticleVersion)" in _PATHS
    assert (
        "OPTIONAL MATCH (r)-[:BASED_ON]->(a:Article)-[:HAS_VERSION]->(v:ArticleVersion)"
        not in _PATHS
    )
    assert (
        "count(DISTINCT a) > count(DISTINCT CASE WHEN v IS NOT NULL THEN a END) "
        "AS has_unversioned_basis"
    ) in _PATHS
    assert (
        "collect(CASE WHEN v IS NOT NULL THEN {work_id: a.work_id, version: properties(v)} END) AS versions"
    ) in _PATHS


def test_only_the_version_in_force_on_the_date_is_used():
    versions = [
        _version(date(2023, 1, 1), date(2025, 1, 1)),
        _version(date(2025, 1, 1)),
    ]

    result = _result([_record(versions)], date(2025, 1, 1))

    assert result.paths[0].node_ids == ["ING-000001", RULE, "LAW-A-제2조-ALL-20250101"]
    assert decide_gate1(result, date(2025, 1, 1)).outcome == "PASS"


def test_law_not_yet_in_force_is_kept_so_the_verifier_holds_r4():
    result = _result([_record([_version(date(2026, 10, 8))])], date(2024, 1, 1))

    assert decide_gate1(result, date(2024, 1, 1)).reasons == ["R4"]


def test_every_designation_is_returned_with_its_dates():
    records = [
        _record([], revoked_at=date(2024, 4, 15)),
        _record([], designated_at=date(2025, 3, 1)),
    ]

    result = _result(records, date(2024, 1, 1))

    assert [(p.edge.valid_from, p.edge.valid_to) for p in result.paths] == [
        (date(2023, 7, 3), date(2024, 4, 15)),
        (date(2025, 3, 1), None),
    ]
    assert [p.node_ids for p in result.paths] == [["ING-000001", RULE]] * 2


@pytest.fixture
def resolver(monkeypatch):
    ingredients = [
        {"RAW_IRDNT_NM": name, "APPN_RELS_DVS": "Y", "APPN_DT": "2023-07-03"}
        for name in ("에보디아민", "미검수성분")
    ]
    id_map = {
        "에보디아민": {"canonical_id": "ING-000001", "review_status": "APPROVED"},
        "미검수성분": {"canonical_id": "ING-000003", "review_status": "PENDING"},
    }
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(ingredients, [], id_map))


def _search(monkeypatch, question, driver):
    monkeypatch.setattr(agent, "_graph_driver", lambda: driver)
    return agent.search_node({"question": question, "as_of": date(2026, 12, 18)})["retrieval"]


def test_search_node_adds_paths_for_the_confirmed_ingredient(resolver, monkeypatch):
    driver = FakeDriver([_record([_version(date(2025, 1, 1))])])

    retrieval = _search(monkeypatch, "에보디아민", driver)

    assert driver.requested == [["ING-000001"]]
    assert [p.edge.ingredient_id for p in retrieval.paths] == ["ING-000001"]


def test_search_node_never_queries_a_pending_ingredient(resolver, monkeypatch):
    driver = FakeDriver([_record([], ingredient_id="ING-000003")])

    retrieval = _search(monkeypatch, "미검수성분", driver)

    assert driver.requested == []
    assert retrieval.paths == []


def test_search_node_propagates_query_failure(resolver, monkeypatch):
    with pytest.raises(ConnectionError):
        _search(monkeypatch, "에보디아민", FakeDriver(error=ConnectionError("down")))


def test_graph_is_off_without_neo4j_uri(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)

    assert agent._graph_driver() is None


def _with_chunks(record, *version_ids):
    record["version_chunks"] = [
        {
            "version_id": version_id,
            "chunks": [
                {"doc_id": f"DOC-MOLEG-{version_id}-{n}", "url": "https://example.test/law", "text": f"{n}호 원문"}
                for n in ("002", "001")
            ],
        }
        for version_id in version_ids
    ]
    return record


def test_article_chunks_and_url_come_with_the_version_in_force():
    old, new = _version(date(2024, 1, 1), date(2026, 1, 1)), _version(date(2026, 1, 1))
    ids = [item["version"]["version_id"] for item in (old, new)]

    result = _result([_with_chunks(_record([old, new]), *ids)], date(2026, 12, 19))

    assert [c.evidence_id for c in result.chunks] == [f"DOC-MOLEG-{ids[1]}-001", f"DOC-MOLEG-{ids[1]}-002"]
    assert {(c.source, c.node_id, c.url, c.effective_date) for c in result.chunks} == {
        ("law_article", ids[1], "https://example.test/law", date(2026, 1, 1))
    }
    assert next(n for n in result.nodes if n.evidence_id == ids[1]).url == "https://example.test/law"


def test_chunks_do_not_change_the_path_or_the_gate_verdict():
    version = _version(date(2024, 1, 1))
    version_id = version["version"]["version_id"]
    plain = _result([_record([version])], date(2026, 12, 19))
    two_rules = [_with_chunks(_record([version]), version_id), _with_chunks(_record([version]), version_id)]

    result = _result(two_rules, date(2026, 12, 19))

    assert result.paths == plain.paths
    assert len(result.chunks) == 2
    assert decide_gate1(result, date(2026, 12, 19)) == decide_gate1(plain, date(2026, 12, 19))


def test_query_reads_only_the_chunk_fields_it_returns():
    assert "(v)-[:EVIDENCED_BY]->(c:Chunk) | c {.doc_id, .url, .text}" in _PATHS


def test_only_item_seven_without_a_cited_law_uses_the_rule_article():
    assert "LAW-IMPORT_RULE-제44조의3-ALL" in _PATHS
    assert "WHERE r.rule_id = '44조의3①-7' AND size(cited) = 0" in _PATHS


# --- 성분·제품 질문의 vector·hybrid: 경로의 청크를 질문과 가까운 순으로 늘어놓는다 -----------------------------------------


def _hybrid_search(
    monkeypatch, requested, ranked_ids=("002", "001"), *, embed_error=None, vectors_error=None, index_ids=None, log=None
):
    """에보디아민 한 건(청크 2개)을 찾고 requested를 요청한 검색 노드 결과를 돌려줍니다. 임베딩과 순위는 가짜입니다.

    index_ids를 주면 Aura 벡터 인덱스가 그 순서(청크 번호)로 순위를 돌려주고, 없으면 인덱스가 실패합니다.
    log에는 질문 임베딩 호출 수("embed")와 순위의 원천("index"·"cache")이 쌓입니다.
    """
    log = [] if log is None else log
    version = _version(date(2025, 1, 1))
    version_id = version["version"]["version_id"]
    driver = FakeDriver([_with_chunks(_record([version]), version_id)])
    monkeypatch.setattr(agent, "_graph_driver", lambda: driver)
    calls = []

    def load_vectors(*args):
        if vectors_error:
            raise vectors_error
        return {f"DOC-MOLEG-{version_id}-{n}": [0.0] for n in ("001", "002", "003")}

    def embed(texts):
        log.append("embed")
        if embed_error:
            raise embed_error
        return [[0.0]]

    def ranking(question, path, **kwargs):
        calls.append(kwargs["mode"])
        log.append("index" if "semantic" in kwargs else "cache")
        ids = kwargs.get("semantic") or [f"DOC-MOLEG-{version_id}-{n}" for n in ranked_ids]
        return [Evidence(evidence_id=i, source="law_article", text="x") for i in ids]

    def index(driver, query_vector, *, database, k):
        if index_ids is None:
            raise ServiceUnavailable("neo4j+s://secret-host")
        return [Evidence(evidence_id=f"DOC-MOLEG-{version_id}-{n}", source="law_article", text="x") for n in index_ids]

    monkeypatch.setattr(agent, "build_chunks", lambda path: [SimpleNamespace(doc_id=f"DOC-MOLEG-{version_id}-{n}") for n in ("001", "002", "003")])
    monkeypatch.setattr(agent, "vector_graph_search", index)
    monkeypatch.setattr(agent, "load_vectors", load_vectors)
    monkeypatch.setattr(agent, "embed_texts", embed)
    monkeypatch.setattr(agent, "search_law_chunks", ranking)
    state = {"question": "에보디아민", "as_of": date(2026, 12, 18)}
    if requested:
        state["decisions"] = [Decision(point="first_search", action="search", search_mode=requested)]
    return agent.search_node(state)["retrieval"], calls, version_id


def test_path_chunks_are_ordered_by_the_ranking_and_the_mode_is_recorded(resolver, monkeypatch):
    retrieval, calls, version_id = _hybrid_search(monkeypatch, "hybrid")

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-002", f"DOC-MOLEG-{version_id}-001"]
    assert (retrieval.search_mode, calls) == ("hybrid", ["hybrid"])


def test_ranking_adds_no_evidence_and_leaves_paths_and_the_verdict_alone(resolver, monkeypatch):
    plain, _, _ = _hybrid_search(monkeypatch, None)
    ranked, _, _ = _hybrid_search(monkeypatch, "hybrid", ranked_ids=("003", "002", "001"))

    assert {c.evidence_id for c in ranked.chunks} == {c.evidence_id for c in plain.chunks}  # 003은 경로에 없어 붙지 않는다
    assert ranked.paths == plain.paths and ranked.nodes == plain.nodes
    assert decide_gate1(ranked, date(2026, 12, 18)) == decide_gate1(plain, date(2026, 12, 18))


def test_chunks_missing_from_the_ranking_keep_their_order_at_the_end(resolver, monkeypatch):
    retrieval, _, version_id = _hybrid_search(monkeypatch, "hybrid", ranked_ids=("002",))

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-002", f"DOC-MOLEG-{version_id}-001"]


@pytest.mark.parametrize("requested", [None, "graph", "vector"])
def test_without_a_hybrid_request_the_order_and_mode_stay_the_graphs(resolver, monkeypatch, requested):
    retrieval, calls, version_id = _hybrid_search(monkeypatch, requested)

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-001", f"DOC-MOLEG-{version_id}-002"]
    assert (retrieval.search_mode, calls) == ("graph", [])


@pytest.mark.parametrize(
    "failure",
    [{"embed_error": LLMUnavailable("키 없음")}, {"vectors_error": FileNotFoundError("캐시 없음")}],
)
def test_when_the_ranking_cannot_run_the_order_stays_and_graph_is_recorded(resolver, monkeypatch, failure):
    retrieval, _, version_id = _hybrid_search(monkeypatch, "hybrid", **failure)

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-001", f"DOC-MOLEG-{version_id}-002"]
    assert retrieval.search_mode == "graph"


def test_a_vector_request_with_no_chunks_on_the_path_is_recorded_as_graph(resolver, monkeypatch):
    driver = FakeDriver([_record([_version(date(2025, 1, 1))])])
    monkeypatch.setattr(agent, "_graph_driver", lambda: driver)
    monkeypatch.setattr(agent, "embed_texts", lambda texts: pytest.fail("청크가 없는데 임베딩을 불렀다"))
    state = {
        "question": "에보디아민",
        "as_of": date(2026, 12, 18),
        "decisions": [Decision(point="first_search", action="search", search_mode="hybrid")],
    }

    assert agent.search_node(state)["retrieval"].search_mode == "graph"


def test_when_none_of_the_path_chunks_is_in_the_ranking_graph_is_recorded(resolver, monkeypatch):
    """캐시와 적재 청크의 ID가 어긋나 순서가 하나도 바뀌지 않았는데 요청한 방식을 적으면 거짓 기록이 된다."""
    retrieval, calls, version_id = _hybrid_search(monkeypatch, "hybrid", ranked_ids=("003",))

    assert calls == ["hybrid"]
    assert retrieval.search_mode == "graph"
    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-001", f"DOC-MOLEG-{version_id}-002"]


def test_a_malformed_embedding_falls_back_to_graph(resolver, monkeypatch):
    retrieval, _, _ = _hybrid_search(monkeypatch, "hybrid", embed_error=ValueError("차원 불일치"))

    assert retrieval.search_mode == "graph"


def test_the_index_ranks_the_path_chunks_when_there_is_no_local_cache(resolver, monkeypatch):
    log = []
    retrieval, _, version_id = _hybrid_search(
        monkeypatch, "hybrid", index_ids=("003", "002", "001"), vectors_error=FileNotFoundError("캐시 없음"), log=log
    )

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-002", f"DOC-MOLEG-{version_id}-001"]
    assert retrieval.search_mode == "hybrid" and log == ["embed", "index"]


def test_the_index_order_wins_over_the_cache_order(resolver, monkeypatch):
    log = []
    retrieval, _, version_id = _hybrid_search(monkeypatch, "hybrid", index_ids=("001", "002", "003"), ranked_ids=("002", "001"), log=log)

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-001", f"DOC-MOLEG-{version_id}-002"]
    assert log == ["embed", "index"]


def test_a_failed_index_falls_back_to_the_cache_and_embeds_the_question_once(resolver, monkeypatch):
    log = []
    retrieval, _, version_id = _hybrid_search(monkeypatch, "hybrid", log=log)

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-002", f"DOC-MOLEG-{version_id}-001"]
    assert retrieval.search_mode == "hybrid" and log == ["embed", "cache"]


def test_a_partial_index_result_is_not_used(resolver, monkeypatch):
    log = []
    retrieval, _, _ = _hybrid_search(monkeypatch, "hybrid", index_ids=("001",), log=log)

    assert retrieval.search_mode == "hybrid" and log == ["embed", "cache"]


def test_when_neither_the_index_nor_the_cache_works_graph_is_recorded(resolver, monkeypatch):
    retrieval, _, version_id = _hybrid_search(monkeypatch, "hybrid", vectors_error=FileNotFoundError("캐시 없음"))

    assert [c.evidence_id for c in retrieval.chunks] == [f"DOC-MOLEG-{version_id}-001", f"DOC-MOLEG-{version_id}-002"]
    assert retrieval.search_mode == "graph"
