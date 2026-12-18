"""OpenAI 호출 한 곳: 모델명, 키 읽기, 구조화 응답(JSON 스키마)을 여기서만 다룹니다.

키는 환경 변수 OPENAI_API_KEY에서 읽고, 없으면 저장소 루트의 .env에서 읽습니다(.env는 커밋하지 않습니다).
키가 없거나 호출이 실패하면 LLMUnavailable을 냅니다. 부르는 쪽은 이를 '해석 실패'로 다루고 확정 답변을 내지 않아야 합니다.
"""

import json
import os
from pathlib import Path
from typing import Any

MODEL = "gpt-6-luna"  # 2026-12-17에 질문 해석 시험을 한 모델. 바꾸면 해석 시험을 다시 합니다.
REASONING_EFFORT = "none"
TIMEOUT_SECONDS = 30.0
_ROOT = Path(__file__).resolve().parents[1]


class LLMUnavailable(RuntimeError):
    """키가 없거나 호출·응답 해석에 실패했습니다."""


def _api_key(env: dict[str, str] | None = None, dotenv: Path | None = None) -> str:
    env = dict(os.environ) if env is None else env
    if key := env.get("OPENAI_API_KEY", "").strip():
        return key
    path = _ROOT / ".env" if dotenv is None else dotenv
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.strip().partition("=")
            if sep and name.strip() == "OPENAI_API_KEY" and (key := value.strip().strip('"').strip("'")):
                return key
    raise LLMUnavailable("OPENAI_API_KEY가 없습니다(.env 또는 환경 변수)")


def complete_json(
    system: str,
    user: str,
    schema: dict[str, Any],
    *,
    name: str = "result",
    model: str = MODEL,
    client: Any = None,
) -> dict:
    """지시문과 질문을 보내고 JSON 스키마(strict)에 맞는 응답을 dict로 돌려줍니다.

    client는 시험에서 가짜를 넣기 위한 자리입니다. 없으면 OpenAI 클라이언트를 만듭니다.
    """
    try:
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=_api_key(), timeout=TIMEOUT_SECONDS)
        response = client.chat.completions.create(
            model=model,
            reasoning_effort=REASONING_EFFORT,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
        )
        return json.loads(response.choices[0].message.content)
    except LLMUnavailable:
        raise
    except Exception as exc:  # 네트워크·한도·형식 오류를 모두 같은 실패로 다룹니다
        raise LLMUnavailable(f"LLM 호출 실패: {type(exc).__name__}") from exc
