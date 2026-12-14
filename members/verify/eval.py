"""검증 에이전트의 평가 지표. 공통 실행기(eval/run_ragas.py)가 METRICS를 불러 씁니다. 기준은 수정본 6장 지표표입니다.

각 함수는 (골든 문항, 최종 State)를 받아 점수를 돌려주며, 이 문항에 해당하지 않으면 None입니다.
"""

from eval.golden import GoldenItem
from shared.contracts.state import GraphState


def _status(state: GraphState) -> str | None:
    verdict = state.get("verdict")
    return verdict.status if verdict else None


def status_accuracy(item: GoldenItem, state: GraphState) -> float | None:
    """최종 판정이 정답 판정과 같은가 (전체 문항)."""
    return 1.0 if _status(state) == item.expected_status else 0.0


def hold_on_hold(item: GoldenItem, state: GraphState) -> float | None:
    """보류 문항에서 보류했는가. 보류 정확도의 앞 절반입니다."""
    if item.expected_status != "HOLD":
        return None
    return 1.0 if _status(state) == "HOLD" else 0.0


def answer_on_confirmed(item: GoldenItem, state: GraphState) -> float | None:
    """확정 문항(차단·목록 아님)에서 보류하지 않고 답했는가. 보류 정확도의 뒤 절반입니다."""
    if item.expected_status not in ("BLOCKED", "NOT_LISTED"):
        return None
    return 1.0 if _status(state) in ("BLOCKED", "NOT_LISTED") else 0.0


def reason_code_accuracy(item: GoldenItem, state: GraphState) -> float | None:
    """보류 문항에서 대표 사유(hold_reasons의 첫 값)가 정답이 인정하는 사유 안에 있는가."""
    if item.expected_status != "HOLD" or not item.expected_reasons:
        return None
    verdict = state.get("verdict")
    if verdict is None or verdict.status != "HOLD" or not verdict.hold_reasons:
        return 0.0
    return 1.0 if verdict.hold_reasons[0] in item.expected_reasons else 0.0


def citation_mismatch(item: GoldenItem, state: GraphState) -> float | None:
    """답변이 인용한 근거 중 검색되지 않은 ID의 수. 목표는 0건입니다. 초안이 없으면 해당 없음."""
    draft, retrieval = state.get("draft"), state.get("retrieval")
    if draft is None or retrieval is None:
        return None
    cited = {i for claim in draft.claims for i in claim.evidence_ids} | {e.evidence_id for e in draft.evidence_path}
    return float(len(cited - retrieval.evidence_ids()))


METRICS = {
    "status_accuracy": status_accuracy,
    "hold_on_hold": hold_on_hold,
    "answer_on_confirmed": answer_on_confirmed,
    "reason_code_accuracy": reason_code_accuracy,
    "citation_mismatch": citation_mismatch,
}

# 수정본 6장: 보류 정확도 = 보류 문항에서 보류한 비율과 확정 문항에서 보류하지 않은 비율의 평균
DERIVED = {"hold_accuracy": ["hold_on_hold", "answer_on_confirmed"]}
