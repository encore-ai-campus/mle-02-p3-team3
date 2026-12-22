"""근거(basis) 답변의 상위 법 조문 주장(kind="article") 시험입니다. LLM·데이터베이스는 쓰지 않습니다."""

from datetime import date
from pathlib import Path

import pytest

from members.reasoning import agent
from members.reasoning.agent import reasoning_node
from members.reasoning.tools.assemble_path import assemble_path
from members.reasoning.tools.generate_answer import generate_answer
from members.verify.agent import gate2_node, load_state
from shared.answer import article_sentence, compose_answer
from shared.contracts.schemas import Evidence, Interpretation

FIXTURE = Path(__file__).resolve().parents[3] / "shared/data/fixtures/state_after_search.json"
RULE, VERSION, CHUNK = "44조의3①-2", "LAW-S01-0002-00-20240101", "DOC-MOLEG-s0c3d4-001"


def _state(question_type=None):
    state = load_state(FIXTURE)
    if question_type is not None:
        state["interpretation"] = Interpretation(included=["성분"], question_type=question_type)
    return state


def _draft(state, **kwargs):
    retrieval, as_of = state["retrieval"], state["as_of"]
    return generate_answer(retrieval, assemble_path(retrieval, as_of), as_of, **kwargs)


def _articles(draft):
    return [claim for claim in draft.claims if claim.kind == "article"]


def test_default_answer_has_no_article_claim():
    """기존 답변은 그대로입니다(상태·규칙 문장만)."""
    assert not _articles(_draft(_state()))


def test_article_claim_follows_the_rule_claim_with_the_version_not_the_chunk():
    draft = _draft(_state(), include_article=True)

    [claim] = _articles(draft)
    kinds = [c.kind for c in draft.claims]
    assert kinds.index("article") == kinds.index("rule") + 1
    assert claim.text == article_sentence(RULE, VERSION)
    assert claim.evidence_ids == [RULE, VERSION]  # 같은 경로의 조문 청크(DOC-MOLEG-…)는 상위 법 조문이 아닙니다
    assert VERSION in {e.evidence_id for e in draft.evidence_path}
    assert draft.answer == compose_answer(draft.claims)


def test_other_claims_are_unchanged_by_the_article_claim():
    without = _draft(_state())
    with_article = _draft(_state(), include_article=True)

    assert [c.text for c in with_article.claims if c.kind != "article"] == [c.text for c in without.claims]


def test_one_article_claim_per_version_and_one_rule_claim():
    state = _state()
    retrieval = state["retrieval"]
    second = Evidence(
        evidence_id="LAW-PHARM-제2조-ALL-20240101", source="law_article", text="약사법 제2조",
        node_id="LAW-PHARM-제2조-ALL-20240101", effective_date=date(2024, 1, 1),
    )
    path = retrieval.paths[0]
    state["retrieval"] = retrieval.model_copy(update={
        "nodes": [*retrieval.nodes, second],
        "paths": [path, path.model_copy(update={"node_ids": [*path.node_ids[:3], second.evidence_id]})],
    })

    draft = _draft(state, include_article=True)

    assert [c.kind for c in draft.claims].count("rule") == 1
    assert [c.evidence_ids for c in _articles(draft)] == [[RULE, VERSION], [RULE, second.evidence_id]]
    assert _articles(draft)[1].text == article_sentence(RULE, second.evidence_id)  # 모르는 형식이 아니면 법령명이 붙습니다
    assert "약사법 제2조" in _articles(draft)[1].text


def test_articles_the_rule_cites_only_as_exclusions_are_not_written_as_basis():
    """①-2는 식품위생법 제2조·건강기능식품법 제3조를 "제외"로만 인용합니다. 경로에 있어도 근거 문장으로 쓰지 않습니다(#147 리뷰)."""
    state = _state()
    retrieval = state["retrieval"]
    excluded = [
        Evidence(evidence_id=f"LAW-{key}-{article}-ALL-20240101", source="law_article", text=f"{key} {article}",
                 node_id=f"LAW-{key}-{article}-ALL-20240101", effective_date=date(2024, 1, 1))
        for key, article in (("FOOD_SANIT", "제2조"), ("HEALTH_FOOD", "제3조"))
    ]
    path = retrieval.paths[0]
    state["retrieval"] = retrieval.model_copy(update={
        "nodes": [*retrieval.nodes, *excluded],
        "paths": [path.model_copy(update={"node_ids": [*path.node_ids, *(e.evidence_id for e in excluded)]})],
    })

    draft = _draft(state, include_article=True)

    assert [c.evidence_ids for c in _articles(draft)] == [[RULE, VERSION]]


def test_incomplete_path_still_gives_an_empty_draft():
    state = _state()
    retrieval = state["retrieval"]
    state["retrieval"] = retrieval.model_copy(update={"chunks": []})

    assert _draft(state, include_article=True).claims == []


# --- reasoning_node: 근거 질문이고 Gate 2가 대조할 수 있을 때만 씁니다 -----------------------------------------------


@pytest.fixture
def gate2_checks_article(monkeypatch):
    monkeypatch.setitem(agent.TEMPLATE_CHECKS, "article", lambda *args: [])


@pytest.mark.parametrize(("question_type", "expected"), [("basis", 1), ("status", 0), ("law", 0), ("unclear", 0), (None, 0)])
def test_node_writes_article_only_for_basis_questions(gate2_checks_article, question_type, expected):
    assert len(_articles(reasoning_node(_state(question_type))["draft"])) == expected


def test_node_does_not_write_article_until_gate2_can_check_it(monkeypatch):
    """검증이 article 문장 틀을 대조하지 못하면 근거 질문도 쓰지 않습니다(쓰면 답변이 모두 반려됩니다).

    Gate 2에 article 대조가 생긴 뒤(J1)에도 이 조건이 지켜지는지 보려고, 대조가 없는 상태를 직접 만듭니다.
    """
    monkeypatch.delitem(agent.TEMPLATE_CHECKS, "article", raising=False)
    assert not _articles(reasoning_node(_state("basis"))["draft"])


def test_node_writes_article_for_basis_now_that_gate2_checks_it():
    """J1로 Gate 2가 article을 대조하므로, 근거 질문 답변에는 조문 문장이 나오고 Gate 2를 통과합니다."""
    state = _state("basis")
    state.update(reasoning_node(state))

    assert len(_articles(state["draft"])) == 1
    assert gate2_node(state)["verdict"].status == "BLOCKED"


def test_node_reads_a_serialized_interpretation(gate2_checks_article):
    state = _state()
    state["interpretation"] = {"included": ["성분"], "question_type": "basis"}

    assert len(_articles(reasoning_node(state)["draft"])) == 1


def test_basis_answer_with_article_passes_the_real_gate2_once_it_can_check_the_claim(gate2_checks_article):
    """인용 ID, [claim_id] 표시, 문장 순서는 실제 Gate 2가 봅니다. 문장 틀 대조(J1)만 가짜입니다."""
    state = _state("basis")
    state.update(reasoning_node(state))

    verdict = gate2_node(state)["verdict"]

    assert _articles(state["draft"])
    assert verdict.status == "BLOCKED"
    assert all(check.supported for check in verdict.claim_checks)
