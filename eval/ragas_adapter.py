"""RAGAS 연결부: faithfulness와 answer relevancy를 잽니다.

수정본 6장: RAGAS는 보조 지표이고, 판정 모델과 프롬프트를 고정해 같은 평가셋을 3회 돌려 평균과 편차를 보고합니다.
판정 모델은 팀이 정하기 전이라 코드에 두지 않고 실행할 때 받습니다. 프롬프트는 고정한 ragas 버전의 것을 씁니다.
"""

import asyncio

from eval.golden import GoldenItem
from shared.contracts.schemas import RetrievalResult
from shared.contracts.state import GraphState
from shared.llm import EMBEDDING_MODEL, TIMEOUT_SECONDS, LLMUnavailable, _api_key


class RagasUnavailable(RuntimeError):
    """RAGAS를 아직 쓸 수 없을 때 이유를 알립니다."""


def _contexts(retrieval: RetrievalResult) -> list[str]:
    """답변이 ID로 가리키므로 근거에도 ID를 붙이고, 판정에 쓴 지정 경로를 문장으로 더합니다."""
    paths = [
        f"지정 이력: 성분 {path.edge.ingredient_id}은(는) 반입차단 성분으로 지정되었고 지정 근거 규칙은 {path.edge.rule_id}입니다. "
        f"지정일 {path.edge.valid_from or '미상'}, 해제일 {path.edge.valid_to or '없음'}."
        for path in retrieval.paths
    ]
    return paths + [f"[{e.evidence_id}] {e.text}" for e in [*retrieval.chunks, *retrieval.nodes]]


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
            "retrieved_contexts": _contexts(retrieval),
            "reference": item.ground_truth,
        })
    return samples


def _scorers(judge_model: str) -> dict:
    """지표 이름 → 표본 하나를 받아 점수를 돌려주는 코루틴."""
    try:
        from openai import AsyncOpenAI
        from ragas.embeddings.base import embedding_factory
        from ragas.llms import llm_factory
        from ragas.metrics.collections import AnswerRelevancy, Faithfulness
    except ImportError as error:
        raise RagasUnavailable("ragas가 설치되어 있지 않습니다 (pip install -r requirements.txt)") from error
    try:
        client = AsyncOpenAI(api_key=_api_key(), timeout=TIMEOUT_SECONDS * 2)
    except LLMUnavailable as error:
        raise RagasUnavailable(str(error)) from error
    llm = llm_factory(judge_model, client=client, temperature=0)
    faithfulness = Faithfulness(llm=llm)
    relevancy = AnswerRelevancy(llm=llm, embeddings=embedding_factory("openai", model=EMBEDDING_MODEL, client=client))

    async def score_faithfulness(sample: dict) -> float:
        result = await faithfulness.ascore(
            user_input=sample["user_input"],
            response=sample["response"],
            retrieved_contexts=sample["retrieved_contexts"],
        )
        return float(result.value)

    async def score_relevancy(sample: dict) -> float:
        result = await relevancy.ascore(user_input=sample["user_input"], response=sample["response"])
        return float(result.value)

    return {"faithfulness": score_faithfulness, "answer_relevancy": score_relevancy}


def check_ragas(judge_model: str | None) -> None:
    """파이프라인을 돌리기 전에 RAGAS를 쓸 수 있는지 확인합니다. 모델은 부르지 않습니다."""
    if not judge_model:
        raise RagasUnavailable("판정 모델을 --judge-model로 주어야 합니다")
    _scorers(judge_model)


def score_with_ragas(samples: list[dict], judge_model: str | None = None, scorers: dict | None = None) -> dict:
    """표본 순서대로 지표별 점수를 돌려줍니다. 판정에 실패한 표본은 None이고 이유를 errors에 남깁니다.

    scorers는 시험에서 가짜를 넣기 위한 자리입니다.
    """
    if scorers is None:
        check_ragas(judge_model)
        scorers = _scorers(judge_model)
    errors: list[str] = []

    async def run() -> dict[str, list[float | None]]:
        scores: dict[str, list[float | None]] = {name: [] for name in scorers}
        for sample in samples:
            for name, scorer in scorers.items():
                try:
                    scores[name].append(await scorer(sample))
                except Exception as error:  # noqa: BLE001 - 한 표본의 실패가 나머지 측정을 막지 않게 합니다
                    scores[name].append(None)
                    errors.append(f"{sample['id']} {name}: {type(error).__name__}: {str(error)[:200]}")
        return scores

    return {"scores": asyncio.run(run()), "errors": errors}
