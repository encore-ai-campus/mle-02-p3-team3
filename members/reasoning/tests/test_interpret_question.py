"""질문 해석을 가짜 LLM으로 확인합니다. 키와 네트워크가 필요 없습니다."""

from datetime import date

import pytest

from members.reasoning.tools.interpret_question import (
    SYSTEM_PROMPT,
    InterpretedQuestion,
    interpret_question,
    name_candidates,
)

TODAY = date(2026, 12, 17)


def fake(ingredients=(), products=(), kind="none", text="", question_type="status"):
    """LLM이 이렇게 답했다고 치는 함수입니다."""
    answer = {
        "ingredients": [{"text": name, "use": use} for name, use in ingredients],
        "products": list(products),
        "time": {"type": kind, "text": text},
        "question_type": question_type,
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


@pytest.mark.parametrize(
    ("text", "name"),
    [("Evodiamine 50mg", "Evodiamine"), ("에보디아민 2.5 g", "에보디아민"), ("5-HTP 200mg", "5-HTP"), ("비타민 D3 1,000IU", "비타민 D3")],
)
def test_dose_written_after_a_name_is_not_part_of_the_name(text, name):
    assert run(f"성분표에 {text} 있어요 괜찮나요?", ingredients=[(text, "포함")]).included == (name,)


@pytest.mark.parametrize("text", ["에보디아민 0mg", "에보디아민 0.0 g", "에보디아민 98%", "Evodiamine 19-acetate", "50mg"])
def test_zero_dose_and_other_numbers_stay_in_the_name(text):
    """"0mg"은 들어 있지 않다는 말일 수 있어, 떼면 그 성분으로 확정될 수 있습니다."""
    assert run(f"성분표에 {text} 있어요 괜찮나요?", ingredients=[(text, "포함")]).included == (text,)


def test_dose_is_dropped_from_excluded_and_unclear_names_without_including_them():
    """함량을 떼도 "뺐다"·"불분명"으로 읽은 이름이 포함으로 바뀌지 않습니다."""
    result = run("에보디아민 50mg은 뺐고 5-HTP 200mg 비슷한 거래요", ingredients=[("에보디아민 50mg", "제외"), ("5-HTP 200mg", "불분명")])

    assert (result.included, result.excluded, result.unclear) == ((), ("에보디아민",), ("5-HTP",))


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
    assert interpret_question("에보디아민 되나요?", parse, today=TODAY) == InterpretedQuestion(failed=True)


def test_unmatched_mentions_keep_unclear_and_excluded_names():
    result = run(
        "에보디아민은 빼고 석류피 들어간 것, 라즈베리 유도체는?",
        ingredients=[("에보디아민", "제외"), ("석류피", "포함"), ("라즈베리", "불분명")],
    )

    assert result.unmatched_mentions == ("라즈베리", "에보디아민")


# --- 질문 유형 (2026-12-19) ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("question_type", ["status", "basis", "law", "unclear"])
def test_question_type_is_passed_through(question_type):
    assert run("에보디아민은요?", question_type=question_type).question_type == question_type


def test_question_type_is_unclear_when_the_model_fails_or_answers_outside_the_list():
    assert interpret_question("x", lambda s, q: (_ for _ in ()).throw(RuntimeError("no key")), today=TODAY).question_type == "unclear"
    assert interpret_question("x", fake(question_type="chat"), today=TODAY) == InterpretedQuestion(failed=True)


def test_prompt_does_not_take_a_reported_date_as_the_asked_date():
    """12/24 측정: "2025년에 해제됐대"의 2025년을 묻는 시점으로 읽어 그해 기준으로 답했습니다. 지시문이 그 경계를 적고 있어야 합니다."""
    assert "듣거나 읽었다는 말은 사용자가 꺼낸 이야기일 뿐 묻는 시점이 아니다" in SYSTEM_PROMPT
    assert "언제부터 막혔는지를 물어도 type은 \"now\"다" in SYSTEM_PROMPT


def test_prompt_keeps_the_v1_rules_and_adds_the_question_type_rules():
    for kept in ("날짜가 반입 상태가 아니라 다른 일", '"date"와 "period"는 그 날짜·기간에', '성분 이름을 그대로 적어 물으면 use는 "포함"'):
        assert kept in SYSTEM_PROMPT
    for added in ("question_type:", '"status"', '"basis"', '"law"', '"unclear"', '"law"가 아니라 "status"나 "basis"'):
        assert added in SYSTEM_PROMPT


def _parsed_without_time(kind):
    return lambda system, question: {
        "ingredients": [{"text": "요힘빈", "use": "포함"}],
        "products": [],
        "time": {"type": kind, "text": ""},
        "question_type": "status",
    }


@pytest.mark.parametrize("kind", ["none"])
def test_written_date_wins_when_model_misses_the_time(kind):
    result = interpret_question("2023년 5월 10일에 요힘빈 반입해도 됐나요?", _parsed_without_time(kind), today=date(2026, 12, 24))
    assert result.as_of == date(2023, 5, 10)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일에 지정됐다던데 지금은 요힘빈 어때요?",
        "2023년 5월 10일에 요힘빈 샀는데 반입되나요?",
    ],
)
def test_question_about_today_stays_today_when_model_says_now(question):
    result = interpret_question(question, _parsed_without_time("now"), today=date(2026, 12, 24))
    assert result.as_of == date(2026, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일에 출시된 요힘빈 젤리 반입 가능한가요?",
        "2023년 5월 10일부터 요힘빈 반입이 안 되나요?",
        "사용기한 2027-03-01인 요힘빈 제품 반입 가능해요?",
        "2027년 1월 5일에 도착 예정인데 요힘빈 괜찮아요?",
    ],
)
@pytest.mark.parametrize("kind", ["none", "now"])
def test_date_that_does_not_ask_about_the_past_stays_today(question, kind):
    result = interpret_question(question, _parsed_without_time(kind), today=date(2026, 12, 24))
    assert result.as_of == date(2026, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일 당시 요힘빈을 반입해도 되나요?",
        "지금 확인해 줘, 2023년 5월 10일에 요힘빈 차단이었어?",
        "이제품 요힘빈 2023년 5월 10일에 차단이었나요?",
    ],
)
def test_question_about_the_past_uses_the_written_date_when_model_misses_it(question):
    result = interpret_question(question, _parsed_without_time("none"), today=date(2026, 12, 24))
    assert result.as_of == date(2023, 5, 10)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일에는 차단이었어요. 지금은 요힘빈 어때요?",
        "2023년 5월 10일에 차단됐었나요? 지금은 요힘빈 어때요?",
        "2023년 5월 10일에 요힘빈이 지정됐다고 들었어요. 반입돼요?",
        "2023년 5월 10일에 요힘빈 젤리를 먹었어요. 괜찮아요?",
        "2023년 5월 10일 당시 차단된 요힘빈, 사도 되나요?",
        "2023년 5월 10일 당시 금지 대상인 요힘빈, 먹어도 돼요?",
    ],
)
def test_past_background_before_a_present_question_stays_today(question):
    result = interpret_question(question, _parsed_without_time("now"), today=date(2026, 12, 24))
    assert result.as_of == date(2026, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일에 요힘빈 반입 가능했나요?",
        "2023년 5월 10일에 요힘빈 막혔나요?",
        "2023년 5월 10일에 요힘빈은 차단 대상이었습니까?",
        "2023년 5월 10일에 요힘빈은 차단됐을까요?",
        "2023년 5월 10일에 요힘빈은 차단 대상이었는데 맞나요?",
    ],
)
def test_other_past_question_endings_use_the_written_date(question):
    result = interpret_question(question, _parsed_without_time("none"), today=date(2026, 12, 24))
    assert result.as_of == date(2023, 5, 10)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일에 지정됐다고 들었는데 그게 맞았나요?",
        "2023년 5월 10일에 해제됐다는 글을 읽었는데 맞았나요?",
    ],
)
def test_reported_date_keeps_the_model_reading_of_now(question):
    result = interpret_question(question, _parsed_without_time("now"), today=date(2026, 12, 24))
    assert result.as_of == date(2026, 12, 24)


# #247 리뷰: 모델이 now로 맞게 읽은 질문은 적힌 날짜로 바꾸지 않습니다.
@pytest.mark.parametrize(
    "question",
    [
        "2023년 7월 3일에 지정된 석류씨, 해제됐나요?",
        "2023년 7월 3일부터 차단이었던 석류씨 해제됐나요?",
        "석류씨 2023년 7월 3일에 막혔는데 해제됐나요?",
        "2023년 7월 3일에 석류씨가 차단됐는데 이제 해제됐나요?",
        "2023년 7월 3일에 차단된 석류씨 그 뒤로 바뀌었나요?",
        "2023년 7월 3일 당시 막혔다는 석류씨 요즘은 어때요?",
        "2023년 7월 3일 당시 뉴스에 석류씨 차단이라고 나왔는데 해제됐나요?",
        "2023년 7월 3일 당시엔 석류씨가 막혔는데 아직 막혀 있나요?",
        "2023년 7월 3일 당시 석류씨 금지, 이제는 반입 가능한가요?",
        "2023년 8월 10일에 출시된 석류씨 젤리, 지정 해제됐나요?",
        "2023년 8월 10일에 석류씨가 막혔다는데 사실이었나요?",
        "2023년 7월 3일에 지정된 석류씨 해제됐는지",
    ],
)
def test_model_reading_of_now_is_not_overridden(question):
    result = interpret_question(question, _parsed_without_time("now"), today=date(2026, 12, 24))
    assert result.as_of == date(2026, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 7월 3일 당시에는 막혔는데 석류씨 사도 되나요?",
        "2023년 7월 3일 당시엔 석류씨가 막혔는데 아직 막혀 있나요?",
        "2023년 7월 3일 당시 막혔다는 석류씨 요즘은 어때요?",
    ],
)
def test_that_time_as_background_stays_today_when_model_misses_the_time(question):
    result = interpret_question(question, _parsed_without_time("none"), today=date(2026, 12, 24))
    assert result.as_of == date(2026, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 8월 10일 당시 석류씨는 차단 대상이었는데 맞나요?",
        "2023년 8월 10일 당시 석류씨 막혔다는 게 사실인가요?",
        "2023년 8월 10일 당시 석류씨가 차단이었는지 알려 주세요",
        "2023년 8월 10일 당시 기준으로 막혔는데 석류씨 사도 되나요?",
    ],
)
def test_that_time_with_a_past_question_uses_the_written_date_when_model_misses_it(question):
    result = interpret_question(question, _parsed_without_time("none"), today=date(2026, 12, 24))
    assert result.as_of == date(2023, 8, 10)
