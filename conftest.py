"""모든 시험에 공통으로 적용합니다. 개발자 PC의 환경 변수와 .env가 시험 결과를 바꾸지 않게 합니다.

출력 레일 LLM 점검은 기본이 꺼져 있지만, OUTPUT_RAIL_LLM=1이 켜진 PC에서 다른 폴더(integration, eval 등)의 시험이
실제 출력 레일 노드를 돌려도 외부 호출이 나가지 않게 저장소 루트에 둡니다. 입력 레일 LLM 점검(INPUT_RAIL_LLM)도 같습니다.
"""

import pytest

from integration import tracing
from members.verify.tools import input_rail_llm, output_rail_llm


@pytest.fixture(autouse=True)
def _output_rail_llm_off(monkeypatch, tmp_path):
    monkeypatch.delenv(output_rail_llm.ENV_FLAG, raising=False)
    monkeypatch.setattr(output_rail_llm, "_ROOT", tmp_path)


@pytest.fixture(autouse=True)
def _input_rail_llm_off(monkeypatch, tmp_path):
    monkeypatch.delenv(input_rail_llm.ENGINE_FLAG, raising=False)
    monkeypatch.delenv(input_rail_llm.ENV_FLAG, raising=False)
    monkeypatch.setattr(input_rail_llm, "_ROOT", tmp_path)


@pytest.fixture(autouse=True)
def _no_shared_neo4j(monkeypatch):
    """셸에 NEO4J_URI가 있어도 시험이 실제 DB를 읽지 않게 합니다."""
    monkeypatch.delenv("NEO4J_URI", raising=False)


@pytest.fixture(autouse=True)
def _no_real_langfuse(monkeypatch, tmp_path):
    """앱과 평가가 기본으로 기록을 보내므로, 시험은 개발자 PC의 키를 읽지 않게 합니다."""
    for key in ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(tracing, "_DOTENV", tmp_path / "no-such.env")
