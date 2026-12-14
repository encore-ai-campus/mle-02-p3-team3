"""RAGAS 연결부. 아직 연결 전입니다: 판정 모델이 정해지지 않았고(shared/llm.py), ragas도 requirements에 없습니다.

수정본 6장: RAGAS는 보조 지표(faithfulness, answer relevancy)이고, 판정 모델과 프롬프트를 3주 동안 고정해
같은 평가셋을 3회 돌려 평균과 편차를 보고합니다. 이 모듈은 RAGAS가 받을 입력을 만드는 부분까지만 구현합니다.
"""

from eval.golden import GoldenItem
from shared.contracts.state import GraphState


class RagasUnavailable(RuntimeError):
    """RAGAS를 아직 쓸 수 없을 때 이유를 알립니다."""


def build_samples(items: list[GoldenItem], states: list[GraphState]) -> list[dict]:
    """답변이 있는 문항만 RAGAS 입력(질문, 답변, 검색된 근거 문장, 정답)으로 바꿉니다.

    보류·거절로 끝나 답변 초안이 없는 문항은 faithfulness를 잴 대상이 아니라서 건너뜁니다.
    필드 이름은 RAGAS 단일 턴 표본(user_input, response, retrieved_contexts, reference) 기준이며,
    설치한 버전에서 확인해야 합니다.
    """
    samples = []
    for item, state in zip(items, states, strict=True):
        draft, retrieval = state.get("draft"), state.get("retrieval")
        if draft is None or retrieval is None:
            continue
        samples.append({
            "id": item.id,
            "user_input": item.question,
            "response": draft.answer,
            "retrieved_contexts": [e.text for e in [*retrieval.chunks, *retrieval.nodes]],
            "reference": item.ground_truth,
        })
    return samples


def score_with_ragas(samples: list[dict], judge_model: str | None = None) -> dict[str, list[float]]:
    """RAGAS로 faithfulness·answer relevancy를 계산합니다. 연결 전이라 이유를 알리고 멈춥니다."""
    try:
        import ragas  # noqa: F401 - 설치 여부만 확인합니다
    except ImportError as error:
        raise RagasUnavailable("ragas가 설치되어 있지 않습니다 (requirements에 없음)") from error
    if not judge_model:
        raise RagasUnavailable("판정 모델이 정해지지 않았습니다 (shared/llm.py 모델명 확정 필요)")
    raise RagasUnavailable("RAGAS 호출은 아직 구현 전입니다 (판정 모델 고정 후 연결)")
