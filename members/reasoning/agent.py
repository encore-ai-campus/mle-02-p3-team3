"""검색 결과를 근거가 연결된 답변 초안으로 바꿉니다."""

from datetime import date

from members.reasoning.tools.assemble_path import assemble_path
from members.reasoning.tools.generate_answer import generate_answer
from shared.contracts.schemas import Draft, RetrievalResult
from shared.contracts.state import GraphState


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
