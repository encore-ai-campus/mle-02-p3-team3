"""RAGAS 연결부: 답변 유형마다 맞는 지표(faithfulness, context recall, law 답의 context precision·answer correctness·answer relevancy)를 잽니다.

수정본 6장: RAGAS는 보조 지표이고, 판정 모델과 프롬프트를 고정해 같은 평가셋을 3회 돌려 평균과 편차를 보고합니다.
판정 모델은 팀이 정하기 전이라 코드에 두지 않고 실행할 때 받습니다. 프롬프트는 고정한 ragas 버전의 것을 씁니다.
"""

import asyncio
import re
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
    """답변이 ID로 가리키므로 근거에도 ID를 붙이고, 판정에 쓴 지정 경로를 문장으로 더합니다.

    경로 문장에는 규칙이 BASED_ON으로 이어진 조문 버전도 적습니다. 근거(basis) 답의 조문 문장은 이 그래프 관계로 만든 것이라,
    빼면 답을 만든 쪽이 받은 근거보다 좁은 근거로 판정하게 됩니다(Day 29 59-2: 실제로 받은 근거로 평가).
    """
    from shared.answer import article_label

    versions = {e.evidence_id for e in retrieval.nodes if e.source == "law_article"}
    paths = []
    for path in retrieval.paths:
        edge = path.edge
        linked = [i for i in dict.fromkeys(path.node_ids) if i in versions and i != edge.rule_id]
        sentence = (
            f"지정 이력: 성분 {edge.ingredient_id}은(는) 반입차단 성분으로 지정되었고 지정 근거 규칙은 {edge.rule_id}입니다. "
            f"지정일 {edge.valid_from or '미상'}, 해제일 {edge.valid_to or '없음'}."
        )
        if linked:
            names = ", ".join(f"{article_label(i)}({i})" if article_label(i) else i for i in linked)
            sentence += f" 그래프 경로에서 규칙 {edge.rule_id}은(는) 근거 관계(BASED_ON)로 다음 상위 법 조문 버전에 이어져 있습니다: {names}."
        paths.append(sentence)
    return paths + [f"[{e.evidence_id}] {e.text}" for e in [*retrieval.chunks, *retrieval.nodes]]


_CLAIM_MARK = re.compile(r"\s*\[c\d+\]")
# 코드가 붙인 줄은 앞에 공백 두 칸이 있습니다(shared/answer.py explanation_block: '  원문: "…"', '  출처: …'). 설명 문장(claim_sentence)은
# 앞뒤 공백이 없어서, Writer 문장이 "출처:"로 시작해도 지워지지 않습니다.
_CODE_LINE_PREFIXES = ("  원문: ", "  출처: ")


def judged_response(answer: str) -> str:
    """faithfulness·answer relevancy가 판정할 답의 본문입니다. 화면 답에서 코드가 붙인 부분을 뺍니다.

    빼는 것: 주장 표시 [cN], law 답의 원문 인용 줄(앞 공백 두 칸의 "원문:", 원문을 코드가 잘라 붙여 늘 근거와 같음), 출처 줄(앞 공백 두 칸의
    "출처:", 조문·URL·시행일), 법률 고지문. 남는 것은 판정·근거 답의 틀 문장과 law 답의 설명 문장입니다. 수업(Day 29 59-2)도 출처 표기를 지우고 내용만 판정하며,
    출처와 문장의 연결은 코드 관문(Gate 2 인용 ID, law 관문 L1~L3)이 따로 검사합니다.
    """
    from shared.answer import LAW_DISCLAIMER

    kept = []
    for line in answer.splitlines():
        stripped = line.strip()
        if line.startswith(_CODE_LINE_PREFIXES) or not stripped or stripped == LAW_DISCLAIMER:
            continue
        kept.append(_CLAIM_MARK.sub("", stripped))
    return " ".join(kept).strip()


# 사용자에게 답이 나간 상태입니다. 보류·거절·재시도로 끝난 문항은 초안이 남아 있어도 사용자가 본 답이 아니라서 재지 않습니다.
ANSWER_STATUSES = frozenset({"BLOCKED", "NOT_LISTED", "ANSWERED"})


def should_answer(item: GoldenItem) -> bool:
    """이 문항은 사용자에게 답이 나가야 하는가(기대 상태가 BLOCKED·NOT_LISTED·ANSWERED).

    기대가 거절·보류인 문항의 기준 답은 "거절합니다" 같은 설명이라 RAGAS 점수(특히 context recall)의 기준이 될 수 없습니다.
    그런 문항에서 시스템이 답을 냈다면 지표의 문제가 아니라 거절·보류에 실패한 것이라, 평균에 섞지 않고 따로 셉니다(answer_audit).
    """
    return item.expected_status in ANSWER_STATUSES


def _as(model, value):
    if value is None or isinstance(value, model):
        return value
    return model.model_validate(value)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    return obj.get(name, default) if isinstance(obj, Mapping) else getattr(obj, name, default)


def item_key(item: GoldenItem, index: int) -> str:
    """문항을 가리키는 키. id가 없는 문항(id는 선택)은 목록 안의 순서로 부릅니다. 같은 칸에 합쳐지지 않게 하려는 것입니다."""
    return item.id or f"id없음-{index + 1}"


def _units(item: GoldenItem, state: Any, index: int = 0) -> list[tuple[str, str, Any, bool]]:
    """채점 단위 (id, 질문, State 또는 하위 질문 결과, 나눈 질문인지). 질문을 나눴으면 하위 질문마다 따로 잽니다(최상위에는 답이 없습니다)."""
    key = item_key(item, index)
    parts = _get(state, "parts") or []
    if parts:
        return [(f"{key}#{n}", _get(part, "question"), part, True) for n, part in enumerate(parts, start=1)]
    return [(key, item.question, state, False)]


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
    for index, (item, state) in enumerate(zip(items, states, strict=True)):
        if state is None:  # 파이프라인이 예외를 낸 실행
            counts["ERROR"] += 1
            continue
        for _, _, unit, _ in _units(item, state, index):
            verdict = _as(Verdict, _get(unit, "verdict"))
            counts[verdict.status if verdict is not None else "NONE"] += 1
    return dict(counts)


def answer_audit(items: list[GoldenItem], states: list[GraphState]) -> dict:
    """답이 나가야 하는 단위 수와, 나가면 안 되는데 답이 나간 단위 id를 셉니다. 응답률과 거절·보류 실패를 RAGAS 점수와 따로 보고합니다."""
    expected_answerable = 0
    should_not_answer: list[str] = []
    for index, (item, state) in enumerate(zip(items, states, strict=True)):
        if state is None:  # 실행이 실패한 문항도 답해야 했다면 분모에 넣습니다(빼면 응답률이 부풀려집니다)
            expected_answerable += 1 if should_answer(item) else 0
            continue
        for unit_id, _, unit, _ in _units(item, state, index):
            if should_answer(item):
                expected_answerable += 1
                continue
            verdict = _as(Verdict, _get(unit, "verdict"))
            if verdict is not None and verdict.status in ANSWER_STATUSES:
                should_not_answer.append(unit_id)
    return {"expected_answerable": expected_answerable, "should_not_answer": should_not_answer}


def build_samples(items: list[GoldenItem], states: list[GraphState]) -> list[dict]:
    """답이 나가야 하고 실제로 사용자에게 답이 나간 채점 단위만 RAGAS 입력(질문, 답변, 검색된 근거 문장, 정답)으로 바꿉니다.

    기대 상태가 거절·보류인 문항은 시스템이 답을 냈더라도 채점하지 않습니다(should_answer, answer_audit 참고).

    답은 출력 레일까지 지난 최종 초안이며, 판정에는 코드가 붙인 표시·인용·출처·고지를 뺀 본문(judged_response)을 씁니다. 최종 상태가 BLOCKED·NOT_LISTED·ANSWERED가 아니면 건너뜁니다
    (Gate 2가 반려해 보류된 초안이나 law 근거 없음의 고지문만 있는 초안은 사용자에게 보인 답이 아닙니다).
    필드 이름은 RAGAS 단일 턴 표본(user_input, response, retrieved_contexts, reference) 기준입니다.
    """
    samples = []
    for index, (item, state) in enumerate(zip(items, states, strict=True)):
        if state is None or not should_answer(item):
            continue
        for unit_id, question, unit, split in _units(item, state, index):
            verdict = _as(Verdict, _get(unit, "verdict"))
            draft = _as(Draft, _get(unit, "draft"))
            retrieval = _as(RetrievalResult, _get(unit, "retrieval"))
            if verdict is None or verdict.status not in ANSWER_STATUSES:
                continue
            if draft is None or retrieval is None or not judged_response(draft.answer):
                continue
            samples.append({
                "id": unit_id,
                "split": split,  # 나눈 질문의 기준 답은 원래 질문 전체의 것이라 하위 질문 하나의 근거·답과 비교하지 않습니다(REFERENCE_METRICS)
                "kind": answer_kind(unit),
                "status": verdict.status,
                "user_input": question,
                "response": judged_response(draft.answer),
                "shown_answer": draft.answer,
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


# 답변 유형마다 재는 지표입니다(수업 Day 29~30과 RAG 평가 지표 자료실의 "어떤 실패를 어느 지표가 잡는가" 기준).
# - 판정·근거 답은 성분을 ID로 말하는 코드 틀 문장이라, 답을 질문·기준 답(이름으로 씀)과 비교하는 answer relevancy·answer correctness는
#   ID 표기 때문에 점수가 흔들립니다(지표 검증에서 ID 틀 문장끼리 구분하지 못함). 정답 여부는 코드 지표(status_accuracy,
#   evidence_path_accuracy)가 정확 대조로 봅니다(Day 33: 규칙으로 먼저 검증).
# - 근거와 비교하는 faithfulness·context recall은 근거에 ID와 이름이 함께 있어 모든 유형에서 잽니다.
# - context precision은 근거 조각마다 판정을 부릅니다. law 답의 근거는 순위가 있는 5개 안팎이고, 성분 경로의 근거는 순위 없이
#   수십 개라(S1 전) law만 잽니다.
METRICS_BY_KIND: dict[str, tuple[str, ...]] = {
    "status": ("faithfulness", "context_recall"),
    "basis": ("faithfulness", "context_recall"),
    "law": ("faithfulness", "context_recall", "context_precision", "answer_correctness", "answer_relevancy"),
}


# 기준 답(reference)과 비교하는 지표입니다. 질문을 나누면 기준 답은 원래 질문 전체에 대한 것이라, 하위 질문 하나의 답·근거로 채점하면
# 다른 하위 질문이 말할 사실이 "빠졌다"고 셉니다(개발용 측정에서 mhi-04의 두 하위 질문 recall이 0.33으로 깎임). 이 지표는 나눈 질문에서 재지 않습니다.
REFERENCE_METRICS = frozenset({"context_recall", "context_precision", "answer_correctness"})


def metrics_for(sample: dict) -> tuple[str, ...]:
    """표본 하나에서 재는 지표. 답변 유형(METRICS_BY_KIND)에서, 나눈 질문이면 기준 답 지표를 뺍니다. 지표 검증도 같은 함수를 씁니다."""
    wanted = METRICS_BY_KIND.get(sample.get("kind", ""))
    if wanted is None:
        return ()
    split = sample.get("split", "#" in str(sample.get("id", "")))  # 옛 리포트(split 칸 없음)는 id의 '#'로 압니다
    return tuple(name for name in wanted if not (split and name in REFERENCE_METRICS))


def _scorers(judge_model: str, counter: CallCounter | None = None) -> dict:
    """지표 이름 → 표본 하나를 받아 점수를 돌려주는 코루틴. counter가 있으면 판정 호출 수를 셉니다."""
    try:
        from openai import AsyncOpenAI
        from ragas.embeddings.base import embedding_factory
        from ragas.llms import llm_factory
        from ragas.metrics.collections import (
            AnswerCorrectness,
            AnswerRelevancy,
            ContextPrecision,
            ContextRecall,
            Faithfulness,
        )
    except ImportError as error:
        raise RagasUnavailable("ragas가 설치되어 있지 않습니다 (pip install -r requirements.txt)") from error
    try:
        client = AsyncOpenAI(api_key=_api_key(), timeout=TIMEOUT_SECONDS * 2)
    except LLMUnavailable as error:
        raise RagasUnavailable(str(error)) from error
    if counter is not None:
        counter.wrap(client)
    llm = llm_factory(judge_model, client=client, temperature=0)
    embeddings = embedding_factory("openai", model=EMBEDDING_MODEL, client=client)
    faithfulness = Faithfulness(llm=llm)
    relevancy = AnswerRelevancy(llm=llm, embeddings=embeddings)
    correctness = AnswerCorrectness(llm=llm, embeddings=embeddings)
    recall = ContextRecall(llm=llm)
    precision = ContextPrecision(llm=llm)

    async def score_faithfulness(sample: dict) -> float:
        result = await faithfulness.ascore(
            user_input=sample["user_input"], response=sample["response"], retrieved_contexts=sample["retrieved_contexts"],
        )
        return float(result.value)

    async def score_relevancy(sample: dict) -> float:
        result = await relevancy.ascore(user_input=sample["user_input"], response=sample["response"])
        return float(result.value)

    async def score_correctness(sample: dict) -> float:
        result = await correctness.ascore(
            user_input=sample["user_input"], response=sample["response"], reference=sample["reference"],
        )
        return float(result.value)

    async def score_recall(sample: dict) -> float:
        result = await recall.ascore(
            user_input=sample["user_input"], retrieved_contexts=sample["retrieved_contexts"], reference=sample["reference"],
        )
        return float(result.value)

    async def score_precision(sample: dict) -> float:
        result = await precision.ascore(
            user_input=sample["user_input"], reference=sample["reference"], retrieved_contexts=sample["retrieved_contexts"],
        )
        return float(result.value)

    return {
        "faithfulness": score_faithfulness,
        "answer_relevancy": score_relevancy,
        "answer_correctness": score_correctness,
        "context_recall": score_recall,
        "context_precision": score_precision,
    }


def check_ragas(judge_model: str | None) -> None:
    """파이프라인을 돌리기 전에 RAGAS를 쓸 수 있는지 확인합니다. 모델은 부르지 않습니다."""
    if not judge_model:
        raise RagasUnavailable("판정 모델을 --judge-model로 주어야 합니다")
    _scorers(judge_model)


def score_with_ragas(
    samples: list[dict], judge_model: str | None = None, scorers: dict | None = None, counter: CallCounter | None = None,
) -> dict:
    """표본 순서대로 지표별 점수를 돌려줍니다. 판정에 실패한 표본은 None이고 이유를 errors에 남깁니다.

    표본마다 그 유형(kind)의 지표만 잽니다(METRICS_BY_KIND). 재지 않은 칸도 None이지만 errors에는 남기지 않습니다.

    scorers는 시험에서 가짜를 넣기 위한 자리입니다.
    """
    if scorers is None:
        check_ragas(judge_model)
        scorers = _scorers(judge_model, counter)
    errors: list[str] = []

    async def run() -> dict[str, list[float | None]]:
        scores: dict[str, list[float | None]] = {name: [] for name in scorers}
        for sample in samples:
            wanted = metrics_for(sample) if sample.get("kind") in METRICS_BY_KIND else tuple(scorers)
            for name, scorer in scorers.items():
                if name not in wanted:
                    scores[name].append(None)  # 이 유형에서는 재지 않는 지표(오류가 아님)
                    continue
                try:
                    scores[name].append(await scorer(sample))
                except Exception as error:  # noqa: BLE001 - 한 표본의 실패가 나머지 측정을 막지 않게 합니다
                    scores[name].append(None)
                    errors.append(f"{sample['id']} {name}: {type(error).__name__}: {str(error)[:200]}")
        return scores

    return {"scores": asyncio.run(run()), "errors": errors}
