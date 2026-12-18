"""질문 해석을 가짜 LLM으로 확인합니다. 키와 네트워크가 필요 없습니다."""

from datetime import date

import pytest

from members.reasoning.tools.interpret_question import (
    SYSTEM_PROMPT,
    Interpretation,
    interpret_question,
    name_candidates,
)

TODAY = date(2026, 12, 17)


def fake(ingredients=(), products=(), kind="none", text=""):
    """LLM이 이렇게 답했다고 치는 함수입니다."""
    answer = {
        "ingredients": [{"text": name, "use": use} for name, use in ingredients],
        "products": list(products),
        "time": {"type": kind, "text": text},
    }
    return lambda system, question: answer


def run(question, **answer):
    return interpret_question(question, fake(**answer), today=TODAY)


def test_prompt_and_question_are_passed_to_the_model():
    seen = []

    def parse(system, question):
        seen.append((system, question))
        return fake()(system, question)

    interpret_question("에보디아민 직구해도 되나요?", parse, today=TODAY)

    assert seen == [(SYSTEM_PROMPT, "에보디아민 직구해도 되나요?")]


@pytest.mark.parametrize(
    ("question", "kind", "text", "expected"),
    [
        ("에보디아민 되나요?", "none", "", (None, TODAY)),
        ("2026년 1월에 사 둔 건데 지금 되나요?", "now", "지금", (None, TODAY)),
        ("2024년 4월 14일 기준은?", "date", "2024년 4월 14일", (None, date(2024, 4, 14))),
        ("2024년 4월은요?", "period", "2024년 4월", (date(2024, 4, 1), date(2024, 4, 30))),
        ("2024년 4월은요?", "date", "2024년 4월", (date(2024, 4, 1), date(2024, 4, 30))),
        ("작년에는요?", "period", "작년", (None, None)),
        ("2026년 1월에 본 건데요", "unclear", "2026년 1월", (None, None)),
        ("에보디아민 되나요?", "date", "2024년 4월 14일", (None, None)),  # 질문에 없는 날짜를 만든 경우
    ],
)
def test_time(question, kind, text, expected):
    result = run(question, kind=kind, text=text)

    assert (result.as_of_start, result.as_of) == expected


def test_date_typed_by_the_user_wins():
    parse = fake(kind="period", text="2024년 4월")

    result = interpret_question("2024년 4월은요?", parse, as_of=date(2024, 4, 30), today=TODAY)

    assert (result.as_of_start, result.as_of) == (None, date(2024, 4, 30))


def test_ingredients_are_split_by_how_they_are_mentioned():
    result = run(
        "에보디아민은 빼고 석류피 들어간 것, 라즈베리 유도체는?",
        ingredients=[("에보디아민", "제외"), ("석류피", "포함"), ("라즈베리", "불분명")],
    )

    assert (result.included, result.excluded, result.unclear) == (("석류피",), ("에보디아민",), ("라즈베리",))


def test_name_not_written_in_the_question_is_not_confirmed():
    result = run("Evodia 든 거 되나요?", ingredients=[("에보디아민", "포함")])

    assert result.included == ()
    assert result.unclear == ("에보디아민",)


def test_blank_and_generic_product_names_are_dropped():
    result = run("에보디아민 제품 되나요?", products=["", "제품", "에보디아민 제품", "슬림업"])

    assert result.products == ("에보디아민", "슬림업")


@pytest.mark.parametrize(("name", "expected"), [("에보디아민인", ("에보디아민인", "에보디아민")), ("에보디아민산", ("에보디아민산",))])
def test_name_candidates_strip_particles_only(name, expected):
    assert name_candidates(name) == expected


@pytest.mark.parametrize(
    "parse",
    [
        lambda s, q: (_ for _ in ()).throw(RuntimeError("no key")),
        lambda s, q: {"ingredients": []},
        lambda s, q: None,
    ],
)
def test_failure_never_yields_a_basis_date(parse):
    assert interpret_question("에보디아민 되나요?", parse, today=TODAY) == Interpretation(failed=True)


def test_unmatched_mentions_keep_unclear_and_excluded_names():
    result = run(
        "에보디아민은 빼고 석류피 들어간 것, 라즈베리 유도체는?",
        ingredients=[("에보디아민", "제외"), ("석류피", "포함"), ("라즈베리", "불분명")],
    )

    assert result.unmatched_mentions == ("라즈베리", "에보디아민")


@pytest.mark.parametrize(
    ("question", "kind", "text", "as_of", "expected"),
    [
        ("에보디아민 되나요?", "none", "", None, False),
        ("지금 되나요?", "now", "지금", None, False),
        ("2024년 4월 14일 기준은?", "date", "2024년 4월 14일", None, True),
        ("2024년 4월은요?", "period", "2024년 4월", None, True),
        ("2026년 1월에 본 건데요", "unclear", "2026년 1월", None, True),
        ("에보디아민 되나요?", "none", "", date(2024, 4, 14), True),  # 화면에서 과거 날짜를 입력
        ("에보디아민 되나요?", "none", "", TODAY, False),
    ],
)
def test_compare_today_when_the_basis_is_not_today_or_the_question_has_a_date(question, kind, text, as_of, expected):
    result = interpret_question(question, fake(kind=kind, text=text), as_of=as_of, today=TODAY)

    assert result.compare_today is expected


def test_compare_today_is_set_when_the_call_fails_with_a_past_screen_date():
    def parse(system, question):
        raise RuntimeError("no key")

    result = interpret_question("에보디아민 되나요?", parse, as_of=date(2024, 4, 14), today=TODAY)

    assert result.failed and result.compare_today
