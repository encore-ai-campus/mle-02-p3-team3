"""제도 시행 전 구간 안내와, 그 값이 법령 원문(로컬 법제처 HTML)과 맞는지 확인합니다. 키와 네트워크가 필요 없습니다."""

import re
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from integration.supervisor import initial_state
from members.reasoning.agent import today_note_node
from members.reasoning.tools.transition_note import (
    MILESTONE,
    Milestone,
    transition_notes,
)
from shared.contracts.schemas import ReasonCode, Verdict

TODAY = date(2026, 12, 22)
LAW_DIR = Path(__file__).resolve().parents[3] / "shared/data/raw/law"


# --- 구간 판정 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2022, 6, 9), "before"),
        (date(2022, 6, 10), "grace"),
        (date(2023, 6, 10), "grace"),
        (date(2023, 6, 11), None),
        (date(2026, 12, 21), None),
    ],
)
def test_note_depends_on_which_side_of_the_boundary_the_day_is(day, expected):
    notes = transition_notes([day])

    if expected is None:
        assert notes == []
    elif expected == "before":
        assert len(notes) == 1 and "공포되기(2022-06-10) 전" in notes[0]
    else:
        assert len(notes) == 1 and "아직 시행되지 않았습니다" in notes[0]


def test_grace_note_states_the_dates_and_does_not_claim_an_item_level_grace():
    [note] = transition_notes([date(2023, 1, 5)])

    assert "법률 제18965호" in note
    assert "2022-06-10에 공포" in note and "2023-06-11부터 시행" in note
    assert "확인한 법률·시행규칙 부칙(로컬 원문 기준)에서는 품목별 유예를 정한 규정을 찾지 못했습니다" in note
    assert "제25조의3" in note
    assert "개별 성분의 지정 여부와는 별개" in note
    # 말로 꾸미지 않는다: 차단 대상이라거나 주의가 필요하다는 판단은 쓰지 않는다.
    assert "차단 대상입" not in note and "차단 대상이었" not in note and "주의" not in note  # 조문 제목의 "대상 지정·해제"는 판단이 아니다


def test_days_on_both_sides_get_separate_sentences_and_dates_are_grouped():
    notes = transition_notes([date(2022, 1, 1), date(2022, 12, 1), date(2023, 3, 1), date(2026, 1, 1)])

    assert len(notes) == 2
    assert "2022-01-01은" in notes[0]
    assert "2022-12-01·2023-03-01에는" in notes[1]


def test_no_days_means_no_note():
    assert transition_notes([]) == []


def test_the_rule_is_not_described_as_promulgated_in_2022():
    """시행규칙 제44조의3은 2023-06-09 공포입니다. 법률의 공포일과 섞어 쓰지 않습니다."""
    assert MILESTONE.rule_promulgated == date(2023, 6, 9)
    assert MILESTONE.act_promulgated == date(2022, 6, 10)
    assert all("제1885호" not in note and "2023-06-09" not in note for note in transition_notes([date(2023, 1, 5)]))


def test_effective_day_is_the_day_after_one_year_has_passed():
    one_year_after = MILESTONE.act_promulgated.replace(year=MILESTONE.act_promulgated.year + 1)

    assert MILESTONE.act_effective == one_year_after + timedelta(days=1)
    assert MILESTONE.rule_effective == MILESTONE.act_effective


# --- 노드 연결 ------------------------------------------------------------------------------------------------------


def _state(verdict, question, as_of=None, retrieval=None):
    state = initial_state(question)
    state.update(verdict=verdict, as_of=as_of, retrieval=retrieval)
    return state


def test_node_adds_the_note_without_changing_status_or_hold_reasons():
    verdict = Verdict(status="HOLD", hold_reasons=[ReasonCode.R4], message="질문하신 날짜에는 다른 기준이 적용됐습니다.")

    updated = today_note_node(_state(verdict, "2023년 1월 5일에 에보디아민 직구 가능했나요?", date(2023, 1, 5)), TODAY)["verdict"]

    assert updated.status == "HOLD" and updated.hold_reasons == [ReasonCode.R4]
    assert updated.message == verdict.message
    assert len(updated.warnings) == 1 and "2023-01-05에는 반입차단 제도가 아직 시행되지 않았습니다" in updated.warnings[0]


def test_node_adds_the_note_even_without_a_retrieval_result():
    updated = today_note_node(_state(Verdict(status="HOLD"), "질문", date(2022, 8, 1)), TODAY)["verdict"]

    assert len(updated.warnings) == 1


def test_node_does_not_repeat_the_note():
    state = _state(Verdict(status="HOLD"), "질문", date(2022, 8, 1))
    state["verdict"] = today_note_node(state, TODAY)["verdict"]

    assert today_note_node(state, TODAY) == {}


@pytest.mark.parametrize("as_of", [date(2023, 6, 11), date(2026, 1, 15)])
def test_node_adds_nothing_after_the_effective_day(as_of):
    assert today_note_node(_state(Verdict(status="BLOCKED"), "질문", as_of), TODAY) == {}


@pytest.mark.parametrize("verdict", [None, Verdict(status="REFUSED")])
def test_node_leaves_refused_and_missing_verdicts_alone(verdict):
    assert today_note_node(_state(verdict, "질문", date(2022, 8, 1)), TODAY) == {}


# --- 법령 원문 대조 -------------------------------------------------------------------------------------------------


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def mismatches_with_law(milestone: Milestone, act_html: str, rule_html: str) -> list[str]:
    """milestone의 값이 법제처 원문에 없으면 어긋난 항목을 돌려줍니다. 비어 있으면 원문과 맞습니다."""
    act, rule = _text(act_html), _text(rule_html)
    found = []

    def expect(ok: bool, what: str):
        if not ok:
            found.append(what)

    act_head = f"{milestone.act_no}, {milestone.act_promulgated.year}. {milestone.act_promulgated.month}. {milestone.act_promulgated.day}."
    act_at = act.find(f"&lt;{act_head}&gt;")
    expect(act_at >= 0, f"법률 부칙 표제 {act_head}")
    expect(
        act_at >= 0 and "이 법은 공포 후 1년이 경과한 날부터 시행한다" in act[act_at : act_at + 200],
        "법률 부칙 제1조 '공포 후 1년이 경과한 날부터 시행'",
    )
    rule_head = f"{milestone.rule_no}, {milestone.rule_promulgated.year}. {milestone.rule_promulgated.month}. {milestone.rule_promulgated.day}."
    rule_at = rule.find(f"&lt;{rule_head}&gt;")
    expect(rule_at >= 0, f"총리령 부칙 표제 {rule_head}")
    effective = milestone.rule_effective
    expect(
        rule_at >= 0 and f"이 규칙은 {effective.year}년 {effective.month}월 {effective.day}일부터 시행한다" in rule[rule_at : rule_at + 400],
        f"총리령 부칙 제1조 시행일 {effective.isoformat()}",
    )
    return found


def _law_html(prefix: str) -> str:
    files = sorted(LAW_DIR.glob(f"{prefix}_*.html"))
    return files[0].read_text(encoding="utf-8", errors="ignore") if files else ""


def test_checker_finds_the_wrong_effective_day_that_was_once_put_in_the_data():
    """과거 실수: 조문 시행일에 최신 개정일(2026-10-08)을 넣었습니다(README, #32). 같은 종류의 값이면 이 검사가 잡아야 합니다."""
    act = "부 칙 &lt;법률 제18965호, 2022. 6. 10.&gt; 이 법은 공포 후 1년이 경과한 날부터 시행한다."
    rule = "부 칙 &lt;총리령 제1885호, 2023. 6. 9.&gt; 제1조(시행일) 이 규칙은 2023년 6월 11일부터 시행한다."

    assert mismatches_with_law(MILESTONE, act, rule) == []
    assert mismatches_with_law(replace(MILESTONE, rule_effective=date(2026, 10, 8)), act, rule) == [
        "총리령 부칙 제1조 시행일 2026-10-08"
    ]
    assert mismatches_with_law(replace(MILESTONE, act_promulgated=date(2022, 6, 11)), act, rule)[0].startswith("법률 부칙 표제")


@pytest.mark.skipif(not (_law_html("act") and _law_html("rule")), reason="원천 데이터가 없습니다")
def test_milestone_matches_the_local_law_text():
    assert mismatches_with_law(MILESTONE, _law_html("act"), _law_html("rule")) == []


# --- 리뷰(종혁·승우): 반입 시점이 아닌 날짜에는 안내를 붙이지 않는다 ------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "2022년 5월에 산 에보디아민 제품을 지금 반입할 수 있나요?",
        "2022년에 만든 에보디아민 제품 지금 들여와도 되나요?",
    ],
)
def test_dates_that_are_not_the_import_day_get_no_note(question):
    state = _state(Verdict(status="BLOCKED"), question, TODAY)

    assert today_note_node(state, TODAY) == {}


def test_a_period_question_uses_both_ends_of_the_period():
    state = _state(Verdict(status="BLOCKED"), "2022년 에보디아민은 차단이었나요?", date(2022, 12, 31))
    state["as_of_start"] = date(2022, 1, 1)

    notes = today_note_node(state, TODAY)["verdict"].warnings

    assert len(notes) == 2 and "2022-01-01은" in notes[0] and "2022-12-31" in notes[1]
