"""law 경로(법·제도 일반 질문)의 그래프 연결을 확인합니다. 검증 노드와 출력 레일은 실제 코드, 검색과 해석은 가짜입니다.

LLM·DB·키를 쓰지 않습니다. law Writer(LLM)는 아직 없어서 가짜 Writer를 꽂아 끝까지 가는 길을 확인합니다.
"""

from datetime import date
from functools import partial

import pytest

from integration.supervisor import build_graph, initial_state
from members.reasoning.agent import law_writer_node
from members.verify.agent import gate1_node, gate2_node
from members.verify.tools import check_law as check_law_module
from members.verify.tools.law_answer import NO_BASIS_MESSAGE
from shared.contracts.schemas import (
    Claim,
    Draft,
    Evidence,
    Interpretation,
    ReasonCode,
    RetrievalResult,
    Verdict,
)

AS_OF = date(2026, 12, 20)
CHUNK_ID = "DOC-MOLEG-aaaaaaaaaaaa-001"
TEXT = "제44조의3(지정 해제) ① 식품의약품안전처장은 다음 각 호의 어느 하나에 해당하는 경우에는 지정을 해제할 수 있다."
QUOTE = "식품의약품안전처장은 다음 각 호의 어느 하나에 해당하는 경우에는 지정을 해제할 수 있다."
GOOD = "지정 해제가 가능한 경우가 정해져 있습니다."
BAD = "180일 안에 해제할 수 있습니다."


def _retrieval(*, with_chunk=True):
    chunk = Evidence(
        evidence_id=CHUNK_ID, text=TEXT, source="law_article", url="https://www.law.go.kr/x",
        effective_date=date(2024, 1, 1), node_id="LAW-KEY-제44조의3-ALL-2024-01-01",
    )
    return RetrievalResult(entities=[], match_tier=None, chunks=[chunk] if with_chunk else [], nodes=[], paths=[])


def _writer(texts):
    """호출할 때마다 texts의 다음 설명으로 claim 하나를 만드는 가짜 Writer입니다."""
    calls = []

    def write(state, retrieval, as_of):
        text = texts[min(len(calls), len(texts) - 1)]
        calls.append(text)
        return [Claim(claim_id="c1", text=text, kind="explanation", evidence_ids=[CHUNK_ID], quote=QUOTE)]

    return write, calls


def _run(monkeypatch, *, write=None, with_chunk=True, supervise=False, question_type="law", forbid_law=False):
    monkeypatch.setattr(check_law_module, "approved_names", lambda: frozenset({"에보디아민"}))
    visited = []
    law_writer = partial(law_writer_node, write=write)

    def reasoning(state):
        visited.append("reasoning")
        return {"draft": Draft(answer="", claims=[], evidence_path=[], as_of_used=AS_OF)}

    def law(state):
        visited.append("law_writer")
        return law_writer(state)

    graph = build_graph(
        {
            "interpret": lambda s: {"interpretation": Interpretation(question_type=question_type), "as_of": AS_OF},
            "search": lambda s: {"retrieval": _retrieval(with_chunk=with_chunk)},
            "gate1": gate1_node,
            "reasoning": reasoning,
            "gate2": gate2_node,
            "law_writer": law,
        },
        supervise=supervise,
    )
    final = graph.invoke(initial_state("지정 해제는 어떤 경우에 하나요?", None, read_question=False))
    return final, visited


@pytest.mark.parametrize("supervise", [False, True])
def test_law_question_goes_through_law_writer_not_reasoning(monkeypatch, supervise):
    write, _ = _writer([GOOD])
    final, visited = _run(monkeypatch, write=write, supervise=supervise)
    assert visited == ["law_writer"]
    assert final["verdict"].status == "ANSWERED"


def test_law_question_without_a_writer_holds_with_no_basis(monkeypatch):
    """LLM Writer가 붙기 전: 빈 초안이 나가고 law 관문이 근거 없음(R2)으로 닫는다."""
    final, visited = _run(monkeypatch)
    assert visited == ["law_writer"]
    verdict = final["verdict"]
    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R2]
    assert verdict.message == NO_BASIS_MESSAGE


@pytest.mark.parametrize("supervise", [False, True])
def test_rewrite_returns_to_law_writer_once_then_answers(monkeypatch, supervise):
    write, calls = _writer([BAD, GOOD])
    final, visited = _run(monkeypatch, write=write, supervise=supervise)
    assert visited == ["law_writer", "law_writer"]
    assert calls == [BAD, GOOD]
    assert final["verdict"].status == "ANSWERED" and final["rewrites"] == 1


@pytest.mark.parametrize("supervise", [False, True])
def test_bad_explanation_twice_holds_r5(monkeypatch, supervise):
    write, _ = _writer([BAD])
    final, visited = _run(monkeypatch, write=write, supervise=supervise)
    assert visited == ["law_writer", "law_writer"]
    assert final["verdict"].status == "HOLD" and final["verdict"].hold_reasons == [ReasonCode.R5]


def test_supervisor_records_vector_first_for_law_question(monkeypatch):
    write, _ = _writer([GOOD])
    final, _ = _run(monkeypatch, write=write, supervise=True)
    first = final["decisions"][0]
    assert (first.point, first.action, first.search_mode) == ("first_search", "search", "vector")


def test_no_chunks_falls_back_once_then_holds_without_writing(monkeypatch):
    write, calls = _writer([GOOD])
    final, visited = _run(monkeypatch, write=write, with_chunk=False, supervise=True)
    assert visited == [] and calls == []
    assert final["verdict"].status == "HOLD" and final["verdict"].message == NO_BASIS_MESSAGE
    assert [(d.point, d.action, d.search_mode) for d in final["decisions"]][:2] == [
        ("first_search", "search", "vector"),
        ("gate1", "fallback", "hybrid"),
    ]


def test_status_question_still_uses_reasoning(monkeypatch):
    """성분이 있는 질문은 law 경로가 아니다."""
    monkeypatch.setattr(check_law_module, "approved_names", lambda: frozenset())
    visited = []

    def reasoning_stub(state):
        visited.append("reasoning")
        return {"draft": Draft(answer="", claims=[], evidence_path=[], as_of_used=AS_OF)}

    graph = build_graph(
        {
            "interpret": lambda s: {
                "interpretation": Interpretation(included=["에보디아민"], question_type="status"),
                "as_of": AS_OF,
            },
            "search": lambda s: {"retrieval": _retrieval()},
            "gate1": lambda s: {"verdict": None},
            "reasoning": reasoning_stub,
            "gate2": lambda s: {"verdict": Verdict(status="NOT_LISTED")},
            "law_writer": lambda s: pytest.fail("law Writer로 가면 안 됩니다"),
        }
    )
    final = graph.invoke(initial_state("에보디아민은?", None, read_question=False))
    assert visited == ["reasoning"] and final["verdict"].status == "NOT_LISTED"
