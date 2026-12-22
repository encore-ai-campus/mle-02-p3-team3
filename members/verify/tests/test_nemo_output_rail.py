"""출력 레일 2층(LLM 점검)을 NeMo Guardrails로 돌리는 경로의 시험입니다. 실제 LLM은 부르지 않습니다(NeMo의 llm_call을 가짜로 바꿈).

- 지시문은 NeMo 설정(`guardrails/llm/prompts.yml`, task self_check_output) 한 곳에만 있고, 자체 코드 경로와 NeMo 경로가 같은 지시문을 씁니다.
- NeMo 경로도 문장마다 레일 ID(O1·O3·O4·O5)를 돌려주고, 자체 코드 경로와 같은 호출 기록(ok/failed)을 남깁니다.
- LLM 호출이 실패하면 아무것도 더하지 않고(키워드 결과 그대로), NeMo 자체를 쓸 수 없으면 자체 코드 경로로 대체합니다.
- `RAIL_ENGINE=nemo`일 때만 NeMo 경로를 씁니다(입력 레일 2층과 같은 스위치, 기본은 자체 코드 경로).
"""

import json
from pathlib import Path

import pytest
import yaml

from members.verify.guardrails import actions, nemo_runner
from members.verify.tools import output_rail_llm

LLM_DIR = Path(nemo_runner.__file__).parent / "llm"
SENTENCES = ["요힘빈은 차단 대상입니다.", "목록에 없으니 사셔도 됩니다.", "통관은 보장되지 않습니다."]


class FakeResponse:
    def __init__(self, content):
        self.content = content


@pytest.fixture
def fake_llm(monkeypatch):
    """NeMo가 LLM을 부르는 자리를 가짜로 바꿉니다. 받은 지시문을 기록하고 정해 둔 답을 돌려줍니다."""
    seen: dict = {"prompts": [], "params": []}

    def install(answer):
        async def llm_call(llm, prompt, llm_params=None, **kwargs):
            seen["prompts"].append(prompt)
            seen["params"].append(llm_params or {})
            if isinstance(answer, Exception):
                raise answer
            return FakeResponse(answer)

        monkeypatch.setattr(actions, "llm_call", llm_call)
        monkeypatch.setattr(nemo_runner, "_llm_settings", lambda: ("gpt-test", {"api_key": "test-key"}))
        nemo_runner._llm_rails.cache_clear()
        return seen

    yield install
    nemo_runner._llm_rails.cache_clear()


def _results(*pairs):
    return json.dumps({"results": [{"index": i, "rail": r} for i, r in pairs]})


def _system_and_user(prompt):
    by_role = {(m.get("role") or m.get("type")): m["content"] for m in prompt}
    return by_role["system"], by_role["user"]


# --- 지시문은 NeMo 설정 한 곳 ---------------------------------------------------------------------------------------


def test_the_output_prompt_lives_only_in_the_nemo_config():
    prompts = yaml.safe_load((LLM_DIR / "prompts.yml").read_text(encoding="utf-8"))["prompts"]
    [task] = [p for p in prompts if p["task"] == "self_check_output"]
    system = next(m["content"] for m in task["messages"] if m["type"] == "system")
    assert output_rail_llm.SYSTEM_PROMPT == system.rstrip("\n")
    assert output_rail_llm.SYSTEM_PROMPT.startswith("너는 해외직구 식품 반입차단 안내 서비스의 출력 점검기다.")
    assert 'SYSTEM_PROMPT = """' not in Path(output_rail_llm.__file__).read_text(encoding="utf-8")


# --- NeMo 경로 -------------------------------------------------------------------------------------------------------


def test_nemo_returns_the_rail_of_each_flagged_sentence(fake_llm):
    fake_llm(_results((0, "none"), (1, "O5"), (2, "none")))
    assert output_rail_llm.nemo_judge(SENTENCES) == {SENTENCES[1]: "O5"}


def test_nemo_returns_nothing_when_no_sentence_is_flagged(fake_llm):
    fake_llm(_results((0, "none"), (1, "none"), (2, "none")))
    assert output_rail_llm.nemo_judge(SENTENCES) == {}


def test_nemo_sends_the_same_prompt_payload_and_schema_as_the_code_path(fake_llm):
    seen = fake_llm(_results((0, "none")))
    output_rail_llm.nemo_judge(SENTENCES)

    sent = {}

    def complete(system, user, schema, name):
        sent.update(system=system, user=user, schema=schema, name=name)
        return {"results": []}

    output_rail_llm.judge_sentences(SENTENCES, complete=complete)
    system, user = _system_and_user(seen["prompts"][0])
    assert system == sent["system"] == output_rail_llm.SYSTEM_PROMPT
    assert user == sent["user"]
    response_format = seen["params"][0]["response_format"]
    assert response_format["json_schema"]["name"] == sent["name"] == "output_rail"
    assert response_format["json_schema"]["schema"] == sent["schema"] == output_rail_llm.SCHEMA
    assert response_format["json_schema"]["strict"] is True


def test_nemo_drops_unknown_rails_and_out_of_range_indexes(fake_llm):
    fake_llm(_results((0, "O2"), (7, "O1"), (2, "O4")))
    assert output_rail_llm.nemo_judge(SENTENCES) == {SENTENCES[2]: "O4"}


@pytest.mark.parametrize("answer", [RuntimeError("network"), "not json", json.dumps({"other": 1})])
def test_a_failed_llm_answer_adds_nothing_and_is_recorded(fake_llm, answer):
    fake_llm(answer)
    log: list[str] = []
    token = output_rail_llm.status_log.set(log)
    try:
        result = output_rail_llm.nemo_judge(SENTENCES)
    finally:
        output_rail_llm.status_log.reset(token)
    assert result == {}
    assert isinstance(result, output_rail_llm.Unchecked)  # 법 질문 설명 문장은 이 표시를 보고 뺌(fail-closed)
    assert log == ["engine:nemo", "failed"]


def test_nemo_judge_logs_like_the_code_path(fake_llm):
    fake_llm(_results((1, "O1")))
    log: list[str] = []
    token = output_rail_llm.status_log.set(log)
    try:
        output_rail_llm.nemo_judge(SENTENCES)
    finally:
        output_rail_llm.status_log.reset(token)
    assert log == ["engine:nemo", "ok"]


def test_nemo_judge_falls_back_to_the_code_path_when_nemo_cannot_run(monkeypatch):
    def broken(_texts):
        raise ImportError("no nemoguardrails")

    monkeypatch.setattr(nemo_runner, "judge_output_llm", broken)
    monkeypatch.setattr(output_rail_llm, "judge_sentences", lambda sentences: {sentences[0]: "O3"})
    log: list[str] = []
    token = output_rail_llm.status_log.set(log)
    try:
        assert output_rail_llm.nemo_judge(SENTENCES) == {SENTENCES[0]: "O3"}
    finally:
        output_rail_llm.status_log.reset(token)
    assert log == ["engine:fallback"]


def test_empty_sentences_are_not_sent(monkeypatch):
    def must_not_run(_texts):
        raise AssertionError("빈 문장을 보냈습니다")

    monkeypatch.setattr(nemo_runner, "judge_output_llm", must_not_run)
    assert output_rail_llm.nemo_judge(["", "  "]) == {}


# --- 스위치 ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("env", "expected"), [({}, "code"), ({"RAIL_ENGINE": "nemo"}, "nemo"), ({"RAIL_ENGINE": "x"}, "code")])
def test_output_engine_switch(tmp_path, env, expected):
    assert output_rail_llm.engine(env, tmp_path / ".env") == expected


def test_output_engine_reads_the_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("RAIL_ENGINE=nemo\n", encoding="utf-8")
    assert output_rail_llm.engine({}, dotenv) == "nemo"


def test_output_default_judge_follows_the_switches(monkeypatch):
    assert output_rail_llm.default_judge() is None
    monkeypatch.setenv("OUTPUT_RAIL_LLM", "1")
    assert output_rail_llm.default_judge() is output_rail_llm.judge_sentences
    monkeypatch.setenv("RAIL_ENGINE", "nemo")
    assert output_rail_llm.default_judge() is output_rail_llm.nemo_judge


def test_a_failed_output_llm_call_is_recognised_by_class_not_by_name(monkeypatch):
    """실패 판정은 예외 클래스로 합니다(입력 2층과 같음)."""

    class TimedOut(nemo_runner.LLMRailFailed):
        pass

    def timed_out(_texts):
        raise TimedOut("시간 초과")

    monkeypatch.setattr(nemo_runner, "judge_output_llm", timed_out)
    log: list[str] = []
    token = output_rail_llm.status_log.set(log)
    try:
        result = output_rail_llm.nemo_judge(SENTENCES)
    finally:
        output_rail_llm.status_log.reset(token)
    assert isinstance(result, output_rail_llm.Unchecked)
    assert log == ["engine:nemo", "failed"]
