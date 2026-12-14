"""LangGraph에서 공유하는 전체 State 계약."""

from datetime import date
from typing import TypedDict

from shared.contracts.schemas import Draft, RetrievalResult, Verdict


MAX_RETRIES = 2


class GraphState(TypedDict):
    question: str
    as_of: date | None
    retrieval: RetrievalResult | None
    draft: Draft | None
    verdict: Verdict | None
    retries: int
