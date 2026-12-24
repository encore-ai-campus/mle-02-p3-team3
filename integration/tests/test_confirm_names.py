"""이름 확정 결정(R1 → Supervisor)의 코드 검사와 그래프 연결을 가짜 LLM으로 확인합니다."""

from datetime import date

import pytest

from integration import confirm_names as module
from integration.confirm_names import confirm_names
from integration.supervisor import build_graph, initial_state
from members.search import confirm
from members.search.confirm import Candidate
from shared.contracts.schemas import (
    Draft,
    Interpretation,
    ReasonCode,
    RetrievalResult,
    Verdict,
)

GOOD = Candidate("ING-000001", "성분", "멜라토닌", "Melatonin", ["멜라토닌"], False)
TYPO = GOOD._replace(id="ING-000002", spellings=[])
BARRED = GOOD._replace(id="ING-000003", barred=True)
STATE = {"question": "멜라토닌 이거 별일 없겠죠?", "interpretation": Interpretation(included=["멜라토닌"])}


@pytest.fixture(autouse=True)
def candidates(monkeypatch):
    monkeypatch.setattr(module, "confirmation_candidates", lambda state: [GOOD, TYPO, BARRED])


def _answer(action="confirm", ids=("ING-000001",), unresolved=()):
    return lambda system, summary: {"action": action, "ids": list(ids), "unresolved": list(unresolved), "reason": "이유"}


def test_confirm_records_a_fallback_and_the_names_left_over():
    decision, ids, unresolved = confirm_names(STATE, _answer(unresolved=["미지물질"]))
    assert (decision.point, decision.action, decision.source) == ("gate1", "fallback", "llm")
    assert "멜라토닌" in decision.reason and "미지물질" in decision.reason
    assert (ids, unresolved) == (["ING-000001"], ["미지물질"])


@pytest.mark.parametrize("ids", [[], ["ING-999999"], ["ING-000002"], ["ING-000003"], ["ING-000001", "ING-000002"]])
def test_code_rejects_a_choice_outside_the_conditions(ids):
    """빈 목록, 후보 밖 ID, 글자가 다른 이름, 뺐다고 한 이름은 하나라도 섞이면 확정하지 않습니다."""
    decision, confirmed, _ = confirm_names(STATE, _answer(ids=ids))
    assert (decision.action, decision.source, confirmed) == ("hold", "rule", [])


@pytest.mark.parametrize("action", ["ask", "hold"])
def test_uncertain_choice_keeps_the_hold(action):
    decision, ids, _ = confirm_names(STATE, _answer(action))
    assert (decision.action, decision.source, ids) == ("hold", "llm", [])


def test_llm_failure_or_bad_format_keeps_the_hold():
    def broken(system, summary):
        raise RuntimeError

    for ask in (broken, lambda system, summary: {"action": "confirm"}):
        assert confirm_names(STATE, ask).decision.action == "hold"


@pytest.mark.parametrize("error", [None, OSError])
def test_no_candidates_means_no_llm_call(monkeypatch, error):
    def none(state):
        if error:
            raise error
        return []

    monkeypatch.setattr(module, "confirmation_candidates", none)
    assert confirm_names(STATE, lambda *args: pytest.fail("부르면 안 됩니다")).decision.action == "hold"


# --- 그래프 연결 ---------------------------------------------------------------------------------------------------


def _run(monkeypatch, ask_names, *, second=None, reasons=("R1",), read=None):
    """첫 Gate 1은 보류, 확정한 뒤의 Gate 1은 second(기본 통과)를 내는 그래프를 돌립니다."""
    calls = []
    empty = RetrievalResult(entities=[], match_tier=None, chunks=[], paths=[])

    def confirmed(state, ids, unresolved):
        calls.append(("confirmed", ids, unresolved))
        return {"retrieval": empty.model_copy(update={"entities": ids})}

    def search(state):
        calls.append("search")
        return {"retrieval": empty}

    def gate1(state):
        calls.append("gate1")
        if state["retries"]:
            return {"verdict": second}
        return {"verdict": Verdict(status="HOLD", hold_reasons=[ReasonCode(r) for r in reasons], message="처음 보류")}

    monkeypatch.setattr(confirm, "confirmed_search", confirmed)
    nodes = {
        "search": search, "gate1": gate1,
        "interpret": lambda s: {"interpretation": read or Interpretation(included=["멜라토닌"], question_type="status"), "verdict": None},
        "reasoning": lambda s: {"draft": Draft(answer="답", claims=[], evidence_path=[], as_of_used=date(2026, 12, 24))},
        "gate2": lambda s: {"verdict": Verdict(status="NOT_LISTED")},
    }
    graph = build_graph(nodes, supervise=True, ask_names=ask_names)
    return graph.invoke(initial_state(STATE["question"], read_question=False)), calls


def test_confirmed_name_is_searched_again_and_passes_both_gates(monkeypatch):
    result, calls = _run(monkeypatch, _answer(unresolved=["미지물질"]))
    assert calls == ["search", "gate1", ("confirmed", ["ING-000001"], ["미지물질"]), "gate1"]
    assert result["verdict"].status == "NOT_LISTED"
    assert result["retries"] == 1
    assert "confirmed" not in result  # 내부 칸은 결과에 나오지 않습니다


def test_hold_choice_keeps_the_gate1_verdict(monkeypatch):
    result, calls = _run(monkeypatch, _answer("ask"))
    assert calls == ["search", "gate1"]
    assert (result["verdict"].status, result["verdict"].message, result["retries"]) == ("HOLD", "처음 보류", 0)
    assert result["decisions"][-1].action == "hold"


def test_names_are_confirmed_only_once(monkeypatch):
    again = Verdict(status="HOLD", hold_reasons=[ReasonCode.R1])
    result, calls = _run(monkeypatch, _answer(), second=again)
    assert len(calls) == 4
    assert result["verdict"].hold_reasons == [ReasonCode.R1]


@pytest.mark.parametrize("case", [{"reasons": ("R3",)}, {"read": Interpretation(question_type="law")}])
def test_other_holds_and_law_questions_do_not_ask_for_names(monkeypatch, case):
    result, _ = _run(monkeypatch, lambda *args: pytest.fail("부르면 안 됩니다"), **case)
    assert result["verdict"].status == "HOLD"


def test_without_ask_names_r1_holds_at_once(monkeypatch):
    result, calls = _run(monkeypatch, None)
    assert calls == ["search", "gate1"]
    assert all(d.point != "gate1" for d in result["decisions"])


def test_ask_names_needs_the_supervisor():
    with pytest.raises(ValueError, match="supervise"):
        build_graph({}, ask_names=_answer())
