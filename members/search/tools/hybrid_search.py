"""벡터 검색 → 그래프 확장: Aura 벡터 인덱스로 조문 청크를 찾고, 그 청크의 조문 버전을 붙입니다(읽기 전용).

    (ArticleVersion)-[:EVIDENCED_BY]->(Chunk {embedding})  <- 벡터 인덱스 chunk_embedding

질문 벡터는 부르는 쪽이 넘기며 여기서는 API를 부르지 않습니다. 결과는 `law_search.search_law_chunks`와 같은
모양의 Evidence입니다. 검색 노드는 법령 질문의 `vector`·`hybrid` 검색에서 이 순위를 씁니다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from neo4j import READ_ACCESS

from members.search.tools.law_search import LAW_TOP_K
from members.search.tools.load_embeddings import INDEX_NAME
from shared.contracts.schemas import Evidence
from shared.llm import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL

# 다른 모델의 벡터와는 거리를 비교할 수 없어 거릅니다. 조문 버전에 이어지지 않은 청크는 근거로 쓰지 않습니다.
# 기준일로는 거르지 않습니다. 시행 여부는 law 관문이 판정합니다(law_search와 같음).
_VECTOR_GRAPH = """
CALL db.index.vector.queryNodes($index, $k, $vector) YIELD node AS c, score
WHERE c.embedding_model = $model
MATCH (v:ArticleVersion)-[:EVIDENCED_BY]->(c)
RETURN c.doc_id AS doc_id, c.text AS text, c.url AS url, v.version_id AS version_id,
       v.effective_from AS effective_from, v.effective_to AS effective_to, score
ORDER BY score DESC, doc_id, version_id
"""


def _date(value: Any) -> date | None:
    """neo4j.time.Date를 datetime.date로 바꿉니다."""
    return value.to_native() if hasattr(value, "to_native") else value


def _read(tx: Any, query_vector: list[float], k: int) -> list[dict]:
    result = tx.run(_VECTOR_GRAPH, index=INDEX_NAME, k=k, vector=query_vector, model=EMBEDDING_MODEL)
    return [dict(record) for record in result]


def vector_graph_search(
    driver: Any, query_vector: list[float], *, database: str, k: int = LAW_TOP_K
) -> list[Evidence]:
    """질문 벡터와 가까운 조문 청크를 가까운 순으로 최대 k개 돌려줍니다.

    유사도 하한이 없어 관련 없는 질문에도 청크가 나옵니다. 인덱스가 없거나 조회에 실패하면
    빈 결과로 바꾸지 않고 Neo4j 예외를 그대로 올립니다.
    """
    if len(query_vector) != EMBEDDING_DIMENSIONS:
        raise ValueError(f"질문 벡터는 {EMBEDDING_DIMENSIONS}차원이어야 합니다: {len(query_vector)}")
    if k < 1:
        raise ValueError("k는 1 이상이어야 합니다")
    with driver.session(database=database, default_access_mode=READ_ACCESS) as session:
        rows = session.execute_read(_read, query_vector, k)
    found: dict[str, Evidence] = {}
    for row in rows:
        previous = found.get(row["doc_id"])
        # 청크는 조문 버전 하나에만 이어집니다(graph_schema.md Chunk '연결'). 둘 이상이면 시행일을 고를 수 없습니다.
        if previous is not None and previous.node_id != row["version_id"]:
            raise ValueError(
                f"청크 {row['doc_id']}가 조문 버전 둘에 이어져 있습니다: {previous.node_id}, {row['version_id']}"
            )
        found[row["doc_id"]] = Evidence(
            evidence_id=row["doc_id"],
            source="law_article",
            text=row["text"],
            url=row["url"],
            node_id=row["version_id"],
            effective_date=_date(row["effective_from"]),
            effective_to=_date(row["effective_to"]),
        )
    return list(found.values())
