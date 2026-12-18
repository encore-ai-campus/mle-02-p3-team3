"""개발자 PC의 환경 변수와 .env가 시험 결과를 바꾸지 않게 합니다(출력 레일 LLM 점검은 기본이 꺼짐)."""

import pytest

from members.verify.tools import output_rail_llm


@pytest.fixture(autouse=True)
def _output_rail_llm_off(monkeypatch, tmp_path):
    monkeypatch.delenv(output_rail_llm.ENV_FLAG, raising=False)
    monkeypatch.setattr(output_rail_llm, "_ROOT", tmp_path)
