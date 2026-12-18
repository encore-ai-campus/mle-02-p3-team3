"""LangGraph에서 세 에이전트가 주고받는 공통 상태입니다."""

from datetime import date
from typing import NotRequired, TypedDict

from .schemas import Draft, RetrievalResult, Verdict


class GraphState(TypedDict):
    """사용자 질문과 단계별 결과, 재검색·재작성 횟수를 담습니다."""

    question: str
    as_of: date | None
    # 월·연도로 물은 질문의 첫날입니다. 이때 as_of는 그 기간의 마지막 날이고, 답변에는 기간을 그대로 표시합니다.
    as_of_start: NotRequired[date | None]
    retrieval: RetrievalResult | None
    draft: Draft | None
    verdict: Verdict | None
    retries: int
    rewrites: int
