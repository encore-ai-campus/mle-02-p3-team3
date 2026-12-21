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
