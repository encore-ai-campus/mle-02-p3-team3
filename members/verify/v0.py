"""검증 판정 규칙 v0: Gate 1(decide_gate1) → Gate 2(check_structured_claims)를 잇습니다.

입력은 판정 규칙 v0 문서 5장의 State 모양입니다. 공통 계약에 필드가 합의되면 verify_node로 옮깁니다.
단독 실행: python -m members.verify.v0 <state.json> --regime-start 2023-06-11
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from shared.contracts.schemas import Draft, ReasonCode, RetrievalResult, Verdict

from .schemas_v0 import Claim, Gate1Result, IngredientJudgement, IngredientRecord
from .tools.check_claims import Gate2Report, check_structured_claims
from .tools.decide_hold import MAX_RETRIES, decide_gate1


class RetrievalV0(RetrievalResult):
    """기존 RetrievalResult 필드 + v0 문서 4장의 추가 제안 필드입니다."""

    ingredients: list[IngredientRecord] = Field(default_factory=list)
    product_listed_at: date | None = None
    disposition_evidence_status: Literal["UNKNOWN", "CANDIDATE", "VERIFIED", "CONFLICT"] = "UNKNOWN"
    data_as_of: date | None = None


class DraftV0(Draft):
    """claims를 문자열 대신 구조화된 Claim으로 받습니다."""

    claims: list[Claim]


class StateV0(BaseModel):
    question: str
    as_of: date | None = None
    retrieval: RetrievalV0 | None = None
    draft: DraftV0 | None = None
    retries: int = 0


class VerdictV0(Verdict):
    """기존 Verdict 3개 필드 + v0 문서 4장의 추가 제안 필드입니다."""

    response_type: Literal["ANSWER", "PARTIAL", "ASK", "HOLD", "REFUSE"] | None = None
    decision_status: Literal["BLOCKED", "NOT_BLOCKED_AT_DATE", "UNDETERMINED"] | None = None
    primary_reason: ReasonCode | None = None
    ingredients: list[IngredientJudgement] = Field(default_factory=list)
    query_as_of: date | None = None
    data_as_of: date | None = None


def _from_gate1(gate1: Gate1Result, **extra) -> VerdictV0:
    hold = gate1.verdict_status in ("HOLD", "RETRY")
    return VerdictV0(
        status=gate1.verdict_status,
        hold_reasons=gate1.reason_codes if hold else [],
        response_type=gate1.response_type,
        decision_status=gate1.decision_status,
        primary_reason=gate1.primary_reason,
        ingredients=gate1.ingredients,
        **extra,
    )


def verify_v0(state: StateV0, regime_start: date, today: date | None = None) -> tuple[VerdictV0, Gate2Report | None]:
    """Gate 1이 답할 수 있는 상태일 때만 Gate 2로 초안을 대조합니다.

    Gate 2가 실패하면 R5로 재작성(지금은 RETRY)을 요청하고, 한도를 넘으면 보류합니다.
    R5의 되돌림 대상(검색인지 추론인지)은 팀 결정 전입니다 [열림].
    """
    as_of = state.as_of or today or date.today()
    retrieval = state.retrieval or RetrievalV0(entities=[], match_tier=None, chunks=[], paths=[])
    extra = {"query_as_of": as_of, "data_as_of": retrieval.data_as_of}

    gate1 = decide_gate1(
        retrieval.ingredients,
        as_of,
        regime_start=regime_start,
        product_listed_at=retrieval.product_listed_at,
        retries=state.retries,
    )
    verdict = _from_gate1(gate1, **extra)
    if gate1.response_type not in ("ANSWER", "PARTIAL") or state.draft is None:
        return verdict, None

    report = check_structured_claims(
        state.draft.answer,
        state.draft.claims,
        gate1,
        retrieved_ids={chunk.evidence_id for chunk in retrieval.chunks},
        query_as_of=as_of,
        data_as_of=retrieval.data_as_of,
        disposition_status=retrieval.disposition_evidence_status,
    )
    if report.passed:
        return verdict, report

    status = "RETRY" if state.retries < MAX_RETRIES else "HOLD"
    failed = verdict.model_copy(
        update={
            "status": status,
            "hold_reasons": [ReasonCode.R5],
            "unsupported_claims": report.unsupported_claims,
            "response_type": None if status == "RETRY" else "HOLD",
            "decision_status": "UNDETERMINED",
            "primary_reason": ReasonCode.R5,
        }
    )
    return failed, report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("--regime-start", type=date.fromisoformat, required=True, help="R7 제도 이전 경계일")
    args = parser.parse_args(argv)

    state = StateV0.model_validate(json.loads(args.state.read_text(encoding="utf-8")))
    verdict, report = verify_v0(state, regime_start=args.regime_start)
    sys.stdout.reconfigure(encoding="utf-8")
    print(verdict.model_dump_json(indent=2))
    if report and not report.passed:
        print(json.dumps({"r5": report.r5, "unsupported": report.unsupported}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
