"""State v1 추가 필드 제안(검증 판정 규칙 v0 문서 4장)을 검증 폴더 안에서만 쓰는 임시 모델입니다.

공통 계약(shared/contracts)에 같은 필드가 합의되면 이 파일을 지우고 공통 계약을 import합니다.
그전까지 검색·추론 쪽은 이 모델을 몰라도 됩니다.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from shared.contracts.schemas import ReasonCode

IngredientStatus = Literal["NOT_YET_DESIGNATED", "DESIGNATED", "REVOKED", "NO_RECORD"]
ConditionStatus = Literal["MET", "NOT_MET", "UNKNOWN", "NA"]
ClaimKind = Literal[
    "status", "date", "rule", "article", "notice", "condition", "disposition", "explanation"
]


class Designation(BaseModel):
    """지정 사건 하나입니다. 같은 성분이 지정→해제→재지정되면 여러 개입니다."""

    designation_id: str
    designated_at: date
    revoked_at: date | None = None
    rule_item: str
    rule_version: str | None = None
    notice_no: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class IngredientRecord(BaseModel):
    """검색 → 검증. Gate 1 입력이며, 이력은 기준일로 거르지 않고 전부 담습니다."""

    surface: str
    link: Literal["linked", "out_of_list", "unresolved"]
    ingredient_id: str | None = None
    candidates: list[str] = Field(default_factory=list)
    askable: bool = True
    history: list[Designation] = Field(default_factory=list)
    condition_text: str | None = None
    condition_status: ConditionStatus = "NA"
    conflict_evidence_ids: list[str] = Field(default_factory=list)


class Claim(BaseModel):
    """추론 → 검증. 주장 한 문장과 그 유형, 채운 빈칸 값, 인용 ID입니다."""

    text: str
    kind: ClaimKind
    ingredient_id: str | None = None
    slots: dict[str, str] = Field(default_factory=dict)
    cited_ids: list[str] = Field(default_factory=list)


class IngredientJudgement(BaseModel):
    """성분 하나의 Gate 1 판정입니다."""

    surface: str
    ingredient_id: str | None = None
    status: IngredientStatus | None = None
    designated_at: date | None = None
    revoked_at: date | None = None
    rule_item: str | None = None
    rule_version: str | None = None
    notice_no: str | None = None
    condition_text: str | None = None
    condition_status: ConditionStatus = "NA"
    reason_codes: list[ReasonCode] = Field(default_factory=list)
    r1_mode: Literal["ASK", "HOLD"] | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class Gate1Result(BaseModel):
    """결합 규칙을 거친 제품(질문) 단위 판정입니다."""

    # 업무분장 Verdict.status에 ASK가 없어 추가 질문은 HOLD로 둡니다 [열림].
    verdict_status: Literal["BLOCKED", "NOT_LISTED", "HOLD", "RETRY"]
    response_type: Literal["ANSWER", "PARTIAL", "ASK", "HOLD"] | None
    decision_status: Literal["BLOCKED", "NOT_BLOCKED_AT_DATE", "UNDETERMINED"]
    primary_reason: ReasonCode | None = None
    reason_codes: list[ReasonCode] = Field(default_factory=list)
    ingredients: list[IngredientJudgement] = Field(default_factory=list)
