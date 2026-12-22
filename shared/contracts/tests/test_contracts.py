"""공유 계약"""
import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from shared.contracts.schemas import (
    REASON_DEFINITIONS,
    Claim,
    Decision,
    Evidence,
    PartResult,
    PathEdge,
    ReasonCode,
    Verdict,
)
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
    assert state["verdict"] is None
    assert (state["retries"], state["rewrites"]) == (0, 0)
    assert any(chunk.source == "notice" for chunk in state["retrieval"].chunks)
    assert (state["draft"] is not None) is has_draft
    if state["draft"] is not None:
        retrievable = state["retrieval"].evidence_ids()
        for claim in state["draft"].claims:
            assert f"[{claim.claim_id}]" in state["draft"].answer
            assert set(claim.evidence_ids) <= retrievable
        assert {e.evidence_id for e in state["draft"].evidence_path} <= retrievable


def test_verdict_accepts_documented_reasons_only():
    """정의된 일곱 사유가 검증 결과에 들어가고 미등록 코드는 거부되는지 확인합니다."""
    assert set(REASON_DEFINITIONS) == set(ReasonCode)
    verdict = Verdict(status="HOLD", hold_reasons=list(ReasonCode))
    assert verdict.model_dump(mode="json")["hold_reasons"] == [f"R{i}" for i in range(1, 8)]

    with pytest.raises(ValidationError):
        Verdict(status="HOLD", hold_reasons=["R8"])


def test_claim_requires_declared_kind():
    assert Claim(claim_id="c1", text="x", kind="other").evidence_ids == []
    with pytest.raises(ValidationError):
        Claim(claim_id="c1", text="x", kind="chat")


def test_source_updated_at_and_warnings_are_optional_additions():
    """원천 갱신일과 경고 칸은 선택값이라 기존 fixture와 호출 코드가 그대로 동작합니다."""
    assert Evidence(evidence_id="e1", source="notice", text="x").source_updated_at is None
    assert Verdict(status="BLOCKED").warnings == []
    assert Evidence(
        evidence_id="e1", source="notice", text="x", source_updated_at=date(2026, 1, 2)
    ).source_updated_at == date(2026, 1, 2)


def test_effective_to_and_notice_doc_id_are_optional_additions():
    evidence = Evidence(evidence_id="LAW-1", source="law_article", text="조문")
    edge = PathEdge(ingredient_id="ING-TEST-001", rule_id="44조의3①-2", relation="BLOCKED_BY")

    assert evidence.effective_to is None
    assert edge.notice_doc_id is None


def test_normal_ingredient_fixtures_use_test_id_namespace():
    filenames = [
        FIXTURES / "state_after_search.json",
        FIXTURES / "state_after_reasoning.json",
        FIXTURES / "state_after_verify.json",
        Path(__file__).resolve().parents[2] / ".." / "members" / "verify" / "tests" / "fixtures" / "state_hold_r4.json",
    ]

    for path in filenames:
        fixture = json.loads(path.resolve().read_text(encoding="utf-8"))
        retrieval = fixture["retrieval"]
        ingredient_ids = {
            node["evidence_id"]
            for node in [*retrieval.get("nodes", []), *retrieval.get("chunks", [])]
            if node.get("source") == "block_ingredient"
        }
        ingredient_ids.update(
            edge["ingredient_id"]
            for item in retrieval.get("paths", [])
            if (edge := item.get("edge")) is not None
        )

        assert ingredient_ids
        assert all(ingredient_id.startswith("ING-TEST-") for ingredient_id in ingredient_ids)


def test_split_decision_is_an_addition_and_old_decisions_still_load():
    """결정 ④(split·keep)는 추가이고, ①②③의 기존 기록은 그대로 읽힙니다."""
    assert Decision(point="first_search", action="search", search_mode="graph").source == "rule"
    assert Decision(point="split", action="split", reason="성분 둘").action == "split"
    assert Decision(point="split", action="keep").search_mode is None
    with pytest.raises(ValidationError):
        Decision(point="split", action="merge")
    with pytest.raises(ValidationError):
        Decision(point="resplit", action="split")


def test_decision_point_and_action_must_match():
    """④(split)에서는 split·keep만, ①②③에서는 split·keep을 쓸 수 없습니다."""
    with pytest.raises(ValidationError):
        Decision(point="gate1", action="split")
    with pytest.raises(ValidationError):
        Decision(point="first_search", action="keep")
    with pytest.raises(ValidationError):
        Decision(point="split", action="hold")
    with pytest.raises(ValidationError):
        Decision(point="split", action="search", search_mode="graph")


def test_parts_are_optional_and_each_part_keeps_its_own_verdict():
    """parts는 선택 칸입니다. 없는 State(기존 fixture)는 그대로이고, 있으면 하위 질문마다 자기 판정을 가집니다."""
    plain: GraphState = {"question": "q", "as_of": None, "retrieval": None, "draft": None, "verdict": None, "retries": 0, "rewrites": 0}
    assert "parts" not in plain
    parts = [
        PartResult(question="a", verdict=Verdict(status="BLOCKED")),
        PartResult(question="b", verdict=Verdict(status="HOLD")),
    ]
    split: GraphState = {**plain, "parts": parts}
    assert [part.verdict.status for part in split["parts"]] == ["BLOCKED", "HOLD"]
    assert PartResult(question="c").verdict is None
    assert (PartResult(question="c").retries, PartResult(question="c").rewrites) == (0, 0)
