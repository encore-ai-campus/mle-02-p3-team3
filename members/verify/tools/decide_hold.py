"""보류 R1–R7 결정. 기준은 기획서 수정본 4장 "보류 규칙"입니다.

수정본에는 추가 질문과 일부 답변이 없습니다. 규칙이 하나라도 걸리면 확정 답변 대신 재검색하거나 보류합니다.
- Gate 1(decide_gate1): R1·R2·R3·R4·R6·R7을 코드로 판정합니다. 초안이 없어도 계산됩니다(Writer 앞에서 호출 가능).
- Gate 2(check_claims 결과): R5를 판정합니다. 재작성은 1회, 재검색은 질문당 2회입니다.

R4는 "기준일에 지정 중이 아님"만으로 보류하지 않습니다. 수정본 10쪽의 시점별 정답률(지정·해제·제도 이전 문항에서
그 날짜의 판정을 맞히는 것)을 위해, 기준일 상태를 먼저 계산하고 초안이 그와 같으면 답변합니다.
R4 보류는 날짜로 판정할 수 없을 때만입니다: 지정일이 비어 있거나, 지정 기간 안이어도 경로 위 법 조문이 아직 시행 전일 때,
또는 제품에서 시작한 질문인데 제품 등록일이 없어 R7(지정 전 등록)을 확인할 수 없을 때.
기준일이 오늘보다 뒤인 R4는 오늘 날짜를 아는 members/verify/agent.py(gate1_node·gate2_node)가 더합니다.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from shared.answer import period_label
from shared.contracts.schemas import (
    Evidence,
    EvidencePath,
    ReasonCode,
    RetrievalResult,
    Verdict,
)

from .check_claims import ClaimReport
from .follow_up import follow_up_questions
from .timeline import blocking_paths, ingredient_statuses, is_active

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

# 성분은 반입차단 목록에 있는데 지정 경로를 받지 못한 R2입니다. 이때 위의 "목록에는 없지만"은 사실이 아닙니다.
R2_HISTORY_NOT_FOUND = "반입차단 성분의 지정 이력을 확인하지 못해 확정하지 않습니다. 반입할 수 있다는 뜻이 아닙니다."

# 제품에서 시작한 질문인데 제품 등록일이 없는 R4입니다. 등록일이 없으면 R7(지정 전 등록)을 확인할 수 없습니다.
# R4 기본 문장("질문하신 날짜에는…")은 조문 시행일 문제라 이 경우에 맞지 않습니다.
R4_PRODUCT_DATE_UNKNOWN = "제품 등록일을 확인하지 못해, 성분 지정 전에 등록된 제품인지 판단할 수 없어 확정하지 않습니다."

# 기준일이 오늘보다 뒤인 R4입니다. "그날에는 다른 기준이 적용됐습니다"는 아직 오지 않은 날짜에 맞지 않습니다.
R4_FUTURE_DATE = (
    "{as_of}은 아직 오지 않은 날짜라 확정하지 않습니다. 그때까지 지정이나 해제가 바뀔 수 있습니다. "
    "오늘({today}) 기준으로 다시 질문해 주세요."
)

# 기준일에 지정 중인 성분이 없고 초안이 그 사실을 맞게 쓴 경우의 답변 안내입니다.
NOT_BLOCKED_MESSAGES = {
    "REVOKED": "{as_of} 기준으로 반입차단 대상이 아닙니다(지정이 해제됨).",
    "NOT_YET_DESIGNATED": "{as_of} 기준으로 반입차단 대상이 아닙니다(아직 지정 전).",
}


@dataclass
class Gate1Result:
    outcome: Literal["PASS", "RETRY", "HOLD"]
    reasons: list[ReasonCode] = field(default_factory=list)
    message: str | None = None
    statuses: dict[str, str] = field(default_factory=dict)  # 성분별 기준일 상태


def _message(code: ReasonCode, **fields: str) -> str:
    return MESSAGES[code].format(**fields)


def _law_in_force(law: Evidence | None, as_of: date) -> bool:
    """조문 버전이 기준일에 시행 중인가: 시행일 <= 기준일 < 종료일(미포함). 날짜가 비어 있으면 그쪽은 제한하지 않습니다."""
    if law is None:
        return True
    if law.effective_date and law.effective_date > as_of:
        return False
    return not (law.effective_to and as_of >= law.effective_to)


def _ingredients_without_path(retrieval: RetrievalResult, paths: list[EvidencePath]) -> set[str]:
    """entities의 성분 중 BLOCKED_BY 경로가 하나도 오지 않은 것. 제품 ID는 성분이 아니므로 세지 않습니다."""
    ingredient_nodes = {e.evidence_id for e in retrieval.nodes if e.source == "block_ingredient"}
    ingredients = {i for i in retrieval.entities if i.startswith("ING-") or i in ingredient_nodes}
    return ingredients - {p.edge.ingredient_id for p in paths}


def _is_product_question(retrieval: RetrievalResult) -> bool:
    """제품에서 시작한 질문인가: entities에 제품 ID가 있거나 검색 결과에 제품 노드가 있습니다."""
    return (any(i.startswith("MFDS-PRD-") for i in retrieval.entities)
            or any(n.source == "block_product" for n in retrieval.nodes))


def _r2_only(missing: set[str], retries: int, statuses: dict[str, str] | None = None) -> Gate1Result:
    outcome = "RETRY" if retries < MAX_RETRIES else "HOLD"
    message = R2_HISTORY_NOT_FOUND if missing else _message(R2)
    return Gate1Result(outcome, [R2], message, statuses or {})


def decide_gate1(retrieval: RetrievalResult | None, as_of: date, retries: int = 0) -> Gate1Result:
    """검색 결과만으로 R1·R2·R3·R4·R6·R7을 판정합니다."""
    if retrieval is None or not retrieval.entities or retrieval.unmatched_mentions:
        return Gate1Result("HOLD", [R1], _message(R1))

    # R2는 성분마다 봅니다. 한 성분의 경로라도 왔다고 넘어가면, 경로가 빠진 차단 성분을 "대상 아님"으로 답하게 됩니다.
    paths = blocking_paths(retrieval)
    missing = _ingredients_without_path(retrieval, paths)
    if not paths:
        return _r2_only(missing, retries)

    if any(p.edge.valid_from is None for p in paths):
        # 지정일을 몰라 기준일 상태를 정할 수 없음
        return Gate1Result("HOLD", [R4, R2] if missing else [R4], _message(R4))

    statuses = ingredient_statuses(retrieval, as_of)
    active = [p for p in paths if is_active(p.edge, as_of)]
    reasons: set[ReasonCode] = {R2} if missing else set()
    details: dict[ReasonCode, str] = {}
    follow_up = ""
    product_date_unknown = False

    if active:
        # 조문 시행일 이전: 경로 위 법 조문이 기준일에 아직 시행되지 않았으면 그 경로는 쓸 수 없습니다.
        laws = {e.evidence_id: e for e in [*retrieval.chunks, *retrieval.nodes] if e.source == "law_article"}
        in_force = [p for p in active if all(_law_in_force(laws.get(n), as_of) for n in p.node_ids)]
        if not in_force:
            reasons.add(R4)

        conditional = [p for p in active if p.condition_text]
        if conditional:
            reasons.add(R3)
            conditions = list(dict.fromkeys(p.condition_text for p in conditional if p.condition_text))
            details[R3] = " / ".join(conditions)
            follow_up = follow_up_questions(conditions)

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
        # 재지정된 성분은 지정 사건이 여럿이라, 가장 이른 지정일과 비교합니다. 첫 지정 기간에 등록한 제품은
        # 제도 이전 등록이 아닙니다.
        first_designated: dict[str, date] = {}
        for p in paths:
            first = first_designated.get(p.edge.ingredient_id)
            if first is None or p.edge.valid_from < first:
                first_designated[p.edge.ingredient_id] = p.edge.valid_from
        if any(p.product_registered_at and p.product_registered_at < first_designated[p.edge.ingredient_id]
               for p in active):
            reasons.add(R7)
        # 제품 시작 질문인데 등록일이 없으면 위 비교를 할 수 없어, 조용히 통과시키지 않고 R4로 보류합니다.
        # 성분에서 시작한 질문은 등록일이 원래 없으므로 제외합니다.
        if _is_product_question(retrieval) and any(p.product_registered_at is None for p in active):
            reasons.add(R4)
            product_date_unknown = bool(in_force)  # 조문 시행 전 R4가 함께면 그쪽 문장을 씁니다

    ordered = [code for code in PRIORITY if code in reasons]
    if not ordered:
        return Gate1Result("PASS", statuses=statuses)
    if ordered == [R2]:
        return _r2_only(missing, retries, statuses)  # 다른 사유가 없으면 재검색으로 경로를 찾아볼 수 있음
    top = ordered[0]
    text = _message(top, condition=details.get(R3, ""), detail=details.get(R6, ""))
    if top == R4 and product_date_unknown:
        text = R4_PRODUCT_DATE_UNKNOWN
    if top == R3:
        text = f"{text} {follow_up}"  # 조건에 해당하는지는 질문만으로 알 수 없어 되묻습니다.
    return Gate1Result("HOLD", ordered, text, statuses)


def decide_hold(
    retrieval: RetrievalResult | None,
    as_of: date,
    retries: int = 0,
    rewrites: int = 0,
    report: ClaimReport | None = None,
    since: date | None = None,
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
    if "DESIGNATED" not in gate1.statuses.values():
        # 기준일에 지정 중인 성분이 없고 초안도 그렇게 썼으므로 보류가 아니라 답변입니다.
        # status 값이 부족해 NOT_LISTED를 씁니다(의미는 "기준일 현재 차단 대상 아님"). 값 이름은 팀에서 정합니다 [열림].
        status_text = NOT_BLOCKED_MESSAGES[min(gate1.statuses.values())].format(as_of=period_label(as_of, since))
        return Verdict(status="NOT_LISTED", claim_checks=checks, message=status_text)
    return Verdict(status="BLOCKED", claim_checks=checks)


def decide_gate1_verdict(retrieval: RetrievalResult | None, as_of: date, retries: int = 0) -> Verdict | None:
    """초안 전 판정: Gate 1이 통과하면 None(Writer로 진행), 아니면 재검색·보류 Verdict를 돌려줍니다."""
    gate1 = decide_gate1(retrieval, as_of, retries)
    if gate1.outcome == "PASS":
        return None
    return Verdict(status=gate1.outcome, hold_reasons=gate1.reasons, message=gate1.message)
