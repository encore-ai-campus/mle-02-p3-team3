"""공유 에이전트 간 입출력 계약.

R1–R7의 정확한 정의와 팀 합의가 필요한 필드는 결정 전까지 여기서
의미를 추정하지 않는다.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


EvidenceSource = Literal[
    "block_ingredient",
    "block_product",
    "law_article",
    "notice",
    "dur",
    "raw_material",
]
HoldReason = Literal["R1", "R2", "R3", "R4", "R5", "R6", "R7"]


class Evidence(BaseModel):
    """검색 결과에서 답변에 인용할 수 있는 근거 하나."""

    evidence_id: str
    source: EvidenceSource
    text: str
    url: str | None = None
    effective_date: date | None = None
    node_id: str | None = None


class RetrievalResult(BaseModel):
    """검색 에이전트의 결과."""

    entities: list[str] = Field(default_factory=list)
    match_tier: int | None = None
    chunks: list[Evidence] = Field(default_factory=list)
    paths: list[list[str]] = Field(default_factory=list)


class Draft(BaseModel):
    """추론 에이전트의 초안."""

    answer: str
    claims: list[str] = Field(default_factory=list)
    evidence_path: list[Evidence] = Field(default_factory=list)
    as_of_used: date | None = None


class Verdict(BaseModel):
    """검증 에이전트의 판정. R1–R7 정의는 합의 후 문서화한다."""

    status: Literal["BLOCKED", "NOT_LISTED", "HOLD", "REFUSED", "RETRY"]
    hold_reasons: list[HoldReason] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
