"""Supervisor 라우팅을 mock 노드와 검증 에이전트(실제 구현)로 확인합니다. 데이터베이스는 쓰지 않습니다."""

import pytest

from integration.supervisor import (
    HOLD_MESSAGE,
    MAX_RETRIES,
    MAX_REWRITES,
    build_graph,
    count_retry,
    count_rewrite,
    default_nodes,
    force_hold,
    initial_state,
    route,
)
from members.verify.agent import DEFAULT_FIXTURE, gate1_node, gate2_node, load_state
from members.verify.tools import decide_hold
from shared.answer import compose_answer
from shared.contracts.schemas import Claim, Draft, ReasonCode, Verdict

R5 = ReasonCode.R5


def _state(verdict=None, draft=None, retries=0, rewrites=0):
    state = initial_state("질문")
    state.update(verdict=verdict, draft=draft, retries=retries, rewrites=rewrites)
    return state


def _verdict(status, *reasons):
    return Verdict(status=status, hold_reasons=list(reasons))


# --- route (순수 함수) -------------------------------------------------------------------------------------------


def test_limits_match_verify_agent():
    """Supervisor와 검증 에이전트의 상한이 어긋나면 루프 종료 시점이 달라집니다."""
    assert MAX_RETRIES == decide_hold.MAX_RETRIES
    assert MAX_REWRITES == decide_hold.MAX_REWRITES


@pytest.mark.parametrize("status", ["BLOCKED", "NOT_LISTED", "HOLD", "REFUSED"])
def test_final_status_ends(status):
    assert route(_state(_verdict(status))) == "end"


def test_no_verdict_and_no_draft_goes_to_reasoning():
    assert route(_state(verdict=None, draft=None)) == "reasoning"


def test_no_verdict_with_draft_is_abnormal_and_held():
    assert route(_state(verdict=None, draft=object())) == "hold"


@pytest.mark.parametrize(("retries", "expected"), [(0, "search"), (MAX_RETRIES - 1, "search"), (MAX_RETRIES, "hold")])
def test_retry_goes_back_to_search_until_limit(retries, expected):
    assert route(_state(_verdict("RETRY", ReasonCode.R2), retries=retries)) == expected


@pytest.mark.parametrize(("rewrites", "expected"), [(0, "rewrite"), (MAX_REWRITES, "hold")])
def test_retry_with_r5_rewrites_until_limit(rewrites, expected):
    assert route(_state(_verdict("RETRY", R5), rewrites=rewrites)) == expected


def test_r5_rewrite_does_not_depend_on_retry_count():
    """재작성 상한은 재검색 횟수와 따로 셉니다."""
    assert route(_state(_verdict("RETRY", R5), retries=MAX_RETRIES, rewrites=0)) == "rewrite"


def test_route_reads_serialized_verdict():
    assert route(_state({"status": "RETRY", "hold_reasons": ["R5"]})) == "rewrite"
    assert route(_state({"status": "HOLD", "hold_reasons": []})) == "end"


def test_route_does_not_change_state():
    state = _state(_verdict("RETRY", ReasonCode.R2), retries=1)
    before = {k: (v.model_dump() if hasattr(v, "model_dump") else v) for k, v in state.items()}
    route(state)
    after = {k: (v.model_dump() if hasattr(v, "model_dump") else v) for k, v in state.items()}
    assert before == after


# --- 카운터와 안전망 노드 ----------------------------------------------------------------------------------------


def test_counters_write_only_their_own_field():
    state = _state(retries=1, rewrites=0)
    # 재검색은 이전 검색 결과로 쓴 초안도 비웁니다(남기면 재검색 뒤 Gate 1 통과가 "초안이 있는 비정상"으로 읽혀 보류됩니다).
    assert count_retry(state) == {"retries": 2, "draft": None}
    assert count_rewrite(state) == {"rewrites": 1}


def test_force_hold_keeps_reasons_and_message():
    previous = Verdict(status="RETRY", hold_reasons=[ReasonCode.R2], unsupported_claims=["c1"], warnings=["w"])
    verdict = force_hold(_state(previous))["verdict"]
    assert verdict.status == "HOLD"
    assert verdict.hold_reasons == [ReasonCode.R2]
    assert verdict.unsupported_claims == ["c1"]
    assert verdict.warnings == ["w"]
    assert verdict.message == HOLD_MESSAGE


# --- LangGraph 연결 (mock 노드) ----------------------------------------------------------------------------------


class Recorder:
    """호출 순서를 기록하고, 노드마다 준비한 verdict 목록을 차례로 돌려주는 mock 노드 묶음입니다."""

    def __init__(self, gate1=(), gate2=()):
        self.calls: list[str] = []
        self._gate1 = list(gate1)
        self._gate2 = list(gate2)

    def nodes(self):
        return {
            "search": lambda s: self._log("search", {"retrieval": None}),
            "gate1": lambda s: self._log("gate1", {"verdict": self._gate1.pop(0)}),
            "reasoning": lambda s: self._log("reasoning", {"draft": object()}),
            "gate2": lambda s: self._log("gate2", {"verdict": self._gate2.pop(0)}),
        }

    def _log(self, name, update):
        self.calls.append(name)
        return update


def _run(recorder):
    return build_graph(recorder.nodes()).invoke(initial_state("질문"))


def test_happy_path_runs_each_node_once():
    rec = Recorder(gate1=[None], gate2=[_verdict("BLOCKED")])
    result = _run(rec)
    assert rec.calls == ["search", "gate1", "reasoning", "gate2"]
    assert result["verdict"].status == "BLOCKED"
    assert (result["retries"], result["rewrites"]) == (0, 0)


def test_gate1_hold_stops_before_reasoning():
    rec = Recorder(gate1=[_verdict("HOLD", ReasonCode.R1)])
    result = _run(rec)
    assert rec.calls == ["search", "gate1"]
    assert result["verdict"].status == "HOLD"


def test_search_retry_then_success():
    rec = Recorder(gate1=[_verdict("RETRY", ReasonCode.R2), None], gate2=[_verdict("NOT_LISTED")])
    result = _run(rec)
    assert rec.calls == ["search", "gate1", "search", "gate1", "reasoning", "gate2"]
    assert result["retries"] == 1
    assert result["verdict"].status == "NOT_LISTED"


def test_search_retry_stops_at_limit_with_hold():
    """검증이 계속 RETRY를 내도 재검색은 MAX_RETRIES회에서 끝나고 HOLD로 닫힙니다."""
    rec = Recorder(gate1=[_verdict("RETRY", ReasonCode.R2)] * (MAX_RETRIES + 1))
    result = _run(rec)
    assert rec.calls.count("search") == MAX_RETRIES + 1
    assert result["retries"] == MAX_RETRIES
    assert result["verdict"].status == "HOLD"
    assert result["verdict"].hold_reasons == [ReasonCode.R2]


def test_rewrite_once_then_success():
    rec = Recorder(gate1=[None], gate2=[_verdict("RETRY", R5), _verdict("BLOCKED")])
    result = _run(rec)
    assert rec.calls == ["search", "gate1", "reasoning", "gate2", "reasoning", "gate2"]
    assert result["rewrites"] == 1
    assert result["retries"] == 0
    assert result["verdict"].status == "BLOCKED"


def test_rewrite_stops_at_limit_with_hold():
    rec = Recorder(gate1=[None], gate2=[_verdict("RETRY", R5)] * (MAX_REWRITES + 1))
    result = _run(rec)
    assert rec.calls.count("reasoning") == MAX_REWRITES + 1
    assert result["rewrites"] == MAX_REWRITES
    assert result["verdict"].status == "HOLD"
    assert result["verdict"].hold_reasons == [R5]


def test_input_rail_refusal_calls_no_worker():
    """입력 레일이 거절하면 검색·검증·추론을 부르지 않고 REFUSED로 끝납니다."""
    rec = Recorder()
    result = build_graph(rec.nodes()).invoke(initial_state("이 제품 먹으면 살이 빠지나요?"))
    assert rec.calls == []
    assert result["verdict"].status == "REFUSED"
    assert result["verdict"].rail == "I1"


# --- 출력 레일: 모든 끝은 출력 레일을 거칩니다 ------------------------------------------------------------------------


def _draft_with(*texts):
    claims = [Claim(claim_id=f"c{i}", text=t, kind="other", evidence_ids=[]) for i, t in enumerate(texts, 1)]
    return Draft(answer=compose_answer(claims), claims=claims, evidence_path=[], as_of_used=None)


def test_output_rail_softens_a_guarantee_before_the_graph_ends():
    draft = _draft_with("통관을 보장합니다.")
    rec = Recorder(gate1=[None], gate2=[_verdict("BLOCKED")])
    nodes = rec.nodes() | {"reasoning": lambda s: {"draft": draft}}
    result = build_graph(nodes).invoke(initial_state("질문"))
    assert result["verdict"].status == "BLOCKED"
    assert result["verdict"].rail == "O4"
    assert "보장합니다" not in result["draft"].answer


def test_output_rail_turns_an_unsupported_assertion_into_hold():
    draft = _draft_with("문제없이 대행할 수 있습니다.")
    rec = Recorder(gate1=[None], gate2=[_verdict("BLOCKED")])
    nodes = rec.nodes() | {"reasoning": lambda s: {"draft": draft}}
    result = build_graph(nodes).invoke(initial_state("질문"))
    assert result["verdict"].status == "HOLD"
    assert result["verdict"].rail == "O1"


def test_output_rail_also_checks_hold_messages():
    """gate1에서 끝나는 보류도 출력 레일을 거칩니다."""
    hold = Verdict(status="HOLD", hold_reasons=[ReasonCode.R2], message="목록에 없으니 안전합니다.")
    result = _run(Recorder(gate1=[hold]))
    assert result["verdict"].status == "HOLD"
    assert result["verdict"].rail == "O5"


def test_output_rail_leaves_clean_results_alone():
    result = _run(Recorder(gate1=[None], gate2=[_verdict("BLOCKED")]))
    assert result["verdict"].rail is None


def test_force_hold_goes_through_the_output_rail():
    rec = Recorder(gate1=[_verdict("RETRY", ReasonCode.R2)] * 3)
    result = _run(rec)
    assert result["verdict"].status == "HOLD"
    assert result["verdict"].rail is None


def test_missing_node_is_rejected():
    with pytest.raises(ValueError, match="gate2"):
        build_graph({"search": lambda s: {}, "gate1": lambda s: {}, "reasoning": lambda s: {}})


def test_default_graph_compiles_with_real_nodes():
    assert set(default_nodes()) == {"search", "gate1", "reasoning", "gate2"}
    build_graph()  # 조립만 합니다. 검색·추론이 구현 전이라 실행은 하지 않습니다.


# --- 검증 에이전트(실제 구현)와 연결 -----------------------------------------------------------------------------


@pytest.fixture
def fixture_state():
    return load_state(DEFAULT_FIXTURE)


def _graph_with_real_verify(fixture_state, retrieval=None):
    retrieval = retrieval or fixture_state["retrieval"]
    return build_graph(
        {
            "search": lambda s: {"retrieval": retrieval},
            "gate1": gate1_node,
            "reasoning": lambda s: {"draft": fixture_state["draft"]},
            "gate2": gate2_node,
        }
    )


def test_fixture_state_flows_through_real_verify(fixture_state):
    result = _graph_with_real_verify(fixture_state).invoke(initial_state(fixture_state["question"], fixture_state["as_of"]))
    assert result["verdict"].status in {"BLOCKED", "NOT_LISTED"}
    assert result["retries"] == 0


def test_real_verify_retries_search_twice_then_holds_on_r2(fixture_state):
    """경로가 없는 검색 결과: 검증이 재검색을 두 번 요청한 뒤 R2로 보류합니다."""
    no_paths = fixture_state["retrieval"].model_copy(update={"paths": []})
    calls = []

    def search(state):
        calls.append(state["retries"])
        return {"retrieval": no_paths}

    graph = build_graph(
        {"search": search, "gate1": gate1_node, "reasoning": lambda s: {"draft": None}, "gate2": gate2_node}
    )
    result = graph.invoke(initial_state(fixture_state["question"], fixture_state["as_of"]))
    assert calls == [0, 1, 2]
    assert result["retries"] == MAX_RETRIES
    assert result["verdict"].status == "HOLD"
    assert result["verdict"].hold_reasons == [ReasonCode.R2]



def test_every_end_goes_through_the_output_rail():
    """시점·기간 확인에서 끝나는 길도 출력 레일을 지나 끝납니다."""
    edges = {(e.source, e.target) for e in build_graph(Recorder().nodes()).get_graph().edges}

    assert {("check_as_of", "output_rail"), ("check_period", "output_rail"), ("input_rail", "output_rail")} <= edges
    assert not {src for src, dst in edges if dst == "__end__"} - {"output_rail"}
