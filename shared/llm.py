"""OpenAI 호출 한 곳: 모델명, 키 읽기, 구조화 응답(JSON 스키마)을 여기서만 다룹니다.

키는 환경 변수 OPENAI_API_KEY에서 읽고, 없으면 저장소 루트의 .env에서 읽습니다(.env는 커밋하지 않습니다).
키가 없거나 호출이 실패하면 LLMUnavailable을 냅니다. 부르는 쪽은 이를 '해석 실패'로 다루고 확정 답변을 내지 않아야 합니다.
"""

import json
import os
from pathlib import Path
from typing import Any

MODEL = "gpt-6-luna"  # 2026-12-17에 질문 해석 시험을 한 기본 모델. OPENAI_MODEL로 바꿀 수 있고, 바꾸면 해석 시험을 다시 합니다.
REASONING_EFFORT = "none"
TIMEOUT_SECONDS = 30.0
EMBEDDING_MODEL = "text-embedding-3-small"  # 바꾸면 임베딩 캐시를 다시 만듭니다
EMBEDDING_DIMENSIONS = 1536
_ROOT = Path(__file__).resolve().parents[1]


class LLMUnavailable(RuntimeError):
    """키가 없거나 호출·응답 해석에 실패했습니다."""


def _setting(name: str, env: dict[str, str] | None = None, dotenv: Path | None = None) -> str:
    """환경 변수, 없으면 .env에서 값을 읽습니다. 없으면 빈 문자열입니다."""
    env = dict(os.environ) if env is None else env
    if value := env.get(name, "").strip():
        return value
    path = _ROOT / ".env" if dotenv is None else dotenv
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key.strip() == name and (value := value.strip().strip('"').strip("'")):
                return value
    return ""


def _api_key(env: dict[str, str] | None = None, dotenv: Path | None = None) -> str:
    if key := _setting("OPENAI_API_KEY", env, dotenv):
        return key
    raise LLMUnavailable("OPENAI_API_KEY가 없습니다(.env 또는 환경 변수)")


def _model(env: dict[str, str] | None = None, dotenv: Path | None = None) -> str:
    """OPENAI_MODEL이 있으면 그 모델, 없으면 시험한 기본 모델입니다. 키마다 쓸 수 있는 모델이 다를 때 씁니다."""
    return _setting("OPENAI_MODEL", env, dotenv) or MODEL


def _effort(env: dict[str, str] | None = None, dotenv: Path | None = None) -> str | None:
    """OPENAI_REASONING_EFFORT 값(기본 none). 추론 설정을 받지 않는 모델은 off로 두면 보내지 않습니다."""
    value = _setting("OPENAI_REASONING_EFFORT", env, dotenv) or REASONING_EFFORT
    return None if value.lower() == "off" else value


def complete_json(
    system: str,
    user: str,
    schema: dict[str, Any],
    *,
    name: str = "result",
    model: str | None = None,
    client: Any = None,
) -> dict:
    """지시문과 질문을 보내고 JSON 스키마(strict)에 맞는 응답을 dict로 돌려줍니다.

    client는 시험에서 가짜를 넣기 위한 자리입니다. 없으면 OpenAI 클라이언트를 만듭니다.
    """
    try:
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=_api_key(), timeout=TIMEOUT_SECONDS)
        request: dict[str, Any] = {
            "model": model or _model(),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
        }
        if effort := _effort():
            request["reasoning_effort"] = effort
        response = client.chat.completions.create(**request)
        return json.loads(response.choices[0].message.content)
    except LLMUnavailable:
        raise
    except Exception as exc:  # 네트워크·한도·형식 오류를 모두 같은 실패로 다룹니다
        raise LLMUnavailable(f"LLM 호출 실패: {type(exc).__name__}") from exc


def embed_texts(texts: list[str], *, client: Any = None) -> list[list[float]]:
    """글마다 임베딩 벡터를 돌려줍니다. 요청 1번이며 자동 재시도는 하지 않습니다(호출 수를 셀 수 있게).

    client는 시험에서 가짜를 넣기 위한 자리입니다.
    """
    try:
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=_api_key(), timeout=TIMEOUT_SECONDS, max_retries=0)
        response = client.embeddings.create(model=EMBEDDING_MODEL, input=texts, dimensions=EMBEDDING_DIMENSIONS)
        vectors = [row.embedding for row in sorted(response.data, key=lambda row: row.index)]
    except LLMUnavailable:
        raise
    except Exception as exc:
        raise LLMUnavailable(f"임베딩 호출 실패: {type(exc).__name__}") from exc
    if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
        raise LLMUnavailable("임베딩 응답의 건수나 차원이 요청과 다릅니다")
    return vectors


def main() -> int:
    """이 키와 모델로 호출이 되는지 확인합니다: python -m shared.llm (키 값은 출력하지 않습니다)."""
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"], "additionalProperties": False}
    model = _model()
    try:
        complete_json("JSON으로 답한다.", "answer에 ok라고 적어라.", schema, name="check")
    except LLMUnavailable as exc:
        print(f"실패: 모델 {model} — {exc}")
        return 1
    print(f"성공: 모델 {model}로 호출이 됩니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
