"""검증 에이전트를 공유 fixture와 그 변형으로 단독 실행합니다.

fixture에는 판정을 넣지 않습니다(verdict는 null). 각 테스트는 입력만 바꾸고 판정은 코드가 계산합니다.
"""

import pytest

from members.verify.agent import DEFAULT_FIXTURE, load_state, main, verify_node
from members.verify.tools.check_claims import check_claims
from members.verify.tools.decide_hold import MAX_RETRIES
from shared.contracts.schemas import Evidence, ReasonCode


@pytest.fixture
def state():
    loaded = load_state(DEFAULT_FIXTURE)
    assert loaded["verdict"] is None
    return loaded


def _evidence(evidence_id: str, text: str, node_id: str = "fixture-ingredient-a") -> Evidence:
    return Evidence(evidence_id=evidence_id, source="notice", text=text, node_id=node_id)


def test_supported_draft_passes(state):
    """근거가 충분하면 보류 사유 없이 통과하고 verdict 칸만 돌려줍니다."""
    result = verify_node(state)

    assert set(result) == {"verdict"}
    verdict = result["verdict"]
    assert verdict.status == "BLOCKED"
    assert verdict.hold_reasons == []
    assert verdict.unsupported_claims == []


def test_unmatched_entity_holds_with_r1(state):
    state["retrieval"] = state["retrieval"].model_copy(update={"entities": [], "match_tier": None})

    verdict = verify_node(state)["verdict"]

    assert verdict.status == "HOLD"
    assert verdict.hold_reasons == [ReasonCode.R1]


@pytest.mark.parametrize(("retries", "status"), [(0, "RETRY"), (MAX_RETRIES, "HOLD")])
def test_missing_evidence_retries_then_holds_with_r2(state, retries, status):
    state["retrieval"] = state["retrieval"].model_copy(update={"chunks": []})
    state["retries"] = retries

    verdict = verify_node(state)["verdict"]

    assert verdict.status == status
    assert verdict.hold_reasons == [ReasonCode.R2]


@pytest.mark.parametrize(("retries", "status"), [(0, "RETRY"), (MAX_RETRIES, "HOLD")])
def test_unsupported_claim_is_reported_with_r5(state, retries, status):
    """근거에 없는 내용을 주장하면 그 주장을 돌려주고 재검색 뒤 보류합니다."""
    extra = "예시 성분 A는 2024년 4월 15일에 해제되었습니다."
    draft = state["draft"]
    state["draft"] = draft.model_copy(update={"claims": [*draft.claims, extra]})
    state["retries"] = retries

    verdict = verify_node(state)["verdict"]

    assert verdict.status == status
    assert verdict.hold_reasons == [ReasonCode.R5]
    assert verdict.unsupported_claims == [extra]


def test_citation_outside_retrieval_fails_r5(state):
    """검색 결과에 없는 근거를 인용하면 문장이 같아도 근거로 인정하지 않습니다."""
    draft = state["draft"]
    forged = draft.evidence_path[0].model_copy(update={"evidence_id": "FIXTURE-NOTICE-999"})
    state["draft"] = draft.model_copy(
        update={
            "evidence_path": [forged],
            "answer": draft.answer.replace("FIXTURE-NOTICE-001", "FIXTURE-NOTICE-999"),
        }
    )

    report = check_claims(state["draft"], state["retrieval"])
    verdict = verify_node(state)["verdict"]

    assert report.unknown_citations == ["FIXTURE-NOTICE-999"]
    assert verdict.status == "RETRY"
    assert verdict.hold_reasons == [ReasonCode.R5]
    assert verdict.unsupported_claims == state["draft"].claims


def test_unfilled_slot_fails_r5(state):
    draft = state["draft"]
    state["draft"] = draft.model_copy(update={"answer": draft.answer + " 공고번호는 {notice_no}입니다."})

    verdict = verify_node(state)["verdict"]

    assert verdict.status == "RETRY"
    assert verdict.hold_reasons == [ReasonCode.R5]


def test_conflicting_sources_hold_with_r6_even_if_not_cited(state):
    """같은 성분에 대해 두 근거의 호가 다르면, 초안이 한쪽만 인용해도 보류합니다."""
    law = _evidence("FIXTURE-LAW-001", "가상 조문입니다. 예시 성분 A는 제6호에 해당합니다.")
    data = _evidence("FIXTURE-DATA-001", "가상 목록입니다. 예시 성분 A의 지정 사유는 제7호입니다.")
    retrieval = state["retrieval"]
    state["retrieval"] = retrieval.model_copy(update={"chunks": [*retrieval.chunks, law, data]})

    verdict = verify_node(state)["verdict"]

    assert verdict.status == "HOLD"
    assert verdict.hold_reasons == [ReasonCode.R6]


def test_same_item_in_two_sources_is_not_conflict(state):
    law = _evidence("FIXTURE-LAW-001", "가상 조문입니다. 예시 성분 A는 제6호에 해당합니다.")
    data = _evidence("FIXTURE-DATA-001", "가상 목록입니다. 예시 성분 A의 지정 사유는 제6호입니다.")
    retrieval = state["retrieval"]
    state["retrieval"] = retrieval.model_copy(update={"chunks": [*retrieval.chunks, law, data]})

    assert verify_node(state)["verdict"].status == "BLOCKED"


def test_draft_without_claims_is_not_passed(state):
    state["draft"] = state["draft"].model_copy(update={"claims": []})

    verdict = verify_node(state)["verdict"]

    assert verdict.status == "RETRY"
    assert verdict.hold_reasons == [ReasonCode.R5]


def test_cli_prints_verdict(capsys):
    main([str(DEFAULT_FIXTURE)])

    assert '"status": "BLOCKED"' in capsys.readouterr().out
