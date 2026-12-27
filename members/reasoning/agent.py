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
from members.reasoning.tools.transition_note import transition_notes
from members.verify.tools.check_claims import TEMPLATE_CHECKS
from shared.contracts.schemas import (
    Claim,
    Draft,
    Interpretation,
    ReasonCode,
    RetrievalResult,
    Verdict,
)
from shared.contracts.state import GraphState

INTERPRET_FAILED_MESSAGE = "질문을 해석하지 못해 확정하지 않습니다. 잠시 후 다시 시도해 주세요."
UNKNOWN_DATE_MESSAGE = "질문에서 날짜를 하나로 정할 수 없습니다. 연·월·일로 알려 주세요."


def _writes_article(state: GraphState) -> bool:
    """근거(basis) 질문이고 검증(Gate 2)이 article 문장 틀을 대조할 수 있으면, 답변에 상위 법 조문 문장을 더합니다.

    검증이 대조하지 못하는 종류의 주장은 모두 반려되므로, 대조 틀이 생기기 전에는 쓰지 않습니다(근거 답변이 전부 보류되는 것을 막습니다).
    """
    raw = state.get("interpretation")
    if raw is None or "article" not in TEMPLATE_CHECKS:
        return False
    return Interpretation.model_validate(raw).question_type == "basis"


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
    return {"draft": generate_answer(
        retrieval, paths, as_of, state.get("as_of_start"), include_article=_writes_article(state)
    )}


LawWriter = Callable[[GraphState, RetrievalResult, date], list[Claim]]


def law_writer_node(state: GraphState, write: LawWriter | None = None) -> dict:
    """법·제도 일반 질문(law)의 초안을 씁니다. 설명 문장은 `write`(LLM Writer)가 만들고, 답변 문장은 코드가 조립합니다.

    `write`가 없으면 쓸 설명이 없는 빈 초안을 냅니다. law 관문(Gate 2)은 이를 "근거 없음" 보류(R2)로 닫으므로
    LLM Writer가 붙기 전에도 law 질문이 인용 없는 답으로 나가지 않습니다. 답변 조립은 관문이 L8로 대조하는
    `compose_law_answer`와 같은 함수를 씁니다. 인용 구절(`quote`)은 Writer가 구간만 고르고 코드가 원문에서 자릅니다.
    질문이 조문에 없는 호를 지목하면 `write`를 부르지 않고 코드가 없다고 답합니다.
    """
    raw_as_of = state.get("as_of")
    as_of = date.fromisoformat(raw_as_of) if isinstance(raw_as_of, str) else raw_as_of or date.today()
    # 설명이 없는 초안: 답변은 고지문만 있고 claims가 비어 있다. 관문이 "Writer가 쓸 설명이 없다"로 읽어 바로 보류(R2)한다.
    from shared.answer import compose_law_answer

    empty = {"draft": Draft(answer=compose_law_answer([], {}), claims=[], evidence_path=[], as_of_used=as_of)}
    raw_retrieval = state.get("retrieval")
    if raw_retrieval is None:
        return empty
    from members.verify.tools.check_law import law_chunks

    from .tools.write_law import missing_item_claims

    retrieval = RetrievalResult.model_validate(raw_retrieval)
    chunks = {e.evidence_id: e for e in law_chunks(retrieval)}
    claims = missing_item_claims(state.get("question") or "", list(chunks.values()))
    if not claims and write is not None:
        claims = write(state, retrieval, as_of)
    if not claims:
        return empty
    cited = list(dict.fromkeys(i for c in claims for i in c.evidence_ids if i in chunks))
    return {
        "draft": Draft(
            answer=compose_law_answer(claims, chunks),
            claims=claims,
            evidence_path=[chunks[i] for i in cited],
            as_of_used=as_of,
        )
    }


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
    """기준일이나 질문 속 날짜의 결과가 오늘과 다르면 두 결과를 함께 알립니다. 제도 시행 전 날짜면 그 사실도 알립니다.

    판정(status)은 바꾸지 않고 warnings에만 싣습니다. 시행 전 안내는 검색 결과가 없어도 붙입니다(날짜만으로 정해집니다).
    """
    verdict, raw = state.get("verdict"), state.get("retrieval")
    if verdict is None or verdict.status == "REFUSED":
        return {}
    now = today or date.today()
    days = days_to_compare(state.get("question") or "", state.get("as_of"), state.get("as_of_start"), now)
    found = today_notes(RetrievalResult.model_validate(raw), days, now) if raw is not None else []
    basis = [d for d in (state.get("as_of_start"), state.get("as_of")) if d is not None]  # 판정에 쓴 날만. 질문 속 다른 날짜는 제외
    notes = [n for n in [*found, *transition_notes(basis)] if n not in verdict.warnings]
    if not notes:
        return {}
    return {"verdict": verdict.model_copy(update={"warnings": [*verdict.warnings, *notes]})}
