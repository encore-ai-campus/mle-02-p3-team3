"""확정된 성분의 지정 경로를 Neo4j에서 읽어 multi_hop_paths의 입력 행으로 만듭니다(읽기 전용)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from neo4j import READ_ACCESS

from shared.contracts.schemas import Evidence, EvidencePath, PathEdge

from .multi_hop import GraphPathRow

# 기준일로 거르지 않고 지정 이력을 전부 가져옵니다(graph_schema.md 2절 원칙 1).
# 적재 시점에 없는 속성(notice_no 등)을 직접 읽으면 경고가 나므로 properties()로 받습니다.
_PATHS = """
MATCH (i:Ingredient)-[e:BLOCKED_BY]->(r:Rule)
WHERE i.canonical_id IN $ingredient_ids
OPTIONAL MATCH (r)-[:BASED_ON]->(cited:Article)
WITH i, e, r, collect(cited) AS cited
// 제7호 본문은 다른 법을 인용하지 않아 BASED_ON이 없습니다. 호가 적힌 시행규칙 제44조의3을 근거로 읽습니다.
OPTIONAL MATCH (own:Article {work_id: 'LAW-IMPORT_RULE-제44조의3-ALL'})
  WHERE r.rule_id = '44조의3①-7' AND size(cited) = 0
WITH i, e, r, CASE WHEN own IS NULL THEN cited ELSE [own] END AS bases
UNWIND CASE WHEN size(bases) = 0 THEN [null] ELSE bases END AS a
OPTIONAL MATCH (a)-[:HAS_VERSION]->(v:ArticleVersion)
WITH i, e, r, a, v
ORDER BY a.work_id, v.effective_from
RETURN i.canonical_id AS ingredient_id, properties(i) AS ingredient,
       r.rule_id AS rule_id, properties(r) AS rule, properties(e) AS edge,
       count(DISTINCT a) > count(DISTINCT CASE WHEN v IS NOT NULL THEN a END) AS has_unversioned_basis,
       collect(CASE WHEN v IS NOT NULL THEN {work_id: a.work_id, version: properties(v)} END) AS versions,
       collect(CASE WHEN v IS NOT NULL THEN {
           version_id: v.version_id,
           chunks: [(v)-[:EVIDENCED_BY]->(c:Chunk) | c {.doc_id, .url, .text}]
       } END) AS version_chunks
ORDER BY ingredient_id, edge.designated_at, rule_id
"""


def _date(value: Any) -> date | None:
    """neo4j.time.Date를 datetime.date로 바꿉니다."""
    return value.to_native() if hasattr(value, "to_native") else value


def _versions_for(versions: Sequence[dict[str, Any]], as_of: date) -> list[Evidence]:
    """조문마다 기준일에 시행 중인 버전을 고릅니다.

    시행 중인 버전이 없는 조문은 버전을 그대로 넘깁니다. 빼 버리면 법령 근거가 없는 경로가
    Gate 1을 통과하므로, 검증이 R4로 보류할 수 있게 둡니다.
    """
    by_article: dict[str, list[Evidence]] = {}
    for item in versions:
        version = item["version"]
        by_article.setdefault(item["work_id"], []).append(
            Evidence(
                evidence_id=version["version_id"],
                source="law_article",
                text=version["text"],
                node_id=version["version_id"],
                effective_date=_date(version.get("effective_from")),
                effective_to=_date(version.get("effective_to")),
            )
        )

    chosen: list[Evidence] = []
    for candidates in by_article.values():
        in_force = [
            law
            for law in candidates
            if (law.effective_date is None or law.effective_date <= as_of)
            and (law.effective_to is None or as_of < law.effective_to)
        ]
        chosen.extend(in_force or candidates)
    return chosen


def _chunks_for(version_chunks: Sequence[dict[str, Any]], laws: Sequence[Evidence]) -> list[Evidence]:
    """고른 조문 버전의 원문 청크입니다. 시행 기간은 버전의 것을 따릅니다. 청크가 없으면 빈 목록입니다."""
    by_version = {item["version_id"]: item["chunks"] for item in version_chunks}
    return [
        Evidence(
            evidence_id=chunk["doc_id"],
            source="law_article",
            text=chunk["text"],
            url=chunk.get("url"),
            node_id=law.evidence_id,
            effective_date=law.effective_date,
            effective_to=law.effective_to,
        )
        for law in laws
        for chunk in sorted(by_version.get(law.evidence_id, []), key=lambda chunk: chunk["doc_id"])
    ]


def _row(record: Any, as_of: date) -> GraphPathRow:
    ingredient_id, rule_id = record["ingredient_id"], record["rule_id"]
    edge, rule = record["edge"], record["rule"]
    rule_evidence = Evidence(
        evidence_id=rule_id,
        source="law_article",
        text=rule.get("title") or f"수입식품안전관리 특별법 시행규칙 {rule_id}",
        node_id=rule_id,
    )
    laws = _versions_for(record["versions"], as_of)
    chunks = _chunks_for(record.get("version_chunks", []), laws)
    urls = {chunk.node_id: chunk.url for chunk in chunks if chunk.url}
    laws = [law.model_copy(update={"url": urls.get(law.evidence_id)}) for law in laws]
    path = EvidencePath(
        node_ids=[ingredient_id, rule_id, *(law.evidence_id for law in laws)],
        edge=PathEdge(
            ingredient_id=ingredient_id,
            rule_id=rule_id,
            relation="BLOCKED_BY",
            valid_from=_date(edge.get("designated_at")),
            valid_to=_date(edge.get("revoked_at")),
            notice_no=edge.get("notice_no"),
            notice_doc_id=edge.get("notice_doc_id"),
            legal_rule_id=edge.get("legal_rule_id"),
        ),
        condition_text=record["ingredient"].get("condition_text"),
    )
    return GraphPathRow(
        ingredient_id=ingredient_id,
        paths=[path.model_dump(mode="json")],
        has_unversioned_basis=record.get("has_unversioned_basis", False),
        # 성분 근거는 검색 노드가 원천 스냅샷에서 이미 만들었으므로 여기서 다시 만들지 않습니다.
        nodes=[item.model_dump(mode="json") for item in (rule_evidence, *laws)],
        chunks=[chunk.model_dump(mode="json") for chunk in chunks],
    )


def fetch_path_rows(driver: Any, ingredient_ids: Sequence[str], as_of: date) -> list[GraphPathRow]:
    """성분별 BLOCKED_BY 경로를 읽습니다. 조회 실패는 빈 결과로 바꾸지 않고 그대로 올립니다."""
    with driver.session(default_access_mode=READ_ACCESS) as session:
        records = session.run(_PATHS, ingredient_ids=list(ingredient_ids))
        return [_row(record, as_of) for record in records]
