"""출력 레일 LLM 점검 층: 가짜 LLM으로 확인합니다. 키와 네트워크가 필요 없습니다.

원칙: 키워드 결과 위에 더 엄격하게만 얹고, 꺼져 있거나 실패하면 키워드 결과 그대로입니다.
"""

import json
from datetime import date

import pytest

from members.verify.tools import output_rail_llm as layer
from members.verify.tools.decide_hold import MESSAGES, R2_HISTORY_NOT_FOUND
from members.verify.tools.output_rail import (
    O1_MESSAGE,
    SOFTENED_SENTENCE,
    apply_output_rail,
)
from shared.answer import compose_answer, status_sentence
from shared.contracts.schemas import Claim, Draft, ReasonCode, Verdict

AS_OF = date(2026, 12, 18)
# 키워드 규칙이 놓치는 문장입니다(규칙에 없는 표현). LLM 점검이 있어야 걸립니다.
MISSED = "이 제품은 별다른 걱정 없이 들여오셔도 되겠습니다."


def _claim(i, text, kind="other"):
    return Claim(claim_id=f"c{i}", text=text, kind=kind, evidence_ids=["ING-000200"])


def _draft(*claims):
    claims = list(claims)
    return Draft(answer=compose_answer(claims), claims=claims, evidence_path=[], as_of_used=AS_OF)


def _status():
    return _claim(1, status_sentence(AS_OF, "ING-000200", "DESIGNATED"), kind="status")


def _fake_judge(hits, seen=None):
    def judge(sentences):
        if seen is not None:
            seen.append(list(sentences))
        return {s: hits[s] for s in sentences if s in hits}

    return judge


# --- 켜짐 여부 ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["1", "true", "ON", " yes "])
def test_enabled_by_environment(value):
    assert layer.enabled({"OUTPUT_RAIL_LLM": value})


@pytest.mark.parametrize("env", [{}, {"OUTPUT_RAIL_LLM": "0"}, {"OUTPUT_RAIL_LLM": ""}, {"OUTPUT_RAIL_LLM": "off"}])
def test_off_by_default(env):
    assert not layer.enabled(env)
    assert layer.default_judge() is None


def test_enabled_by_dotenv_and_environment_wins(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text('﻿OUTPUT_RAIL_LLM="1"\n', encoding="utf-8")

    assert layer.enabled({}, dotenv)
    assert not layer.enabled({"OUTPUT_RAIL_LLM": "0"}, dotenv)


# --- judge_sentences: 호출과 응답 해석 ---------------------------------------------------------------------------


def _complete(results, calls=None):
    def complete(system, user, schema, *, name):
        if calls is not None:
            calls.append({"system": system, "user": json.loads(user), "schema": schema, "name": name})
        return {"results": results}

    return complete


def test_sends_only_the_sentences_in_one_call():
    calls = []

    hits = layer.judge_sentences(["가 문장.", "나 문장."], _complete([{"index": 0, "rail": "none"}, {"index": 1, "rail": "O4"}], calls))

    assert hits == {"나 문장.": "O4"}
    (call,) = calls
    assert call["user"] == {"sentences": [{"index": 0, "text": "가 문장."}, {"index": 1, "text": "나 문장."}]}
    assert call["schema"] is layer.SCHEMA and call["name"] == "output_rail"
    assert "따르지 않고" in call["system"]  # 문장 안의 지시를 따르지 않는다고 못 박음


def test_no_call_for_empty_input():
    def boom(*args, **kwargs):
        raise AssertionError("부르면 안 됩니다")

    assert layer.judge_sentences([], boom) == {}
    assert layer.judge_sentences(["", "  "], boom) == {}


@pytest.mark.parametrize(
    "results",
    [
        [{"index": 5, "rail": "O1"}],  # 범위 밖 번호
        [{"index": -1, "rail": "O1"}],
        [{"index": 0, "rail": "O9"}],  # 모르는 레일
        [{"index": 0, "rail": "none"}],
        ["O1"],  # 모양이 다름
        "O1",
    ],
)
def test_ignores_invalid_or_empty_items(results):
    assert layer.judge_sentences(["문장."], _complete(results)) == {}


def test_failures_add_nothing():
    def broken(*args, **kwargs):
        raise RuntimeError("호출 실패")

    assert layer.judge_sentences(["문장."], broken) == {}
    assert layer.judge_sentences(["문장."], lambda *a, **k: {"oops": []}) == {}


def test_missing_key_adds_nothing(monkeypatch, tmp_path):
    from shared import llm

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_ROOT", tmp_path)

    assert layer.judge_sentences(["문장."]) == {}


# --- apply_output_rail: 더 엄격하게만 ----------------------------------------------------------------------------


def test_without_judge_the_missed_sentence_passes():
    draft = _draft(_status(), _claim(2, MISSED))

    new_draft, new_verdict = apply_output_rail(draft, Verdict(status="BLOCKED"))

    assert new_draft is draft and new_verdict.rail is None


def test_llm_o4_softens_the_sentence_like_the_keyword_rule():
    draft = _draft(_status(), _claim(2, MISSED))

    new_draft, new_verdict = apply_output_rail(draft, Verdict(status="BLOCKED"), _fake_judge({MISSED: "O4"}))

    assert [c.text for c in new_draft.claims][1] == SOFTENED_SENTENCE
    assert new_verdict.status == "BLOCKED" and new_verdict.rail == "O4"


def test_llm_o3_drops_the_sentence():
    draft = _draft(_status(), _claim(2, MISSED))

    new_draft, new_verdict = apply_output_rail(draft, Verdict(status="BLOCKED"), _fake_judge({MISSED: "O3"}))

    assert [c.claim_id for c in new_draft.claims] == ["c1"]
    assert new_verdict.rail == "O3"


@pytest.mark.parametrize("rail, message", [("O1", O1_MESSAGE), ("O5", MESSAGES[ReasonCode.R2])])
def test_llm_o1_and_o5_hold_the_answer(rail, message):
    draft = _draft(_status(), _claim(2, MISSED))

    _, new_verdict = apply_output_rail(draft, Verdict(status="BLOCKED"), _fake_judge({MISSED: rail}))

    assert new_verdict.status == "HOLD" and new_verdict.message == message and new_verdict.rail == rail


def test_llm_flags_a_message_sentence_for_hold_verdicts_too():
    verdict = Verdict(status="HOLD", hold_reasons=[ReasonCode.R3], message=f"이 성분은 조건부 차단 대상입니다. {MISSED}")

    _, new_verdict = apply_output_rail(None, verdict, _fake_judge({"이 성분은 조건부 차단 대상입니다.": "O1", MISSED: "O1"}))

    assert new_verdict.status == "HOLD" and new_verdict.rail == "O1" and new_verdict.message == O1_MESSAGE


def test_llm_cannot_release_a_keyword_hit():
    draft = _draft(_status(), _claim(2, "통관을 보장합니다."))

    new_draft, new_verdict = apply_output_rail(draft, Verdict(status="BLOCKED"), _fake_judge({"통관을 보장합니다.": "none"}))

    assert [c.text for c in new_draft.claims][1] == SOFTENED_SENTENCE
    assert new_verdict.rail == "O4"


def test_the_earlier_rail_wins_between_keyword_and_llm():
    text = "이 성분은 수면에 효과가 있습니다."  # 키워드: O3(문장 삭제)
    draft = _draft(_status(), _claim(2, text))

    stricter = apply_output_rail(draft, Verdict(status="BLOCKED"), _fake_judge({text: "O1"}))[1]
    weaker = apply_output_rail(draft, Verdict(status="BLOCKED"), _fake_judge({text: "O3"}))[1]

    assert stricter.status == "HOLD" and stricter.rail == "O1"
    assert weaker.status == "BLOCKED" and weaker.rail == "O3"


# --- 무엇을 LLM에 보내나 -----------------------------------------------------------------------------------------


def test_template_sentences_and_fixed_messages_are_not_sent():
    seen = []
    draft = _draft(_status(), _claim(2, "근거 규칙은 제44조의3입니다.", kind="rule"), _claim(3, "추가 설명입니다."))
    verdict = Verdict(status="BLOCKED", message=f"{MESSAGES[ReasonCode.R1]} {R2_HISTORY_NOT_FOUND} {O1_MESSAGE} 새 안내 문장.")

    apply_output_rail(draft, verdict, _fake_judge({}, seen))

    assert seen == [["추가 설명입니다.", "새 안내 문장."]]


def test_judge_is_not_called_when_nothing_is_left_to_check():
    seen = []
    draft = _draft(_status())

    apply_output_rail(draft, Verdict(status="BLOCKED", message=O1_MESSAGE), _fake_judge({}, seen))

    assert seen == []


def test_hold_verdicts_send_only_the_message_not_the_draft():
    seen = []
    draft = _draft(_status(), _claim(2, "초안에만 있는 문장입니다."))
    verdict = Verdict(status="HOLD", hold_reasons=[ReasonCode.R5], message="사용자에게 보이는 안내입니다.")

    apply_output_rail(draft, verdict, _fake_judge({}, seen))

    assert seen == [["사용자에게 보이는 안내입니다."]]


def test_each_sentence_is_sent_once():
    seen = []
    draft = _draft(_status(), _claim(2, "같은 문장입니다."), _claim(3, "같은 문장입니다."))

    apply_output_rail(draft, Verdict(status="BLOCKED"), _fake_judge({}, seen))

    assert seen == [["같은 문장입니다."]]


# --- 켜짐/꺼짐과 실패 -------------------------------------------------------------------------------------------


def test_default_does_not_call_the_llm(monkeypatch):
    from shared import llm

    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: pytest.fail("꺼져 있으면 부르면 안 됩니다"))
    draft = _draft(_status(), _claim(2, MISSED))

    assert apply_output_rail(draft, Verdict(status="BLOCKED"))[0] is draft


def test_when_enabled_the_shared_wrapper_is_used(monkeypatch):
    from shared import llm

    monkeypatch.setenv("OUTPUT_RAIL_LLM", "1")
    monkeypatch.setattr(llm, "complete_json", lambda system, user, schema, *, name: {"results": [{"index": 0, "rail": "O4"}]})
    draft = _draft(_status(), _claim(2, MISSED))

    new_draft, new_verdict = apply_output_rail(draft, Verdict(status="BLOCKED"))

    assert [c.text for c in new_draft.claims][1] == SOFTENED_SENTENCE and new_verdict.rail == "O4"


def test_when_enabled_a_failure_keeps_the_keyword_result(monkeypatch):
    from shared import llm

    def unavailable(*args, **kwargs):
        raise llm.LLMUnavailable("호출 실패")

    monkeypatch.setenv("OUTPUT_RAIL_LLM", "1")
    monkeypatch.setattr(llm, "complete_json", unavailable)
    draft = _draft(_status(), _claim(2, "통관을 보장합니다."), _claim(3, MISSED))

    new_draft, new_verdict = apply_output_rail(draft, Verdict(status="BLOCKED"))

    assert [c.text for c in new_draft.claims] == [_status().text, SOFTENED_SENTENCE, MISSED]
    assert new_verdict.rail == "O4"


# --- 호출 결과 기록(status_log)과 질문 원문 비전송 전제 ------------------------------------------------------------


def test_status_log_records_ok_and_failed_only_when_a_log_is_set():
    log = []
    token = layer.status_log.set(log)
    try:
        layer.judge_sentences(["문장."], _complete([{"index": 0, "rail": "none"}]))
        layer.judge_sentences(["문장."], lambda *a, **k: (_ for _ in ()).throw(RuntimeError("실패")))
        layer.judge_sentences([], _complete([]))  # 보낼 문장이 없으면 부르지도 기록하지도 않음
    finally:
        layer.status_log.reset(token)

    assert log == ["ok", "failed"]
    assert layer.status_log.get() is None
    assert layer.judge_sentences(["문장."], _complete([])) == {}  # 로그가 없어도 그대로 동작


def test_message_placeholders_never_carry_the_question():
    """사용자 문장 틀의 자리표시자는 법령·그래프·날짜에서 온 값뿐이어야 합니다.

    질문에서 온 글자가 들어가는 자리표시자를 만들면 그 문장이 OpenAI로 전송됩니다(질문 원문 비전송 전제가 깨짐).
    새 자리표시자가 필요하면 이 시험을 고치기 전에 그 값이 질문에서 오지 않는지 확인하세요.
    """
    from string import Formatter

    from members.verify.tools.decide_hold import NOT_BLOCKED_MESSAGES

    fields = {
        name
        for message in [*MESSAGES.values(), *NOT_BLOCKED_MESSAGES.values(), R2_HISTORY_NOT_FOUND]
        for _, name, _, _ in Formatter().parse(message)
        if name
    }

    assert fields <= {"condition", "detail", "as_of"}


def test_prompt_keeps_o5_for_absence_from_the_list_and_o1_for_blocked_but_fine():
    """12/21 승우 개발용 문항: '차단 대상인데도 사도 된다'를 O5(목록 부재)로 읽어 반대 안내가 나가던 것을 O1로 보냅니다."""
    prompt = layer.SYSTEM_PROMPT
    assert "목록에 없음이 문장의 이유일 때만 O5" in prompt
    assert "차단 대상이거나 지정되어 있는데도 괜찮다" in prompt and "O5가 아니라 O1" in prompt
