"""Supervisor 결정 노드의 그래프 연결(규칙표 모드, 가짜 LLM)을 mock 노드로 확인합니다. LLM·데이터베이스는 쓰지 않습니다."""

from integration.supervisor import after_decision, build_graph, initial_state
from shared.contracts.schemas import Decision, Interpretation, ReasonCode, Verdict

R1, R2, R5 = ReasonCode.R1, ReasonCode.R2, ReasonCode.R5


def _verdict(status, *reasons):
    return Verdict(status=status, hold_reasons=list(reasons))


class Recorder:
    def __init__(self, gate1=(), gate2=(), interpretation=None):
        self.calls: list[str] = []
        self._gate1, self._gate2 = list(gate1), list(gate2)
        self._interpretation = interpretation

    def nodes(self):
        nodes = {
            "search": lambda s: self._log("search", {"retrieval": None}),
            "gate1": lambda s: self._log("gate1", {"verdict": self._gate1.pop(0)}),
            "reasoning": lambda s: self._log("reasoning", {"draft": object()}),
            "gate2": lambda s: self._log("gate2", {"verdict": self._gate2.pop(0)}),
        }
        if self._interpretation is not None:
            nodes["interpret"] = lambda s: self._log("interpret", {"interpretation": self._interpretation, "verdict": None})
        return nodes

    def _log(self, name, update):
        self.calls.append(name)
        return update


def _run(rec, **kwargs):
    return build_graph(rec.nodes(), supervise=True, **kwargs).invoke(initial_state("질문"))


def _points(result):
    return [(d.point, d.action, d.search_mode, d.source) for d in result["decisions"]]


def test_first_search_is_recorded_with_rule_table():
    rec = Recorder(gate1=[None], gate2=[_verdict("NOT_LISTED")], interpretation=Interpretation(included=["x"], question_type="basis"))
    result = _run(rec)
    assert _points(result) == [("first_search", "search", "hybrid", "rule")]
    assert rec.calls == ["interpret", "search", "gate1", "reasoning", "gate2"]


def test_unclear_without_names_holds_before_search():
    rec = Recorder(interpretation=Interpretation(question_type="unclear"))
    result = _run(rec)
    assert rec.calls == ["interpret"]
    assert result["verdict"].status == "HOLD"
    assert result["verdict"].hold_reasons == [R1]
    assert _points(result) == [("first_search", "hold", None, "rule")]


def test_gate1_retry_falls_back_once_then_holds():
    rec = Recorder(gate1=[_verdict("RETRY", R2), _verdict("RETRY", R2)])
    result = _run(rec)
    assert rec.calls == ["search", "gate1", "search", "gate1"]
    assert _points(result) == [
        ("first_search", "search", "graph", "rule"),
        ("gate1", "fallback", "hybrid", "rule"),
        ("gate1", "hold", None, "rule"),
    ]
    assert result["verdict"].status == "HOLD"
    assert result["retries"] == 1


def test_gate1_r1_retry_falls_back_to_vector():
    rec = Recorder(gate1=[_verdict("RETRY", R1), None], gate2=[_verdict("NOT_LISTED")])
    result = _run(rec)
    assert result["decisions"][1].search_mode == "vector"


def test_gate2_r5_rewrites_once_then_holds():
    rec = Recorder(gate1=[None], gate2=[_verdict("RETRY", R5), _verdict("RETRY", R5)])
    result = _run(rec)
    assert rec.calls == ["search", "gate1", "reasoning", "gate2", "reasoning", "gate2"]
    assert _points(result)[1:] == [("gate2", "rewrite", None, "rule")]
    assert result["rewrites"] == 1
    assert result["verdict"].status == "HOLD"


def test_gate2_retrieval_retry_goes_through_the_supervisor_and_searches_again():
    """Gate 2가 근거 부족(R2)으로 RETRY하면 바로 재검색하지 않고 결정 ③을 거칩니다. 기록과 재검색 횟수가 남습니다."""
    rec = Recorder(gate1=[None, None], gate2=[_verdict("RETRY", R2), _verdict("NOT_LISTED")])
    result = _run(rec)
    assert rec.calls == ["search", "gate1", "reasoning", "gate2", "search", "gate1", "reasoning", "gate2"]
    assert _points(result)[1:] == [("gate2", "fallback", "hybrid", "rule")]
    assert result["retries"] == 1
    assert result["verdict"].status == "NOT_LISTED"


def test_gate2_retrieval_retry_holds_after_a_fallback_was_used():
    rec = Recorder(gate1=[None, None, None], gate2=[_verdict("RETRY", R2)] * 3)
    result = _run(rec)
    assert _points(result)[1:] == [("gate2", "fallback", "hybrid", "rule"), ("gate2", "hold", None, "rule")]
    assert result["retries"] == 1
    assert result["verdict"].status == "HOLD"


def test_gate2_retrieval_retry_ignores_a_fake_llm_that_asks_to_rewrite():
    def ask(system, summary):
        return {"action": "rewrite", "search_mode": "none", "reason": "문장을 다시 쓴다"}

    rec = Recorder(gate1=[None, None], gate2=[_verdict("RETRY", R1), _verdict("NOT_LISTED")])
    result = _run(rec, ask=ask)
    assert _points(result)[1] == ("gate2", "fallback", "vector", "rule")  # 허용 목록 밖이라 규칙표가 대신합니다
    assert result["rewrites"] == 0


def test_gate2_retrieval_retry_without_supervisor_also_answers_after_searching_again():
    rec = Recorder(gate1=[None, None], gate2=[_verdict("RETRY", R2), _verdict("NOT_LISTED")])
    result = build_graph(rec.nodes()).invoke(initial_state("질문"))
    assert rec.calls == ["search", "gate1", "reasoning", "gate2", "search", "gate1", "reasoning", "gate2"]
    assert result["retries"] == 1 and not result.get("decisions")
    assert result["verdict"].status == "NOT_LISTED"


def test_gate2_r5_fallback_searches_again_and_can_end_in_an_answer():
    """R5에서 Supervisor가 fallback을 골라 다시 찾은 뒤에도 답변까지 갑니다(낡은 초안 때문에 항상 보류되지 않습니다)."""

    def ask(system, summary):
        return {"action": "fallback", "search_mode": "hybrid", "reason": "근거가 모자란다"}

    rec = Recorder(gate1=[None, None], gate2=[_verdict("RETRY", R5), _verdict("BLOCKED")])
    result = _run(rec, ask=ask)
    assert _points(result)[1] == ("gate2", "fallback", "hybrid", "llm")
    assert rec.calls == ["search", "gate1", "reasoning", "gate2", "search", "gate1", "reasoning", "gate2"]
    assert result["verdict"].status == "BLOCKED"


def test_fake_llm_choice_is_used_when_allowed():
    def ask(system, summary):
        return {"action": "fallback", "search_mode": "vector", "reason": "이름 후보를 넓힌다"}

    rec = Recorder(gate1=[_verdict("RETRY", R2), None], gate2=[_verdict("NOT_LISTED")])
    result = _run(rec, ask=ask)
    assert _points(result)[1] == ("gate1", "fallback", "vector", "llm")  # 허용 목록 안이라 그대로 씁니다


def test_fake_llm_out_of_list_value_falls_back_to_rule_table():
    def ask(system, summary):
        return {"action": "search", "search_mode": "graph", "reason": "목록 밖(gate1에서는 search 불가)"}

    rec = Recorder(gate1=[_verdict("RETRY", R2), None], gate2=[_verdict("NOT_LISTED")])
    result = _run(rec, ask=ask)
    assert _points(result)[1] == ("gate1", "fallback", "hybrid", "rule")


def test_fake_llm_failure_falls_back_to_rule_table():
    def ask(system, summary):
        raise RuntimeError("LLM 장애")

    rec = Recorder(gate1=[None], gate2=[_verdict("NOT_LISTED")])
    result = _run(rec, ask=ask)
    assert _points(result)[0][3] == "rule"
    assert result["verdict"].status == "NOT_LISTED"


def test_supervise_off_records_nothing():
    rec = Recorder(gate1=[_verdict("RETRY", R2), None], gate2=[_verdict("NOT_LISTED")])
    result = build_graph(rec.nodes()).invoke(initial_state("질문"))
    assert "decisions" not in result or not result["decisions"]


def test_after_decision_maps_actions():
    def state(action):
        return {"decisions": [Decision(point="gate1", action=action)]}

    assert after_decision(state("hold")) == "hold"
    assert after_decision(state("rewrite")) == "rewrite"
    assert after_decision(state("fallback")) == "search"
    assert after_decision({}) == "hold"


# --- 모든 끝길이 출력 레일을 지납니다 (supervise=True에서도) ---------------------------------------------------


def _scenarios():
    unclear = Interpretation(question_type="unclear")
    named = Interpretation(included=["x"], question_type="status")
    return {
        "happy": Recorder(gate1=[None], gate2=[_verdict("NOT_LISTED")], interpretation=named),
        "first_search_hold": Recorder(interpretation=unclear),
        "gate1_hold": Recorder(gate1=[_verdict("HOLD", R1)]),
        "gate1_fallback_then_ok": Recorder(gate1=[_verdict("RETRY", R2), None], gate2=[_verdict("NOT_LISTED")]),
        "gate1_fallback_then_hold": Recorder(gate1=[_verdict("RETRY", R2)] * 2),
        "gate2_rewrite_then_ok": Recorder(gate1=[None], gate2=[_verdict("RETRY", R5), _verdict("BLOCKED")]),
        "gate2_rewrite_then_hold": Recorder(gate1=[None], gate2=[_verdict("RETRY", R5)] * 2),
        "gate2_other_retry_then_hold": Recorder(gate1=[None, None, None], gate2=[_verdict("RETRY", R2)] * 3),
    }


def _last_node(rec, **kwargs):
    graph = build_graph(rec.nodes(), supervise=True, **kwargs)
    last = None
    for update in graph.stream(initial_state("질문"), stream_mode="updates"):
        last = next(iter(update))
    return last


def test_every_ending_passes_the_output_rail_with_rule_table():
    for name, rec in _scenarios().items():
        assert _last_node(rec) == "output_rail", name


def test_every_ending_passes_the_output_rail_with_a_fake_llm_that_always_holds():
    """LLM이 hold만 골라도, 목록 밖 값을 내도 끝은 출력 레일입니다."""

    def ask(system, summary):
        return {"action": "hold", "search_mode": "none", "reason": "찾지 않는다"}

    for name, rec in _scenarios().items():
        assert _last_node(rec, ask=ask) == "output_rail", name
