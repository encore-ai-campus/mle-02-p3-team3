"""질문 해석 노드와 오늘 결과 함께 표시를 가짜 LLM으로 확인합니다. 키와 네트워크가 필요 없습니다."""

from datetime import date

import pytest

from integration.supervisor import build_graph, initial_state
from members.reasoning.agent import (
    INTERPRET_FAILED_MESSAGE,
    interpret_node,
    today_note_node,
)
from members.reasoning.tools.compare_today import days_to_compare, today_notes
from members.reasoning.tools.resolve_as_of import days_mentioned
from shared.contracts.schemas import (
    Evidence,
    EvidencePath,
    PathEdge,
    ReasonCode,
    RetrievalResult,
    Verdict,
)

TODAY = date(2026, 12, 18)


def fake(ingredients=(), products=(), kind="none", text="", question_type="status"):
    answer = {
        "ingredients": [{"text": name, "use": use} for name, use in ingredients],
        "products": list(products),
        "time": {"type": kind, "text": text},
        "question_type": question_type,
    }
    return lambda system, question: answer


def blocked_since_feb_2026() -> RetrievalResult:
    """에보디아민이 2026-02-05부터 차단인 검색 결과입니다."""
    node = Evidence(evidence_id="ING-000200", source="block_ingredient", text="x", node_id="ING-000200")
    edge = PathEdge(ingredient_id="ING-000200", rule_id="44조의3①-2", relation="BLOCKED_BY", valid_from=date(2026, 2, 5))
    return RetrievalResult(
        entities=["ING-000200"], match_tier=1, chunks=[], nodes=[node],
        paths=[EvidencePath(node_ids=["ING-000200", "44조의3①-2"], edge=edge)],
    )


# --- 질문 해석 노드 -------------------------------------------------------------------------------------------------


def test_interpretation_and_basis_date_are_written_to_state():
    state = initial_state("2024년 4월 14일 기준 에보디아민은요?", read_question=False)

    update = interpret_node(state, fake([("에보디아민", "포함")], kind="date", text="2024년 4월 14일"), TODAY)

    assert update["as_of"] == date(2024, 4, 14)
    assert update["interpretation"].included == ["에보디아민"]
    assert update["verdict"] is None


def test_failure_holds_instead_of_guessing():
    def broken(system, question):
        raise RuntimeError("no key")

    update = interpret_node(initial_state("에보디아민 되나요?", read_question=False), broken, TODAY)

    assert update["interpretation"].failed
    assert update["verdict"].status == "HOLD"
    assert update["verdict"].hold_reasons == [ReasonCode.R1]
    assert update["verdict"].message == INTERPRET_FAILED_MESSAGE


def test_unreadable_date_asks_again():
    update = interpret_node(initial_state("작년에 에보디아민은요?", read_question=False), fake(kind="period", text="작년"), TODAY)

    assert update["as_of"] is None
    assert update["verdict"].hold_reasons == [ReasonCode.R4]


def test_date_typed_on_screen_wins_over_the_question():
    state = initial_state("2024년 4월 14일 기준 에보디아민은요?", read_question=False)
    state["as_of"] = date(2025, 1, 1)

    update = interpret_node(state, fake(kind="date", text="2024년 4월 14일"), TODAY)

    assert update["as_of"] == date(2025, 1, 1)


# --- 질문 속 날짜 읽기 ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("2026년 1월 15일에 본 제품 사도 되나요?", [date(2026, 1, 15)]),
        ("2024.4.14 기준 그리고 2025-03-01에 산 것", [date(2024, 4, 14), date(2025, 3, 1)]),
        ("2026년 1월에 산 거 지금 되나요?", [date(2026, 1, 1), date(2026, 1, 31)]),
        ("에보디아민 되나요?", []),
        ("유통기한 2027년 5월 3일인 제품 되나요?", []),
    ],
)
def test_days_mentioned_includes_dates_that_are_not_the_asked_time(question, expected):
    assert days_mentioned(question, TODAY) == expected


# --- 오늘 결과 함께 표시 --------------------------------------------------------------------------------------------


def test_note_when_the_question_date_differs_from_today():
    notes = today_notes(blocked_since_feb_2026(), [date(2026, 1, 15)], TODAY)

    assert notes == ["2026-01-15에는 성분 ING-000200은 지정 전 상태였지만, 오늘(2026-12-18)은 반입차단 대상입니다."]


def test_no_note_when_the_result_is_the_same_as_today():
    assert today_notes(blocked_since_feb_2026(), [date(2026, 6, 1)], TODAY) == []


def test_today_and_basis_dates_are_compared_even_if_the_llm_read_the_time_as_now():
    """질문에 날짜가 있는데 LLM이 now로 읽어 기준일이 오늘이 되어도, 질문 속 날짜와 비교합니다."""
    days = days_to_compare("2026년 1월 15일에 본 에보디아민 제품 사도 되나요?", TODAY, None, TODAY)

    assert days == [date(2026, 1, 15)]


def _state_with(verdict, question, as_of=TODAY, retrieval=None):
    state = initial_state(question)
    state.update(verdict=verdict, as_of=as_of, retrieval=retrieval if retrieval is not None else blocked_since_feb_2026())
    return state


def test_node_adds_the_note_to_warnings_without_changing_the_status():
    state = _state_with(Verdict(status="BLOCKED"), "2026년 1월 15일에 본 에보디아민 제품 사도 되나요?")

    verdict = today_note_node(state, TODAY)["verdict"]

    assert verdict.status == "BLOCKED"
    assert verdict.warnings == ["2026-01-15에는 성분 ING-000200은 지정 전 상태였지만, 오늘(2026-12-18)은 반입차단 대상입니다."]


@pytest.mark.parametrize("verdict", [None, Verdict(status="REFUSED")])
def test_node_does_nothing_without_a_verdict_to_annotate(verdict):
    assert today_note_node(_state_with(verdict, "2026년 1월 15일에 본 에보디아민"), TODAY) == {}


def test_node_does_nothing_when_the_question_has_no_other_day():
    assert today_note_node(_state_with(Verdict(status="BLOCKED"), "에보디아민 되나요?"), TODAY) == {}


def test_node_does_not_repeat_a_note_it_already_added():
    state = _state_with(Verdict(status="BLOCKED"), "2026년 1월 15일에 본 에보디아민 제품 사도 되나요?")
    once = today_note_node(state, TODAY)["verdict"]
    state["verdict"] = once

    assert today_note_node(state, TODAY) == {}


# --- 그래프 연결 ----------------------------------------------------------------------------------------------------


def _graph_nodes(interpret):
    gate = Verdict(status="BLOCKED")
    nodes = {
        "search": lambda s: {"retrieval": blocked_since_feb_2026()},
        "gate1": lambda s: {"verdict": None},
        "reasoning": lambda s: {"draft": None},
        "gate2": lambda s: {"verdict": gate},
    }
    return nodes | ({"interpret": interpret} if interpret else {})


def test_graph_uses_the_interpret_node_and_adds_the_note_at_the_end():
    interpret = lambda s: interpret_node(s, fake([("에보디아민", "포함")], kind="now", text="지금"), TODAY)
    question = "2026년 1월 15일에 본 에보디아민 제품 사도 되나요?"

    result = build_graph(_graph_nodes(interpret)).invoke(initial_state(question, read_question=False))

    assert result["interpretation"].included == ["에보디아민"]
    assert result["as_of"] == TODAY
    assert result["verdict"].status == "BLOCKED"
    assert any("지정 전 상태였지만" in w for w in result["verdict"].warnings)


def test_graph_stops_at_the_interpret_node_when_it_holds():
    def broken(system, question):
        raise RuntimeError("no key")

    interpret = lambda s: interpret_node(s, broken, TODAY)

    result = build_graph(_graph_nodes(interpret)).invoke(initial_state("에보디아민 되나요?", read_question=False))

    assert result["verdict"].status == "HOLD"
    assert result["verdict"].message == INTERPRET_FAILED_MESSAGE
    assert result["retrieval"] is None  # 검색까지 가지 않음


def test_state_started_without_reading_the_question_keeps_only_the_screen_date():
    question = "2026년 1월에 사 둔 에보디아민 제품 지금 가져와도 돼?"

    assert initial_state(question, read_question=False)["as_of"] is None
    assert initial_state(question, date(2025, 5, 5), read_question=False)["as_of"] == date(2025, 5, 5)


def test_period_in_the_question_is_read_by_the_interpret_node_not_by_the_initial_state():
    question = "2026년 1월은 어땠나요?"
    state = initial_state(question, read_question=False)

    update = interpret_node(state, fake(kind="period", text="2026년 1월"), TODAY)

    assert (update["as_of_start"], update["as_of"]) == (date(2026, 1, 1), date(2026, 1, 31))


def test_days_in_the_same_state_are_merged_into_one_sentence():
    notes = today_notes(blocked_since_feb_2026(), [date(2026, 1, 1), date(2026, 1, 31)], TODAY)

    assert notes == ["2026-01-01·2026-01-31에는 성분 ING-000200은 지정 전 상태였지만, 오늘(2026-12-18)은 반입차단 대상입니다."]


def test_question_type_is_written_to_the_interpretation_and_failure_leaves_it_unclear():
    state = initial_state("해제 기준이 뭐예요?", read_question=False)

    law = interpret_node(state, fake(question_type="law"), TODAY)
    assert law["interpretation"].question_type == "law"

    def broken(system, question):
        raise RuntimeError("no key")

    failed = interpret_node(state, broken, TODAY)
    assert failed["interpretation"].failed
    assert failed["interpretation"].question_type == "unclear"
