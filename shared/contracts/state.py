"""LangGraph에서 세 에이전트가 주고받는 공통 상태입니다."""

from datetime import date
from typing import NotRequired, TypedDict

from .schemas import (
    Decision,
    Draft,
    Interpretation,
    PartResult,
    RetrievalResult,
    Verdict,
)


class GraphState(TypedDict):
    """사용자 질문과 단계별 결과, 재검색·재작성 횟수를 담습니다."""

    question: str
    as_of: date | None
    # 월·연도로 물은 질문의 첫날입니다. 이때 as_of는 그 기간의 마지막 날이고, 답변에는 기간을 그대로 표시합니다.
    as_of_start: NotRequired[date | None]
    # 질문 해석 노드(추론 담당)가 채웁니다. 없으면 해석 단계를 거치지 않은 State입니다(기존 fixture 포함).
    interpretation: NotRequired[Interpretation | None]
    # Supervisor만 씁니다. 결정 지점마다 고른 행동을 순서대로 쌓습니다. 없으면 Supervisor 결정을 기록하지 않은 State입니다.
    decisions: NotRequired[list[Decision]]
    # Supervisor가 질문을 나눴을 때(결정 ④ split)만 채우며, 하위 질문마다 자기 판정을 가진 결과를 순서대로 담습니다.
    # 있으면 최상위 retrieval·draft·verdict는 비어 있습니다. 하위 판정을 합친 판정은 만들지 않습니다. 없으면 나누지 않은 State입니다.
    parts: NotRequired[list[PartResult]]
    retrieval: RetrievalResult | None
    draft: Draft | None
    verdict: Verdict | None
    retries: int
    rewrites: int
