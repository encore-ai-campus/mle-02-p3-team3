"""성분의 기준일 상태 계산. Gate 1(decide_hold)과 Gate 2(check_claims)가 함께 씁니다.

기간 규칙은 기획서 수정본 3장의 Q2 조건을 따릅니다:
valid_from <= 기준일 AND (valid_to IS NULL OR valid_to >= 기준일). valid_to는 해제일이므로 해제일 당일까지 지정 중입니다.
"""

from datetime import date

from shared.contracts.schemas import EvidencePath, PathEdge, RetrievalResult

Status = str  # "DESIGNATED" | "REVOKED" | "NOT_YET_DESIGNATED"


def blocking_paths(retrieval: RetrievalResult) -> list[EvidencePath]:
    return [p for p in retrieval.paths if p.edge is not None and p.edge.relation == "BLOCKED_BY"]


def is_active(edge: PathEdge, as_of: date) -> bool:
    return (edge.valid_from is None or edge.valid_from <= as_of) and (
        edge.valid_to is None or edge.valid_to >= as_of
    )


def status_at(edges: list[PathEdge], as_of: date) -> Status:
    """한 성분의 BLOCKED_BY 이력으로 기준일 상태를 정합니다. 지정 후 해제, 재지정도 이력 전체로 봅니다."""
    if any(is_active(e, as_of) for e in edges):
        return "DESIGNATED"
    if any(e.valid_to is not None and e.valid_to < as_of for e in edges):
        return "REVOKED"
    return "NOT_YET_DESIGNATED"


def ingredient_statuses(retrieval: RetrievalResult, as_of: date) -> dict[str, Status]:
    by_ingredient: dict[str, list[PathEdge]] = {}
    for path in blocking_paths(retrieval):
        by_ingredient.setdefault(path.edge.ingredient_id, []).append(path.edge)
    return {ing: status_at(edges, as_of) for ing, edges in by_ingredient.items()}
