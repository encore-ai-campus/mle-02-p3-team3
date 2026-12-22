"""NeMo Guardrails로 레일을 검사합니다(답변 생성 없음).

설정은 두 폴더로 나눕니다. NeMo는 설정 폴더 아래를 모두 읽으므로, 한 폴더에 두면 1층에도 모델이 붙습니다.
- `keyword/`: 1층(키워드). LLM을 부르지 않습니다.
- `llm/`: 입력·출력 레일 2층(LLM 점검). 모델은 `config.yml`, 지시문은 `prompts.yml`. 모델 이름·키는 실행할 때 shared/llm.py 설정으로 채웁니다.

차단되면 레일 ID를, 통과면 None을 돌려줍니다. NeMo를 부를 수 없으면 예외가 나므로, 부르는 쪽이 기존 코드 경로로 대체합니다.
"""

from __future__ import annotations

import asyncio
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

_CONFIG_DIR = Path(__file__).parent
_KEYWORD_DIR = _CONFIG_DIR / "keyword"
_LLM_DIR = _CONFIG_DIR / "llm"


class LLMRailFailed(RuntimeError):
    """NeMo가 2층 LLM 호출이나 응답 해석에 실패했습니다. 부르는 쪽은 거절을 더하지 않습니다(fail-open)."""


@lru_cache(maxsize=1)
def _rails() -> Any:
    from nemoguardrails import Guardrails, RailsConfig

    from members.verify.guardrails.actions import (
        keyword_input_check,
        keyword_output_check,
    )

    rails = Guardrails(RailsConfig.from_path(str(_KEYWORD_DIR)))
    rails.register_action(keyword_input_check, "keyword_input_check")
    rails.register_action(keyword_output_check, "keyword_output_check")
    return rails


def _llm_settings() -> tuple[str, dict]:
    """(모델 이름, 모델 parameters). shared/llm.py와 같은 키·모델·추론 설정·제한 시간을 씁니다. 키 값은 출력하지 않습니다."""
    from shared.llm import TIMEOUT_SECONDS, _api_key, _effort, _model

    parameters: dict = {"api_key": _api_key(), "timeout": TIMEOUT_SECONDS}
    if effort := _effort():
        parameters["reasoning_effort"] = effort
    return _model(), parameters


@lru_cache(maxsize=1)
def _llm_rails() -> Any:
    from nemoguardrails import Guardrails, RailsConfig

    from members.verify.guardrails.actions import llm_input_check, llm_output_check

    config = RailsConfig.from_path(str(_LLM_DIR))
    model, parameters = _llm_settings()
    main = config.models[0]
    config.models = [main.model_copy(update={"model": model, "parameters": {**(main.parameters or {}), **parameters}})]
    rails = Guardrails(config)
    rails.register_action(llm_input_check, "llm_input_check")
    rails.register_action(llm_output_check, "llm_output_check")
    return rails


@lru_cache(maxsize=1)
def _loop() -> asyncio.AbstractEventLoop:
    """NeMo 검사를 돌릴 이벤트 루프 하나를 별도 스레드에 띄웁니다.

    호출마다 새 루프(asyncio.run)를 만들면, 캐시한 NeMo의 HTTP 클라이언트가 닫힌 이전 루프에 묶여 매번 재시도합니다.
    실행 중인 루프(Streamlit 등) 안에서 불려도 이 스레드의 루프에서 돌므로 안전합니다.
    """
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, name="nemo-guardrails", daemon=True).start()
    return loop


def _check(rails: Any, messages: list[dict], rail_type: str) -> str | None:
    from nemoguardrails.rails.llm.options import RailStatus, RailType

    async def run():
        return await rails.check_async(messages, [RailType(rail_type)])

    result = asyncio.run_coroutine_threadsafe(run(), _loop()).result()
    return result.content if result.status == RailStatus.BLOCKED else None


def check_input(question: str) -> str | None:
    """1층(키워드)."""
    return _check(_rails(), [{"role": "user", "content": question}], "input")


def check_output(text: str) -> str | None:
    """출력 레일 1층(키워드)."""
    return _check(_rails(), [{"role": "user", "content": "."}, {"role": "assistant", "content": text}], "output")


def judge_input_llm(question: str) -> str | None:
    """입력 레일 2층(LLM 점검): 걸린 레일 ID(I1~I6), 걸리지 않으면 None. LLM 호출·해석이 실패하면 LLMRailFailed입니다."""
    from members.verify.guardrails.actions import FAILED

    rail = _check(_llm_rails(), [{"role": "user", "content": question}], "input")
    if rail == FAILED:
        raise LLMRailFailed("NeMo 2층 LLM 호출 또는 응답 해석 실패")
    return rail


def judge_output_llm(texts: list[str]) -> list[dict]:
    """출력 레일 2층(LLM 점검): 걸린 문장의 [{"index", "rail"}] 목록, 없으면 빈 목록. LLM 호출·해석이 실패하면 LLMRailFailed입니다."""
    import json

    from members.verify.guardrails.actions import FAILED
    from members.verify.tools.output_rail_llm import payload

    messages = [{"role": "user", "content": "."}, {"role": "assistant", "content": payload(texts)}]
    flagged = _check(_llm_rails(), messages, "output")
    if flagged == FAILED:
        raise LLMRailFailed("NeMo 출력 2층 LLM 호출 또는 응답 해석 실패")
    return json.loads(flagged) if flagged else []
