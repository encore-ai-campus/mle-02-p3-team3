"""구조 전환 제안(2026-12-19)으로 더한 계약 필드: 기본값이 기존 데이터를 깨지 않고, 새 값이 아직 판정을 바꾸지 않는지 확인합니다."""

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from members.verify.tools.check_claims import check_claims
from shared.contracts.schemas import (
    Claim,
    Decision,
    Draft,
    Evidence,
    Interpretation,
    RetrievalResult,
    Verdict,
)
from shared.contracts.state import GraphState

FIXTURES = Path(__file__).parents[1] / "shared" / "data" / "fixtures"


def test_new_fields_have_defaults_so_existing_data_still_validates():
    assert Interpretation().question_type == "unclear"
    retrieval = RetrievalResult(entities=[], match_tier=None, chunks=[], paths=[])
    assert retrieval.search_mode is None
    assert retrieval.fallback_used is False
    assert Claim(claim_id="c1", text="t", kind="status").quote is None


def test_existing_state_fixtures_still_validate_without_decisions():
    for name in ("state_after_search.json", "state_after_reasoning.json"):
        state = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        assert "decisions" not in state
        TypeAdapter(GraphState).validate_python(state)


def test_decisions_are_optional_and_validated():
    base = {"question": "q", "as_of": None, "retrieval": None, "draft": None, "verdict": None, "retries": 0, "rewrites": 0}
    decision = {"point": "gate1", "action": "fallback", "search_mode": "vector", "reason": "성분 미확정", "source": "llm"}

    state = TypeAdapter(GraphState).validate_python({**base, "decisions": [decision]})

    assert state["decisions"][0].action == "fallback"
    assert Decision(point="first_search", action="search", search_mode="graph").source == "rule"
    with pytest.raises(ValidationError):
        Decision(point="gate3", action="search")
    with pytest.raises(ValidationError):
        Decision(point="gate1", action="answer")  # Supervisor는 답변 확정을 고를 수 없다


def test_answered_status_and_question_types_are_accepted_but_unknown_values_are_not():
    assert Verdict(status="ANSWERED").status == "ANSWERED"
    for question_type in ("status", "basis", "law", "unclear"):
        assert Interpretation(question_type=question_type).question_type == question_type
    with pytest.raises(ValidationError):
        Interpretation(question_type="chat")
    with pytest.raises(ValidationError):
        Verdict(status="MAYBE")


def test_explanation_claims_are_rejected_by_gate2_until_the_verifier_supports_them():
    """검증이 설명 문장을 대조할 수 있게 되기 전에는, 이 종류가 들어와도 통과하지 않습니다."""
    evidence = Evidence(evidence_id="DOC-X-1", source="law_article", text="원문 구절")
    retrieval = RetrievalResult(entities=[], match_tier=None, chunks=[evidence], paths=[])
    claim = Claim(claim_id="c1", text="설명입니다", kind="explanation", evidence_ids=["DOC-X-1"], quote="원문 구절")
    draft = Draft(answer="설명입니다 [c1].", claims=[claim], evidence_path=[evidence], as_of_used=date(2026, 12, 19))

    report = check_claims(draft, retrieval, date(2026, 12, 19))

    assert not report.passed
    assert "문장 틀이 없는 유형" in (report.checks[0].note or "")


def test_unconfirmed_ingredients_default_empty_and_separate_from_unmatched_mentions():
    retrieval = RetrievalResult(entities=[], match_tier=None, chunks=[], paths=[])
    assert retrieval.unconfirmed_ingredients == []
    assert retrieval.unmatched_mentions == []
    both = RetrievalResult(
        entities=["ING-000200"], match_tier=None, chunks=[], paths=[], unmatched_mentions=["질문 속 이름"], unconfirmed_ingredients=["Agmatine"]
    )
    assert both.unmatched_mentions == ["질문 속 이름"]
    assert both.unconfirmed_ingredients == ["Agmatine"]


def test_link_claim_kind_and_sentence_template():
    from shared.answer import claim_sentence, product_link_sentence

    text = product_link_sentence("MFDS-PRD-1", "ING-000200")
    assert text == "제품 MFDS-PRD-1에는 성분 ING-000200이 포함되어 있는 것으로 확인되었습니다."
    claim = Claim(claim_id="c1", text=text, kind="link", evidence_ids=["MFDS-PRD-1"])
    assert claim_sentence(claim).endswith("[c1].")


def test_link_claim_is_rejected_until_verification_has_a_template():
    """계약만 더한 단계입니다. 검증이 link 문장 틀을 대조하기 전에는 link claim이 반려되어 답변으로 나가지 않습니다."""
    from members.verify.tools.check_claims import TEMPLATE_CHECKS

    assert "link" not in TEMPLATE_CHECKS
