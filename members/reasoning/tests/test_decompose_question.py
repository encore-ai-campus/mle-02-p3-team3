import pytest

from members.reasoning.tools.decompose_question import (
    MAX_PARTS,
    SYSTEM,
    Decomposition,
    asks_beyond_names,
    decompose_question,
    parts_keep_names,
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


# --- 나누면서 이름이나 제외하는 말이 빠지면 묻지 않은 성분을 "차단 대상 아님"으로 답합니다 --------------------------

RELEASED = ["라즈베리 케톤", "석류씨"]


@pytest.mark.parametrize("word", ["무첨가", "미함유", "미포함", "불포함"])
def test_a_dropped_free_of_word_falls_back(word):
    question = f"에보디아민 {word} 제품은 되나요, 그리고 해제 기준은 뭔가요?"
    assert decompose_question(question, _fake(["에보디아민 제품은 되나요?", "해제 기준은 뭔가요?"])) == [question]
    kept = [f"에보디아민 {word} 제품은 되나요?", "해제 기준은 뭔가요?"]
    assert decompose_question(question, _fake(kept)) == kept


def test_a_dropped_word_for_excluded_from_the_list_falls_back():
    """"대상에서 제외"는 그 밖의 것을 묻는 말이 아니라 나눌 수 있지만, 빠지면 제외 기준이 차단 기준으로 바뀝니다."""
    question = "차단 대상에서 제외되는 기준이 뭔가요? 그리고 에보디아민은 차단 성분인가요?"
    assert decompose_question(question, _fake(["차단 대상 기준이 뭔가요?", "에보디아민은 차단 성분인가요?"])) == [question]
    kept = ["차단 대상에서 제외되는 기준이 뭔가요?", "에보디아민은 차단 성분인가요?"]
    assert decompose_question(question, _fake(kept)) == kept


@pytest.mark.parametrize(
    "words",
    [
        "이외 제품은", "이외의 제품은", "이외에 다른 건", "외에 다른 건", "외에도 되는 게 있나요,", "외의 성분은", "말고 다른 건", "말고는", "빼고 나머지는", "빼면",
        "뺀 제품은", "뺐다는 제품은", "제외한 제품은", "대신 다른 건", "대신 사용할 다른 건", "든 제품 말고 다른 건", "는 알아요. 이거 말고 다른 건",
        "말고기타 제품은", "말고기존 제품은", "말고 기타 제품은", "외 제품은", "외 다른 건", "외엔 뭐가", "외는 다",
    ],
)
def test_a_question_about_everything_but_the_names_is_beyond_them(words):
    assert asks_beyond_names(f"라즈베리 케톤이랑 석류씨 {words} 직구해도 되나요?", RELEASED)


@pytest.mark.parametrize(
    "question",
    [
        "라즈베리 케톤 외에 석류씨도 차단 성분인가요?",  # 더해 묻는 말
        "라즈베리케톤 이외에도 석류씨가 차단 성분인가요?",
        "석류씨는 되나요? 차단 대상에서 제외되는 기준도 궁금해요.",
        "석류씨는 금지 목록에서제외됐나요?",
        "살 빼고 싶은데 라즈베리 케톤이랑 석류씨는 되나요?",
        "석류씨로 살빼고 싶은데 되나요?",
        "석류씨로 살 뺀 친구가 있는데 되나요?",
        "석류씨로 살을 빼면 좋다는데 되나요?",
        "석류씨를 해외에서 샀는데 되나요?",
        "석류씨를 시외에서 샀는데 되나요?",
        "석류씨를 해외에 사는 친구가 줬는데 되나요?",
        "석류씨를 국외에 있는 가게나 야외에 있는 시장에서 샀는데 되나요?",
        "석류씨가 예외의 경우인가요?",
        "석류씨를 국내외의 사이트에서 파는데 되나요?",
        "석류씨를 국내외에 파는데 되나요?",
        "석류씨를 실외에 뒀는데 되나요?",
        "석류씨가 의외의 성분인데 되나요?",
        "석류씨와 말고기는 되나요?",
        *(f"석류씨와 말고기{ending} 되나요?" for ending in ("", "가", "랑 녹용도", "하고 녹용은", "도", "만", "로 만든 육포는", "육포는", "엑기스는", ", 녹용은")),
        "석류씨와 참외 둘 다 되나요?",
        "석류씨를 미국 외 국가에서 사도 되나요?",
        "석류씨 역외 직구는 되나요?",
        "석류씨를 해외 직구로 사도 되나요?",
        "석류씨를 국내외 사이트에서 파는데 되나요?",
        "석류씨를 외국이나 외부에서 샀는데 되나요?",
        "라즈베리 케톤 외 석류씨도 차단 성분인가요?",
        "석류씨 걱정하지 말고 사도 되나요?",
        "석류씨 걱정하지말고 사도 되나요?",
        "석류씨를 부모님 대신 사도 되나요?",
        *(f"석류씨를 부모님 대신 {buy} 되나요?" for buy in ("주문해도", "구매해도", "구입해도", "구해도", "받아도")),
        "다른 건 말고 석류씨만 되나요?",
    ],
)
def test_words_that_only_look_like_an_exclusion_are_not(question):
    assert not asks_beyond_names(question, RELEASED)


def test_an_excluded_name_followed_by_the_asked_ones_is_still_an_exclusion():
    """더해 묻는 말은 "외에"뿐입니다. "A는 빼고 B와 C는"을 나누면 "빼고"가 B에 옮겨 붙어도 알 수 없습니다."""
    question = "요힘빈은 빼고 라즈베리 케톤과 석류씨는 각각 차단 성분인가요?"
    assert asks_beyond_names(question, [*RELEASED, "요힘빈"])


def test_an_exclusion_with_no_name_to_attach_to_is_treated_as_one():
    assert asks_beyond_names("이거 말고 다른 건 되나요?", [])
    assert not asks_beyond_names("해제 기준이 뭔가요?", [])


THREE = "요힘빈, 라즈베리 케톤, 석류씨 각각 직구해도 되나요?"
THREE_PARTS = ["요힘빈은 직구해도 되나요?", "라즈베리케톤은 직구해도 되나요?", "석류씨는 직구해도 되나요?"]


def test_every_name_must_be_in_some_part():
    names = ["요힘빈", "라즈베리 케톤", "석류씨"]
    assert parts_keep_names(THREE, THREE_PARTS, names)  # 띄어쓰기는 달라도 됩니다
    for dropped in range(3):
        assert not parts_keep_names(THREE, THREE_PARTS[:dropped] + THREE_PARTS[dropped + 1 :], names)


def test_a_short_name_inside_a_longer_one_does_not_count():
    question = "라즈베리, 라즈베리 케톤, 석류씨 각각 직구해도 되나요?"
    names = ["라즈베리", "라즈베리 케톤", "석류씨"]
    assert not parts_keep_names(question, ["라즈베리 케톤은 직구해도 되나요?", "석류씨는 직구해도 되나요?"], names)
    # 질문에도 긴 이름 안에만 있으면 따로 요구하지 않습니다.
    assert parts_keep_names("라즈베리 케톤이랑 석류씨는?", ["라즈베리 케톤은?", "석류씨는?"], names)


def test_a_one_letter_name_cannot_be_told_from_a_particle():
    question = "은, 라즈베리 케톤, 석류씨 각각 직구해도 되나요?"
    assert not parts_keep_names(question, THREE_PARTS[1:], ["은", "라즈베리 케톤", "석류씨"])


def test_a_name_that_is_not_in_the_question_cannot_be_checked():
    assert not parts_keep_names("석류피랑 석류씨는 되나요?", ["석류피는 되나요?", "석류씨는 되나요?"], ["석류 껍질", "석류씨"])
