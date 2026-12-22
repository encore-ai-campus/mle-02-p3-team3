"""RAGAS 연결부: faithfulness와 answer relevancy를 잽니다.

수정본 6장: RAGAS는 보조 지표이고, 판정 모델과 프롬프트를 고정해 같은 평가셋을 3회 돌려 평균과 편차를 보고합니다.
판정 모델은 팀이 정하기 전이라 코드에 두지 않고 실행할 때 받습니다. 프롬프트는 고정한 ragas 버전의 것을 씁니다.
"""

import asyncio
from collections import Counter
from collections.abc import Mapping
from typing import Any

from eval.golden import GoldenItem
from shared.contracts.schemas import Draft, Interpretation, RetrievalResult, Verdict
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


# 사용자에게 답이 나간 상태입니다. 보류·거절·재시도로 끝난 문항은 초안이 남아 있어도 사용자가 본 답이 아니라서 재지 않습니다.
ANSWER_STATUSES = frozenset({"BLOCKED", "NOT_LISTED", "ANSWERED"})


def _as(model, value):
    if value is None or isinstance(value, model):
        return value
    return model.model_validate(value)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    return obj.get(name, default) if isinstance(obj, Mapping) else getattr(obj, name, default)


def _units(item: GoldenItem, state: Any) -> list[tuple[str, str, Any]]:
    """채점 단위 (id, 질문, State 또는 하위 질문 결과). 질문을 나눴으면 하위 질문마다 따로 잽니다(최상위에는 답이 없습니다)."""
    parts = _get(state, "parts") or []
    if parts:
        return [(f"{item.id}#{n}", _get(part, "question"), part) for n, part in enumerate(parts, start=1)]
    return [(item.id, item.question, state)]


def answer_kind(state: Any) -> str:
    """보고를 나누는 답변 유형: law(법·제도 질문의 인용 답), basis(근거 질문), status(판정 질문).

    law 답의 설명 문장은 LLM이 쓰고, 판정·근거 답의 문장은 코드 틀이라 faithfulness의 뜻이 다릅니다(같이 평균하지 않습니다).
    """
    verdict = _as(Verdict, _get(state, "verdict"))
    if verdict is not None and verdict.status == "ANSWERED":
        return "law"
    interpretation = _as(Interpretation, _get(state, "interpretation"))
    return "basis" if interpretation is not None and interpretation.question_type == "basis" else "status"


def final_statuses(items: list[GoldenItem], states: list[GraphState]) -> dict[str, int]:
    """채점 단위의 최종 상태별 개수. 응답률(답이 나간 단위 ÷ 전체)을 RAGAS 점수와 함께 보고하는 데 씁니다."""
    counts: Counter[str] = Counter()
    for item, state in zip(items, states, strict=True):
        for _, _, unit in _units(item, state):
            verdict = _as(Verdict, _get(unit, "verdict"))
            counts[verdict.status if verdict is not None else "NONE"] += 1
    return dict(counts)


def build_samples(items: list[GoldenItem], states: list[GraphState]) -> list[dict]:
    """사용자에게 답이 나간 채점 단위만 RAGAS 입력(질문, 답변, 검색된 근거 문장, 정답)으로 바꿉니다.

    답은 출력 레일까지 지난 최종 초안입니다. 최종 상태가 BLOCKED·NOT_LISTED·ANSWERED가 아니면 건너뜁니다
    (Gate 2가 반려해 보류된 초안이나 law 근거 없음의 고지문만 있는 초안은 사용자에게 보인 답이 아닙니다).
    필드 이름은 RAGAS 단일 턴 표본(user_input, response, retrieved_contexts, reference) 기준입니다.
    """
    samples = []
    for item, state in zip(items, states, strict=True):
        for unit_id, question, unit in _units(item, state):
            verdict = _as(Verdict, _get(unit, "verdict"))
            draft = _as(Draft, _get(unit, "draft"))
            retrieval = _as(RetrievalResult, _get(unit, "retrieval"))
            if verdict is None or verdict.status not in ANSWER_STATUSES:
                continue
            if draft is None or not draft.answer.strip() or retrieval is None:
                continue
            samples.append({
                "id": unit_id,
                "kind": answer_kind(unit),
                "status": verdict.status,
                "user_input": question,
                "response": draft.answer,
                "retrieved_contexts": _contexts(retrieval),
                "reference": item.ground_truth,
            })
    return samples


class CallCounter:
    """판정에 쓴 OpenAI 호출 수를 셉니다(채팅·임베딩). ragas가 지표 하나에 몇 번 부르는지는 버전마다 달라 직접 셉니다."""

    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()

    def wrap(self, client: Any) -> Any:
        for kind, resource in (("chat", client.chat.completions), ("embeddings", client.embeddings)):
            original = resource.create

            async def counted(*args, _original=original, _kind=kind, **kwargs):
                self.calls[_kind] += 1
                return await _original(*args, **kwargs)

            resource.create = counted
        return client


def _scorers(judge_model: str, counter: CallCounter | None = None) -> dict:
    """지표 이름 → 표본 하나를 받아 점수를 돌려주는 코루틴. counter가 있으면 판정 호출 수를 셉니다."""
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
    if counter is not None:
        counter.wrap(client)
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


def score_with_ragas(
    samples: list[dict], judge_model: str | None = None, scorers: dict | None = None, counter: CallCounter | None = None,
) -> dict:
    """표본 순서대로 지표별 점수를 돌려줍니다. 판정에 실패한 표본은 None이고 이유를 errors에 남깁니다.

    scorers는 시험에서 가짜를 넣기 위한 자리입니다.
    """
    if scorers is None:
        check_ragas(judge_model)
        scorers = _scorers(judge_model, counter)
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
