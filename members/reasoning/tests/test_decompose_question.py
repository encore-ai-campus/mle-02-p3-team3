import pytest

from members.reasoning.tools.decompose_question import (
    MAX_PARTS,
    SYSTEM,
    Decomposition,
    decompose_question,
    parts_stay_within_question,
)

QUESTION = "해제 기준이 뭔지, 그리고 에보디아민은 지금 차단인가요?"


def _fake(parts):
    return lambda system, question: {"parts": parts}


def test_independent_questions_are_split():
    parts = ["해제 기준이 뭔가요?", "에보디아민은 지금 차단인가요?"]
    assert decompose_question(QUESTION, _fake(parts)) == parts


def test_a_single_part_returns_the_original_text_not_the_rewrite():
    assert decompose_question(QUESTION, _fake(["다른 말로 바꾼 질문입니다"])) == [QUESTION]


def test_date_is_carried_to_every_part():
    question = "석류피랑 석류씨 둘 다 2024년 5월 1일 기준으로 반입차단 대상이었나요?"
    parts = ["석류피는 2024년 5월 1일 기준으로 반입차단 대상이었나요?", "석류씨는 2024년 5월 1일 기준으로 반입차단 대상이었나요?"]
    assert decompose_question(question, _fake(parts)) == parts


@pytest.mark.parametrize(
    "parts",
    [
        ["해제 기준이 뭔가요?", "실데나필은 지금 차단인가요?"],  # 원문에 없는 성분
        ["해제 기준이 뭔가요?", "에보디아민은 2024년에 차단이었나요?"],  # 원문에 없는 숫자
        ["해제 기준이 뭔가요?", "Evodiamine은 지금 차단인가요?"],  # 원문에 없는 영문 이름
        ["해제 기준이 뭔가요?", "해제 기준이 뭔가요?"],  # 중복
        ["해제 기준이 뭔가요?", "에보디아민은 지금 차단인가요?", "해제 기준이 뭔지요 다시", "에보디아민 지금 차단"],  # 상한 초과
        ["해제 기준이 뭔가요?", "   "],  # 빈 하위 질문
    ],
)
def test_parts_that_leave_the_question_fall_back_to_the_original(parts):
    assert decompose_question(QUESTION, _fake(parts)) == [QUESTION]


@pytest.mark.parametrize(
    "response",
    [{"parts": "문자열"}, {"parts": [1, 2]}, {"other": []}, {"parts": ["a"], "extra": 1}, None],
)
def test_malformed_response_falls_back(response):
    assert decompose_question(QUESTION, lambda s, q: response) == [QUESTION]


def test_llm_failure_falls_back():
    from shared.llm import LLMUnavailable

    def fail(system, question):
        raise LLMUnavailable("키 없음")

    assert decompose_question(QUESTION, fail) == [QUESTION]


def test_empty_question_is_returned_as_is():
    assert decompose_question("  ", _fake(["가", "나"])) == ["  "]


def test_checker_counts_and_ranges():
    assert not parts_stay_within_question(QUESTION, ["에보디아민은 지금 차단인가요?"])
    assert MAX_PARTS == 3


def test_response_schema_meets_openai_strict_rules():
    schema = Decomposition.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])


def test_prompt_states_the_principle():
    assert "원문 그대로 한 개" in SYSTEM and "근거는 판정의 다음 단계" in SYSTEM


# --- 12/21 #107 리뷰: 토글을 켜기 전에 막을 세 가지 --------------------------------------------------------------


def test_a_date_dropped_from_a_subject_part_falls_back():
    question = "2024년 4월 14일 기준으로 에보디아민과 실데나필은 각각 반입차단 성분인가요?"
    dropped = ["에보디아민은 반입차단 성분인가요?", "실데나필은 반입차단 성분인가요?"]
    assert decompose_question(question, _fake(dropped)) == [question]
    kept = ["에보디아민은 2024년 4월 14일 기준으로 반입차단 성분인가요?", "실데나필은 2024년 4월 14일 기준으로 반입차단 성분인가요?"]
    assert decompose_question(question, _fake(kept)) == kept


def test_a_law_only_part_does_not_need_the_date():
    question = "해제 기준이 뭔지, 그리고 에보디아민은 2024년 4월 14일 기준 차단인가요?"
    parts = ["해제 기준이 뭔가요?", "에보디아민은 2024년 4월 14일 기준 차단인가요?"]
    assert decompose_question(question, _fake(parts)) == parts


def test_two_letter_ingredient_name_not_in_the_question_falls_back():
    parts = ["대마는 반입차단 성분인가요?", "실데나필은 반입차단 성분인가요?"]
    question = "에보디아민과 실데나필은 각각 반입차단 성분인가요?"
    assert decompose_question(question, _fake(parts)) == [question]
    parts = ["에보디아민은 반입차단 성분인가요?", "마황은 반입차단 성분인가요?"]
    assert decompose_question(question, _fake(parts)) == [question]


def test_a_two_letter_name_that_is_in_the_question_passes():
    question = "대마와 마황은 각각 반입차단 성분인가요?"
    parts = ["대마는 반입차단 성분인가요?", "마황은 반입차단 성분인가요?"]
    assert decompose_question(question, _fake(parts)) == parts


def test_one_letter_question_word_does_not_let_a_name_through():
    question = "에보디아민과 실데나필은 각각 반입차단 성분인가요?"
    parts = ["든든은 반입차단 성분인가요?", "실데나필은 반입차단 성분인가요?"]  # '든'으로 시작하는 이름
    assert decompose_question(question, _fake(parts)) == [question]


def test_a_dropped_negation_falls_back():
    question = "에보디아민이 안 든 제품도 차단인가요, 그리고 해제 기준은 뭔가요?"
    flipped = ["에보디아민이 든 제품도 차단인가요?", "해제 기준은 뭔가요?"]
    assert decompose_question(question, _fake(flipped)) == [question]
    kept = ["에보디아민이 안 든 제품도 차단인가요?", "해제 기준은 뭔가요?"]
    assert decompose_question(question, _fake(kept)) == kept


@pytest.mark.parametrize("word", ["안전", "안내", "안전하게"])
def test_words_that_only_contain_an_are_not_negations(word):
    question = f"{word} 기준이 뭔지, 그리고 에보디아민은 지금 차단인가요?"
    parts = [f"{word} 기준이 뭔가요?", "에보디아민은 지금 차단인가요?"]
    assert decompose_question(question, _fake(parts)) == parts


def test_question_with_several_different_dates_is_not_decomposed():
    """날짜를 질문끼리 맞바꿔도 코드가 알아채지 못하므로, 서로 다른 날짜가 둘 이상이면 원문 한 개로 둡니다(#120 리뷰)."""
    question = "라즈베리 케톤은 2024년 4월 14일 기준, 석류씨는 2024년 5월 1일 기준 차단이었나요?"
    correct = ["라즈베리 케톤은 2024년 4월 14일 기준 차단이었나요?", "석류씨는 2024년 5월 1일 기준 차단이었나요?"]
    swapped = ["라즈베리 케톤은 2024년 5월 1일 기준 차단이었나요?", "석류씨는 2024년 4월 14일 기준 차단이었나요?"]
    lost = ["라즈베리 케톤은 2024년 4월 14일 기준 차단이었나요?", "석류씨는 지금 차단이었나요?"]
    for parts in (correct, swapped, lost):
        assert decompose_question(question, _fake(parts)) == [question]


def test_same_date_written_twice_still_decomposes():
    question = "2024년 4월 14일 기준 에보디아민은 차단이었나요? 2024년 4월 14일 기준 실데나필은요?"
    parts = ["2024년 4월 14일 기준 에보디아민은 차단이었나요?", "2024년 4월 14일 기준 실데나필은 차단이었나요?"]
    assert decompose_question(question, _fake(parts)) == parts
