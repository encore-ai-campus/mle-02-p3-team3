"""검증 에이전트의 평가 지표 테스트 (수정본 6장 지표표 기준)."""

import pytest

from eval.golden import GoldenItem
from members.verify.agent import DEFAULT_FIXTURE, load_state, verify_node
from members.verify.eval import (
    answer_on_confirmed,
    citation_mismatch,
    hold_on_hold,
    reason_code_accuracy,
    status_accuracy,
)
from shared.contracts.schemas import Verdict


def _item(status, **fields) -> GoldenItem:
    return GoldenItem(question="q", ground_truth="a", expected_status=status, **fields)


@pytest.fixture
def blocked_state():
    state = load_state(DEFAULT_FIXTURE)
    state["verdict"] = verify_node(state)["verdict"]
    return state


def _with_verdict(state, **fields):
    state["verdict"] = Verdict(**fields)
    return state


def test_status_accuracy_compares_final_status(blocked_state):
    assert status_accuracy(_item("BLOCKED"), blocked_state) == 1.0
    assert status_accuracy(_item("HOLD"), blocked_state) == 0.0
    blocked_state["verdict"] = None
    assert status_accuracy(_item("BLOCKED"), blocked_state) == 0.0


def test_hold_accuracy_halves_apply_only_to_their_own_items(blocked_state):
    assert hold_on_hold(_item("BLOCKED"), blocked_state) is None
    assert hold_on_hold(_item("HOLD"), blocked_state) == 0.0
    assert answer_on_confirmed(_item("HOLD"), blocked_state) is None
    assert answer_on_confirmed(_item("BLOCKED"), blocked_state) == 1.0

    held = _with_verdict(blocked_state, status="HOLD", hold_reasons=["R3"])
    assert hold_on_hold(_item("HOLD"), held) == 1.0
    assert answer_on_confirmed(_item("BLOCKED"), held) == 0.0


def test_retry_is_neither_a_hold_nor_an_answer(blocked_state):
    retry = _with_verdict(blocked_state, status="RETRY", hold_reasons=["R5"])

    assert hold_on_hold(_item("HOLD"), retry) == 0.0
    assert answer_on_confirmed(_item("BLOCKED"), retry) == 0.0


def test_reason_code_uses_the_representative_reason(blocked_state):
    item = _item("HOLD", expected_reasons=["R3", "R6"])

    assert reason_code_accuracy(_item("HOLD"), blocked_state) is None  # 인정 사유가 없으면 해당 없음
    assert reason_code_accuracy(_item("BLOCKED"), blocked_state) is None
    assert reason_code_accuracy(item, _with_verdict(blocked_state, status="HOLD", hold_reasons=["R6", "R3"])) == 1.0
    assert reason_code_accuracy(item, _with_verdict(blocked_state, status="HOLD", hold_reasons=["R1"])) == 0.0
    assert reason_code_accuracy(item, _with_verdict(blocked_state, status="BLOCKED")) == 0.0


def test_citation_mismatch_counts_ids_outside_retrieval(blocked_state):
    assert citation_mismatch(_item("BLOCKED"), blocked_state) == 0.0

    draft = blocked_state["draft"]
    claims = [draft.claims[0].model_copy(update={"evidence_ids": ["DOC-EX-1", "DOC-EX-2"]}), *draft.claims[1:]]
    blocked_state["draft"] = draft.model_copy(update={"claims": claims})
    assert citation_mismatch(_item("BLOCKED"), blocked_state) == 2.0

    blocked_state["draft"] = None
    assert citation_mismatch(_item("BLOCKED"), blocked_state) is None
