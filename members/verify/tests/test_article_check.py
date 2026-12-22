"""Gate 2의 article 주장(규칙이 가리키는 상위 법 조문) 대조 (J1).

정답 문장은 검색 경로의 (rule_id, 조문 버전 ID)로 shared/answer.py의 article_sentence를 채워 만듭니다.
LLM·데이터베이스는 쓰지 않고 공통 fixture(state_after_search.json)를 씁니다.
"""

from datetime import date
from pathlib import Path

import pytest

from members.verify.agent import load_state
from members.verify.tools.check_claims import TEMPLATE_CHECKS, check_claims
from shared.answer import (
    article_sentence,
    compose_answer,
    rule_sentence,
    status_sentence,
)
from shared.contracts.schemas import Claim, Draft, Evidence

FIXTURE = Path(__file__).resolve().parents[3] / "shared/data/fixtures/state_after_search.json"
RULE, VERSION, CHUNK, ING = "44조의3①-2", "LAW-S01-0002-00-20240101", "DOC-MOLEG-s0c3d4-001", "ING-TEST-001"
AS_OF = date(2026, 12, 14)


@pytest.fixture
def retrieval():
    return load_state(FIXTURE)["retrieval"]


def _with_versions(retrieval, *version_ids):
    """경로 끝에 조문 버전 노드를 더합니다(Aura의 Rule-BASED_ON->Article-HAS_VERSION->ArticleVersion과 같은 모양)."""
    nodes = [
        Evidence(evidence_id=v, source="law_article", text=v, node_id=v, effective_date=date(2024, 1, 1))
        for v in version_ids
    ]
    path = retrieval.paths[0]
    return retrieval.model_copy(update={
        "nodes": [*retrieval.nodes, *nodes],
        "paths": [path.model_copy(update={"node_ids": [*path.node_ids, *version_ids]})],
    })


def _check(retrieval, text, evidence_ids, as_of=AS_OF):
    claims = [
        Claim(claim_id="c1", text=status_sentence(as_of, ING, "DESIGNATED"), kind="status", evidence_ids=[ING]),
        Claim(claim_id="c2", text=rule_sentence(ING, RULE), kind="rule", evidence_ids=[ING, RULE]),
        Claim(claim_id="c3", text=text, kind="article", evidence_ids=evidence_ids),
    ]
    draft = Draft(answer=compose_answer(claims), claims=claims, evidence_path=[], as_of_used=as_of)
    return check_claims(draft, retrieval, as_of)


def _note(report, claim_id="c3"):
    return next(c.note for c in report.checks if c.claim_id == claim_id) or ""


def test_article_has_a_template_check():
    """추론(#149)은 TEMPLATE_CHECKS에 article이 있을 때만 근거 답변에 조문 문장을 씁니다."""
    assert "article" in TEMPLATE_CHECKS


def test_article_sentence_from_the_path_is_supported(retrieval):
    report = _check(retrieval, article_sentence(RULE, VERSION), [RULE, VERSION])

    assert report.passed, [c.note for c in report.checks]


def test_named_article_version_is_supported(retrieval):
    version = "LAW-PHARM-제2조-ALL-20261112"
    report = _check(_with_versions(retrieval, version), article_sentence(RULE, version), [RULE, version])

    assert report.passed, [c.note for c in report.checks]


def test_reworded_article_sentence_is_rejected(retrieval):
    """틀과 다른 문장(유일한 근거라고 단정)은 반려합니다."""
    text = f"규칙 {RULE}의 상위 법 근거 조문은 {VERSION}입니다."

    report = _check(retrieval, text, [RULE, VERSION])

    assert report.unsupported_claims == ["c3"]
    assert "문장이 틀과 다름" in _note(report)


def test_article_must_cite_both_rule_and_version(retrieval):
    report = _check(retrieval, article_sentence(RULE, VERSION), [VERSION])

    assert report.unsupported_claims == ["c3"]
    assert "rule_id·조문 버전" in _note(report)


def test_law_chunk_on_the_path_is_not_an_article_version(retrieval):
    """경로에 있는 조문 청크(DOC-MOLEG-…)는 원문 조각이지 상위 법 조문 버전이 아닙니다."""
    report = _check(retrieval, article_sentence(RULE, CHUNK), [RULE, CHUNK])

    assert report.unsupported_claims == ["c3"]


def test_rule_cannot_be_its_own_article(retrieval):
    report = _check(retrieval, article_sentence(RULE, RULE), [RULE])

    assert report.unsupported_claims == ["c3"]


def test_version_from_another_path_is_rejected(retrieval):
    """검색 결과에 있어도 그 규칙의 경로에 없는 조문 버전은 그 규칙의 근거라고 말할 수 없습니다."""
    stray = Evidence(
        evidence_id="LAW-PHARM-제2조-ALL-20261112", source="law_article", text="약사법 제2조",
        node_id="LAW-PHARM-제2조-ALL-20261112", effective_date=date(2024, 1, 1),
    )
    retrieval = retrieval.model_copy(update={"nodes": [*retrieval.nodes, stray]})

    report = _check(retrieval, article_sentence(RULE, stray.evidence_id), [RULE, stray.evidence_id])

    assert report.unsupported_claims == ["c3"]
    assert "rule_id·조문 버전" in _note(report)


@pytest.mark.parametrize(
    "version",
    ["LAW-FOOD_SANIT-제2조-ALL-20261008", "LAW-HEALTH_FOOD-제3조-ALL-20261008"],
)
def test_article_cited_only_as_an_exclusion_is_rejected_even_on_the_path(retrieval, version):
    """Aura에는 ①-2 → 식품위생법 제2조·건강기능식품법 제3조가 BASED_ON으로 있지만, 원문은 이 둘을 '제외'로만 인용합니다(#147)."""
    report = _check(_with_versions(retrieval, version), article_sentence(RULE, version), [RULE, version])

    assert report.unsupported_claims == ["c3"]
    assert "제외·면제" in _note(report)


def test_article_of_a_released_designation_is_rejected(retrieval):
    """규칙 주장과 같이, 기준일에 유효한 지정 경로의 조문만 말할 수 있습니다(지정 전 기준일)."""
    before = date(2023, 1, 1)
    claims = [
        Claim(claim_id="c1", text=article_sentence(RULE, VERSION), kind="article", evidence_ids=[RULE, VERSION]),
    ]
    draft = Draft(answer=compose_answer(claims), claims=claims, evidence_path=[], as_of_used=before)

    report = check_claims(draft, retrieval, before)

    assert "c1" in report.unsupported_claims
    assert "기준일에 유효한" in _note(report, "c1")
