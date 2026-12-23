import json
from datetime import date
from functools import partial
from types import SimpleNamespace

import pytest
from neo4j.exceptions import ConfigurationError, ServiceUnavailable

from integration.supervisor import build_graph, initial_state
from members.reasoning.agent import law_writer_node
from members.search import agent
from members.search.tools import law_embeddings
from members.search.tools.chunk_law import build_chunks
from members.search.tools.law_search import search_law_chunks
from members.search.tools.resolve_entity import EntityResolver
from members.verify.agent import gate1_node, gate2_node
from members.verify.tools import check_law as check_law_module
from shared import llm
from shared.contracts.schemas import Claim, Decision, Evidence, Interpretation

QUESTION = "지정 해제 기준이 뭐예요?"


def _fake_embed(texts):
    """'과태료' 쪽 글은 질문과 같은 방향, 나머지는 직각인 2차원 벡터입니다. API를 부르지 않습니다."""
    return [[1.0, 0.0] if "과태료" in t or t == QUESTION else [0.0, 1.0] for t in texts]


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    rows = [
        {
            "law_key": "T",
            "law": "시험법",
            "article": article,
            "effective_from": "20261008",
            "text": text,
            "url": "https://example.test",
            "observed_at": "2026-12-13",
        }
        for article, text in (
            ("제1조", "제1조(지정 해제) 성분 지정을 해제할 수 있다."),
            ("제2조", "제2조(과태료) 과태료를 부과한다."),
        )
    ]
    articles, cache = tmp_path / "articles.json", tmp_path / "cache.json"
    articles.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    monkeypatch.delenv("NEO4J_URI", raising=False)
    monkeypatch.setattr(agent, "_resolver", lambda: EntityResolver([], [], {}))
    monkeypatch.setattr(agent, "ARTICLES", articles)
    monkeypatch.setattr(agent, "EMBEDDINGS", cache)
    monkeypatch.setattr(agent, "embed_texts", _fake_embed)
    return articles, cache


def _retrieve(mode, action="search"):
    state = {
        "question": QUESTION,
        "interpretation": Interpretation(question_type="law"),
    }
    if mode:
        state["decisions"] = [
            Decision(point="first_search", action=action, search_mode=mode)
        ]
    return agent.search_node(state)["retrieval"]


@pytest.mark.parametrize(
    ("mode", "first_article"), [("vector", "과태료"), (None, "지정 해제")]
)
def test_requested_mode_changes_ranking_and_is_recorded(corpus, mode, first_article):
    law_embeddings.build_cache(*corpus, embed=_fake_embed)

    retrieval = _retrieve(mode)

    assert first_article in retrieval.chunks[0].text
    assert retrieval.search_mode == mode


def test_hybrid_keeps_both_rankings_and_marks_fallback(corpus):
    law_embeddings.build_cache(*corpus, embed=_fake_embed)

    retrieval = _retrieve("hybrid", action="fallback")

    assert len(retrieval.chunks) == 2
    assert (retrieval.search_mode, retrieval.fallback_used) == ("hybrid", True)


def test_without_cache_falls_back_to_lexical_without_calling_api(corpus, monkeypatch):
    monkeypatch.setattr(
        agent, "embed_texts", lambda texts: pytest.fail("캐시 없이 호출했습니다")
    )

    retrieval = _retrieve("vector")

    assert "지정 해제" in retrieval.chunks[0].text
    assert retrieval.search_mode is None


def test_changed_source_makes_cache_stale(corpus):
    articles, cache = corpus
    law_embeddings.build_cache(articles, cache, embed=_fake_embed)
    articles.write_text(
        articles.read_text(encoding="utf-8").replace("부과한다", "매긴다"), "utf-8"
    )

    with pytest.raises(law_embeddings.StaleEmbeddings):
        law_embeddings.load_vectors(articles, cache)


def test_vector_mode_requires_vectors(corpus):
    with pytest.raises(ValueError):
        search_law_chunks(QUESTION, corpus[0], mode="vector")


def test_embed_texts_rejects_wrong_dimension():
    response = SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.0])])
    client = SimpleNamespace(embeddings=SimpleNamespace(create=lambda **_: response))

    with pytest.raises(llm.LLMUnavailable):
        llm.embed_texts(["글"], client=client)


@pytest.mark.parametrize("damage", ["", "{}", "[]", "short_vector"])
def test_damaged_cache_is_stale_and_search_falls_back(corpus, damage):
    articles, cache = corpus
    law_embeddings.build_cache(articles, cache, embed=_fake_embed)
    if damage == "short_vector":
        payload = json.loads(cache.read_text(encoding="utf-8"))
        next(iter(payload["vectors"].values()))["vector"] = []
        damage = json.dumps(payload)
    cache.write_text(damage, encoding="utf-8")

    with pytest.raises(law_embeddings.StaleEmbeddings):
        law_embeddings.load_vectors(articles, cache)
    assert _retrieve("vector").search_mode is None


def test_supervised_graph_runs_hybrid_search_for_law_question(corpus, monkeypatch):
    """Supervisor를 켠 그래프에서 규칙표가 고른 hybrid가 검색까지 전달되는지 봅니다. 해석·Writer·임베딩은 가짜입니다."""
    law_embeddings.build_cache(*corpus, embed=_fake_embed)
    monkeypatch.setattr(check_law_module, "approved_names", lambda: frozenset())

    def write(state, retrieval, as_of):
        # 순위는 검색 방식에 따라 달라지므로 인용할 문장이 든 청크를 고릅니다(이 시험은 방식이 전달되는지만 봅니다).
        chunk = next(c for c in retrieval.chunks if "과태료를 부과한다." in c.text)
        return [
            Claim(
                claim_id="c1",
                text="과태료가 부과됩니다.",
                kind="explanation",
                evidence_ids=[chunk.evidence_id],
                quote="과태료를 부과한다.",
            )
        ]

    graph = build_graph(
        {
            "interpret": lambda s: {
                "interpretation": Interpretation(question_type="law"),
                "as_of": date(2026, 12, 20),
            },
            "search": agent.search_node,
            "gate1": gate1_node,
            "reasoning": lambda s: {},
            "gate2": gate2_node,
            "law_writer": partial(law_writer_node, write=write),
        },
        supervise=True,
    )

    result = graph.invoke(initial_state(QUESTION))

    assert result["retrieval"].search_mode == "hybrid"
    assert result["verdict"].status == "ANSWERED", result["verdict"]


def _hit(chunk_id, version_id, effective_to=None):
    return Evidence(
        evidence_id=chunk_id, source="law_article", text="그래프 본문", node_id=version_id,
        effective_date=date(2026, 1, 1), effective_to=effective_to,
    )


@pytest.mark.parametrize("mode", ["vector", "hybrid"])
def test_index_ranking_and_graph_version_are_used_when_neo4j_is_set(corpus, monkeypatch, mode):
    ids = [c.doc_id for c in build_chunks(corpus[0])]
    seen = {}

    def fake(driver, query_vector, *, database, k):
        seen["k"] = k
        return [_hit(i, "V-graph", date(2026, 12, 31)) for i in reversed(ids)]

    monkeypatch.setattr(agent, "_graph_driver", lambda: object())
    monkeypatch.setattr(agent, "vector_graph_search", fake)

    chunks, used = agent._law_search(QUESTION, mode)

    found = next(c for c in chunks if c.evidence_id == ids[-1])
    assert used == mode and seen["k"] == len(ids)
    assert (found.node_id, found.effective_to) == ("V-graph", date(2026, 12, 31))
    assert found.text != "그래프 본문"  # 본문은 로컬 원문을 씁니다


@pytest.mark.parametrize("mode", ["vector", "hybrid"])
def test_index_wins_over_local_cache(corpus, monkeypatch, mode):
    law_embeddings.build_cache(*corpus, embed=_fake_embed)
    ids = [c.doc_id for c in build_chunks(corpus[0])]
    monkeypatch.setattr(agent, "_graph_driver", lambda: object())
    monkeypatch.setattr(agent, "vector_graph_search", lambda *a, **k: [_hit(i, "V-graph") for i in ids])

    retrieval = _retrieve(mode)

    assert retrieval.search_mode == mode
    assert [(c.evidence_id, c.node_id) for c in retrieval.chunks] == [(i, "V-graph") for i in ids]


@pytest.mark.parametrize("step", [1, -1])
def test_vector_search_keeps_the_index_order(corpus, monkeypatch, step):
    ids = [c.doc_id for c in build_chunks(corpus[0])][::step]
    monkeypatch.setattr(agent, "_graph_driver", lambda: object())
    monkeypatch.setattr(agent, "vector_graph_search", lambda *a, **k: [_hit(i, "V-graph") for i in ids])

    assert [c.evidence_id for c in _retrieve("vector").chunks] == ids


def test_index_failure_falls_back_to_local_cache(corpus, monkeypatch):
    law_embeddings.build_cache(*corpus, embed=_fake_embed)

    def broken(*args, **kwargs):
        raise ServiceUnavailable("neo4j+s://secret-host")

    monkeypatch.setattr(agent, "_graph_driver", lambda: object())
    monkeypatch.setattr(agent, "vector_graph_search", broken)

    chunks, used = agent._law_search(QUESTION, "hybrid")

    assert used == "hybrid" and chunks


def test_partial_index_result_is_not_used(corpus, monkeypatch):
    law_embeddings.build_cache(*corpus, embed=_fake_embed)
    ids = [c.doc_id for c in build_chunks(corpus[0])]
    monkeypatch.setattr(agent, "_graph_driver", lambda: object())
    monkeypatch.setattr(agent, "vector_graph_search", lambda *a, **k: [_hit(ids[0], "V-graph")])

    assert agent._index_search(QUESTION, "hybrid") is None
    chunks, used = agent._law_search(QUESTION, "hybrid")

    assert used == "hybrid" and all(c.node_id != "V-graph" for c in chunks)


def test_driver_creation_failure_falls_back_but_bad_graph_data_does_not(corpus, monkeypatch):
    def no_driver():
        raise ConfigurationError("neo4j+s://secret-host")

    monkeypatch.setattr(agent, "_graph_driver", no_driver)
    assert agent._index_search(QUESTION, "vector") is None

    def bad_data(*args, **kwargs):
        raise ValueError("청크가 조문 버전 둘에 이어져 있습니다")

    monkeypatch.setattr(agent, "_graph_driver", lambda: object())
    monkeypatch.setattr(agent, "vector_graph_search", bad_data)
    with pytest.raises(ValueError, match="조문 버전 둘"):
        agent._law_search(QUESTION, "vector")
