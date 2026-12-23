"""검증 에이전트를 공유 fixture와 그 변형으로 단독 실행합니다. 판정 기준은 기획서 수정본 4장입니다.

fixture에는 판정을 넣지 않습니다(verdict는 null). 각 테스트는 입력만 바꾸고 판정은 코드가 계산합니다.
"""

from datetime import date
from pathlib import Path

import pytest

from members.reasoning.agent import reasoning_node
from members.verify.agent import (
    DEFAULT_FIXTURE,
    gate1_node,
    gate2_node,
    load_state,
    main,
    verify_node,
)
from members.verify.tools.check_claims import check_claims
from members.verify.tools.decide_hold import (
    MAX_RETRIES,
    R4_PRODUCT_DATE_UNKNOWN,
    decide_gate1,
)
from shared.answer import compose_answer, status_sentence
from shared.contracts.schemas import Claim, EvidencePath, PathEdge, ReasonCode

HOLD_R4 = Path(__file__).parent / "fixtures" / "state_hold_r4.json"
D = date.fromisoformat


@pytest.fixture
def state():
    loaded = load_state(DEFAULT_FIXTURE)
    assert loaded["verdict"] is None
    return loaded


def _edge(state, **changes) -> EvidencePath:
    """첫 경로의 edge·경로 속성만 바꾼 복사본입니다."""
    path = state["retrieval"].paths[0]
    edge_changes = {k: v for k, v in changes.items() if k in PathEdge.model_fields}
    path_changes = {k: v for k, v in changes.items() if k not in PathEdge.model_fields}
    return path.model_copy(update={"edge": path.edge.model_copy(update=edge_changes), **path_changes})


def _with_paths(state, paths):
    state["retrieval"] = state["retrieval"].model_copy(update={"paths": paths})
    return state


def _with_claim(state, claim_id="c2", **changes):
    draft = state["draft"]
    claims = [c.model_copy(update=changes) if c.claim_id == claim_id else c for c in draft.claims]
    state["draft"] = draft.model_copy(update={"claims": claims, "answer": compose_answer(claims)})
    return state


def _with_answer(state, answer):
    state["draft"] = state["draft"].model_copy(update={"answer": answer})
    return state


def _verdict(state):
    return verify_node(state)["verdict"]


# --- 통과와 시점 -----------------------------------------------------------------


def test_supported_draft_passes_and_writes_only_verdict(state):
    result = verify_node(state)

    assert set(result) == {"verdict"}
    verdict = result["verdict"]
    assert verdict.status == "BLOCKED"
    assert verdict.hold_reasons == []
    assert verdict.unsupported_claims == []
    assert [c.claim_id for c in verdict.claim_checks] == ["c1", "c2"]
    assert all(c.supported for c in verdict.claim_checks)
    assert verdict.message is None


def test_stale_claim_on_revoked_ingredient_is_rewritten_once_then_held():
    """해제된 성분을 오늘도 차단이라고 쓴 초안: 상태 불일치라 재작성 1회, 다시 틀리면 보류(R5)."""
    state = load_state(HOLD_R4)

    first = _verdict(state)
    assert (first.status, first.hold_reasons) == ("RETRY", [ReasonCode.R5])
    assert first.unsupported_claims == ["c1"]
    assert "상태 불일치" in first.claim_checks[0].note

    state["rewrites"] = 1
    second = _verdict(state)
    assert (second.status, second.hold_reasons) == ("HOLD", [ReasonCode.R5])


def _revoked_state_with_claim(text, as_of=None):
    state = load_state(HOLD_R4)
    claims = [state["draft"].claims[0].model_copy(update={"text": text})]
    state["draft"] = state["draft"].model_copy(
        update={"claims": claims, "answer": compose_answer(claims)}
    )
    if as_of:
        state["as_of"] = as_of
    return state


def test_correct_answer_for_revoked_ingredient_is_answered_not_held():
    """수정본 10쪽 시점별 정답률: 해제 사실을 맞게 쓴 초안은 R4 보류가 아니라 답변입니다."""
    state = _revoked_state_with_claim("2026-12-14 기준 성분 ING-TEST-002은 반입차단 성분 지정이 해제되었습니다.")

    verdict = _verdict(state)

    assert verdict.status == "NOT_LISTED"
    assert verdict.hold_reasons == []
    assert verdict.claim_checks[0].supported
    assert "해제" in verdict.message


def test_correct_answer_before_designation_is_answered():
    """지정 전 날짜의 질문(제도 이전 문항)도 "그때는 차단 대상 아님"을 맞게 쓰면 답변입니다."""
    state = _revoked_state_with_claim("2023-07-02 기준 성분 ING-TEST-002은 아직 반입차단 성분으로 지정되지 않았습니다.", D("2023-07-02"))

    verdict = _verdict(state)

    assert verdict.status == "NOT_LISTED"
    assert "지정 전" in verdict.message


def test_designation_date_missing_is_ambiguous_r4(state):
    """R4 보류는 날짜로 판정할 수 없을 때만: 지정일이 비어 있으면 기준일 상태를 정할 수 없습니다."""
    _with_paths(state, [_edge(state, valid_from=None)])

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R4])


def test_validity_period_includes_revocation_day():
    """수정본 3장 Q2: valid_to >= 기준일. 해제일 당일까지 지정 중이고 다음 날부터 해제 상태입니다."""
    retrieval = load_state(HOLD_R4)["retrieval"]
    state_at = {d: decide_gate1(retrieval, D(d)).statuses for d in (
        "2023-07-02", "2023-07-03", "2024-04-15", "2024-04-16")}

    assert all(decide_gate1(retrieval, D(d)).outcome == "PASS" for d in state_at)
    assert set(state_at["2023-07-02"].values()) == {"NOT_YET_DESIGNATED"}
    assert set(state_at["2023-07-03"].values()) == {"DESIGNATED"}
    assert set(state_at["2024-04-15"].values()) == {"DESIGNATED"}
    assert set(state_at["2024-04-16"].values()) == {"REVOKED"}


def test_article_not_yet_in_force_is_r4(state):
    """지정 기간 안이어도 경로 위 법 조문의 시행일(2024-01-01) 전이면 R4입니다."""
    state["as_of"] = D("2023-12-31")

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R4])


def _with_law_end(state, effective_to):
    """경로 위 상위 법 조문 버전(시행 2024-01-01)에 종료일을 붙입니다."""
    retrieval = state["retrieval"]
    nodes = [n.model_copy(update={"effective_to": effective_to}) if n.evidence_id == "LAW-S01-0002-00-20240101" else n
             for n in retrieval.nodes]
    state["retrieval"] = retrieval.model_copy(update={"nodes": nodes})
    return state


def test_article_version_ended_before_as_of_is_r4(state):
    """종료일(미포함)이 기준일 이전이면 그 조문 버전은 현행이 아니라 R4입니다."""
    _with_law_end(state, D("2026-06-01"))

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R4])


@pytest.mark.parametrize(("effective_to", "status"), [(D("2026-12-14"), "HOLD"), (D("2026-12-15"), "BLOCKED"), (None, "BLOCKED")])
def test_article_effective_to_is_exclusive(state, effective_to, status):
    """기준일(2026-12-14)이 종료일과 같으면 이미 끝났고, 하루 전이면 아직 시행 중입니다."""
    _with_law_end(state, effective_to)

    assert _verdict(state).status == status


# --- Gate 1: R1·R2·R3·R6·R7 ------------------------------------------------------


@pytest.mark.parametrize(
    "update", [{"entities": []}, {"unmatched_mentions": ["Synepherine"]}], ids=["no-entity", "unmatched"]
)
def test_unmatched_ingredient_holds_immediately_with_r1(state, update):
    state["retrieval"] = state["retrieval"].model_copy(update=update)

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R1])
    assert verdict.message == "입력하신 성분명을 확인하지 못했습니다."


@pytest.mark.parametrize(("retries", "status"), [(0, "RETRY"), (MAX_RETRIES - 1, "RETRY"), (MAX_RETRIES, "HOLD")])
def test_no_path_retries_twice_then_holds_with_r2(state, retries, status):
    _with_paths(state, [])
    state["retries"] = retries

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == (status, [ReasonCode.R2])
    assert "지정 이력을 확인하지 못해" in verdict.message


def test_released_only_path_is_not_a_block_record(state):
    """RELEASED_BY만 있고 BLOCKED_BY가 없으면 지정 이력이 없는 것이라 R2입니다."""
    _with_paths(state, [_edge(state, relation="RELEASED_BY")])

    assert _verdict(state).hold_reasons == [ReasonCode.R2]


def test_conditional_ingredient_holds_with_condition_text(state):
    _with_paths(state, [_edge(state, condition_text="미니컵젤리에 한함")])

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R3])
    assert verdict.message == (
        "이 성분은 조건부 차단 대상입니다. 조건: 미니컵젤리에 한함 제품이 미니컵젤리인지 알려 주세요."
    )


def test_legal_rule_mismatch_is_r6_and_wins_over_r3(state):
    """법은 제6호, 데이터는 제7호: 두 근거를 나란히 보이고 보류. 조건이 함께 있어도 R6이 대표입니다."""
    _with_paths(state, [_edge(state, rule_id="44조의3①-7", legal_rule_id="44조의3①-6",
                              condition_text="예시 조건")])

    verdict = _verdict(state)

    assert verdict.hold_reasons == [ReasonCode.R6, ReasonCode.R3]
    assert "44조의3①-7" in verdict.message and "44조의3①-6" in verdict.message


def test_two_rules_active_at_once_is_r6_but_redesignation_is_not(state):
    registered = D("2025-06-01")  # 재지정일 뒤에 등록해 R7이 걸리지 않게 합니다
    first = _edge(state, valid_from=D("2023-01-01"), valid_to=D("2023-12-31"), product_registered_at=registered)
    again = _edge(state, valid_from=D("2025-01-01"), valid_to=None, product_registered_at=registered)
    other_rule = _edge(state, rule_id="44조의3①-3", product_registered_at=registered)

    assert decide_gate1(_with_paths(state, [first, again])["retrieval"], D("2026-12-14")).outcome == "PASS"
    state = load_state(DEFAULT_FIXTURE)
    state = _with_paths(state, [_edge(state, product_registered_at=registered), other_rule])
    assert decide_gate1(state["retrieval"], D("2026-12-14")).reasons == [ReasonCode.R6]


def test_product_registered_before_designation_is_r7(state):
    """등록일이 성분 지정일(2023-07-03)보다 이르면 R7입니다. 경계일을 코드에 두지 않고 데이터로 비교합니다."""
    _with_paths(state, [_edge(state, product_registered_at=D("2023-06-12"))])

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R7])
    assert "현행 성분 지정 전" in verdict.message


def test_redesignated_ingredient_compares_with_first_designation(state):
    """재지정된 성분: 첫 지정 기간에 등록한 제품은 제도 이전이 아니고, 첫 지정보다 먼저 등록하면 R7입니다."""
    first = {"valid_from": D("2023-07-03"), "valid_to": D("2024-04-15")}
    again = {"valid_from": D("2025-01-01"), "valid_to": None}
    as_of = D("2026-12-14")

    def paths_for(registered):
        return [_edge(state, product_registered_at=registered, **first),
                _edge(state, product_registered_at=registered, **again)]

    during_first = decide_gate1(_with_paths(state, paths_for(D("2024-02-01")))["retrieval"], as_of)
    before_first = decide_gate1(_with_paths(state, paths_for(D("2023-06-12")))["retrieval"], as_of)

    assert during_first.outcome == "PASS"
    assert before_first.reasons == [ReasonCode.R7]


def test_registered_on_designation_day_is_not_r7(state):
    _with_paths(state, [_edge(state, product_registered_at=D("2023-07-03"))])

    assert _verdict(state).status == "BLOCKED"


# --- Gate 1: 제품 시작 질문의 등록일 ----------------------------------------------
# 등록일이 없으면 R7(지정 전 등록)을 확인할 수 없습니다. 조용히 넘기면 지정 전 제품도 확정 답변이 됩니다.


def test_product_question_without_registered_date_is_r4(state):
    """fixture는 제품(MFDS-PRD-S001)에서 시작한 질문입니다. 등록일이 비면 확정하지 않습니다."""
    _with_paths(state, [_edge(state, product_registered_at=None)])

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R4])
    assert verdict.message == R4_PRODUCT_DATE_UNKNOWN


def test_product_question_detected_by_product_node_alone(state):
    """entities에 제품 ID가 없어도 검색 결과에 제품 노드가 있으면 제품 시작 질문입니다."""
    retrieval = state["retrieval"]
    state["retrieval"] = retrieval.model_copy(
        update={"entities": [e for e in retrieval.entities if not e.startswith("MFDS-PRD-")]})
    _with_paths(state, [_edge(state, product_registered_at=None)])

    assert _verdict(state).hold_reasons == [ReasonCode.R4]


def test_ingredient_question_without_registered_date_still_passes(state):
    """성분에서 시작한 질문은 등록일이 원래 없습니다. 제품 ID·제품 노드가 없으면 그대로 답변합니다."""
    retrieval = state["retrieval"]
    state["retrieval"] = retrieval.model_copy(update={
        "entities": [e for e in retrieval.entities if not e.startswith("MFDS-PRD-")],
        "nodes": [n for n in retrieval.nodes if n.source != "block_product"],
    })
    _with_paths(state, [_edge(state, product_registered_at=None)])

    assert decide_gate1(state["retrieval"], state["as_of"]).outcome == "PASS"


def test_product_question_with_registered_date_is_unchanged(state):
    """등록일이 있으면 지금처럼 R7만 비교합니다: 지정 뒤 등록은 통과, 지정 전 등록은 R7."""
    after = decide_gate1(_with_paths(state, [_edge(state, product_registered_at=D("2024-02-01"))])["retrieval"],
                         state["as_of"])
    before = decide_gate1(_with_paths(state, [_edge(state, product_registered_at=D("2023-06-12"))])["retrieval"],
                          state["as_of"])

    assert after.outcome == "PASS"
    assert before.reasons == [ReasonCode.R7]


@pytest.mark.parametrize("period", [{"valid_to": D("2025-01-01")}, {"valid_from": D("2027-01-01")}],
                         ids=["revoked", "not-yet"])
def test_product_without_date_is_not_held_when_nothing_is_active(state, period):
    """기준일에 지정 중인 성분이 없으면 R7을 볼 일이 없으므로 등록일이 없어도 보류하지 않습니다."""
    _with_paths(state, [_edge(state, product_registered_at=None, **period)])

    assert decide_gate1(state["retrieval"], state["as_of"]).outcome == "PASS"


def test_law_not_in_force_keeps_its_own_r4_message(state):
    """조문 시행 전 R4와 겹치면 조문 쪽 문장을 씁니다(날짜 문제가 더 근본적)."""
    _with_paths(state, [_edge(state, product_registered_at=None)])
    state["as_of"] = D("2023-12-31")

    verdict = _verdict(state)

    assert verdict.hold_reasons == [ReasonCode.R4]
    assert verdict.message == "질문하신 날짜에는 다른 기준이 적용됐습니다."


def test_gate1_hold_wins_over_bad_claims_but_reports_them(state):
    _with_paths(state, [_edge(state, condition_text="예시 조건")])
    _with_claim(state, text="성분 ING-TEST-001의 지정 근거 규칙은 44조의3①-6입니다.")

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R3])
    assert verdict.unsupported_claims == ["c2"]


# --- Gate 2: R5 ------------------------------------------------------------------


def test_citation_outside_retrieval_retries_then_holds_with_r5(state):
    _with_claim(state, evidence_ids=["ING-TEST-001", "44조의3①-2", "DOC-EX-999"])

    first = _verdict(state)
    state["rewrites"] = 1
    second = _verdict(state)

    assert (first.status, first.hold_reasons, first.unsupported_claims) == ("RETRY", [ReasonCode.R5], ["c2"])
    assert first.claim_checks[1].missing_ids == ["DOC-EX-999"]
    assert (second.status, second.hold_reasons) == ("HOLD", [ReasonCode.R5])
    assert second.message == "답변의 근거를 확인하지 못해 확정하지 않습니다."


def test_evidence_path_outside_retrieval_fails(state):
    draft = state["draft"]
    forged = draft.evidence_path[0].model_copy(update={"evidence_id": "MFDS-BLK-FAKE"})
    state["draft"] = draft.model_copy(update={"evidence_path": [forged]})

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])


def test_marker_without_claim_and_claim_without_marker_fail(state):
    draft = state["draft"]
    state["draft"] = draft.model_copy(update={"answer": draft.answer.replace("[c2]", "[c9]")})

    report = check_claims(state["draft"], state["retrieval"], state["as_of"])
    verdict = _verdict(state)

    notes = {c.claim_id: c.note for c in report.checks if not c.supported}
    assert set(notes) == {"c2", "c9"}
    assert verdict.unsupported_claims == ["c2", "c9"]
    assert verdict.hold_reasons == [ReasonCode.R5]


def test_fact_claim_without_evidence_fails(state):
    _with_claim(state, evidence_ids=[])
    assert _verdict(state).claim_checks[1].note == "근거 ID가 없음"


# --- Gate 2: kind=other는 정해진 안내 문구만 -------------------------------------


NOTICE = "자세한 내용은 식품안전나라에서 확인해 주세요"


@pytest.fixture
def allow_notice(monkeypatch):
    monkeypatch.setattr("shared.answer.ALLOWED_OTHER_TEXTS", frozenset({NOTICE}))


def _with_other(state, text, evidence_ids=()):
    other = Claim(claim_id="c5", text=text, kind="other", evidence_ids=list(evidence_ids))
    claims = [*state["draft"].claims, other]
    state["draft"] = state["draft"].model_copy(update={"claims": claims, "answer": compose_answer(claims)})
    return state


@pytest.mark.parametrize(
    "text", ["이 제품은 안전하므로 구매대행해도 됩니다", "식약처 허가를 받은 제품입니다", "기준일 안내입니다", ""]
)
def test_other_claim_outside_allowed_texts_is_unsupported(state, allow_notice, text):
    verdict = _verdict(_with_other(state, text))

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])
    assert verdict.unsupported_claims == ["c5"]
    assert "허용되지 않은 other 문구" in verdict.claim_checks[-1].note


@pytest.mark.parametrize("text", [NOTICE, f"{NOTICE}.", f"  {NOTICE.replace(' ', '  ')}  "])
def test_allowed_other_text_passes_regardless_of_period_and_spacing(state, allow_notice, text):
    assert _verdict(_with_other(state, text)).status == "BLOCKED"


@pytest.mark.parametrize(
    "text",
    [f"{NOTICE}. 이 제품은 구매대행해도 됩니다", f"이 제품은 안전합니다. {NOTICE}", NOTICE[:-3]],
    ids=["appended", "prepended", "truncated"],
)
def test_allowed_other_text_must_match_as_a_whole(state, allow_notice, text):
    """허용 문구를 품고 있는 것으로는 부족합니다. 문장 전체가 같아야 합니다."""
    assert _verdict(_with_other(state, text)).unsupported_claims == ["c5"]


def test_citing_evidence_does_not_allow_an_other_text(state, allow_notice):
    _with_other(state, "이 제품은 구매대행해도 됩니다", evidence_ids=state["draft"].claims[1].evidence_ids)

    assert _verdict(state).unsupported_claims == ["c5"]


def test_disallowed_other_text_holds_after_one_rewrite(state):
    _with_other(state, "이 제품은 안전하므로 구매대행해도 됩니다")
    state["rewrites"] = 1

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R5])


# --- Gate 2: 문장 틀 대조 --------------------------------------------------------
# status·rule 문장은 검색 결과와 기준일로 만든 정답 문장과 같아야 합니다. 틀이 없는 유형은 반려합니다.


ING, RULE = "ING-TEST-001", "44조의3①-2"
DESIGNATED = f"2026-12-14 기준 성분 {ING}은 반입차단 성분으로 지정되어 있습니다."
RULE_TEXT = f"성분 {ING}의 지정 근거 규칙은 {RULE}입니다."


def _check(state, claim_id):
    report = check_claims(state["draft"], state["retrieval"], state["as_of"])
    return next(c for c in report.checks if c.claim_id == claim_id)


@pytest.mark.parametrize(
    ("kind", "evidence_ids"),
    [("status", [ING]), ("rule", [ING, RULE]), ("date", [ING]),
     ("article", ["LAW-S01-0002-00-20240101"]), ("condition", [ING])],
)
def test_unrelated_sentence_is_unsupported_whatever_its_kind(state, kind, evidence_ids):
    """PR #26에서 남은 우회: 진짜 근거를 인용하고 유형 이름표만 바꿔 붙인 문장입니다."""
    extra = Claim(claim_id="c3", text="이 제품은 안전하므로 구매대행해도 됩니다", kind=kind, evidence_ids=evidence_ids)
    claims = [*state["draft"].claims, extra]
    state["draft"] = state["draft"].model_copy(update={"claims": claims, "answer": compose_answer(claims)})

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])
    assert verdict.unsupported_claims == ["c3"]


@pytest.mark.parametrize("kind", ["date", "condition"])  # article은 틀이 생겼습니다(test_article_check.py)
def test_kind_without_template_is_unsupported_even_with_a_true_sentence(state, kind):
    _with_claim(state, claim_id="c1", kind=kind)

    assert "문장 틀이 없는 유형" in _check(state, "c1").note


@pytest.mark.parametrize(
    "text",
    [
        DESIGNATED.replace("2026-12-14", "2026-12-13"),
        DESIGNATED.replace(ING, "ING-TEST-999"),
        DESIGNATED + " 그래도 구매대행해도 됩니다.",
        "다만 " + DESIGNATED,
        DESIGNATED.replace("지정되어 있습니다", "지정되어 있지 않습니다"),
        "샘플성분A는 반입차단 대상이 아닙니다",
    ],
    ids=["wrong-date", "wrong-ingredient", "appended", "prepended", "negated", "free-text"],
)
def test_status_sentence_must_match_the_template_and_its_values(state, text):
    _with_claim(state, claim_id="c1", text=text)

    check = _check(state, "c1")

    assert not check.supported
    assert "문장이 틀과 다름" in check.note


@pytest.mark.parametrize(
    ("phrase", "claimed"),
    [("반입차단 성분 지정이 해제되었습니다", "REVOKED"), ("아직 반입차단 성분으로 지정되지 않았습니다", "NOT_YET_DESIGNATED")],
)
def test_template_sentence_for_another_status_is_named_as_a_status_mismatch(state, phrase, claimed):
    _with_claim(state, claim_id="c1", text=f"2026-12-14 기준 성분 {ING}은 {phrase}.")

    assert _check(state, "c1").note == f"상태 불일치: 주장 {claimed}, 기준일 판정 DESIGNATED"


def test_status_expectation_follows_the_search_result(state):
    """같은 문장도 검색 결과의 해제일이 달라지면 틀린 문장이 됩니다."""
    assert _check(state, "c1").supported

    _with_paths(state, [_edge(state, valid_to=D("2025-01-01"))])

    assert "기준일 판정 REVOKED" in _check(state, "c1").note


def test_status_claim_must_cite_the_ingredient(state):
    _with_claim(state, claim_id="c1", evidence_ids=["MFDS-PRD-S001"])

    assert "성분 근거가 없음" in _check(state, "c1").note


@pytest.mark.parametrize("text", [DESIGNATED.rstrip("."), f"  {DESIGNATED.replace(' ', '  ')}  "])
def test_period_and_spacing_do_not_matter(state, text):
    _with_claim(state, claim_id="c1", text=text)

    assert _verdict(state).status == "BLOCKED"


@pytest.mark.parametrize(
    "text",
    [
        RULE_TEXT.replace("①-2", "①-6"),
        RULE_TEXT.replace("①-2", "②-2"),
        RULE_TEXT.replace(RULE, "제44조의3 제2항 제2호"),
        RULE_TEXT.replace(ING, "ING-TEST-999"),
        RULE_TEXT + " 따라서 소량은 반입할 수 있습니다.",
    ],
    ids=["wrong-item", "wrong-paragraph", "other-notation", "wrong-ingredient", "appended"],
)
def test_rule_sentence_must_match_the_template_and_its_values(state, text):
    _with_claim(state, text=text)

    check = _check(state, "c2")

    assert not check.supported
    assert check.note == f"문장이 틀과 다름: 기대 '{RULE_TEXT}'"


@pytest.mark.parametrize("evidence_ids", [[ING], [RULE], ["DOC-MFDS-s0a1b2-001"]])
def test_rule_claim_must_cite_both_the_ingredient_and_its_rule(state, evidence_ids):
    _with_claim(state, evidence_ids=evidence_ids)

    assert "rule_id 근거가 없음" in _check(state, "c2").note


def test_rule_of_an_ended_designation_cannot_be_given_as_the_basis(state):
    _with_paths(state, [_edge(state, valid_to=D("2025-01-01"))])

    assert "기준일에 유효한 지정 경로" in _check(state, "c2").note


def test_rule_sentence_cannot_borrow_another_ingredients_rule(state):
    """두 성분의 ID와 규칙을 모두 인용해도, 문장 안의 짝이 경로의 짝과 같아야 합니다."""
    other = {"ingredient_id": "ING-TEST-003", "rule_id": "44조의3①-7"}
    retrieval = state["retrieval"]
    nodes = [*retrieval.nodes]
    for node_id, source in [(other["ingredient_id"], "block_ingredient"), (other["rule_id"], "law_article")]:
        nodes.append(retrieval.nodes[0].model_copy(update={"evidence_id": node_id, "node_id": node_id, "source": source}))
    state["retrieval"] = retrieval.model_copy(update={"nodes": nodes, "paths": [retrieval.paths[0], _edge(state, **other)]})
    cited = [ING, RULE, *other.values()]

    _with_claim(state, text=f"성분 {ING}의 지정 근거 규칙은 44조의3①-7입니다.", evidence_ids=cited)
    assert not _check(state, "c2").supported

    _with_claim(state, text=RULE_TEXT, evidence_ids=cited)
    assert _check(state, "c2").supported


@pytest.mark.parametrize(
    ("changes", "kinds"),
    [({}, ["status", "rule"]),
     ({"valid_to": D("2025-01-01")}, ["status"]),
     ({"valid_from": D("2027-01-01")}, ["status"])],
    ids=["designated", "revoked", "not-yet"],
)
def test_every_sentence_the_writer_produces_is_supported(state, changes, kinds):
    """Writer와 shared/answer.py의 틀이 어긋나면 여기서 먼저 깨집니다."""
    _with_paths(state, [_edge(state, product_registered_at=None, **changes)])
    state.update(reasoning_node(state))

    report = check_claims(state["draft"], state["retrieval"], state["as_of"])

    assert [c.kind for c in state["draft"].claims] == kinds
    assert report.passed, report.checks


def test_notice_of_another_ingredient_is_unsupported_when_path_knows_its_notice(state):
    """경로가 공고 ID를 알려 주면 다른 공고를 인용한 주장은 R5 대상입니다."""
    other = state["retrieval"].chunks[0].model_copy(update={"evidence_id": "DOC-MFDS-other-001"})
    state["retrieval"] = state["retrieval"].model_copy(update={"chunks": [*state["retrieval"].chunks, other]})
    _with_claim(state, evidence_ids=[ING, RULE, "DOC-MFDS-other-001"])

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c2"]
    assert "지정 공고가 아님" in verdict.claim_checks[1].note


def test_notice_is_not_checked_when_path_has_no_notice_doc_id(state):
    """notice_doc_id가 비어 있으면 대조할 수 없으므로 기존처럼 통과합니다."""
    path = state["retrieval"].paths[0]
    edge = path.edge.model_copy(update={"notice_doc_id": None})
    other = state["retrieval"].chunks[0].model_copy(update={"evidence_id": "DOC-MFDS-other-001"})
    state["retrieval"] = state["retrieval"].model_copy(
        update={"paths": [path.model_copy(update={"edge": edge})], "chunks": [*state["retrieval"].chunks, other]}
    )
    _with_claim(state, evidence_ids=[ING, RULE, "DOC-MFDS-other-001"])

    assert _verdict(state).status == "BLOCKED"


def test_draft_without_claims_is_not_passed(state):
    state["draft"] = state["draft"].model_copy(update={"claims": [], "answer": "근거 없는 답변입니다"})

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])


def test_gate2_without_draft_is_not_passed(state):
    state["draft"] = None

    assert gate2_node(state)["verdict"].hold_reasons == [ReasonCode.R5]


# --- Gate 2: answer와 claims 일치 -------------------------------------------------


def test_compose_answer_puts_mark_before_period_and_joins_in_claim_order():
    claims = [
        Claim(claim_id="c1", text="첫 문장이다", kind="other"),
        Claim(claim_id="c2", text=" 둘째 문장이다. ", kind="other"),
    ]

    assert compose_answer(claims) == "첫 문장이다 [c1]. 둘째 문장이다 [c2]."


def test_answer_saying_the_opposite_of_its_claim_is_unsupported(state):
    """claims는 맞고 사용자에게 보이는 문장만 반대로 쓴 초안입니다."""
    claim = state["draft"].claims[0]
    _with_answer(state, state["draft"].answer.replace(claim.text.rstrip("."), "샘플제품A는 반입차단 대상이 아니다"))

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])
    assert verdict.unsupported_claims == ["c1"]
    assert "답변 문장이 claim 문장과 다름" in verdict.claim_checks[0].note


@pytest.mark.parametrize("where", ["before", "between", "after"])
def test_unmarked_sentence_in_answer_is_unsupported(state, where):
    extra = "이 제품은 안전하므로 구매대행해도 됩니다."
    answer = state["draft"].answer
    answer = {
        "before": f"{extra} {answer}",
        "between": answer.replace("[c1].", f"[c1]. {extra}"),
        "after": f"{answer} {extra}",
    }[where]
    _with_answer(state, answer)

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])
    assert verdict.unsupported_claims == ["answer"]
    assert extra in verdict.claim_checks[-1].note


def test_words_inserted_in_front_of_a_claim_sentence_are_unsupported(state):
    """claim 문장을 그대로 품고 있어도 앞에 말을 붙이면 뜻이 달라질 수 있습니다."""
    _with_answer(state, "다음은 사실이 아닙니다: " + state["draft"].answer)

    assert _verdict(state).unsupported_claims == ["answer"]


def test_sentences_out_of_claim_order_are_unsupported(state):
    _with_answer(state, compose_answer(list(reversed(state["draft"].claims))))

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["answer"]
    assert "순서" in verdict.claim_checks[-1].note


def test_repeated_claim_sentence_is_unsupported(state):
    first = compose_answer(state["draft"].claims[:1])
    _with_answer(state, f"{state['draft'].answer} {first}")

    assert _verdict(state).unsupported_claims == ["answer"]


@pytest.mark.parametrize("separator", ["\n", "\n\n", "  "])
def test_line_breaks_and_extra_spaces_between_sentences_pass(state, separator):
    """줄바꿈·공백 차이는 문장을 바꾸지 않으므로 재작성 사유가 아닙니다."""
    _with_answer(state, state["draft"].answer.replace("]. ", f"].{separator}"))

    assert _verdict(state).status == "BLOCKED"


def test_answer_mismatch_holds_after_one_rewrite(state):
    _with_answer(state, state["draft"].answer + " 안심하고 구매하세요.")
    state["rewrites"] = 1

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R5])


# --- Gate 2: 지정 중인 성분은 빠짐없이 말하기 -------------------------------------
# 문장 하나하나가 참이어도, 차단 성분을 빼고 해제된 성분만 말하면 읽는 사람은 사도 된다고 이해합니다.


B, RULE_B = "ING-TEST-009", "44조의3①-7"
ACTIVE = {"valid_from": D("2023-07-03"), "valid_to": None}
ENDED = {"valid_from": D("2023-07-03"), "valid_to": D("2025-01-01")}
FUTURE = {"valid_from": D("2027-01-01"), "valid_to": None}


def _with_two_ingredients(state, a, b):
    """fixture의 성분(ING)에 둘째 성분(B)을 더하고, 두 성분의 지정 기간을 a·b로 둡니다."""
    retrieval = state["retrieval"]
    nodes = [*retrieval.nodes]
    for node_id, original in [(B, ING), (RULE_B, RULE)]:
        node = next(n for n in retrieval.nodes if n.evidence_id == original)
        nodes.append(node.model_copy(update={"evidence_id": node_id, "node_id": node_id}))
    registered = D("2023-07-03")  # 두 성분 지정일과 같은 날: R7도, 등록일 없음 R4도 걸리지 않게 합니다
    first = _edge(state, product_registered_at=registered, **a)
    second = _edge(state, product_registered_at=registered, ingredient_id=B, rule_id=RULE_B, **b)
    swap = {ING: B, RULE: RULE_B}
    second = second.model_copy(update={"node_ids": [swap.get(i, i) for i in second.node_ids]})
    state["retrieval"] = retrieval.model_copy(
        update={"entities": [*retrieval.entities, B], "nodes": nodes, "paths": [first, second]}
    )
    return state


def _say(state, *statements):
    """(성분 ID, 상태) 목록대로 status 문장만 있는 초안을 만듭니다."""
    claims = [
        Claim(claim_id=f"c{n}", text=status_sentence(state["as_of"], ing, status), kind="status", evidence_ids=[ing])
        for n, (ing, status) in enumerate(statements, 1)
    ]
    state["draft"] = state["draft"].model_copy(update={"claims": claims, "answer": compose_answer(claims)})
    return state


def test_saying_only_the_revoked_ingredient_hides_a_blocked_one(state):
    _say(_with_two_ingredients(state, ACTIVE, ENDED), (B, "REVOKED"))

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])
    assert verdict.unsupported_claims == ["answer"]
    assert verdict.claim_checks[0].supported  # 쓴 문장 자체는 참입니다
    assert verdict.claim_checks[-1].note == f"지정 중인 성분의 상태 문장이 없음: 필요 '{DESIGNATED}'"


def test_missing_blocked_ingredient_holds_after_one_rewrite(state):
    _say(_with_two_ingredients(state, ACTIVE, ENDED), (B, "REVOKED"))
    state["rewrites"] = 1

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R5])


@pytest.mark.parametrize(("said", "missing"), [(ING, B), (B, ING)], ids=["second-missing", "first-missing"])
def test_every_blocked_ingredient_needs_its_own_sentence(state, said, missing):
    _say(_with_two_ingredients(state, ACTIVE, ACTIVE), (said, "DESIGNATED"))

    note = _check(state, "answer").note

    assert status_sentence(state["as_of"], missing, "DESIGNATED") in note
    assert status_sentence(state["as_of"], said, "DESIGNATED") not in note


def test_rule_sentence_alone_does_not_count_as_saying_it_is_blocked(state):
    claims = [state["draft"].claims[1].model_copy(update={"claim_id": "c1"})]
    state["draft"] = state["draft"].model_copy(update={"claims": claims, "answer": compose_answer(claims)})

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["answer"]


@pytest.mark.parametrize(("other", "status"), [(ENDED, "REVOKED"), (FUTURE, "NOT_YET_DESIGNATED")], ids=["revoked", "not-yet"])
def test_ingredient_that_is_not_blocked_may_be_left_out(state, other, status):
    _say(_with_two_ingredients(state, ACTIVE, other), (ING, "DESIGNATED"))

    assert _verdict(state).status == "BLOCKED"


@pytest.mark.parametrize("order", [1, -1], ids=["blocked-first", "blocked-last"])
def test_saying_both_passes_in_either_order(state, order):
    _say(_with_two_ingredients(state, ACTIVE, ENDED), *[(ING, "DESIGNATED"), (B, "REVOKED")][::order])

    assert _verdict(state).status == "BLOCKED"


def test_redesignated_ingredient_needs_one_sentence(state):
    _with_paths(state, [_edge(state, **ENDED), _edge(state, valid_from=D("2026-01-01"), valid_to=None)])
    _say(state, (ING, "DESIGNATED"))

    assert _verdict(state).status == "BLOCKED"


def test_missing_sentence_and_added_text_are_reported_together(state):
    _say(_with_two_ingredients(state, ACTIVE, ENDED), (B, "REVOKED"))
    _with_answer(state, state["draft"].answer + " 안심하고 구매하세요.")

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["answer"]
    assert "안심하고 구매하세요" in verdict.claim_checks[-1].note
    assert "지정 중인 성분의 상태 문장이 없음" in verdict.claim_checks[-1].note


def test_writer_states_every_blocked_ingredient(state):
    """Writer는 성분마다 status 문장을 만들므로, 이 규칙 때문에 막히지 않아야 합니다."""
    _with_two_ingredients(state, ACTIVE, ENDED)
    state.update(reasoning_node(state))

    report = check_claims(state["draft"], state["retrieval"], state["as_of"])

    assert [c.kind for c in state["draft"].claims].count("status") == 2
    assert report.passed, report.checks


# --- Gate 1: R2는 성분마다 ------------------------------------------------------
# 차단 성분의 경로만 검색에서 빠지고 해제된 성분의 경로만 오면, 경로가 '있기는 해서' 대상 아님으로 답할 수 있습니다.


def _without_path_of(state, ingredient):
    return _with_paths(state, [p for p in state["retrieval"].paths if p.edge.ingredient_id != ingredient])


@pytest.mark.parametrize(("retries", "status"), [(0, "RETRY"), (MAX_RETRIES - 1, "RETRY"), (MAX_RETRIES, "HOLD")])
def test_blocked_ingredient_without_path_is_not_answered_as_not_blocked(state, retries, status):
    _without_path_of(_with_two_ingredients(state, ACTIVE, ENDED), ING)
    _say(state, (B, "REVOKED"))
    state["retries"] = retries

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == (status, [ReasonCode.R2])
    assert "대상이 아닙니다" not in verdict.message


def test_ingredient_without_path_stops_before_the_writer(state):
    _without_path_of(_with_two_ingredients(state, ACTIVE, ENDED), ING)
    state["draft"] = None

    verdict = gate1_node(state)["verdict"]

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R2])


@pytest.mark.parametrize("found", [ACTIVE, ENDED, FUTURE], ids=["designated", "revoked", "not-yet"])
def test_missing_path_is_r2_whatever_the_other_ingredient_says(state, found):
    """수정본에는 일부 답변이 없어서, 찾은 성분이 차단 중이어도 나머지를 모르면 확정하지 않습니다."""
    _without_path_of(_with_two_ingredients(state, found, ACTIVE), B)

    result = decide_gate1(state["retrieval"], state["as_of"])

    assert (result.outcome, result.reasons) == ("RETRY", [ReasonCode.R2])


def test_released_only_path_of_one_ingredient_is_r2(state):
    _with_two_ingredients(state, ACTIVE, ENDED)
    first, second = state["retrieval"].paths
    released = second.model_copy(update={"edge": second.edge.model_copy(update={"relation": "RELEASED_BY"})})
    _with_paths(state, [first, released])

    assert decide_gate1(state["retrieval"], state["as_of"]).reasons == [ReasonCode.R2]


def test_ingredient_is_recognised_by_its_evidence_source_too(state):
    """ID 형식이 달라도 근거 종류가 반입차단 성분이면 성분으로 봅니다."""
    retrieval = state["retrieval"]
    node = next(n for n in retrieval.nodes if n.evidence_id == ING)
    other = node.model_copy(update={"evidence_id": "OTHER-1", "node_id": "OTHER-1"})
    state["retrieval"] = retrieval.model_copy(
        update={"entities": [*retrieval.entities, "OTHER-1"], "nodes": [*retrieval.nodes, other]}
    )

    assert decide_gate1(state["retrieval"], state["as_of"]).reasons == [ReasonCode.R2]


def test_product_entity_needs_no_path_of_its_own(state):
    retrieval = state["retrieval"]
    assert any(e.startswith("MFDS-PRD-") for e in retrieval.entities)

    assert decide_gate1(retrieval, state["as_of"]).outcome == "PASS"


@pytest.mark.parametrize(
    ("a", "b", "outcome"), [(ACTIVE, ACTIVE, "PASS"), (ACTIVE, ENDED, "PASS"), (ENDED, FUTURE, "PASS")],
    ids=["both-designated", "one-revoked", "none-designated"],
)
def test_every_ingredient_with_a_path_passes(state, a, b, outcome):
    _with_two_ingredients(state, a, b)

    assert decide_gate1(state["retrieval"], state["as_of"]).outcome == outcome


def test_other_hold_reason_stays_first_and_r2_is_added(state):
    _with_two_ingredients(state, ACTIVE, ENDED)
    first = state["retrieval"].paths[0].model_copy(update={"condition_text": "씨앗에 한함"})
    _with_paths(state, [first])

    result = decide_gate1(state["retrieval"], state["as_of"])

    assert (result.outcome, result.reasons) == ("HOLD", [ReasonCode.R3, ReasonCode.R2])
    assert "씨앗에 한함" in result.message


def test_unknown_designation_date_stays_r4_and_r2_is_added(state):
    _with_two_ingredients(state, {"valid_from": None, "valid_to": None}, ENDED)
    _without_path_of(state, B)

    result = decide_gate1(state["retrieval"], state["as_of"])

    assert (result.outcome, result.reasons) == ("HOLD", [ReasonCode.R4, ReasonCode.R2])


def test_listed_ingredient_without_any_path_is_not_called_unlisted(state):
    """목록에 있는 성분인데 '목록에는 없지만'이라고 안내하면 안 됩니다."""
    _with_paths(state, [])

    message = decide_gate1(state["retrieval"], state["as_of"]).message

    assert "목록에는 없지만" not in message
    assert "지정 이력을 확인하지 못해" in message


def test_no_ingredient_and_no_path_keeps_the_unlisted_message(state):
    retrieval = state["retrieval"]
    state["retrieval"] = retrieval.model_copy(update={"entities": ["MFDS-PRD-S001"], "nodes": [], "paths": []})

    assert "목록에는 없지만" in decide_gate1(state["retrieval"], state["as_of"]).message


# --- 초안 전 판정(수정본 흐름: Verifier → Writer) ---------------------------------


def test_gate1_before_draft_passes_without_verdict(state):
    state["draft"] = None

    assert verify_node(state) == {"verdict": None}
    assert gate1_node(state) == {"verdict": None}


def test_gate1_before_draft_still_retries_or_holds(state):
    state["draft"] = None
    _with_paths(state, [])

    first = gate1_node(state)["verdict"]
    state["retries"] = MAX_RETRIES
    last = gate1_node(state)["verdict"]

    assert (first.status, first.hold_reasons) == ("RETRY", [ReasonCode.R2])
    assert (last.status, last.hold_reasons) == ("HOLD", [ReasonCode.R2])


# --- 오지 않은 날짜 ---------------------------------------------------------------


@pytest.mark.parametrize("node", [gate1_node, gate2_node])
@pytest.mark.parametrize("changes", [{}, {"valid_to": D("2024-04-15")}], ids=["designated", "revoked"])
def test_future_as_of_is_held_r4_not_answered(state, node, changes):
    """앞으로 지정되거나 해제될 수 있어, 지금 데이터로 미래의 상태를 확정하지 않습니다."""
    _with_paths(state, [_edge(state, valid_from=D("2023-07-03"), **changes)])
    state["as_of"] = D("2028-03-01")

    verdict = node(state, today=D("2026-12-23"))["verdict"]

    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R4]
    assert "2028-03-01" in verdict.message and "2026-12-23" in verdict.message


def test_as_of_today_is_not_future(state):
    assert verify_node(state, today=state["as_of"])["verdict"].status == "BLOCKED"


def test_future_as_of_is_not_retried_when_no_path_was_found(state):
    _with_paths(state, [])
    state["as_of"] = D("2028-03-01")

    verdict = gate1_node(state, today=D("2026-12-23"))["verdict"]

    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R4]


def test_other_hold_reason_stays_first_for_future_as_of(state):
    """이름을 확인하지 못한 질문은 날짜보다 이름을 먼저 알려야 합니다."""
    state["retrieval"] = state["retrieval"].model_copy(update={"unmatched_mentions": ["모르는성분"]})
    state["as_of"] = D("2028-03-01")

    assert gate1_node(state, today=D("2026-12-23"))["verdict"].hold_reasons == [ReasonCode.R1]


# --- 180일 경고(수정본 8쪽: 출처 최종 갱신일 기준) ---------------------------------


def _with_source_date(state, source_updated_at):
    chunks = [state["retrieval"].chunks[0].model_copy(update={"source_updated_at": source_updated_at})]
    chunks += state["retrieval"].chunks[1:]
    state["retrieval"] = state["retrieval"].model_copy(update={"chunks": chunks})
    return state, state["retrieval"].chunks[0].evidence_id


def test_source_older_than_180_days_adds_reference_date_warning(state):
    state, evidence_id = _with_source_date(state, D("2026-06-01"))
    _with_claim(state, evidence_ids=[ING, RULE, evidence_id])  # 초안이 인용한 근거만 경고 대상입니다

    verdict = verify_node(state, today=D("2026-12-14"))["verdict"]

    assert verdict.status == "BLOCKED"
    assert len(verdict.warnings) == 1 and "자료 기준일 2026-06-01" in verdict.warnings[0]


def test_source_within_180_days_or_unknown_has_no_warning(state):
    state, _ = _with_source_date(state, D("2026-06-18"))  # 정확히 179일 전
    assert verify_node(state, today=D("2026-12-14"))["verdict"].warnings == []
    state, _ = _with_source_date(state, None)
    assert verify_node(state, today=D("2026-12-14"))["verdict"].warnings == []


def test_warning_is_kept_on_hold_verdict(state):
    state, _ = _with_source_date(state, D("2025-01-01"))
    state["draft"] = None
    _with_paths(state, [])

    verdict = gate1_node(state, today=D("2026-12-14"))["verdict"]

    assert verdict.status == "RETRY" and verdict.warnings


# --- 입출력 ----------------------------------------------------------------------


def test_node_accepts_plain_dict_state(state):
    plain = {
        "question": state["question"],
        "as_of": state["as_of"],
        "retrieval": state["retrieval"].model_dump(mode="json"),
        "draft": state["draft"].model_dump(mode="json"),
        "retries": 0,
        "rewrites": 0,
    }

    assert verify_node(plain)["verdict"].status == "BLOCKED"


def test_cli_prints_verdict(capsys):
    main([str(DEFAULT_FIXTURE)])
    assert '"status": "BLOCKED"' in capsys.readouterr().out

    main([str(HOLD_R4)])
    out = capsys.readouterr().out
    assert '"status": "RETRY"' in out and '"R5"' in out
