"""검증 에이전트: question, as_of, retrieval, draft, retries, rewrites를 읽고 verdict를 씁니다.

초안 전에는 gate1_node, 초안 뒤에는 gate2_node를 부르고, verify_node는 draft 유무로 둘 중 하나를 고릅니다.

단독 실행: python -m members.verify.agent [state.json]
경로를 주지 않으면 shared/data/fixtures/state_after_reasoning.json을 읽습니다.
"""

import json
import sys
from datetime import date
from pathlib import Path

from pydantic import TypeAdapter

from shared.contracts.schemas import Draft, ReasonCode, RetrievalResult, Verdict
from shared.contracts.state import GraphState

from .tools.check_claims import check_claims
from .tools.check_law import (
    approved_names,
    check_law,
    decide_law,
    decide_law_gate1,
    is_law_path,
)
from .tools.decide_hold import (
    R4_FUTURE_DATE,
    decide_gate1_verdict,
    decide_hold,
)
from .tools.freshness import stale_warnings

DEFAULT_FIXTURE = (
    Path(__file__).resolve().parents[2] / "shared" / "data" / "fixtures" / "state_after_reasoning.json"
)


def _read(state) -> tuple[RetrievalResult | None, Draft | None, date]:
    retrieval = state.get("retrieval")
    draft = state.get("draft")
    if isinstance(retrieval, dict):
        retrieval = RetrievalResult.model_validate(retrieval)
    if isinstance(draft, dict):
        draft = Draft.model_validate(draft)
    as_of = state.get("as_of") or (draft.as_of_used if draft else None) or date.today()
    return retrieval, draft, as_of


def _with_warnings(verdict: Verdict | None, retrieval, draft, today: date | None) -> Verdict | None:
    if verdict is None:
        return None
    warnings = stale_warnings(retrieval, draft, today or date.today())
    return verdict.model_copy(update={"warnings": [*verdict.warnings, *warnings]}) if warnings else verdict


def _hold_future(verdict: Verdict | None, as_of: date, today: date | None) -> Verdict | None:
    """기준일이 오늘보다 뒤면 확정하지 않고 R4로 보류합니다. 이미 다른 사유로 보류한 것은 그대로 둡니다.

    지금 데이터로는 그날까지 지정·해제나 조문이 바뀔지 알 수 없습니다. 재검색해도 달라지지 않아 RETRY도 보류로 바꿉니다.
    """
    now = today or date.today()
    if as_of <= now or (verdict is not None and verdict.status == "HOLD"):
        return verdict
    message = R4_FUTURE_DATE.format(as_of=as_of.isoformat(), today=now.isoformat())
    return Verdict(
        status="HOLD", hold_reasons=[ReasonCode.R4], message=message,
        unsupported_claims=verdict.unsupported_claims if verdict else [],
        claim_checks=verdict.claim_checks if verdict else [],
    )


def gate1_node(state, today: date | None = None) -> dict:
    """초안 전 판정(수정본 흐름: Verifier → Writer). 통과하면 verdict는 None이라 Writer로 진행합니다."""
    retrieval, draft, as_of = _read(state)
    if is_law_path(state):  # 법·제도 일반 질문: 성분 단위 Gate 1 대신 조문 청크 근거를 봅니다(명세 3절)
        verdict = decide_law_gate1(retrieval, as_of, retries=state.get("retries", 0))
        return {"verdict": _with_warnings(_hold_future(verdict, as_of, today), retrieval, draft, today)}
    verdict = decide_gate1_verdict(retrieval, as_of, retries=state.get("retries", 0))
    return {"verdict": _with_warnings(_hold_future(verdict, as_of, today), retrieval, draft, today)}


def gate2_node(state, today: date | None = None) -> dict:
    """초안 뒤 판정: Gate 1을 다시 적용하고 주장↔근거 대조(R5)로 답변·재작성·보류를 정합니다."""
    retrieval, draft, as_of = _read(state)
    if is_law_path(state):
        question = state.get("question") or ""
        report = check_law(draft, retrieval, as_of, names=approved_names(), question=question) if draft and retrieval else None
        verdict = decide_law(
            retrieval, as_of, retries=state.get("retries", 0), rewrites=state.get("rewrites", 0), report=report,
        )
        return {"verdict": _with_warnings(_hold_future(verdict, as_of, today), retrieval, draft, today)}
    since = state.get("as_of_start")
    report = check_claims(draft, retrieval, as_of, since) if draft is not None and retrieval is not None else None
    verdict = decide_hold(
        retrieval, as_of, retries=state.get("retries", 0), rewrites=state.get("rewrites", 0), report=report,
        since=since,
    )
    return {"verdict": _with_warnings(_hold_future(verdict, as_of, today), retrieval, draft, today)}


def verify_node(state, today: date | None = None) -> dict:
    """초안이 없으면 gate1_node, 있으면 gate2_node를 실행하고 verdict 칸만 돌려줍니다."""
    if state.get("draft") is None:
        return gate1_node(state, today)
    return gate2_node(state, today)


def load_state(path: Path) -> GraphState:
    """JSON 파일을 공통 State로 읽습니다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return TypeAdapter(GraphState).validate_python(data)


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    state = load_state(Path(args[0]) if args else DEFAULT_FIXTURE)
    verdict = verify_node(state)["verdict"]
    sys.stdout.reconfigure(encoding="utf-8")
    if verdict is None:
        print("verdict=None: 초안 전 Gate 1을 통과했습니다. Writer(추론 에이전트)로 넘어갑니다.")
        return
    print(verdict.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
