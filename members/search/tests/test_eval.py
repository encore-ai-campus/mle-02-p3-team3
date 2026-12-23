"""Tests for the search Hit@k metric using synthetic values."""

import pytest

from eval.golden import GoldenItem
from eval.metrics import discover_metrics
from members.search.eval import hit_at_k, make_hit_at_k_metric
from shared.contracts.schemas import Evidence, EvidencePath, RetrievalResult


def test_hit_at_k_hits_when_one_result_has_every_expected_id():
    ranked = [["other"], ["rule-a", "law-a", "extra"]]

    assert hit_at_k(["law-a", "rule-a"], ranked, k=2) == 1.0


@pytest.mark.parametrize(
    "ranked",
    [
        [["ing-a", "rule-wrong"]],
        [["ing-wrong", "rule-a"]],
        [["ing-a"], ["rule-a"]],
    ],
)
def test_hit_at_k_misses_when_no_single_result_has_every_expected_id(ranked):
    assert hit_at_k(["ing-a", "rule-a"], ranked, k=5) == 0.0


def test_hit_at_k_misses_when_expected_ids_are_outside_the_cutoff():
    assert hit_at_k(["law-a"], [["other"], ["law-a"]], k=1) == 0.0


def test_hit_at_k_is_not_applicable_without_expected_ids():
    assert hit_at_k([], [["law-a"]], k=5) is None


def test_hit_at_k_rejects_non_positive_k():
    with pytest.raises(ValueError, match="k must be positive"):
        hit_at_k(["law-a"], [["law-a"]], k=0)


def test_metric_factory_uses_the_supplied_comparison_fields():
    item = GoldenItem(
        question="synthetic question",
        ground_truth="synthetic answer",
        expected_status="ANSWERED",
        expected_path=["law-a"],
    )
    state = {
        "question": item.question,
        "as_of": None,
        "retrieval": RetrievalResult(
            entities=[],
            match_tier=None,
            chunks=[],
            paths=[EvidencePath(node_ids=["law-a"])],
        ),
        "draft": None,
        "verdict": None,
        "retries": 0,
        "rewrites": 0,
    }
    metric = make_hit_at_k_metric(
        expected_values=lambda golden: golden.expected_path,
        ranked_values=lambda graph_state: [
            path.node_ids for path in graph_state["retrieval"].paths
        ],
        k=1,
    )

    assert metric(item, state) == 1.0


def test_search_hit_metric_is_discoverable():
    assert "hit_at_5_path_ids" in discover_metrics(agents=("search",)).metrics


def test_search_hit_metric_uses_law_chunk_versions_when_there_are_no_paths():
    version = "LAW-T-제1조-ALL-20260930"
    chunk = Evidence(evidence_id="DOC-MOLEG-aaaaaaaaaaaa-001", source="law_article", text="t", node_id=version)
    item = GoldenItem(question="q", ground_truth="a", expected_status="ANSWERED", expected_path=[version])
    state = {"retrieval": RetrievalResult(entities=[], match_tier=None, chunks=[chunk], paths=[])}

    assert discover_metrics(agents=("search",)).metrics["hit_at_5_path_ids"](item, state) == 1.0
