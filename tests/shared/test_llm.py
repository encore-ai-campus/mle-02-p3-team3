"""LLM 호출 래퍼를 가짜 클라이언트로 확인합니다. 키와 네트워크가 필요 없습니다."""

from types import SimpleNamespace

import pytest

from shared import llm
from shared.contracts.schemas import Interpretation

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"], "additionalProperties": False}


class FakeClient:
    def __init__(self, content='{"a": "x"}', error=None):
        self.calls = []
        self._content, self._error = content, error
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))])


def test_request_uses_strict_schema_and_no_reasoning():
    client = FakeClient()

    result = llm.complete_json("지시문", "질문", SCHEMA, name="question", client=client)

    assert result == {"a": "x"}
    (call,) = client.calls
    assert call["model"] == llm.MODEL == "gpt-6-luna"
    assert call["reasoning_effort"] == "none"
    assert call["messages"] == [{"role": "system", "content": "지시문"}, {"role": "user", "content": "질문"}]
    assert call["response_format"] == {"type": "json_schema", "json_schema": {"name": "question", "strict": True, "schema": SCHEMA}}


@pytest.mark.parametrize("client", [FakeClient(error=TimeoutError("slow")), FakeClient(content="not json"), FakeClient(content=None)])
def test_call_and_format_failures_become_llm_unavailable(client):
    with pytest.raises(llm.LLMUnavailable):
        llm.complete_json("s", "q", SCHEMA, client=client)


def test_failure_message_does_not_leak_the_original_error_text():
    with pytest.raises(llm.LLMUnavailable) as caught:
        llm.complete_json("s", "q", SCHEMA, client=FakeClient(error=RuntimeError("secret sk-123")))

    assert "sk-123" not in str(caught.value)


def test_key_comes_from_environment_first(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("OPENAI_API_KEY=from-file\n", encoding="utf-8")

    assert llm._api_key({"OPENAI_API_KEY": "from-env"}, dotenv) == "from-env"
    assert llm._api_key({}, dotenv) == "from-file"


def test_key_is_read_from_dotenv_with_quotes_and_bom(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text('\ufeff# 주석\nOTHER=1\nOPENAI_API_KEY="quoted"\n', encoding="utf-8")

    assert llm._api_key({}, dotenv) == "quoted"


@pytest.mark.parametrize("content", [None, "OPENAI_API_KEY=\n", "OTHER=1\n"])
def test_missing_key_is_llm_unavailable(tmp_path, content):
    dotenv = tmp_path / ".env"
    if content is not None:
        dotenv.write_text(content, encoding="utf-8")

    with pytest.raises(llm.LLMUnavailable):
        llm._api_key({}, dotenv)


def test_interpretation_defaults_to_empty_and_not_failed():
    assert Interpretation().model_dump() == {"included": [], "unclear": [], "excluded": [], "products": [], "failed": False}
