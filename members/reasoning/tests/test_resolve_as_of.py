"""질문에서 기준일을 읽는 규칙을 확인합니다."""

from datetime import date

import pytest

from eval.golden import load_golden
from integration.supervisor import initial_state
from members.reasoning.tools.resolve_as_of import date_in_question, resolve_as_of

TODAY = date(2026, 12, 17)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("2024년 4월 14일 기준 반입차단 대상인가요?", date(2024, 4, 14)),
        ("2024년4월14일에는요?", date(2024, 4, 14)),
        ("2024-04-14 기준", date(2024, 4, 14)),
        ("2024.4.14. 당시에는?", date(2024, 4, 14)),
        ("2024/04/14에 들여왔어요", date(2024, 4, 14)),
        ("2026년 1월에 들여올 수 있었나요?", date(2026, 1, 15)),
    ],
)
def test_reads_date_formats(question, expected):
    assert date_in_question(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "에보디아민 직구해도 되나요?",
        "4월 14일에는요?",
        "작년에는 어땠나요?",
        "2024년에는요?",
        "2024년 2월 30일 기준",
        "2024-04.14 기준",
        "제품번호 120240414 반입되나요?",
    ],
)
def test_unreadable_date_is_none(question):
    assert date_in_question(question) is None


def test_basis_date_wins_over_other_dates():
    question = "2023년 7월 3일에 지정됐다는데 2024년 5월 1일 기준으로도 차단인가요?"
    assert date_in_question(question) == date(2024, 5, 1)


def test_several_dates_without_basis_are_not_guessed():
    assert date_in_question("2024-04-14랑 2024-04-16 중에 언제 차단이었나요?") is None


def test_priority_is_explicit_then_question_then_today():
    question = "2024년 4월 14일 기준인가요?"
    assert resolve_as_of(question, date(2025, 1, 1), TODAY) == date(2025, 1, 1)
    assert resolve_as_of(question, today=TODAY) == date(2024, 4, 14)
    assert resolve_as_of("에보디아민은요?", today=TODAY) == TODAY


def test_initial_state_fills_as_of_from_question():
    assert initial_state("2024년 4월 14일 기준인가요?")["as_of"] == date(2024, 4, 14)
    assert initial_state("2024년 4월 14일 기준인가요?", TODAY)["as_of"] == TODAY
    assert isinstance(initial_state("에보디아민은요?")["as_of"], date)


def test_golden_temporal_questions_resolve_to_their_as_of():
    temporal = [item for item in load_golden() if item.qtype == "temporal"]

    assert temporal
    for item in temporal:
        assert date_in_question(item.question) == item.as_of, item.id
