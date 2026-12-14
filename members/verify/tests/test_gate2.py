"""판정 규칙 v0 문서 6장 check_claims(Gate 2) 케이스 C1–C9와 5장 샘플입니다.

C10(출력 레일 O5)은 Guardrails 작업(12/18) 범위라 여기서 다루지 않습니다.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from members.verify.schemas_v0 import Claim, Designation, IngredientRecord
from members.verify.tools.check_claims import check_structured_claims
from members.verify.tools.decide_hold import decide_gate1
from members.verify.v0 import StateV0, main, verify_v0

REGIME_START = date(2023, 6, 11)
SAMPLE = Path(__file__).parent / "fixtures" / "state_after_reasoning_v0.json"
RK_ID = "ING-RASPBERRY-KETONE"


@pytest.fixture
def state() -> StateV0:
    loaded = StateV0.model_validate(json.loads(SAMPLE.read_text(encoding="utf-8")))
    assert "verdict" not in json.loads(SAMPLE.read_text(encoding="utf-8"))
    return loaded


def _with_claim(state: StateV0, answer: str | None = None, **claim) -> StateV0:
    base = state.draft.claims[0].model_dump()
    draft = state.draft.model_copy(
        update={"claims": [Claim(**{**base, **claim})], "answer": answer or state.draft.answer}
    )
    return state.model_copy(update={"draft": draft})


def test_c1_sample_passes_with_expected_output(state):
    """5장 기대 출력: NOT_LISTED, ANSWER, NOT_BLOCKED_AT_DATE, R4, 성분 REVOKED, unsupported 없음."""
    verdict, report = verify_v0(state, regime_start=REGIME_START)

    assert report.passed
    assert verdict.status == "NOT_LISTED"
    assert verdict.response_type == "ANSWER"
    assert verdict.decision_status == "NOT_BLOCKED_AT_DATE"
    assert verdict.primary_reason == "R4"
    assert [j.status for j in verdict.ingredients] == ["REVOKED"]
    assert verdict.unsupported_claims == []


@pytest.mark.parametrize(("retries", "status"), [(0, "RETRY"), (1, "HOLD")])
def test_c2_citation_outside_retrieval_is_r5(state, retries, status):
    state = _with_claim(state, cited_ids=["MFDS-BLK-0001", "DOC-EX-999"]).model_copy(update={"retries": retries})

    verdict, report = verify_v0(state, regime_start=REGIME_START)

    assert report.r5 == ["검색에 없는 인용: DOC-EX-999"]
    assert (verdict.status, verdict.hold_reasons) == (status, ["R5"])


def test_c3_unfilled_slot_is_r5(state):
    state = _with_claim(state, slots={})

    verdict, report = verify_v0(state, regime_start=REGIME_START)

    assert report.r5 == ["빈칸 미채움: {revoked_at}"]
    assert verdict.status == "RETRY"


def test_c4_status_mismatch_is_unsupported(state):
    claim_text = "라즈베리 케톤은 지정 중입니다"
    state = _with_claim(state, text=claim_text)

    verdict, report = verify_v0(state, regime_start=REGIME_START)

    assert report.unsupported == [(claim_text, "상태 불일치: 주장 DESIGNATED, 판정 REVOKED")]
    assert verdict.unsupported_claims == [claim_text]
    assert verdict.hold_reasons == ["R5"]


def test_c5_wrong_date_is_unsupported(state):
    state = _with_claim(state, text="라즈베리 케톤은 2024-04-14에 해제됐다", slots={"revoked_at": "2024-04-14"})

    _, report = verify_v0(state, regime_start=REGIME_START)

    assert {reason for _, reason in report.unsupported} == {"날짜 불일치: revoked_at", "날짜 불일치: 2024-04-14"}


def test_c6_unverified_disposition_is_unsupported(state):
    state = _with_claim(
        state, text="이 제품은 시행규칙 제44조의3에 의해 처분됐다", kind="disposition",
        cited_ids=["LAW-EX-44의3-2-1-20230611"],
    )

    _, report = verify_v0(state, regime_start=REGIME_START)

    assert [reason for _, reason in report.unsupported] == ["개별 처분 근거 UNKNOWN"]


def test_c7_query_after_data_needs_collection_date_notice(state):
    state = state.model_copy(update={"as_of": date(2027, 1, 10)})

    verdict, report = verify_v0(state, regime_start=REGIME_START)
    assert report.r5 == ["수집일 기준 문구 누락"]
    assert verdict.status == "RETRY"

    noted = state.draft.answer + " (자료 수집일 2026-12-10 기준)"
    _, report = verify_v0(_with_claim(state, answer=noted), regime_start=REGIME_START)
    assert report.passed


def test_c8_wrong_evidence_kind_is_unsupported(state):
    state = _with_claim(state, kind="date", cited_ids=["LAW-EX-44의3-2-1-20230611"])

    _, report = verify_v0(state, regime_start=REGIME_START)

    assert [reason for _, reason in report.unsupported] == ["근거 종류 불일치"]


def test_c9_date_borrowed_from_other_ingredient_is_unsupported():
    def linked(ingredient_id, revoked):
        event = Designation(
            designation_id=f"D-{ingredient_id}", designated_at=date(2023, 7, 3), revoked_at=revoked,
            rule_item="44조의3①-EX", evidence_ids=[f"MFDS-BLK-{ingredient_id}"],
        )
        return IngredientRecord(surface=ingredient_id, link="linked", ingredient_id=ingredient_id, history=[event])

    gate1 = decide_gate1(
        [linked("A", date(2024, 4, 15)), linked("B", date(2025, 1, 1))],
        date(2025, 6, 1),
        regime_start=REGIME_START,
    )
    claim = Claim(
        text="A는 2025-01-01에 해제됐다", kind="status", ingredient_id="A",
        slots={"revoked_at": "2025-01-01"}, cited_ids=["MFDS-BLK-A"],
    )

    report = check_structured_claims("", [claim], gate1, retrieved_ids={"MFDS-BLK-A", "MFDS-BLK-B"})

    assert {reason for _, reason in report.unsupported} == {"날짜 불일치: revoked_at", "날짜 불일치: 2025-01-01"}


def test_claim_without_citation_is_unsupported(state):
    state = _with_claim(state, cited_ids=[])

    _, report = verify_v0(state, regime_start=REGIME_START)

    assert [reason for _, reason in report.unsupported] == ["인용 없음"]


def test_gate1_hold_skips_draft_check(state):
    """Gate 1이 답할 수 없는 상태면 초안을 대조하지 않고 Gate 1 판정을 돌려줍니다."""
    retrieval = state.retrieval.model_copy(
        update={"ingredients": [IngredientRecord(surface="미상 표기", link="unresolved")]}
    )
    verdict, report = verify_v0(state.model_copy(update={"retrieval": retrieval}), regime_start=REGIME_START)

    assert report is None
    assert (verdict.status, verdict.primary_reason) == ("HOLD", "R1")


def test_cli_requires_regime_start(capsys):
    with pytest.raises(SystemExit):
        main([str(SAMPLE)])
    main([str(SAMPLE), "--regime-start", "2023-06-11"])

    assert '"decision_status": "NOT_BLOCKED_AT_DATE"' in capsys.readouterr().out
