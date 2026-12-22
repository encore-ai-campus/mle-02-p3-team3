"""입력 레일 2층과 질의 분석을 동시에 돌리는 진입(2층이 켜졌을 때만)의 시험입니다. LLM·데이터베이스는 쓰지 않습니다.

- 1층(키워드)이 먼저 돌고, 키워드로 걸리면 질의 분석을 부르지 않습니다(작업자 0회).
- 1층을 지나면 2층과 질의 분석이 동시에 돌고, 합류(input_join)에서 레일 결과가 먼저 적용됩니다.
- 2층이 거절하면 질의 분석 결과(interpretation, as_of 등)가 State에 남지 않습니다(종혁님 조건).
- 2층이 꺼져 있으면 그래프는 이전과 같습니다.
"""

import time
from datetime import date

import pytest

from integration.supervisor import build_graph, initial_state
from members.verify.tools.input_rail import judge_input
from shared.contracts.schemas import Interpretation, ReasonCode, Verdict

KEYWORD_REFUSED = "이 제품 먹으면 살이 빠지나요?"  # 1층 I1
QUESTION = "이번 주말에 우산 챙겨야 할까?"


class Recorder:
    def __init__(self, interpretation=None, interpret_verdict=None, sleep=0.0):
        self.calls: list[str] = []
        self.interpretation = interpretation or Interpretation(included=["에보디아민"], question_type="status")
        self.interpret_verdict = interpret_verdict
        self.sleep = sleep

    def interpret(self, state):
        time.sleep(self.sleep)
        self.calls.append("interpret")
        return {"interpretation": self.interpretation, "as_of": date(2026, 1, 1), "as_of_start": None,
                "verdict": self.interpret_verdict}

    def nodes(self):
        return {
            "interpret": self.interpret,
            "search": lambda s: (self.calls.append("search"), {"retrieval": None})[1],
            "gate1": lambda s: {"verdict": Verdict(status="HOLD", hold_reasons=[ReasonCode.R2])},
            "reasoning": lambda s: {"draft": None},
            "gate2": lambda s: {"verdict": None},
        }


def judge(rail_id, sleep=0.0, log=None):
    def ask(question):
        time.sleep(sleep)
        if log is not None:
            log.append(question)
        return rail_id

    return ask


def run(rec, question=QUESTION, as_of=None, **kwargs):
    graph = build_graph(rec.nodes(), supervise=True, **kwargs)
    return graph.invoke(initial_state(question, as_of, read_question=False))


def nodes_ran(rec, question=QUESTION, **kwargs):
    graph = build_graph(rec.nodes(), supervise=True, **kwargs)
    return [name for update in graph.stream(initial_state(question, None, read_question=False), stream_mode="updates")
            for name in update]


# --- 1층 거절: 작업자 0회 ----------------------------------------------------------------------------------------


def test_keyword_refusal_does_not_call_the_second_layer_or_the_interpreter():
    rec, asked = Recorder(), []
    result = run(rec, KEYWORD_REFUSED, input_judge=judge("I6", log=asked))

    assert (result["verdict"].status, result["verdict"].rail) == ("REFUSED", "I1")
    assert rec.calls == [] and asked == []
    assert nodes_ran(rec, KEYWORD_REFUSED, input_judge=judge("I6")) == ["input_rail", "output_rail"]


# --- 2층 거절: 분석 결과는 버림 ------------------------------------------------------------------------------------


@pytest.mark.parametrize("as_of", [None, date(2025, 5, 1)])
def test_second_layer_refusal_leaves_no_interpretation_in_the_state(as_of):
    """2층이 거절하면 분석이 돌았어도 interpretation·as_of_start가 없고, as_of는 처음 값(화면 입력 또는 None) 그대로입니다."""
    rec = Recorder()
    result = run(rec, as_of=as_of, input_judge=judge("I6"))

    assert (result["verdict"].status, result["verdict"].rail) == ("REFUSED", "I6")
    assert result["verdict"].message  # 레일의 거절 문장
    assert rec.calls == ["interpret"]  # 동시에 돌았지만
    assert result.get("interpretation") is None and result.get("as_of_start") is None  # 결과는 남지 않음
    assert result["as_of"] == as_of
    assert "entry_interpret" not in result  # 합류만 읽는 내부 칸은 최종 결과에 나오지 않음
    assert not result.get("decisions")  # Supervisor·검색은 돌지 않음


def test_second_layer_refusal_skips_supervisor_and_search():
    names = nodes_ran(Recorder(), input_judge=judge("I5"))
    assert set(names[1:3]) == {"input_rail_llm", "interpret"}  # 동시에 돌아 순서는 실행마다 다를 수 있음
    assert names[0] == "input_rail" and names[3:] == ["input_join", "output_rail"]


# --- 2층 통과: 분석 결과를 적용하고 이어서 진행 ---------------------------------------------------------------------


def test_second_layer_pass_applies_the_interpretation_and_continues():
    rec = Recorder()
    result = run(rec, input_judge=judge(None))

    assert result["interpretation"].question_type == "status"
    assert result["as_of"] == date(2026, 1, 1)
    assert rec.calls == ["interpret", "search"]
    assert result["decisions"][0].point == "first_search"


def test_interpreter_hold_still_applies_when_the_second_layer_passes():
    """해석 실패(R1)·날짜 불명(R4) 보류는 합류에서 레일 판정 다음에 그대로 적용됩니다."""
    rec = Recorder(interpretation=Interpretation(failed=True),
                   interpret_verdict=Verdict(status="HOLD", hold_reasons=[ReasonCode.R1], message="해석 실패"))
    result = run(rec, input_judge=judge(None))

    assert (result["verdict"].status, result["verdict"].hold_reasons) == ("HOLD", [ReasonCode.R1])
    assert "search" not in rec.calls


def test_second_layer_refusal_wins_over_an_interpreter_hold():
    rec = Recorder(interpret_verdict=Verdict(status="HOLD", hold_reasons=[ReasonCode.R4]))
    result = run(rec, input_judge=judge("I2"))
    assert (result["verdict"].status, result["verdict"].rail) == ("REFUSED", "I2")


def test_second_layer_and_interpreter_run_at_the_same_time():
    """각 0.5초짜리 두 노드가 동시에 돌면 1초보다 훨씬 짧게 끝납니다(첫 실행의 NeMo 준비 시간은 빼고 잽니다)."""
    run(Recorder(), input_judge=judge("I6"))  # 준비
    start = time.time()
    run(Recorder(sleep=0.5), input_judge=judge("I6", sleep=0.5))
    assert time.time() - start < 0.9


# --- 2층이 꺼져 있으면 이전과 같다 --------------------------------------------------------------------------------


def test_without_the_second_layer_the_graph_is_unchanged():
    rec = Recorder()
    names = nodes_ran(rec)
    assert names[:2] == ["input_rail", "interpret"]
    assert "input_rail_llm" not in names and "input_join" not in names


def test_without_an_interpreter_there_is_no_parallel_entry():
    """질문 해석 노드가 없는 그래프(단어 규칙 check_as_of)는 2층이 있어도 이전처럼 한 줄로 돕니다."""
    nodes = Recorder().nodes()
    nodes.pop("interpret")
    graph = build_graph(nodes, supervise=True, input_judge=judge(None))
    names = [n for u in graph.stream(initial_state(QUESTION, date(2026, 1, 1)), stream_mode="updates") for n in u]
    assert names[:2] == ["input_rail", "check_as_of"]


def test_split_graph_also_uses_the_parallel_entry():
    """분해(결정 ④)를 켠 그래프에서도 진입은 같고, 2층 거절이면 분해하지 않고 끝납니다."""
    graph = build_graph(Recorder().nodes(), supervise=True, split=True, input_judge=judge("I6"), decompose=lambda q: [q])
    result = graph.invoke(initial_state(QUESTION, None, read_question=False))
    assert result["verdict"].rail == "I6" and not result.get("parts")


# --- judge_input -----------------------------------------------------------------------------------------------


def test_judge_input_maps_the_rail_id_to_the_rail_with_its_message():
    rail = judge_input(QUESTION, judge("I6"))
    assert rail is not None and rail.rail_id == "I6" and rail.message
    assert judge_input(QUESTION, judge(None)) is None
    assert judge_input(QUESTION, judge("X9")) is None  # 모르는 ID는 버림
    assert judge_input("   ", judge("I6")) is None
