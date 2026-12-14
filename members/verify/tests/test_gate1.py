"""판정 규칙 v0 문서 6장 decide_hold(Gate 1) 케이스 17개입니다.

라즈베리 케톤의 지정·해제일만 본안의 실제 값이고, 나머지 ID·날짜는 예시입니다.
R7 경계일은 팀 확정 전이라 테스트에서만 본안 값(2023-06-11)을 넘깁니다.
"""

from datetime import date

import pytest

from members.verify.schemas_v0 import Designation, IngredientRecord
from members.verify.tools.decide_hold import decide_gate1, status_at

REGIME_START = date(2023, 6, 11)
TODAY = date(2026, 12, 14)
D = date.fromisoformat


def _linked(surface, ingredient_id, start, end=None, **kw) -> IngredientRecord:
    event = Designation(
        designation_id=f"D-{ingredient_id}",
        designated_at=D(start),
        revoked_at=D(end) if end else None,
        rule_item="44조의3①-EX",
        evidence_ids=[f"MFDS-BLK-{ingredient_id}"],
    )
    return IngredientRecord(surface=surface, link="linked", ingredient_id=ingredient_id, history=[event], **kw)


A = _linked("예시 성분 A", "A", "2023-01-01")
RK = _linked("라즈베리 케톤", "RK", "2023-07-03", "2024-04-15")
SYN = IngredientRecord(surface="Synepherine", link="unresolved", candidates=["ING-SYNEPHRINE"])
NO_CANDIDATE = IngredientRecord(surface="미상 표기", link="unresolved")
CHLOR = IngredientRecord(surface="클로람페니콜", link="out_of_list")


def _konjac(condition_status):
    return _linked(
        "곤약", "KONJAC", "2023-01-01", condition_text="미니컵젤리에 한함", condition_status=condition_status
    )


WOOPI = _linked(
    "우피유래 성분",
    "WOOPI",
    "2023-01-01",
    condition_text="예시 조건",
    condition_status="UNKNOWN",
    conflict_evidence_ids=["LAW-EX-6", "MFDS-BLK-WOOPI-7"],
)

# (ID, 성분, 기준일, 제품 등록일, 재검색 횟수, 응답, decision_status, 대표 코드, 코드 집합)
CASES = [
    ("P1", [A], TODAY, "2024-01-01", 0, "ANSWER", "BLOCKED", None, set()),
    ("B1", [RK], "2023-07-02", None, 0, "ANSWER", "NOT_BLOCKED_AT_DATE", "R4", {"R4"}),
    ("B2", [RK], "2023-07-03", None, 0, "ANSWER", "BLOCKED", None, set()),
    ("B3", [RK], "2024-04-14", None, 0, "ANSWER", "BLOCKED", None, set()),
    ("B4", [RK], "2024-04-15", None, 0, "ANSWER", "NOT_BLOCKED_AT_DATE", "R4", {"R4"}),
    ("B5", [RK], "2024-05-01", None, 0, "ANSWER", "NOT_BLOCKED_AT_DATE", "R4", {"R4"}),
    ("H1", [SYN], TODAY, None, 0, "ASK", "UNDETERMINED", "R1", {"R1"}),
    ("H2", [NO_CANDIDATE], TODAY, None, 0, "HOLD", "UNDETERMINED", "R1", {"R1"}),
    ("H3", [CHLOR], TODAY, None, 0, None, "UNDETERMINED", "R2", {"R2"}),
    ("H4", [CHLOR], TODAY, None, 1, "HOLD", "UNDETERMINED", "R2", {"R2"}),
    ("H5", [_konjac("UNKNOWN")], TODAY, None, 0, "ASK", "UNDETERMINED", "R3", {"R3"}),
    ("P2", [_konjac("MET")], TODAY, None, 0, "ANSWER", "BLOCKED", None, set()),
    ("F1", [_konjac("NOT_MET")], TODAY, None, 0, "ANSWER", "NOT_BLOCKED_AT_DATE", None, set()),
    ("H6", [WOOPI], TODAY, None, 0, "HOLD", "UNDETERMINED", "R6", {"R3", "R6"}),
    ("P3", [A], TODAY, "2022-05-01", 0, "PARTIAL", "BLOCKED", "R7", {"R7"}),
    ("M1", [A, NO_CANDIDATE], TODAY, None, 0, "PARTIAL", "BLOCKED", "R1", {"R1"}),
    ("M2", [RK, SYN], "2024-05-01", None, 0, "ASK", "UNDETERMINED", "R1", {"R1", "R4"}),
]


@pytest.mark.parametrize(
    ("case", "ingredients", "as_of", "listed_at", "retries", "response", "decision", "primary", "codes"),
    CASES,
    ids=[c[0] for c in CASES],
)
def test_gate1_cases(case, ingredients, as_of, listed_at, retries, response, decision, primary, codes):
    as_of = as_of if isinstance(as_of, date) else D(as_of)
    result = decide_gate1(
        ingredients,
        as_of,
        regime_start=REGIME_START,
        product_listed_at=D(listed_at) if listed_at else None,
        retries=retries,
    )

    assert result.response_type == response
    assert result.decision_status == decision
    assert result.primary_reason == primary
    assert set(result.reason_codes) == codes


@pytest.mark.parametrize(
    ("response", "verdict_status"),
    [("H3", "RETRY"), ("H4", "HOLD"), ("P1", "BLOCKED"), ("B5", "NOT_LISTED"), ("H5", "HOLD")],
)
def test_verdict_status_mapping(response, verdict_status):
    """업무분장 Verdict.status 대응입니다. 추가 질문(H5)은 대응 값이 없어 HOLD로 둡니다 [열림]."""
    _, ingredients, as_of, listed_at, retries, *_ = next(c for c in CASES if c[0] == response)
    as_of = as_of if isinstance(as_of, date) else D(as_of)
    result = decide_gate1(
        ingredients,
        as_of,
        regime_start=REGIME_START,
        product_listed_at=D(listed_at) if listed_at else None,
        retries=retries,
    )
    assert result.verdict_status == verdict_status


def test_redesignation_uses_latest_event():
    """지정→해제→재지정이면 기준일에 유효한 사건을 고릅니다."""
    first, = RK.history
    again = first.model_copy(update={"designation_id": "D-RK-2", "designated_at": D("2025-01-01"), "revoked_at": None})

    assert status_at([first, again], D("2024-06-01"))[0] == "REVOKED"
    status, event = status_at([first, again], D("2025-01-01"))
    assert (status, event.designation_id) == ("DESIGNATED", "D-RK-2")


def test_regime_start_changes_r7():
    """경계일 하루 차이(본안 6/11, 수정본 6/12)로 6/11 등록분의 R7이 갈립니다."""
    listed = D("2023-06-11")
    by_draft = decide_gate1([A], TODAY, regime_start=D("2023-06-11"), product_listed_at=listed)
    by_revision = decide_gate1([A], TODAY, regime_start=D("2023-06-12"), product_listed_at=listed)

    assert by_draft.primary_reason is None
    assert by_revision.primary_reason == "R7"


def test_no_ingredients_holds_with_r1():
    result = decide_gate1([], TODAY, regime_start=REGIME_START)
    assert (result.verdict_status, result.primary_reason) == ("HOLD", "R1")
