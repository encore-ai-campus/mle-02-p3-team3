"""보류 R1–R7 결정. 기준은 기획서 수정본 4장 "보류 규칙"입니다.

수정본에는 추가 질문과 일부 답변이 없습니다. 규칙이 하나라도 걸리면 확정 답변 대신 재검색하거나 보류합니다.
- Gate 1(decide_gate1): R1·R2·R3·R4·R6·R7을 코드로 판정합니다.
- Gate 2(check_claims 결과): R5를 판정합니다. 재작성은 1회, 재검색은 질문당 2회입니다.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from shared.contracts.schemas import ReasonCode, RetrievalResult, Verdict

from .check_claims import ClaimReport
from .timeline import blocking_paths, is_active

R1, R2, R3, R4, R5, R6, R7 = (ReasonCode(f"R{i}") for i in range(1, 8))

MAX_RETRIES = 2  # 수정본 4장: 재검색은 질문당 최대 2회
MAX_REWRITES = 1  # 수정본 4장 R5: 재작성 1회, 다시 실패하면 보류

# 여러 규칙이 함께 걸릴 때의 대표 사유 순서입니다. 수정본에 정의가 없어 v0로 정했습니다 [열림].
PRIORITY = (R1, R6, R3, R4, R7, R2)

# 수정본 4장 표의 "사용자에게 보이는 문장 예"입니다.
MESSAGES = {
    R1: "입력하신 성분명을 확인하지 못했습니다.",
    R2: "반입차단 성분 목록에는 없지만, 목록에 없다고 반입이 보장되지는 않습니다.",
    R3: "이 성분은 조건부 차단 대상입니다. 조건: {condition}",
    R4: "질문하신 날짜에는 다른 기준이 적용됐습니다.",
    R5: "답변의 근거를 확인하지 못해 확정하지 않습니다.",
    R6: "두 공식 자료가 다르게 적혀 있어 확정하지 않습니다. ({detail})",
    R7: "이 제품은 현행 성분 지정 전에 차단됐습니다. 현재 기준으로 안내합니다.",
}


@dataclass
class Gate1Result:
    outcome: Literal["PASS", "RETRY", "HOLD"]
    reasons: list[ReasonCode] = field(default_factory=list)
    message: str | None = None


def _message(code: ReasonCode, **fields: str) -> str:
    return MESSAGES[code].format(**fields)


def decide_gate1(retrieval: RetrievalResult | None, as_of: date, retries: int = 0) -> Gate1Result:
    """검색 결과만으로 R1·R2·R3·R4·R6·R7을 판정합니다."""
    if retrieval is None or not retrieval.entities or retrieval.unmatched_mentions:
        return Gate1Result("HOLD", [R1], _message(R1))

    paths = blocking_paths(retrieval)
    if not paths:
        outcome = "RETRY" if retries < MAX_RETRIES else "HOLD"
        return Gate1Result(outcome, [R2], _message(R2))

    active = [p for p in paths if is_active(p.edge, as_of)]
    reasons: set[ReasonCode] = set()
    details: dict[ReasonCode, str] = {}

    if not active:
        reasons.add(R4)  # 기준일이 모든 지정 기간 밖
    else:
        # 조문 시행일 이전: 경로 위 법 조문이 기준일에 아직 시행되지 않았으면 그 경로는 쓸 수 없습니다.
        law_dates = {e.evidence_id: e.effective_date for e in [*retrieval.chunks, *retrieval.nodes]
                     if e.source == "law_article" and e.effective_date}
        in_force = [p for p in active if all(law_dates.get(n, as_of) <= as_of for n in p.node_ids)]
        if not in_force:
            reasons.add(R4)

        conditional = [p for p in active if p.condition_text]
        if conditional:
            reasons.add(R3)
            details[R3] = conditional[0].condition_text

        for p in active:
            if p.edge.legal_rule_id and p.edge.legal_rule_id != p.edge.rule_id:
                reasons.add(R6)
                details[R6] = f"데이터 {p.edge.rule_id} / 법 {p.edge.legal_rule_id}"
        rules: dict[str, set[str]] = {}
        for p in active:
            rules.setdefault(p.edge.ingredient_id, set()).add(p.edge.rule_id)
        for ingredient, ids in rules.items():
            if len(ids) > 1:
                reasons.add(R6)
                details[R6] = f"{ingredient}: {' / '.join(sorted(ids))}"

        # R7은 제품 등록일이 그 성분의 지정일보다 이른 경우입니다. 경계일이 아니라 데이터로 비교합니다.
        if any(p.product_registered_at and p.edge.valid_from and p.product_registered_at < p.edge.valid_from
               for p in active):
            reasons.add(R7)

    ordered = [code for code in PRIORITY if code in reasons]
    if not ordered:
        return Gate1Result("PASS")
    top = ordered[0]
    text = _message(top, condition=details.get(R3, ""), detail=details.get(R6, ""))
    return Gate1Result("HOLD", ordered, text)


def decide_hold(
    retrieval: RetrievalResult | None,
    as_of: date,
    retries: int = 0,
    rewrites: int = 0,
    report: ClaimReport | None = None,
) -> Verdict:
    """Gate 1을 먼저 적용하고, 통과하면 Gate 2(R5) 결과로 답변·재작성·보류를 정합니다.

    수정본에는 "목록에 없음 답변"이 따로 없어 NOT_LISTED는 내지 않습니다(R2는 재검색 뒤 보류) [열림].
    """
    gate1 = decide_gate1(retrieval, as_of, retries)
    checks = report.checks if report else []
    unsupported = report.unsupported_claims if report else []

    if gate1.outcome != "PASS":
        return Verdict(
            status=gate1.outcome, hold_reasons=gate1.reasons, unsupported_claims=unsupported,
            claim_checks=checks, message=gate1.message,
        )
    if report is None or not report.passed:
        status = "RETRY" if rewrites < MAX_REWRITES else "HOLD"
        return Verdict(
            status=status, hold_reasons=[R5], unsupported_claims=unsupported, claim_checks=checks,
            message=_message(R5) if status == "HOLD" else None,
        )
    return Verdict(status="BLOCKED", claim_checks=checks)
