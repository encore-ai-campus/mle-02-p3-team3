"""검증 에이전트를 공유 fixture와 그 변형으로 단독 실행합니다. 판정 기준은 기획서 수정본 4장입니다.

fixture에는 판정을 넣지 않습니다(verdict는 null). 각 테스트는 입력만 바꾸고 판정은 코드가 계산합니다.
"""

from datetime import date
from pathlib import Path

import pytest

from members.verify.agent import (
    DEFAULT_FIXTURE,
    gate1_node,
    gate2_node,
    load_state,
    main,
    verify_node,
)
from members.verify.tools.check_claims import check_claims
from members.verify.tools.decide_hold import MAX_RETRIES, decide_gate1
from shared.answer import compose_answer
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
    assert [c.claim_id for c in verdict.claim_checks] == ["c1", "c2", "c3", "c4"]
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
    state = _revoked_state_with_claim("라즈베리 케톤은 2024-04-15에 해제되어 현재는 반입차단 대상이 아니다")

    verdict = _verdict(state)

    assert verdict.status == "NOT_LISTED"
    assert verdict.hold_reasons == []
    assert verdict.claim_checks[0].supported
    assert "해제" in verdict.message


def test_correct_answer_before_designation_is_answered():
    """지정 전 날짜의 질문(제도 이전 문항)도 "그때는 차단 대상 아님"을 맞게 쓰면 답변입니다."""
    state = _revoked_state_with_claim("라즈베리 케톤은 2023-07-03 지정 전이라 반입차단 대상이 아니었다", D("2023-07-02"))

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
    assert "보장되지는 않습니다" in verdict.message


def test_released_only_path_is_not_a_block_record(state):
    """RELEASED_BY만 있고 BLOCKED_BY가 없으면 지정 이력이 없는 것이라 R2입니다."""
    _with_paths(state, [_edge(state, relation="RELEASED_BY")])

    assert _verdict(state).hold_reasons == [ReasonCode.R2]


def test_conditional_ingredient_holds_with_condition_text(state):
    _with_paths(state, [_edge(state, condition_text="미니컵젤리에 한함")])

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R3])
    assert verdict.message == "이 성분은 조건부 차단 대상입니다. 조건: 미니컵젤리에 한함"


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


def test_gate1_hold_wins_over_bad_claims_but_reports_them(state):
    _with_paths(state, [_edge(state, condition_text="예시 조건")])
    _with_claim(state, text="샘플성분A는 2023-07-04에 지정됐다")

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", [ReasonCode.R3])
    assert verdict.unsupported_claims == ["c2"]


# --- Gate 2: R5 ------------------------------------------------------------------


def test_citation_outside_retrieval_retries_then_holds_with_r5(state):
    _with_claim(state, evidence_ids=["MFDS-BLK-S001", "DOC-EX-999"])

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
    state["draft"] = draft.model_copy(update={"answer": draft.answer.replace("[c4]", "[c9]")})

    report = check_claims(state["draft"], state["retrieval"], state["as_of"])
    verdict = _verdict(state)

    notes = {c.claim_id: c.note for c in report.checks if not c.supported}
    assert set(notes) == {"c4", "c9"}
    assert verdict.unsupported_claims == ["c4", "c9"]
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


def test_wrong_date_in_claim_is_unsupported(state):
    _with_claim(state, text="샘플성분A는 2023-07-04에 반입차단 성분으로 지정됐다")

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c2"]
    assert "날짜 불일치: 2023-07-04" in verdict.claim_checks[1].note


def test_notice_of_another_ingredient_is_unsupported_when_path_knows_its_notice(state):
    """경로가 공고 ID를 알려 주면 다른 공고를 인용한 주장은 R5 대상입니다."""
    other = state["retrieval"].chunks[0].model_copy(update={"evidence_id": "DOC-MFDS-other-001"})
    state["retrieval"] = state["retrieval"].model_copy(update={"chunks": [*state["retrieval"].chunks, other]})
    _with_claim(state, claim_id="c3", evidence_ids=["44조의3①-2", "DOC-MFDS-other-001"])

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c3"]
    assert "지정 공고가 아님" in verdict.claim_checks[2].note


def test_notice_is_not_checked_when_path_has_no_notice_doc_id(state):
    """notice_doc_id가 비어 있으면 대조할 수 없으므로 기존처럼 통과합니다."""
    path = state["retrieval"].paths[0]
    edge = path.edge.model_copy(update={"notice_doc_id": None})
    other = state["retrieval"].chunks[0].model_copy(update={"evidence_id": "DOC-MFDS-other-001"})
    state["retrieval"] = state["retrieval"].model_copy(
        update={"paths": [path.model_copy(update={"edge": edge})], "chunks": [*state["retrieval"].chunks, other]}
    )
    _with_claim(state, claim_id="c3", evidence_ids=["44조의3①-2", "DOC-MFDS-other-001"])

    assert _verdict(state).status == "BLOCKED"


def test_rule_claim_must_cite_a_rule_node(state):
    """호 주장이 공고 청크만 인용하면 근거 종류가 맞지 않습니다."""
    _with_claim(state, claim_id="c3", evidence_ids=["DOC-MFDS-s0a1b2-001"])

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c3"]
    assert "rule_id" in verdict.claim_checks[2].note


def test_status_claim_must_match_status_at_as_of(state):
    _with_claim(state, claim_id="c1", text="샘플제품A는 반입차단 대상이 아니다")

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c1"]
    assert "상태 불일치" in verdict.claim_checks[0].note


def test_draft_without_claims_is_not_passed(state):
    state["draft"] = state["draft"].model_copy(update={"claims": [], "answer": "근거 없는 답변입니다"})

    verdict = _verdict(state)

    assert (verdict.status, verdict.hold_reasons) == ("RETRY", [ReasonCode.R5])


def test_gate2_without_draft_is_not_passed(state):
    state["draft"] = None

    assert gate2_node(state)["verdict"].hold_reasons == [ReasonCode.R5]


@pytest.mark.parametrize(
    "text",
    ["반입차단 대상이 아닙니다", "반입차단 대상 아님", "반입차단 대상이 아닌 제품이다", "차단 대상이 없다", "지정된 적이 없다"],
)
def test_negated_status_forms_are_read_as_not_blocked(state, text):
    """지정 중인 제품을 어떤 부정 표현으로든 차단 아님이라고 쓰면 통과시키지 않습니다."""
    _with_claim(state, claim_id="c1", text=f"샘플제품A는 {text}")

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c1"]
    assert "주장 NOT_BLOCKED" in verdict.claim_checks[0].note


@pytest.mark.parametrize(
    "text",
    ["해제되지 않아 현재도 반입차단 제품이다", "해제 이력이 없는 반입차단 제품이다", "해제된 적 없다", "지정이 해제되지 않았다"],
)
def test_negated_release_is_read_as_designated(state, text):
    """"해제"라는 낱말이 있어도 해제되지 않았다는 문장은 지정 중 주장입니다."""
    _with_claim(state, claim_id="c1", text=f"샘플제품A는 {text}")

    assert _verdict(state).status == "BLOCKED"


@pytest.mark.parametrize("written", ["2023년 7월 4일", "2023.07.04", "2023. 7. 4.", "2023/07/04"])
def test_wrong_date_is_unsupported_in_any_common_notation(state, written):
    _with_claim(state, text=f"샘플성분A는 {written}에 반입차단 성분으로 지정됐다")

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c2"]
    assert "날짜 불일치" in verdict.claim_checks[1].note


@pytest.mark.parametrize("written", ["2023년 7월 3일", "2023.07.03", "2023. 7. 3.", "2023/07/03"])
def test_right_date_passes_in_any_common_notation(state, written):
    _with_claim(state, text=f"샘플성분A는 {written}에 반입차단 성분으로 지정됐다")

    assert _verdict(state).status == "BLOCKED"


@pytest.mark.parametrize("written", ["2023-02-30", "2023년 13월 1일"])
def test_impossible_date_is_unsupported_instead_of_crashing(state, written):
    _with_claim(state, text=f"샘플성분A는 {written}에 반입차단 성분으로 지정됐다")

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c2"]
    assert "없는 날짜" in verdict.claim_checks[1].note


@pytest.mark.parametrize("text", ["지정 근거는 제44조의3 제1항제6호다", "지정 근거는 제2호와 제6호다"])
def test_rule_claim_with_wrong_item_number_is_unsupported(state, text):
    """맞는 호 노드를 인용해도 문장에 쓴 호 번호가 다르면 통과시키지 않습니다."""
    _with_claim(state, claim_id="c3", text=text)

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c3"]
    assert "호 불일치" in verdict.claim_checks[2].note


@pytest.mark.parametrize("text", ["지정 근거는 제44조의3 제1항 제 2 호다", "지정 근거는 시행규칙의 해당 호다"])
def test_rule_claim_with_right_or_no_item_number_passes(state, text):
    _with_claim(state, claim_id="c3", text=text)

    assert _verdict(state).status == "BLOCKED"


@pytest.mark.parametrize(
    "text",
    ["지정 근거는 제44조의3 제2항 제2호다", "지정 근거는 44조의3②-2다", "지정 근거는 제44조의3 제2항이다",
     "지정 근거는 제1항제2호와 제2항제2호다"],
)
def test_rule_claim_with_wrong_paragraph_is_unsupported(state, text):
    """호 번호가 같아도 문장에 적은 항이 인용한 rule_id의 항과 다르면 통과시키지 않습니다."""
    _with_claim(state, claim_id="c3", text=text)

    verdict = _verdict(state)

    assert verdict.unsupported_claims == ["c3"]
    assert "항 불일치" in verdict.claim_checks[2].note


@pytest.mark.parametrize(
    "text",
    ["지정 근거는 44조의3①-2다", "지정 근거는 제44조의3 제 1 항의 제 2 호다", "지정 근거는 제44조의3 제1항이다", "지정 근거는 제2호다"],
)
def test_rule_claim_with_right_or_no_paragraph_passes(state, text):
    _with_claim(state, claim_id="c3", text=text)

    assert _verdict(state).status == "BLOCKED"


@pytest.mark.parametrize(("text", "supported"), [("제1항제2호와 제2항제3호", True), ("제1항제3호", False)])
def test_paragraph_and_item_are_compared_as_a_pair(state, text, supported):
    """호 노드를 둘 인용했을 때, 한쪽의 항과 다른 쪽의 호를 섞어 쓴 문장은 막습니다."""
    retrieval = state["retrieval"]
    other = next(n for n in retrieval.nodes if n.evidence_id == "44조의3①-2").model_copy(
        update={"evidence_id": "44조의3②-3", "node_id": "44조의3②-3"}
    )
    state["retrieval"] = retrieval.model_copy(
        update={"nodes": [*retrieval.nodes, other], "paths": [retrieval.paths[0], _edge(state, rule_id="44조의3②-3")]}
    )
    _with_claim(state, claim_id="c3", text=text, evidence_ids=["44조의3①-2", "44조의3②-3"])

    report = check_claims(state["draft"], state["retrieval"], state["as_of"])

    assert report.checks[2].supported is supported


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
    _with_answer(state, state["draft"].answer.replace(claim.text, "샘플제품A는 반입차단 대상이 아니다"))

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


# --- 180일 경고(수정본 8쪽: 출처 최종 갱신일 기준) ---------------------------------


def _with_source_date(state, source_updated_at):
    chunks = [state["retrieval"].chunks[0].model_copy(update={"source_updated_at": source_updated_at})]
    chunks += state["retrieval"].chunks[1:]
    state["retrieval"] = state["retrieval"].model_copy(update={"chunks": chunks})
    return state, state["retrieval"].chunks[0].evidence_id


def test_source_older_than_180_days_adds_reference_date_warning(state):
    state, evidence_id = _with_source_date(state, D("2026-06-01"))
    cited = {i for c in state["draft"].claims for i in c.evidence_ids}
    assert evidence_id in cited  # 초안이 인용한 근거여야 경고 대상입니다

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
