"""Supervisor가 고른 검색 방식이 실제 검색에 반영됐는지 확인하는 검사(search_modes, search_mode_mismatch)의 시험입니다.

LLM·데이터베이스는 쓰지 않습니다. 그래프 시험은 가짜 검색 노드로 "요청을 무시하는 검색"과 "요청을 따르는 검색"을 흉내 냅니다.
"""

import pytest

from integration.supervisor import build_graph, initial_state
from integration.supervisor_policy import search_mode_mismatch, search_modes
from shared.contracts.schemas import (
    Decision,
    Interpretation,
    PartResult,
    ReasonCode,
    RetrievalResult,
    Verdict,
)


def _retrieval(mode):
    return RetrievalResult(entities=["ING-000200"], match_tier=1, chunks=[], paths=[], search_mode=mode)


def _search(mode="graph"):
    return Decision(point="first_search", action="search", search_mode=mode)


def test_same_mode_is_not_a_mismatch():
    state = {"decisions": [_search("graph")], "retrieval": _retrieval("graph")}
    assert search_modes(state) == ("graph", "graph")
    assert search_mode_mismatch(state) is None


def test_requested_mode_ignored_by_search_is_a_mismatch():
    state = {"decisions": [_search("hybrid")], "retrieval": _retrieval("graph")}
    assert search_mode_mismatch(state) == ("hybrid", "graph")


def test_unrecorded_actual_mode_counts_as_a_mismatch():
    """law 질문의 글자 겹침 검색처럼 실제 방식이 계약 밖이면 요청한 방식으로 찾지 않은 것입니다."""
    state = {"decisions": [_search("vector")], "retrieval": _retrieval(None)}
    assert search_mode_mismatch(state) == ("vector", None)


def test_last_search_decision_is_the_request():
    """fallback 뒤의 결과는 fallback 요청과 비교합니다. 재작성·보류 결정은 검색 요청이 아니므로 건너뜁니다."""
    decisions = [
        _search("graph"),
        Decision(point="gate1", action="fallback", search_mode="hybrid"),
        Decision(point="gate2", action="rewrite"),
    ]
    state = {"decisions": decisions, "retrieval": _retrieval("graph")}
    assert search_mode_mismatch(state) == ("hybrid", "graph")


@pytest.mark.parametrize(
    "state",
    [
        {"retrieval": _retrieval("graph")},  # Supervisor를 끈 그래프: 결정이 없음
        {"decisions": [_search("hybrid")], "retrieval": None},  # 검색 전에 끝남
        {"decisions": [Decision(point="first_search", action="hold")], "retrieval": _retrieval("graph")},
    ],
)
def test_no_record_is_not_reported(state):
    assert search_modes(state) is None
    assert search_mode_mismatch(state) is None


def test_reads_serialized_state_and_part_results():
    serialized = {
        "decisions": [{"point": "first_search", "action": "search", "search_mode": "hybrid"}],
        "retrieval": {"search_mode": "graph"},
    }
    part = PartResult(question="에보디아민은?", decisions=[_search("hybrid")], retrieval=_retrieval("hybrid"))
    assert search_mode_mismatch(serialized) == ("hybrid", "graph")
    assert search_mode_mismatch(part) is None


# --- 그래프 전체: 요청 → 검색 → 기록이 끝까지 이어지는가 ------------------------------------------------------------


def _requested(state):
    for decision in reversed(state.get("decisions") or []):
        if decision.action in ("search", "fallback"):
            return decision.search_mode
    return None


def _run(search, gate1, question_type="basis"):
    verdicts = list(gate1)
    nodes = {
        "interpret": lambda s: {
            "interpretation": Interpretation(included=["에보디아민"], question_type=question_type),
            "verdict": None,
        },
        "search": search,
        "gate1": lambda s: {"verdict": verdicts.pop(0)},
        "reasoning": lambda s: {"draft": None},
        "gate2": lambda s: {"verdict": Verdict(status="BLOCKED")},
    }
    return build_graph(nodes, supervise=True).invoke(initial_state("에보디아민은 어느 법 때문에 막혔나요?", read_question=False))


def test_graph_catches_a_search_that_ignores_the_requested_mode():
    """지금 성분 경로의 검색처럼 요청과 상관없이 graph로 찾으면, 근거(basis) 질문의 hybrid 요청이 불일치로 잡힙니다."""
    result = _run(lambda s: {"retrieval": _retrieval("graph")}, gate1=[None])

    assert result["decisions"][0].search_mode == "hybrid"
    assert search_mode_mismatch(result) == ("hybrid", "graph")


def test_graph_reports_nothing_when_search_follows_the_request():
    result = _run(lambda s: {"retrieval": _retrieval(_requested(s))}, gate1=[None])

    assert search_mode_mismatch(result) is None


def test_graph_compares_the_fallback_with_the_search_after_it():
    """R2로 다시 찾을 때 fallback(hybrid)을 요청했는데 같은 graph 검색이 돌면 불일치입니다."""
    gate1 = [Verdict(status="RETRY", hold_reasons=[ReasonCode.R2]), Verdict(status="HOLD", hold_reasons=[ReasonCode.R2])]
    result = _run(lambda s: {"retrieval": _retrieval("graph")}, gate1=gate1, question_type="status")

    assert [(d.point, d.action, d.search_mode) for d in result["decisions"]][:2] == [
        ("first_search", "search", "graph"),
        ("gate1", "fallback", "hybrid"),
    ]
    assert search_mode_mismatch(result) == ("hybrid", "graph")
