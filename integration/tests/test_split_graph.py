"""결정 ④(질문 분해)의 그래프 연결: 나누면 하위 질문마다 그래프를 돌리고, 못 나누면 원문 그대로 진행합니다. LLM·DB는 쓰지 않습니다."""

from datetime import date

import pytest

from integration.supervisor import build_graph, initial_state
from shared.contracts.schemas import Interpretation, Verdict

TWO = Interpretation(included=["에보디아민", "실데나필"], question_type="status")
ONE = Interpretation(included=["에보디아민"], question_type="status")
QUESTION = "에보디아민과 실데나필은 각각 차단 성분인가요?"
PARTS = ["에보디아민은 차단 성분인가요?", "실데나필은 차단 성분인가요?"]


class Run:
    """노드 호출을 기록하는 가짜 노드 묶음입니다. 하위 질문도 같은 노드를 쓰므로 호출 순서에 부모와 하위 질문이 함께 보입니다."""

    def __init__(self, interpretation=TWO, statuses=("NOT_LISTED", "BLOCKED", "HOLD")):
        self.calls: list[tuple[str, str]] = []
        self.as_of_seen: list[tuple[str, date | None, date | None]] = []
        self._interpretation = interpretation
        self._statuses = list(statuses)

    def nodes(self):
        def interpret(state):
            self.calls.append(("interpret", state["question"]))
            self.as_of_seen.append((state["question"], state.get("as_of"), state.get("as_of_start")))
            return {"interpretation": self._interpretation, "as_of": state.get("as_of") or date(2026, 1, 15), "verdict": None}

        def gate2(state):
            self.calls.append(("gate2", state["question"]))
            return {"verdict": Verdict(status=self._statuses.pop(0))}

        return {
            "interpret": interpret,
            "search": lambda s: self.calls.append(("search", s["question"])) or {"retrieval": None},
            "gate1": lambda s: self.calls.append(("gate1", s["question"])) or {"verdict": None},
            "reasoning": lambda s: self.calls.append(("reasoning", s["question"])) or {"draft": None},
            "gate2": gate2,
        }


def _graph(run, *, decompose=lambda q: PARTS, ask=None, split=True):
    return build_graph(run.nodes(), supervise=True, split=split, decompose=decompose, ask=ask)


def _decisions(state):
    return [(d.point, d.action, d.search_mode, d.source) for d in state["decisions"]]


def test_split_runs_each_part_through_the_whole_graph():
    run = Run()
    state = _graph(run).invoke(initial_state(QUESTION, read_question=False))
    assert _decisions(state) == [("split", "split", None, "rule")]
    assert [part.question for part in state["parts"]] == PARTS
    assert [part.verdict.status for part in state["parts"]] == ["NOT_LISTED", "BLOCKED"]
    # 부모는 해석만 하고, 하위 질문마다 해석부터 Gate 2까지 다시 지납니다.
    assert run.calls == [
        ("interpret", QUESTION),
        *[(name, part) for part in PARTS for name in ("interpret", "search", "gate1", "reasoning", "gate2")],
    ]


def test_split_leaves_top_level_verdict_empty_and_does_not_merge():
    state = _graph(Run()).invoke(initial_state(QUESTION, read_question=False))
    assert state["verdict"] is None
    assert state["draft"] is None
    assert state["retrieval"] is None


def test_each_part_keeps_its_own_decisions_and_does_not_split_again():
    state = _graph(Run()).invoke(initial_state(QUESTION, read_question=False))
    for part in state["parts"]:
        assert [(d.point, d.action) for d in part.decisions] == [("first_search", "search")]


def test_parts_receive_the_parent_as_of():
    run = Run()
    state = _graph(run).invoke(initial_state(QUESTION, read_question=False))
    assert [as_of for question, as_of, _ in run.as_of_seen if question in PARTS] == [date(2026, 1, 15)] * 2
    assert [part.as_of for part in state["parts"]] == [date(2026, 1, 15)] * 2


def test_split_ends_at_the_output_rail():
    graph = _graph(Run())
    last = None
    for update in graph.stream(initial_state(QUESTION, read_question=False), stream_mode="updates"):
        last = next(iter(update))
    assert last == "output_rail"


def test_failed_decomposition_keeps_the_original_question():
    """나눈 문장이 검사를 통과하지 못해 원문 한 개가 돌아오면, keep으로 기록하고 원문 그대로 첫 검색을 합니다."""
    run = Run(statuses=("NOT_LISTED",))
    state = _graph(run, decompose=lambda q: [q]).invoke(initial_state(QUESTION, read_question=False))
    assert "parts" not in state or not state["parts"]
    assert _decisions(state) == [
        ("split", "split", None, "rule"),
        ("split", "keep", None, "rule"),
        ("first_search", "search", "graph", "rule"),
    ]
    assert state["verdict"].status == "NOT_LISTED"
    assert [name for name, _ in run.calls] == ["interpret", "search", "gate1", "reasoning", "gate2"]


def test_single_ingredient_question_is_kept_without_calling_the_decomposer():
    def never(question):
        raise AssertionError("나누지 않는 질문은 분해기를 부르지 않습니다")

    state = _graph(Run(interpretation=ONE, statuses=("BLOCKED",)), decompose=never).invoke(
        initial_state("에보디아민은 차단인가요?", read_question=False)
    )
    assert _decisions(state)[:2] == [("split", "keep", None, "rule"), ("first_search", "search", "graph", "rule")]
    assert state["verdict"].status == "BLOCKED"


def test_llm_choice_to_split_is_used_when_allowed():
    def ask(system, summary):
        if summary["point"] == "split":
            return {"action": "split", "search_mode": "none", "reason": "독립 질문"}
        return {"action": "search", "search_mode": "graph", "reason": "그래프"}

    state = _graph(Run(interpretation=ONE), ask=ask).invoke(initial_state("해제 기준이 뭔지, 에보디아민은 차단인가요?", read_question=False))
    assert _decisions(state)[0] == ("split", "split", None, "llm")
    assert len(state["parts"]) == 2


def test_llm_cannot_split_a_question_with_several_dates():
    def ask(system, summary):
        return {"action": "split", "search_mode": "none", "reason": "나눈다"}

    question = "에보디아민은 2024년 4월 14일 기준, 실데나필은 2024년 5월 1일 기준 차단이었나요?"
    state = _graph(Run(statuses=("BLOCKED",)), ask=ask).invoke(initial_state(question, read_question=False))
    assert _decisions(state)[0] == ("split", "keep", None, "rule")
    assert not state.get("parts")


def test_split_is_not_added_unless_asked_and_old_behaviour_is_unchanged():
    run = Run(statuses=("NOT_LISTED",))
    state = _graph(run, split=False).invoke(initial_state(QUESTION, read_question=False))
    assert [point for point, *_ in _decisions(state)] == ["first_search"]
    assert not state.get("parts")


def test_split_needs_supervise():
    with pytest.raises(ValueError):
        build_graph(Run().nodes(), split=True)


def test_without_an_interpret_node_there_is_no_split_decision():
    nodes = {k: v for k, v in Run().nodes().items() if k != "interpret"}
    graph = build_graph(nodes, supervise=True, split=True, decompose=lambda q: PARTS)
    state = graph.invoke(initial_state(QUESTION))
    assert [point for point, *_ in _decisions(state)] == ["first_search"]
    assert not state.get("parts")


def test_period_question_is_not_split():
    """월·연도로 물은 질문은 하위 질문이 기간의 시작일을 잃으므로 나누지 않고 원문 그대로 진행합니다(#145 리뷰)."""
    run = Run(statuses=("NOT_LISTED",))
    nodes = run.nodes()
    nodes["interpret"] = lambda s: {
        "interpretation": TWO, "as_of": date(2024, 3, 31), "as_of_start": date(2024, 3, 1), "verdict": None,
    }

    def never(question):
        raise AssertionError("기간 질문은 분해기를 부르지 않습니다")

    graph = build_graph(nodes, supervise=True, split=True, decompose=never)
    state = graph.invoke(initial_state("2024년 3월에 에보디아민과 실데나필은 각각 차단 성분이었나요?", read_question=False))
    assert _decisions(state)[:2] == [("split", "keep", None, "rule"), ("first_search", "search", "graph", "rule")]
    assert not state.get("parts")


def test_first_search_hold_after_a_keep_decision_still_closes_with_r1():
    """④의 keep이 먼저 쌓여도 ①이 hold를 내면 R1 보류로 닫힙니다(마지막 결정을 읽는 라우팅이 어긋나지 않습니다, #144 리뷰)."""
    run = Run(interpretation=Interpretation(question_type="unclear"))
    state = _graph(run).invoke(initial_state("그거 되나요?", read_question=False))
    assert _decisions(state) == [("split", "keep", None, "rule"), ("first_search", "hold", None, "rule")]
    assert state["verdict"].status == "HOLD"
    assert [str(r) for r in state["verdict"].hold_reasons] == ["R1"]
    assert [name for name, _ in run.calls] == ["interpret"]


@pytest.mark.parametrize("field", ["included", "unclear", "excluded", "products"])
def test_a_name_missing_from_every_part_keeps_the_original_question(field):
    """해석이 읽은 이름이 나눈 문장에서 사라지면 그 이름에 답하지 않게 되므로, 나누지 않고 원문 그대로 진행합니다."""
    read = {"included": ["에보디아민", "실데나필"], "question_type": "status"}
    read[field] = [*read.get(field, []), "요힘빈"]

    def ask(system, summary):
        if summary["point"] == "split":
            return {"action": "split", "search_mode": "none", "reason": "각각 묻는다"}
        return {"action": "search", "search_mode": "graph", "reason": "그래프"}

    question = "에보디아민, 실데나필, 요힘빈은 각각 차단 성분인가요?"
    run = Run(interpretation=Interpretation(**read), statuses=("HOLD",))
    state = _graph(run, ask=ask).invoke(initial_state(question, read_question=False))
    assert not state.get("parts")
    assert _decisions(state)[:2] == [("split", "split", None, "llm"), ("split", "keep", None, "rule")]
    assert state["verdict"].status == "HOLD"

    parts = [*PARTS, "요힘빈은 차단 성분인가요?"]
    run = Run(interpretation=Interpretation(**read))
    state = _graph(run, ask=ask, decompose=lambda q: parts).invoke(initial_state(question, read_question=False))
    assert [part.question for part in state["parts"]] == parts


@pytest.mark.parametrize("words", ["이외의 제품은", "는 빼고 다른 건"])
def test_a_question_about_the_rest_is_kept_without_calling_the_decomposer(words):
    """이름을 대고 그 밖의 것을 물으면, 나눈 문장에서 "이외"가 어느 이름에 붙는지 코드가 확인하지 못하므로 나누지 않습니다."""

    def never(question):
        raise AssertionError("그 밖의 것을 묻는 질문은 분해기를 부르지 않습니다")

    run = Run(statuses=("HOLD",))
    state = _graph(run, decompose=never).invoke(initial_state(f"에보디아민이랑 실데나필 {words} 되나요?", read_question=False))
    assert _decisions(state)[:2] == [("split", "split", None, "rule"), ("split", "keep", None, "rule")]
    assert not state.get("parts")
