"""보류 R1–R7 결정.

- decide_gate1: 판정 규칙 v0 문서 2장(본안 부록 C)의 성분별 판정과 결합 규칙입니다.
  입력은 검증 폴더의 임시 모델(schemas_v0)이며, 공통 계약에 필드가 합의되면 그쪽으로 옮깁니다.
- decide_hold: 현재 공통 계약 필드만으로 판정하는 경로입니다(R1·R2·R5·R6).
"""

from datetime import date

from shared.contracts.schemas import ReasonCode, RetrievalResult, Verdict

from ..schemas_v0 import Designation, Gate1Result, IngredientJudgement, IngredientRecord
from .check_claims import ClaimReport

R1, R2, R3, R4, R5, R6, R7 = (ReasonCode(f"R{i}") for i in range(1, 8))

# 본안 부록 C: 재검색·재작성은 각각 1회. 업무분장 문서는 "2회를 넘으면 HOLD" [열림].
MAX_RETRIES = 1

# 대표 코드 순서. 본안에 정의가 없어 v0 문서의 제안을 따릅니다 [v0 제안].
HARD_HOLD_ORDER = (R6, R1, R2)
ASK_ORDER = (R1, R3)
PARTIAL_ORDER = (R6, R1, R3)


def status_at(history: list[Designation], as_of: date) -> tuple[str, Designation | None]:
    """기준일의 성분 상태와 그 상태를 만든 지정 사건을 돌려줍니다.

    지정일 당일부터 지정, 해제일 당일부터 해제입니다: designated_at ≤ as_of < revoked_at.
    """
    if not history:
        return "NO_RECORD", None
    active = [
        d for d in history if d.designated_at <= as_of and (d.revoked_at is None or as_of < d.revoked_at)
    ]
    if active:
        return "DESIGNATED", max(active, key=lambda d: d.designated_at)
    past = [d for d in history if d.designated_at <= as_of]
    if past:
        return "REVOKED", max(past, key=lambda d: d.revoked_at or d.designated_at)
    return "NOT_YET_DESIGNATED", min(history, key=lambda d: d.designated_at)


def judge_ingredient(ing: IngredientRecord, as_of: date) -> IngredientJudgement:
    """성분 하나에 상태와 사유 코드를 붙입니다. R6은 R3보다 앞에 둡니다."""
    base = {"surface": ing.surface, "ingredient_id": ing.ingredient_id}
    if ing.link == "unresolved":
        mode = "ASK" if ing.candidates and ing.askable else "HOLD"
        return IngredientJudgement(**base, reason_codes=[R1], r1_mode=mode)
    if ing.link == "out_of_list" or not ing.history:
        return IngredientJudgement(**base, status="NO_RECORD", reason_codes=[R2])

    status, event = status_at(ing.history, as_of)
    codes = [R4] if status in ("NOT_YET_DESIGNATED", "REVOKED") else []
    if ing.conflict_evidence_ids:
        codes.append(R6)
    condition = ing.condition_status if ing.condition_text else "NA"
    if ing.condition_text and condition == "UNKNOWN" and status == "DESIGNATED":
        codes.append(R3)

    return IngredientJudgement(
        **base,
        status=status,
        designated_at=event.designated_at,
        revoked_at=event.revoked_at,
        rule_item=event.rule_item,
        rule_version=event.rule_version,
        notice_no=event.notice_no,
        condition_text=ing.condition_text,
        condition_status=condition,
        reason_codes=codes,
        evidence_ids=[*event.evidence_ids, *ing.conflict_evidence_ids],
    )


def _first(codes: set[ReasonCode], order: tuple[ReasonCode, ...]) -> ReasonCode | None:
    return next((code for code in order if code in codes), None)


def decide_gate1(
    ingredients: list[IngredientRecord],
    as_of: date,
    regime_start: date,
    product_listed_at: date | None = None,
    retries: int = 0,
    max_retries: int = MAX_RETRIES,
) -> Gate1Result:
    """성분별 판정을 결합 규칙 1→4 순서로 합칩니다.

    regime_start(R7 제도 이전 경계일)는 팀 확정 전이라 기본값을 두지 않습니다.
    """
    per = [judge_ingredient(ing, as_of) for ing in ingredients]
    all_codes = {code for j in per for code in j.reason_codes}

    def result(verdict_status, response_type, decision, primary, codes=all_codes):
        return Gate1Result(
            verdict_status=verdict_status,
            response_type=response_type,
            decision_status=decision,
            primary_reason=primary,
            reason_codes=sorted(codes),
            ingredients=per,
        )

    if not per:
        return result("HOLD", "HOLD", "UNDETERMINED", R1, {R1})

    # 1. 지정 중이고 조건이 없거나 충족된 성분이 있으면 차단. 나머지의 R1·R3·R6과 R7은 일부 답변.
    blocked = [
        j
        for j in per
        if j.status == "DESIGNATED" and R6 not in j.reason_codes and j.condition_status in ("NA", "MET")
    ]
    if blocked:
        others = {
            code for j in per if j not in blocked for code in j.reason_codes if code in PARTIAL_ORDER
        }
        r7 = product_listed_at is not None and product_listed_at < regime_start
        primary = R7 if r7 else _first(others, PARTIAL_ORDER)
        codes = all_codes | ({R7} if r7 else set())
        response = "PARTIAL" if r7 or others else "ANSWER"
        return result("BLOCKED", response, "BLOCKED", primary, codes)

    # 2. R1 보류형·R2·R6이 있으면 보류. R2만 있으면 재검색을 먼저 합니다.
    hard = {
        code
        for j in per
        for code in j.reason_codes
        if code in (R2, R6) or (code == R1 and j.r1_mode == "HOLD")
    }
    if hard:
        if hard == {R2} and retries < max_retries:
            return result("RETRY", None, "UNDETERMINED", R2)
        return result("HOLD", "HOLD", "UNDETERMINED", _first(hard, HARD_HOLD_ORDER))

    # 3. R3이나 질문형 R1이 있으면 추가 질문.
    ask = {code for j in per for code in j.reason_codes if code in (R1, R3)}
    if ask:
        return result("HOLD", "ASK", "UNDETERMINED", _first(ask, ASK_ORDER))

    # 4. 모두 지정 전·해제됨·조건 불충족이면 그 시점 기준 답변.
    return result("NOT_LISTED", "ANSWER", "NOT_BLOCKED_AT_DATE", R4 if R4 in all_codes else None)


def _retry_or_hold(reasons: list[ReasonCode], retries: int, unsupported: list[str]) -> Verdict:
    status = "RETRY" if retries < MAX_RETRIES else "HOLD"
    return Verdict(status=status, hold_reasons=reasons, unsupported_claims=unsupported)


def decide_hold(
    retrieval: RetrievalResult | None,
    report: ClaimReport | None,
    retries: int = 0,
) -> Verdict:
    """현재 공통 계약 필드만으로 사유를 우선순위대로 검사합니다.

    1. R1 성분 미확인: 매칭된 엔티티가 없으면 바로 보류합니다.
    2. R2 근거 없음: 엔티티는 있으나 근거 청크가 없으면 재검색, 횟수를 넘기면 보류합니다.
    3. 초안이 없으면 검증할 대상이 없으므로 R5로 보류합니다.
    4. R6 출처 충돌: 재검색으로 풀리지 않으므로 바로 보류합니다.
    5. R5 인용 불일치: 검색에 없는 ID, 남은 빈칸, 근거 없는 주장, 주장 0개는 재검색 후 보류합니다.
    6. 모두 통과하면 근거 경로가 있으면 BLOCKED, 없으면 NOT_LISTED로 둡니다(임시 규칙).
    """
    if retrieval is None or not retrieval.entities:
        return Verdict(status="HOLD", hold_reasons=[R1])

    if not retrieval.chunks:
        return _retry_or_hold([R2], retries, [])

    if report is None:
        return Verdict(status="HOLD", hold_reasons=[R5])

    unsupported = report.unsupported_claims
    if report.conflicts:
        return Verdict(status="HOLD", hold_reasons=[R6], unsupported_claims=unsupported)

    if report.unknown_citations or report.unfilled_slots or unsupported or not report.claims:
        return _retry_or_hold([R5], retries, unsupported)

    return Verdict(status="BLOCKED" if retrieval.paths else "NOT_LISTED")
