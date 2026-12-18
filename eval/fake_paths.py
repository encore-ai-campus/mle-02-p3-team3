"""가짜 근거 경로로 E2E 배선을 확인하는 검색 노드 래퍼입니다.

진짜 `search_node`는 성분을 찾지만 그래프 경로(`paths`)는 비워 둡니다. 그래서 그대로 돌리면 모든 문항이 R2로 보류됩니다.
이 래퍼는 진짜 검색이 확정한 성분(`retrieval.entities`)에 한해 경로·규칙·법 조문을 덧붙입니다.
성분 인식과 보류 판정은 진짜 코드가 하고, 경로만 가짜입니다.

※ 이 경로로 얻은 점수는 배선 확인용입니다. 최종 성능으로 쓰지 않습니다.
※ 성분 ID·규칙 ID·지정/해제일은 검수 완료 4건의 실제 값(docs/review/2026-12-16_aura-load-manifest.md)이고,
  법 조문 본문과 시행일은 가짜입니다. 시행일은 PR #32 결정(인용 부분 동일, 2023-06-11)을 따릅니다.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from shared.contracts.schemas import Evidence, EvidencePath, PathEdge, RetrievalResult

NodeFn = Callable[[Any], dict]

LAW_EFFECTIVE_FROM = date(2023, 6, 11)
# 제44조의3 제1항 본문이 인용하는 상위 법 조문(가상 본문). 모든 호가 공유합니다.
LAW_ID = "LAW-FAKE-제25조의3-①-0-20230611"


@dataclass(frozen=True)
class FakePath:
    ingredient_id: str
    rule_id: str
    valid_from: date
    valid_to: date | None = None


FAKE_PATHS: dict[str, FakePath] = {
    "ING-000200": FakePath("ING-000200", "44조의3①-2", date(2026, 2, 5)),  # 에보디아민
    "ING-000164": FakePath("ING-000164", "44조의3①-2", date(2023, 7, 3)),  # 석류피
    "ING-000163": FakePath("ING-000163", "44조의3①-2", date(2023, 7, 3), date(2024, 4, 15)),  # 석류씨(해제)
    "ING-000092": FakePath("ING-000092", "44조의3①-3", date(2023, 7, 3), date(2024, 4, 15)),  # 라즈베리 케톤(해제)
}


def _law_evidence() -> Evidence:
    return Evidence(
        evidence_id=LAW_ID,
        source="law_article",
        text="(가상) 수입식품안전관리 특별법 제25조의3 제1항 본문",
        node_id=LAW_ID,
        effective_date=LAW_EFFECTIVE_FROM,
    )


def _rule_evidence(rule_id: str) -> Evidence:
    return Evidence(
        evidence_id=rule_id,
        source="law_article",
        text=f"(가상) 수입식품안전관리 특별법 시행규칙 제44조의3 {rule_id}",
        node_id=rule_id,
    )


def _path(item: FakePath) -> EvidencePath:
    return EvidencePath(
        node_ids=[item.ingredient_id, item.rule_id, LAW_ID],
        edge=PathEdge(
            ingredient_id=item.ingredient_id,
            rule_id=item.rule_id,
            relation="BLOCKED_BY",
            valid_from=item.valid_from,
            valid_to=item.valid_to,
        ),
    )


def with_fake_paths(search: NodeFn, table: Mapping[str, FakePath] | None = None) -> NodeFn:
    """`search`가 확정한 성분 중 표에 있는 것에 가짜 경로를 덧붙이는 노드를 돌려줍니다."""
    paths_by_ingredient = FAKE_PATHS if table is None else table

    def node(state: Any) -> dict:
        update = search(state)
        retrieval: RetrievalResult | None = update.get("retrieval")
        if retrieval is None:
            return update
        chosen = [paths_by_ingredient[e] for e in retrieval.entities if e in paths_by_ingredient]
        if not chosen:
            return update
        nodes = {e.evidence_id: e for e in retrieval.nodes}
        for item in chosen:
            nodes.setdefault(item.rule_id, _rule_evidence(item.rule_id))
        nodes.setdefault(LAW_ID, _law_evidence())
        filled = retrieval.model_copy(
            update={"nodes": list(nodes.values()), "paths": [*retrieval.paths, *map(_path, chosen)]}
        )
        return {**update, "retrieval": filled}

    return node
