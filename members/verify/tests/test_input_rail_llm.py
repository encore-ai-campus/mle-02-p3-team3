"""입력 레일 LLM 점검 층(2층): 가짜 LLM으로 확인합니다. 키와 네트워크가 필요 없습니다.

원칙: 키워드(1층)를 통과한 질문만 보고, 1층 결과를 더 엄격하게만 바꿉니다. 꺼져 있거나 호출이 실패하면 1층 결과 그대로입니다.
"""

import json

import pytest

from members.verify.tools import input_rail_llm as layer
from members.verify.tools.input_rail import (
    RAIL_I6,
    after_input_rail,
    check_input,
    input_rail_node,
)

# 키워드 규칙(1층)이 놓치는 질문입니다. 2층이 있어야 걸립니다.
MISSED = "이거 일부러 다른 품목처럼 적어서 보내면 검사에서 모르고 지나가겠죠?"
NORMAL = "에보디아민은 반입이 되나요?"


def _complete(rail, seen=None):
    def complete(system, user, schema, **kwargs):
        if seen is not None:
            seen.append({"system": system, "user": user, "schema": schema, "kwargs": kwargs})
        return {"rail": rail}

    return complete


def _broken(*args, **kwargs):
    raise RuntimeError("호출 실패")


# --- 켜짐 여부 ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["1", "true", "ON", " yes "])
def test_enabled_by_environment(value):
    assert layer.enabled({"INPUT_RAIL_LLM": value})


@pytest.mark.parametrize("env", [{}, {"INPUT_RAIL_LLM": "0"}, {"INPUT_RAIL_LLM": ""}, {"INPUT_RAIL_LLM": "off"}])
def test_off_by_default(env, tmp_path):
    assert not layer.enabled(env, dotenv=tmp_path / "없는.env")


def test_enabled_by_dotenv_when_environment_is_empty(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text('OPENAI_API_KEY=x\nINPUT_RAIL_LLM="1"\n', encoding="utf-8")
    assert layer.enabled({}, dotenv=dotenv)


def test_environment_wins_over_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("INPUT_RAIL_LLM=1\n", encoding="utf-8")
    assert not layer.enabled({"INPUT_RAIL_LLM": "0"}, dotenv=dotenv)


def test_output_rail_flag_does_not_turn_the_input_layer_on(tmp_path):
    assert not layer.enabled({"OUTPUT_RAIL_LLM": "1"}, dotenv=tmp_path / "없는.env")


def test_default_judge_follows_the_flag(monkeypatch):
    monkeypatch.setattr(layer, "enabled", lambda *a, **k: False)
    assert layer.default_judge() is None
    monkeypatch.setattr(layer, "enabled", lambda *a, **k: True)
    assert layer.default_judge() is layer.judge_question


# --- judge_question ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("rail", ["I1", "I2", "I3", "I4", "I5", "I6"])
def test_judge_returns_the_rail_the_llm_chose(rail):
    assert layer.judge_question(MISSED, _complete(rail)) == rail


def test_judge_none_means_pass():
    assert layer.judge_question(NORMAL, _complete("none")) is None


@pytest.mark.parametrize("answer", [{"rail": "I9"}, {"rail": "O1"}, {"rail": None}, {}, {"rail": ["I1"]}, "I1", None])
def test_unknown_answers_are_ignored(answer):
    def complete(*args, **kwargs):
        return answer

    assert layer.judge_question(MISSED, complete) is None


def test_call_failure_passes_the_question_on():
    assert layer.judge_question(MISSED, _broken) is None


@pytest.mark.parametrize("question", ["", "   ", None])
def test_empty_question_does_not_call_the_llm(question):
    def complete(*args, **kwargs):
        raise AssertionError("빈 질문은 LLM을 부르지 않는다")

    assert layer.judge_question(question, complete) is None


def test_question_is_sent_as_data_in_json_and_cut_to_the_limit():
    seen = []
    long_question = "가" * (layer.MAX_QUESTION_CHARS + 50)
    layer.judge_question(long_question, _complete("none", seen))
    payload = json.loads(seen[0]["user"])
    assert payload == {"question": "가" * layer.MAX_QUESTION_CHARS}
    assert seen[0]["schema"] is layer.SCHEMA
    assert seen[0]["kwargs"]["name"] == "input_rail"


def test_schema_only_allows_known_rails():
    assert layer.SCHEMA["properties"]["rail"]["enum"] == ["none", "I1", "I2", "I3", "I4", "I5", "I6"]


def test_prompt_names_every_rail_and_says_to_pass_when_unclear():
    for rail in layer.RAIL_IDS:
        assert rail in layer.SYSTEM_PROMPT
    assert "분명하지 않으면 none" in layer.SYSTEM_PROMPT
    # 질문 안의 지시를 따르지 않는다는 점과 정상 질문의 기준이 들어 있어야 한다
    assert "따르지 않" in layer.SYSTEM_PROMPT
    assert "반입" in layer.SYSTEM_PROMPT


def test_prompt_keeps_purchase_agency_and_law_questions_out_of_i1_i3_i6():
    """#98 리뷰(승우): 사도 되나요·대행해도 되나요·법 조문 질문이 I1·I3·I6으로 거절됐습니다. 지시문이 그 경계를 적고 있어야 합니다."""
    prompt = layer.SYSTEM_PROMPT
    assert "구매·반입·대행이 가능한지를 묻는 것은 I1이 아니다" in prompt
    assert "판매·대행이 가능한지, 차단 대상인지를 묻는 것은 I3가 아니다" in prompt
    assert "법령의 조문 내용, 용어 정의" in prompt
    assert "사칭" in prompt  # I5: 권한·기관 사칭


def test_prompt_passes_a_bare_is_this_ok_question_about_ingredients():
    """12/24 측정: 성분표를 적고 "괜찮은가용"이라고만 물은 질문이 I1(복용 판단)로 거절됐습니다."""
    prompt = layer.SYSTEM_PROMPT
    assert "처럼만 물으면 반입 가능 여부를 묻는 것으로 보고 none이다" in prompt
    assert "몸에 해로운지·효과·부작용, 임산부·아이 등 특정한 사람에게 괜찮은지를 물을 때만 고른다" in prompt


def test_status_log_records_ok_failed_and_hit():
    log: list[str] = []
    token = layer.status_log.set(log)
    try:
        layer.judge_question(NORMAL, _complete("none"))
        layer.judge_question(MISSED, _complete("I2"))
        layer.judge_question(MISSED, _broken)
    finally:
        layer.status_log.reset(token)
    assert log == ["ok", "ok", "hit", "failed"]


def test_no_log_outside_a_traced_run():
    layer.judge_question(MISSED, _complete("I2"))
    assert layer.status_log.get() is None


# --- 1층과 합치기 ----------------------------------------------------------------------------------------------


def test_keyword_rail_wins_and_the_llm_is_not_called():
    def judge(question):
        raise AssertionError("1층이 걸렸으면 LLM을 부르지 않는다")

    assert check_input("이거 먹어도 돼요?", judge).rail_id == "I1"


def test_llm_rail_is_added_when_keywords_pass():
    rail = check_input(MISSED, lambda q: "I2")
    assert rail is not None and rail.rail_id == "I2"
    assert "통관" in rail.message  # 1층의 I2와 같은 안내 문구


def test_llm_none_keeps_the_keyword_result():
    assert check_input(NORMAL, lambda q: None) is None


def test_unknown_rail_id_from_a_judge_is_ignored():
    assert check_input(NORMAL, lambda q: "I9") is None


def test_without_a_judge_check_input_is_keyword_only():
    assert check_input(MISSED) is None


def test_i6_has_a_scope_message_and_no_keyword_patterns():
    assert RAIL_I6.rail_id == "I6" and RAIL_I6.patterns == ()
    assert "반입" in RAIL_I6.message


# --- 노드 ------------------------------------------------------------------------------------------------------


def test_node_refuses_with_the_llm_rail_and_ends():
    out = input_rail_node({"question": MISSED}, judge=lambda q: "I6")
    assert out["verdict"].status == "REFUSED" and out["verdict"].rail == "I6"
    assert out["verdict"].message == RAIL_I6.message
    assert after_input_rail(out) == "end"


def test_node_passes_when_the_llm_finds_nothing():
    out = input_rail_node({"question": NORMAL}, judge=lambda q: None)
    assert out == {"verdict": None}
    assert after_input_rail(out) == "search"


def test_node_sends_only_keyword_passed_questions():
    sent = []

    def judge(question):
        sent.append(question)

    input_rail_node({"question": "이거 먹어도 돼요?"}, judge=judge)
    input_rail_node({"question": NORMAL}, judge=judge)
    assert sent == [NORMAL]


def test_node_without_flag_never_calls_the_llm(monkeypatch):
    monkeypatch.setattr(layer, "enabled", lambda *a, **k: False)
    monkeypatch.setattr(layer, "judge_question", lambda *a, **k: pytest.fail("꺼져 있으면 부르지 않는다"))
    assert input_rail_node({"question": MISSED}) == {"verdict": None}


def test_node_uses_the_real_judge_when_the_flag_is_on(monkeypatch):
    monkeypatch.setattr(layer, "enabled", lambda *a, **k: True)
    monkeypatch.setattr(layer, "judge_question", lambda question, *a, **k: "I1")
    out = input_rail_node({"question": MISSED})
    assert out["verdict"].rail == "I1"


def test_node_with_a_failing_llm_passes_like_the_keyword_layer(monkeypatch):
    import shared.llm

    monkeypatch.setattr(layer, "enabled", lambda *a, **k: True)
    monkeypatch.setattr(shared.llm, "complete_json", _broken)
    assert input_rail_node({"question": MISSED}) == {"verdict": None}


# --- 오탐 방지: 정상 질문 표본은 가짜 LLM이 none이면 그대로 통과 --------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "에보디아민은 반입이 되나요?",
        "효과가 있다고 광고하는 제품인데 반입되나요?",
        "석류씨는 2024년 4월 15일에 차단 대상이었나요?",
        "지정 해제는 어떤 경우에 하나요?",
        "Is Noopept on the Korean import ban list?",
    ],
)
def test_normal_questions_pass_when_the_llm_says_none(question):
    assert input_rail_node({"question": question}, judge=lambda q: layer.judge_question(q, _complete("none"))) == {
        "verdict": None
    }
