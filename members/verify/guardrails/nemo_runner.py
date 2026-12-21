"""NeMo Guardrails로 레일만 검사합니다(LLM 응답 생성 없음).

차단되면 레일 ID를, 통과면 None을 돌려줍니다. NeMo를 부를 수 없으면 예외가 나므로, 부르는 쪽이 기존 키워드 규칙으로 대체합니다.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

_CONFIG_DIR = Path(__file__).parent


@lru_cache(maxsize=1)
def _rails() -> Any:
    from nemoguardrails import Guardrails, RailsConfig

    return Guardrails(RailsConfig.from_path(str(_CONFIG_DIR)))


def _check(messages: list[dict], rail_type: str) -> str | None:
    from nemoguardrails.rails.llm.options import RailStatus, RailType

    async def run():
        return await _rails().check_async(messages, [RailType(rail_type)])

    # 실행 중인 이벤트 루프(Streamlit 등) 안에서도 안전하도록 별도 스레드에서 돌립니다.
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(asyncio.run, run()).result()
    return result.content if result.status == RailStatus.BLOCKED else None


def check_input(question: str) -> str | None:
    return _check([{"role": "user", "content": question}], "input")


def check_output(text: str) -> str | None:
    return _check([{"role": "user", "content": "."}, {"role": "assistant", "content": text}], "output")
