import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from shared.contracts.schemas import REASON_DEFINITIONS, ReasonCode, Verdict
from shared.contracts.state import GraphState

FIXTURES = Path(__file__).resolve().parents[2] / "data" / "fixtures"


@pytest.mark.parametrize(
    ("filename", "has_draft"),
    [("state_after_search.json", False), ("state_after_reasoning.json", True)],
)
def test_stage_fixture_matches_graph_state(filename, has_draft):
    """단계별 JSON을 공통 상태로 읽고 검색 결과와 초안의 일관성을 확인합니다."""
    fixture = json.loads((FIXTURES / filename).read_text(encoding="utf-8"))
    state = TypeAdapter(GraphState).validate_python(fixture)

    assert state["as_of"] == date(2026, 12, 14)
    assert state["retrieval"] is not None
    assert state["retrieval"].chunks[0].source == "notice"
    assert (state["draft"] is not None) is has_draft
    assert state["verdict"] is None
    if state["draft"] is not None:
        assert state["draft"].evidence_path == state["retrieval"].chunks


def test_verdict_accepts_documented_reasons_only():
    """정의된 일곱 사유가 검증 결과에 들어가고 미등록 코드는 거부되는지 확인합니다."""
    assert set(REASON_DEFINITIONS) == set(ReasonCode)
    verdict = Verdict(status="HOLD", hold_reasons=list(ReasonCode))
    assert verdict.model_dump(mode="json")["hold_reasons"] == [f"R{i}" for i in range(1, 8)]

    with pytest.raises(ValidationError):
        Verdict(status="HOLD", hold_reasons=["R8"])
