"""단계별 교환 데이터와 기획서 수정본 4장의 판정 사유(R1~R7)를 정의합니다."""

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ReasonCode(StrEnum):
    """판정과 평가 기록에 남기는 R1~R7 사유 코드입니다."""

    R1 = "R1"
    R2 = "R2"
    R3 = "R3"
    R4 = "R4"
    R5 = "R5"
    R6 = "R6"
    R7 = "R7"


# 수정본 4장 "보류 규칙" 표의 조건과 행동입니다. 실제 판정은 검증 에이전트가 코드로 수행합니다.
REASON_DEFINITIONS: dict[ReasonCode, str] = {
    ReasonCode.R1: "대표 ID 매칭에 실패한 성분이 있으면 즉시 보류합니다.",
    ReasonCode.R2: "성분은 있으나 반입차단 규칙까지 경로가 없으면 재검색 2회 후 보류합니다.",
    ReasonCode.R3: "성분에 예외 조건(condition_text)이 있으면 조건 문구를 그대로 제시하고 보류합니다.",
    ReasonCode.R4: "기준일이 지정~해제 기간 밖이거나 조문 시행일 이전이면 해당 시점 기준을 제시하고 보류합니다.",
    ReasonCode.R5: "초안이 검색 근거에 없는 ID를 인용하면 해당 문장을 지우고 재작성 1회, 다시 실패하면 보류합니다.",
    ReasonCode.R6: "두 공식 자료의 내용이 다르면 두 근거를 나란히 제시하고 보류합니다.",
    ReasonCode.R7: "제품 등록일이 성분 지정일보다 이르면 제44조의3 경로를 사유로 제시하지 않고 현재 기준만 안내합니다.",
}

Source = Literal["block_ingredient", "block_product", "law_article", "dur", "raw_material", "notice"]
# explanation: LLM이 쓰는 설명 문장입니다. 청크 ID를 인용하고 quote에 원문 구절을 담아야 하며, 지금은 검증이 문장 틀을 만들 수 없어 모두 반려합니다.
# link: 제품 시작 답변에서 "제품에 이 성분이 들어 있다"는 연결 문장입니다. 문장 틀은 shared/answer.py의 product_link_sentence이고, 검수 승인된 연결(CONTAINS.reviewed)만 쓸 수 있습니다.
ClaimKind = Literal["status", "rule", "article", "date", "condition", "explanation", "link", "other"]
# 질문 유형: status 판정, basis 근거·Multi-hop, law 법·제도 일반, unclear 분류하지 못함
QuestionType = Literal["status", "basis", "law", "unclear"]
SearchMode = Literal["graph", "vector", "hybrid"]


class Interpretation(BaseModel):
    """질문 해석 결과입니다. LLM이 질문에서 옮긴 이름만 담고, 성분 ID 확정은 검색이, 판정은 검증이 합니다."""

    included: list[str] = Field(default_factory=list)  # 확정을 시도할 성분명
    unclear: list[str] = Field(default_factory=list)  # 확정하면 안 되는 언급(유도체·유사 물질, 질문에 없는 글자)
    excluded: list[str] = Field(default_factory=list)  # 없다·뺐다고 한 성분
    products: list[str] = Field(default_factory=list)
    failed: bool = False  # LLM 호출·형식 실패. 확정 답변을 내면 안 됩니다.
    question_type: QuestionType = "unclear"  # Supervisor가 검색 방식을 고를 때 참고합니다. 분류하지 못하면 unclear


class Evidence(BaseModel):
    """검색하거나 인용할 수 있는 원문 청크 또는 그래프 노드입니다."""

    evidence_id: str
    source: Source
    text: str
    url: str | None = None
    effective_date: date | None = None
    # 조문 버전의 시행 종료일(미포함). 없으면 현행입니다. 시행 기간은 effective_date <= 기준일 < effective_to로 봅니다.
    effective_to: date | None = None
    node_id: str | None = None
    retrieved_at: date | None = None
    # 원천 자료의 최종 갱신일(예: 식품안전나라 I2715의 LAST_UPDT_DTM). retrieved_at은 우리가 받은 날이라 180일 경고에는 이 값을 씁니다.
    source_updated_at: date | None = None


class PathEdge(BaseModel):
    """BLOCKED_BY·RELEASED_BY 관계의 속성입니다. valid_from은 지정일, valid_to는 해제일입니다."""

    ingredient_id: str
    rule_id: str
    relation: Literal["BLOCKED_BY", "RELEASED_BY"]
    valid_from: date | None = None
    valid_to: date | None = None
    notice_no: str | None = None
    # 법령상의 호가 데이터의 호와 다를 때(예: 법 제6호, 데이터 제7호) 법 쪽 호를 보존합니다. R6 판정에 씁니다.
    legal_rule_id: str | None = None
    # 이 지정 사건의 공고 원문 청크 ID(BLOCKED_BY.notice_doc_id). 인용한 공고가 이 성분의 것인지 대조하는 데 씁니다.
    notice_doc_id: str | None = None


class EvidencePath(BaseModel):
    """그래프 경로 하나와 판정에 필요한 속성입니다."""

    node_ids: list[str]
    edge: PathEdge | None = None
    condition_text: str | None = None
    product_registered_at: date | None = None


class RetrievalResult(BaseModel):
    """검색 결과로 매칭된 엔티티, 근거 청크·노드, 그래프 경로를 전달합니다."""

    entities: list[str]
    match_tier: int | None
    unmatched_mentions: list[str] = Field(default_factory=list)
    # 제품의 원재료 중 성분으로 확정하지 못한 표기입니다(목록 밖 원료, 검수 전 연결). 질문에서 온 미확인 이름은 여기 넣지 않고 unmatched_mentions에 둡니다.
    # 제품 시작 답변에서 지정 중인 성분이 하나라도 있으면 이 칸은 BLOCKED를 막지 않고 경고로만 남습니다(제안서 5.9 규칙 2). 비어 있으면 기존 동작과 같습니다.
    unconfirmed_ingredients: list[str] = Field(default_factory=list)
    search_mode: SearchMode | None = None  # 이 결과를 만든 검색 방식. 없으면 기록하지 않은 것
    fallback_used: bool = False  # 첫 검색이 부족해 다른 방식으로 다시 찾은 결과인지
    chunks: list[Evidence]
    nodes: list[Evidence] = Field(default_factory=list)
    paths: list[EvidencePath]

    def evidence_ids(self) -> set[str]:
        """초안이 인용할 수 있는 ID의 집합입니다. R5 판정의 기준입니다."""
        return {e.evidence_id for e in [*self.chunks, *self.nodes]}


class Claim(BaseModel):
    """답변의 사실 문장 하나입니다. 답변 속 [claim_id] 표시와 같은 ID를 씁니다."""

    claim_id: str
    text: str
    kind: ClaimKind
    evidence_ids: list[str] = Field(default_factory=list)
    # kind="explanation"일 때 인용한 청크 원문의 구절입니다. 검증이 청크 text에 실제로 있는지 대조합니다.
    quote: str | None = None


class Draft(BaseModel):
    """추론이 작성한 답변과 검증할 주장, 인용 근거, 적용 기준일입니다."""

    answer: str
    claims: list[Claim]
    evidence_path: list[Evidence]
    as_of_used: date | None


class ClaimCheck(BaseModel):
    """주장 하나의 대조 결과입니다."""

    claim_id: str
    supported: bool
    missing_ids: list[str] = Field(default_factory=list)
    note: str | None = None


class Verdict(BaseModel):
    """검증 결과와 보류 사유, 근거를 확인하지 못한 주장을 전달합니다."""

    # ANSWERED: 법·제도 일반 질문에 인용 근거로 답했다는 뜻이며 차단 여부를 판정한 것이 아닙니다. 이름은 팀 협의로 바뀔 수 있습니다.
    status: Literal["BLOCKED", "NOT_LISTED", "ANSWERED", "HOLD", "REFUSED", "RETRY"]
    hold_reasons: list[ReasonCode] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    claim_checks: list[ClaimCheck] = Field(default_factory=list)
    message: str | None = None
    rail: str | None = None
    # 판정과 별개로 사용자에게 알릴 주의. 예: 출처 최종 갱신일이 180일을 넘으면 "자료 기준일" 경고(수정본 8쪽).
    warnings: list[str] = Field(default_factory=list)


class Decision(BaseModel):
    """Supervisor가 결정 지점마다 고른 행동의 기록입니다. 화면·추적·trajectory 평가가 읽습니다."""

    # 결정 지점 ① 첫 검색 ② Gate 1 불통과 ③ Gate 2 불통과 ④ 질문 분해(질문 해석 뒤, 첫 검색 앞)
    point: Literal["first_search", "gate1", "gate2", "split"]
    # split·keep은 ④에서만 씁니다(split: 독립 하위 질문으로 나눔, keep: 나누지 않고 원문 한 개로 진행).
    # search·fallback·rewrite·hold는 ①②③에서만 씁니다. 읽는 쪽은 모르는 행동을 재검색으로 읽지 않습니다.
    action: Literal["search", "fallback", "rewrite", "hold", "split", "keep"]
    search_mode: SearchMode | None = None  # search·fallback일 때만
    reason: str = ""  # 고른 이유 한 줄
    source: Literal["llm", "rule"] = "rule"  # LLM이 골랐는지, LLM 실패·목록 밖 값이라 규칙표가 대신했는지

    @model_validator(mode="after")
    def _action_matches_point(self) -> "Decision":
        """④(split)에서는 split·keep만, ①②③에서는 split·keep을 쓸 수 없습니다. 잘못된 조합은 모델에서 막습니다."""
        if (self.point == "split") != (self.action in ("split", "keep")):
            raise ValueError(f"결정 지점 {self.point}에서 쓸 수 없는 행동입니다: {self.action}")
        return self


class PartResult(BaseModel):
    """질문을 나눴을 때 하위 질문 하나의 최종 결과입니다. 하위 질문마다 자기 판정(verdict)을 갖고, 판정을 합치지 않습니다.

    `draft`·`verdict`는 그 하위 질문이 **출력 레일까지 지난 뒤의 값**이어야 합니다. 나눈 State는 최상위 `verdict`가 비어 있어
    출력 레일이 `parts`를 보지 않으므로, 하위 질문을 돌린 그래프의 출력 레일만 단정 표현을 지킵니다. 레일을 건너뛴 값을 담지 않습니다.
    """

    question: str
    as_of: date | None = None
    interpretation: Interpretation | None = None
    decisions: list[Decision] = Field(default_factory=list)
    retrieval: RetrievalResult | None = None
    draft: Draft | None = None
    verdict: Verdict | None = None
    # trajectory의 상한 검사(재검색 2회·재작성 1회)를 하위 질문별로 하기 위한 횟수입니다.
    retries: int = 0
    rewrites: int = 0
