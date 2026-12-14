"""단계별 교환 데이터와 본안 부록 C의 판정 사유를 정의합니다."""

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class ReasonCode(StrEnum):
    """판정과 평가 기록에 남기는 R1~R7 사유 코드입니다."""

    R1 = "R1"
    R2 = "R2"
    R3 = "R3"
    R4 = "R4"
    R5 = "R5"
    R6 = "R6"
    R7 = "R7"


# 사유 설명은 본안의 조건과 대응을 담습니다. 실제 판정은 에이전트가 수행합니다.
REASON_DEFINITIONS: dict[ReasonCode, str] = {
    ReasonCode.R1: "성분을 확정할 수 없으면 후보를 확인하고, 질문으로도 가릴 수 없으면 보류합니다.",
    ReasonCode.R2: "물질은 확인됐으나 차단 기록이 없으면 한 번 재검색한 뒤 보류합니다.",
    ReasonCode.R3: "조건 충족 여부가 불명확하면 질문하고, 답이 없으면 조건 문구와 함께 보류합니다.",
    ReasonCode.R4: "기준일이 지정 기간 밖이거나 조문 시행일 이전이면 그 시점 기준으로 답합니다.",
    ReasonCode.R5: "검색에 없는 ID를 인용했거나 빈칸이 남으면 한 번 다시 작성하고 재실패 시 보류합니다.",
    ReasonCode.R6: "공식 자료 간 내용이 충돌하면 두 근거를 나란히 제시하고 보류합니다.",
    ReasonCode.R7: "제도 이전 등록분은 현재 판정과 성분 지정 근거를 답하고 당시 개별 처분은 근거 상태만 표시합니다.",
}


class Evidence(BaseModel):
    """검색하거나 인용할 수 있는 원문 청크 또는 그래프 노드입니다."""

    evidence_id: str
    source: Literal["block_ingredient", "block_product", "law_article", "dur", "raw_material", "notice"]
    text: str
    url: str | None = None
    effective_date: date | None = None
    node_id: str | None = None


class RetrievalResult(BaseModel):
    """검색 결과로 매칭된 엔티티, 근거 청크, 그래프 경로를 전달합니다."""

    entities: list[str]
    match_tier: int | None
    chunks: list[Evidence]
    paths: list[list[str]]


class Draft(BaseModel):
    """추론이 작성한 답변과 검증할 주장, 인용 근거, 적용 기준일입니다."""

    answer: str
    claims: list[str]
    evidence_path: list[Evidence]
    as_of_used: date | None


class Verdict(BaseModel):
    """검증 결과와 보류 사유, 근거를 확인하지 못한 주장을 전달합니다."""

    status: Literal["BLOCKED", "NOT_LISTED", "HOLD", "REFUSED", "RETRY"]
    hold_reasons: list[ReasonCode] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
