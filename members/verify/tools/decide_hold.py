"""보류 R1–R7 결정: 검색 결과와 check_claims 결과로 Verdict를 정합니다.

현재 계약 필드로 판정할 수 있는 사유는 R1·R2·R5·R6입니다.
R3(조건 충족 여부), R4(지정·해제 기간), R7(등록일)은 Evidence에 해당 값이 없어 아직 판정하지 않습니다.
"""

from shared.contracts.schemas import ReasonCode, RetrievalResult, Verdict

from .check_claims import ClaimReport

# 업무분장 문서의 Supervisor 규칙(재검색 2회를 넘으면 HOLD)에 맞춘 값입니다.
# 본안 부록 C는 R2·R5를 "1회"로 적고 있어 팀 확정이 필요합니다.
MAX_RETRIES = 2


def _retry_or_hold(reasons: list[ReasonCode], retries: int, unsupported: list[str]) -> Verdict:
    status = "RETRY" if retries < MAX_RETRIES else "HOLD"
    return Verdict(status=status, hold_reasons=reasons, unsupported_claims=unsupported)


def decide_hold(
    retrieval: RetrievalResult | None,
    report: ClaimReport | None,
    retries: int = 0,
) -> Verdict:
    """사유를 우선순위대로 검사해 첫 판정을 돌려줍니다.

    1. R1 성분 미확인: 매칭된 엔티티가 없으면 바로 보류합니다.
    2. R2 근거 없음: 엔티티는 있으나 근거 청크가 없으면 재검색, 횟수를 넘기면 보류합니다.
    3. 초안이 없으면 검증할 대상이 없으므로 R5로 보류합니다.
    4. R6 출처 충돌: 재검색으로 풀리지 않으므로 바로 보류합니다.
    5. R5 인용 불일치: 검색에 없는 ID, 남은 빈칸, 근거 없는 주장, 주장 0개는 재검색 후 보류합니다.
    6. 모두 통과하면 근거 경로가 있으면 BLOCKED, 없으면 NOT_LISTED로 둡니다(임시 규칙).
    """
    if retrieval is None or not retrieval.entities:
        return Verdict(status="HOLD", hold_reasons=[ReasonCode.R1])

    if not retrieval.chunks:
        return _retry_or_hold([ReasonCode.R2], retries, [])

    if report is None:
        return Verdict(status="HOLD", hold_reasons=[ReasonCode.R5])

    unsupported = report.unsupported_claims
    if report.conflicts:
        return Verdict(status="HOLD", hold_reasons=[ReasonCode.R6], unsupported_claims=unsupported)

    if report.unknown_citations or report.unfilled_slots or unsupported or not report.claims:
        return _retry_or_hold([ReasonCode.R5], retries, unsupported)

    return Verdict(status="BLOCKED" if retrieval.paths else "NOT_LISTED")
