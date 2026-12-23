import pytest

from eval import compare_no_gate as compare
from eval import inject_hallucinations as inject
from shared.contracts.schemas import Evidence, RetrievalResult
from shared.graph.law import ARTICLES


def test_gate2_blocks_every_injected_judgement_error():
    assert all(r.blocked for r in inject.judgement_results())


@pytest.mark.skipif(not ARTICLES.exists(), reason="원천 조문 파일이 없습니다")
def test_law_gate_blocks_forged_citations():
    assert all(r.blocked for r in inject.law_results() if r.group == inject.FORGED)


@pytest.mark.parametrize(
    ("expected", "actual", "wrong"),
    [("HOLD", "NOT_LISTED", True), ("BLOCKED", "NOT_LISTED", True), ("BLOCKED", "HOLD", False),
     ("BLOCKED", "BLOCKED", False), ("REFUSED", "HOLD", False), ("HOLD", None, False)],
)
def test_wrong_assertion_counts_only_answers_that_differ(expected, actual, wrong):
    assert compare.wrong_assertion(expected, actual) is wrong


def test_evidence_text_keeps_the_evidence_but_not_the_hold_signal():
    chunk = Evidence(evidence_id="E1", source="law_article", text="본문")
    retrieval = RetrievalResult(entities=[], match_tier=None, chunks=[chunk], paths=[], unmatched_mentions=["비타민C"])

    assert compare.evidence_text(retrieval) == "[E1] 본문"
    assert compare.evidence_text(None) == "(검색된 근거 없음)"
