"""answer relevancy · 근거 경로 정확도

공통 실행기(eval/run_ragas.py)가 METRICS를 불러 씁니다. answer relevancy는 RAGAS 연결 뒤에 추가합니다.
각 함수는 (골든 문항, 최종 State)를 받아 점수를 돌려주며, 이 문항에 해당하지 않으면 None입니다.
"""

from eval.golden import GoldenItem
from shared.contracts.state import GraphState


def evidence_path_accuracy(item: GoldenItem, state: GraphState) -> float | None:
    """정답 근거 ID(expected_path) 중 초안의 evidence_path에 담긴 비율입니다.

    expected_path는 핵심 ID(규칙·조문 등)만 적는다고 보고, 그 밖의 근거(제품·공고 등)가 더 있어도 감점하지 않습니다.
    순서는 보지 않습니다. 정답이 비어 있으면 None, 정답이 있는데 초안이 없으면 0.0입니다.
    법령 청크(`law_article`)는 청크 ID(DOC-…)와 함께 조문 버전 ID(node_id, LAW-…)로도 맞춰 봅니다.
    정답 경로가 조문 버전 ID로 적혀 있기 때문입니다. 따라서 조 단위의 대조이고 항·호까지 맞는지는 보지 않습니다.
    """
    expected = set(item.expected_path)
    if not expected:
        return None
    draft = state.get("draft")
    if draft is None:
        return 0.0
    found = {evidence.evidence_id for evidence in draft.evidence_path}
    found |= {e.node_id for e in draft.evidence_path if e.source == "law_article" and e.node_id}
    return len(expected & found) / len(expected)


METRICS = {"evidence_path_accuracy": evidence_path_accuracy}
