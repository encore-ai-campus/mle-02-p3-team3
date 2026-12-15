"""단계별 State fixtures가 서로 이어지고, 각 단계가 자기 칸만 채우는지 확인합니다."""

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from members.verify.agent import main as verify_main
from members.verify.agent import verify_node
from shared.contracts.state import GraphState

FIXTURES = Path(__file__).parents[1] / "shared" / "data" / "fixtures"
STAGES = ["state_initial", "state_after_search", "state_after_reasoning", "state_after_verify"]
# 단계마다 새로 채워지는 칸 (앞 단계 칸은 그대로 이어집니다)
FILLED = {
    "state_initial": [],
    "state_after_search": ["retrieval"],
    "state_after_reasoning": ["retrieval", "draft"],
    "state_after_verify": ["retrieval", "draft", "verdict"],
}


def _load(name: str) -> GraphState:
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return TypeAdapter(GraphState).validate_python(data)


@pytest.mark.parametrize("name", STAGES)
def test_each_stage_is_a_valid_graph_state(name):
    state = _load(name)

    for slot in ("retrieval", "draft", "verdict"):
        assert (state[slot] is not None) == (slot in FILLED[name]), f"{name}.{slot}"


def test_stages_share_the_same_question_and_as_of():
    states = [_load(name) for name in STAGES]

    assert len({s["question"] for s in states}) == 1
    assert len({s["as_of"] for s in states}) == 1


def test_later_stages_keep_earlier_slots_unchanged():
    search, reasoning, verify = (_load(n) for n in STAGES[1:])

    assert reasoning["retrieval"] == search["retrieval"]
    assert verify["retrieval"] == reasoning["retrieval"]
    assert verify["draft"] == reasoning["draft"]


def test_verify_passes_gate1_on_search_stage():
    assert verify_node(_load("state_after_search"))["verdict"] is None


def test_verify_reproduces_stored_verdict_on_reasoning_stage():
    stored = _load("state_after_verify")["verdict"]

    assert verify_node(_load("state_after_reasoning"))["verdict"] == stored
    assert stored.status == "BLOCKED"


def test_verify_cli_prints_a_message_when_gate1_passes(capsys):
    verify_main([str(FIXTURES / "state_after_search.json")])

    assert "verdict=None" in capsys.readouterr().out
