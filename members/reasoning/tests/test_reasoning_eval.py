"""추론 에이전트의 평가 지표 테스트."""

from pathlib import Path

import pytest

from eval.golden import GoldenItem
from eval.metrics import discover_metrics
from members.reasoning.agent import reasoning_node
from members.reasoning.eval import evidence_path_accuracy
from members.verify.agent import load_state

FIXTURE = Path(__file__).resolve().parents[3] / "shared/data/fixtures/state_after_search.json"
RULE_ID = "44조의3①-2"
LAW_ID = "LAW-S01-0002-00-20240101"


def _item(*expected_path) -> GoldenItem:
    return GoldenItem(question="q", ground_truth="a", expected_status="BLOCKED", expected_path=list(expected_path))


@pytest.fixture
def state():
    state = load_state(FIXTURE)
    state.update(reasoning_node(state))
    return state


def test_all_expected_ids_found_ignoring_order_and_extra_evidence(state):
    assert evidence_path_accuracy(_item(LAW_ID, RULE_ID), state) == 1.0


def test_score_is_share_of_expected_ids_found(state):
    assert evidence_path_accuracy(_item(RULE_ID, "LAW-MISSING"), state) == 0.5
    assert evidence_path_accuracy(_item("LAW-MISSING"), state) == 0.0


def test_duplicated_expected_id_counts_once(state):
    assert evidence_path_accuracy(_item(RULE_ID, RULE_ID, "LAW-MISSING"), state) == 0.5


def test_item_without_expected_path_does_not_apply(state):
    assert evidence_path_accuracy(_item(), state) is None


def test_missing_or_empty_draft_scores_zero(state):
    state["retrieval"].paths = []
    state.update(reasoning_node(state))
    assert evidence_path_accuracy(_item(RULE_ID), state) == 0.0

    state["draft"] = None
    assert evidence_path_accuracy(_item(RULE_ID), state) == 0.0


def test_common_runner_discovers_the_metric():
    assert discover_metrics().metrics["evidence_path_accuracy"] is evidence_path_accuracy
