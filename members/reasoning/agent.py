"""검색 결과를 근거가 연결된 답변 초안으로 바꿉니다."""

from collections.abc import Callable
from datetime import date

from members.reasoning.tools.assemble_path import assemble_path
from members.reasoning.tools.compare_today import days_to_compare, today_notes
from members.reasoning.tools.generate_answer import generate_answer
from members.reasoning.tools.interpret_question import (
    InterpretedQuestion,
    interpret_question,
    llm_parse,
)
from shared.contracts.schemas import (
    Draft,
    Interpretation,
    ReasonCode,
    RetrievalResult,
    Verdict,
)
from shared.contracts.state import GraphState

INTERPRET_FAILED_MESSAGE = "질문을 해석하지 못해 확정하지 않습니다. 잠시 후 다시 시도해 주세요."
UNKNOWN_DATE_MESSAGE = "질문에서 날짜를 하나로 정할 수 없습니다. 연·월·일로 알려 주세요."


def reasoning_node(state: GraphState) -> dict:
    """State의 draft만 쓰며, 검증할 수 없는 입력은 빈 초안으로 전달합니다."""
    raw_as_of = state.get("as_of")
    as_of = date.fromisoformat(raw_as_of) if isinstance(raw_as_of, str) else raw_as_of or date.today()
    raw_retrieval = state.get("retrieval")
    if raw_retrieval is None:
        return {"draft": Draft(answer="", claims=[], evidence_path=[], as_of_used=as_of)}

    retrieval = RetrievalResult.model_validate(raw_retrieval)
    try:
        paths = assemble_path(retrieval, as_of)
    except ValueError:
        return {"draft": Draft(answer="", claims=[], evidence_path=[], as_of_used=as_of)}
    return {"draft": generate_answer(retrieval, paths, as_of, state.get("as_of_start"))}


def interpret_node(state: GraphState, parse: Callable | None = None, today: date | None = None) -> dict:
    """질문 해석: LLM이 뽑은 이름과 시점을 State에 싣고 기준일은 코드가 계산합니다. interpretation, as_of, as_of_start만 씁니다.

    해석에 실패하거나 날짜를 하나로 정할 수 없으면 확정하지 않고 보류(verdict)합니다. 화면에서 입력한 as_of가 있으면 그것이 우선입니다.
    """
    result: InterpretedQuestion = interpret_question(state.get("question") or "", parse or llm_parse, state.get("as_of"), today)
    update: dict = {
        "interpretation": Interpretation(
            included=list(result.included),
            unclear=list(result.unclear),
            excluded=list(result.excluded),
            products=list(result.products),
            failed=result.failed,
            question_type=result.question_type,
        ),
        "as_of": result.as_of,
        "as_of_start": result.as_of_start,
        "verdict": None,
    }
    if result.failed:
        update["verdict"] = Verdict(status="HOLD", hold_reasons=[ReasonCode.R1], message=INTERPRET_FAILED_MESSAGE)
    elif result.as_of is None:
        update["verdict"] = Verdict(status="HOLD", hold_reasons=[ReasonCode.R4], message=UNKNOWN_DATE_MESSAGE)
    return update


def today_note_node(state: GraphState, today: date | None = None) -> dict:
    """기준일이나 질문 속 날짜의 결과가 오늘과 다르면 두 결과를 함께 알립니다. 판정(status)은 바꾸지 않고 warnings에만 싣습니다."""
    verdict, raw = state.get("verdict"), state.get("retrieval")
    if verdict is None or raw is None or verdict.status == "REFUSED":
        return {}
    now = today or date.today()
    days = days_to_compare(state.get("question") or "", state.get("as_of"), state.get("as_of_start"), now)
    notes = [n for n in today_notes(RetrievalResult.model_validate(raw), days, now) if n not in verdict.warnings]
    if not notes:
        return {}
    return {"verdict": verdict.model_copy(update={"warnings": [*verdict.warnings, *notes]})}
