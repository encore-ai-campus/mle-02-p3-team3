"""검증 에이전트: question, retrieval, draft를 읽고 verdict를 씁니다.

단독 실행: python -m members.verify.agent [state.json]
경로를 주지 않으면 shared/data/fixtures/state_after_reasoning.json을 읽습니다.
"""

import json
import sys
from pathlib import Path

from pydantic import TypeAdapter

from shared.contracts.schemas import Draft, RetrievalResult
from shared.contracts.state import GraphState

from .tools.check_claims import check_claims
from .tools.decide_hold import decide_hold

DEFAULT_FIXTURE = (
    Path(__file__).resolve().parents[2] / "shared" / "data" / "fixtures" / "state_after_reasoning.json"
)


def verify_node(state) -> dict:
    """초안의 주장을 검색 근거와 대조하고 verdict 칸만 돌려줍니다."""
    retrieval = state.get("retrieval")
    draft = state.get("draft")
    if isinstance(retrieval, dict):
        retrieval = RetrievalResult.model_validate(retrieval)
    if isinstance(draft, dict):
        draft = Draft.model_validate(draft)

    report = check_claims(draft, retrieval) if draft is not None and retrieval is not None else None
    # retries는 계약상 Supervisor 칸이지만, 재검색 한도를 넘었는지 알기 위해 읽기만 합니다.
    verdict = decide_hold(retrieval, report, retries=state.get("retries", 0))
    return {"verdict": verdict}


def load_state(path: Path) -> GraphState:
    """JSON 파일을 공통 State로 읽습니다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return TypeAdapter(GraphState).validate_python(data)


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    state = load_state(Path(args[0]) if args else DEFAULT_FIXTURE)
    verdict = verify_node(state)["verdict"]
    sys.stdout.reconfigure(encoding="utf-8")
    print(verdict.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
