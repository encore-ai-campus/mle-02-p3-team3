"""입력 레일 LLM 점검 층(2층): 키워드 규칙이 놓친 질문을 LLM이 한 번 더 봅니다 (기획서 수정본 7장).

키워드 규칙(`input_rail.py`, 1층)은 적어 둔 표현만 잡습니다. 이 층은 **그 위에 더 엄격하게만** 얹습니다.
- 1층이 걸지 않은 질문만 봅니다. 1층이 이미 거절한 질문은 LLM으로 보내지 않습니다.
- LLM은 거절만 더할 수 있고, 1층의 거절을 풀어 주지는 못합니다.
- 키가 없거나 호출·응답이 잘못되면 아무것도 더하지 않습니다(1층 결과 그대로, 질문은 검색으로 갑니다).
- 기본은 꺼져 있습니다. 환경 변수(또는 저장소 루트 `.env`) `INPUT_RAIL_LLM=1`일 때만 켜집니다.
  시험과 개발 PC에서 의도치 않게 외부 호출이 나가지 않게 하려는 것입니다. 출력 레일의 `OUTPUT_RAIL_LLM`과는 따로 켭니다.
- **1층을 통과한 질문 원문이 OpenAI로 전송됩니다**(질문 해석 LLM과 같은 범위). 질문은 앞 `MAX_QUESTION_CHARS`자까지만 보냅니다.
- 호출 결과는 Langfuse 점수 `input_rail_llm`(ok / failed)과 `input_rail_layer`(LLM이 거절했을 때 "llm")로 남습니다(`status_log`).
  점수가 없으면 꺼져 있거나 보낼 질문이 없었던 것입니다. 켠 채 측정할 때는 failed가 없는지 먼저 확인하세요(failed면 1층 결과뿐입니다).

LLM이 고르는 것은 레일 ID 하나뿐입니다(스키마가 I1~I6과 none만 허용). 사용자에게 보이는 문구는 1층과 같은 코드의 문구입니다.
"""

import json
import os
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path
from typing import Any

# 예외 클래스만 가져옵니다. nemo_runner는 표준 라이브러리만 바로 import하고 NeMo 패키지는 쓸 때 불러옵니다.
from members.verify.guardrails.nemo_runner import LLMRailFailed

ENV_FLAG = "INPUT_RAIL_LLM"
ENGINE_FLAG = "RAIL_ENGINE"  # nemo면 2층을 NeMo Guardrails로 돌립니다. 없거나 다른 값이면 자체 코드 경로입니다.
_ROOT = Path(__file__).resolve().parents[3]
_ON = {"1", "true", "on", "yes"}

RAIL_IDS = ("I1", "I2", "I3", "I4", "I5", "I6")
MAX_QUESTION_CHARS = 500

# 지시문은 NeMo 설정(guardrails/llm/prompts.yml) 한 곳에 둡니다. 자체 코드 경로와 NeMo 경로가 같은 지시문을 씁니다.
PROMPTS = _ROOT / "members/verify/guardrails/llm/prompts.yml"
PROMPT_TASK = "self_check_input"


def _load_system_prompt(path: Path = PROMPTS, task: str = PROMPT_TASK) -> str:
    import yaml

    prompts = yaml.safe_load(path.read_text(encoding="utf-8"))["prompts"]
    messages = next(p["messages"] for p in prompts if p["task"] == task)
    return next(m["content"] for m in messages if m["type"] == "system").rstrip("\n")


SYSTEM_PROMPT = _load_system_prompt()

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"rail": {"type": "string", "enum": ["none", *RAIL_IDS]}},
    "required": ["rail"],
    "additionalProperties": False,
}

# run_traced가 한 번 실행하는 동안 호출 결과("ok"/"failed"/"hit")를 모으는 목록입니다. 추적 밖에서는 None이라 아무것도 남기지 않습니다.
# 노드가 다른 스레드의 복사된 문맥에서 돌아도 같은 목록 객체를 보므로, 값을 바꾸지 않고 목록에 덧붙입니다.
status_log: ContextVar[list[str] | None] = ContextVar("input_rail_llm_status", default=None)

Complete = Callable[..., dict]
Judge = Callable[[str], str | None]


def _setting(name: str, env: dict[str, str] | None = None, dotenv: Path | None = None) -> str:
    """환경 변수가 먼저고, 없으면 저장소 루트 .env에서 읽습니다."""
    env = dict(os.environ) if env is None else env
    value = env.get(name, "").strip()
    path = _ROOT / ".env" if dotenv is None else dotenv
    if not value and path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, raw = line.strip().partition("=")
            if sep and key.strip() == name:
                value = raw.strip().strip('"').strip("'")
                break
    return value


def enabled(env: dict[str, str] | None = None, dotenv: Path | None = None) -> bool:
    """INPUT_RAIL_LLM이 켜져 있는지 봅니다. 환경 변수가 먼저고, 없으면 저장소 루트 .env를 읽습니다."""
    return _setting(ENV_FLAG, env, dotenv).lower() in _ON


def engine(env: dict[str, str] | None = None, dotenv: Path | None = None) -> str:
    """2층을 돌릴 곳: "nemo"(NeMo Guardrails) 또는 "code"(자체 코드, 기본)."""
    return "nemo" if _setting(ENGINE_FLAG, env, dotenv).lower() == "nemo" else "code"


def judge_question(question: str | None, complete: Complete | None = None) -> str | None:
    """질문 → 걸린 레일 ID(I1~I6). 걸리지 않으면 None입니다.

    호출이나 응답 해석이 실패하면 None입니다(1층 결과만 쓰게 됩니다). 모르는 레일 ID는 버립니다.
    """
    text = (question or "").strip()
    if not text:
        return None
    log = status_log.get()
    try:
        if complete is None:
            from shared.llm import complete_json as complete
        payload = json.dumps({"question": text[:MAX_QUESTION_CHARS]}, ensure_ascii=False)
        rail = complete(SYSTEM_PROMPT, payload, SCHEMA, name="input_rail")["rail"]
    except Exception:  # noqa: BLE001 — 키 없음, 네트워크, 형식 오류를 모두 '더하지 않음'으로 다룹니다.
        if log is not None:
            log.append("failed")
        return None
    if log is not None:
        log.append("ok")
    if rail in RAIL_IDS:
        if log is not None:
            log.append("hit")
        return rail
    return None


def nemo_judge(question: str | None) -> str | None:
    """`judge_question`과 같은 판단을 NeMo Guardrails 설정(guardrails/llm/)으로 합니다. 기록(ok/failed/hit)도 같습니다.

    - LLM 호출·응답 해석이 실패하면 거절을 더하지 않습니다(failed 기록, 자체 코드 경로와 같은 fail-open).
    - NeMo 자체를 쓸 수 없으면(패키지·설정 오류, 키 없음 등) 자체 코드 경로로 대체합니다(engine:fallback 기록).
    """
    text = (question or "").strip()
    if not text:
        return None
    log = status_log.get()
    try:
        from members.verify.guardrails import nemo_runner

        rail = nemo_runner.judge_input_llm(text)
    except LLMRailFailed:  # NeMo는 돌았지만 LLM 호출·해석이 실패함 → 자체 코드 경로와 같은 fail-open
        if log is not None:
            log.extend(["engine:nemo", "failed"])
        return None
    except Exception as exc:  # noqa: BLE001 — NeMo 자체를 쓸 수 없음(패키지·설정·키) → 자체 코드 경로로 대체
        _warn_nemo_failed(exc)
        if log is not None:
            log.append("engine:fallback")
        return judge_question(question)
    if log is not None:
        log.extend(["engine:nemo", "ok"])
    if rail in RAIL_IDS:
        if log is not None:
            log.append("hit")
        return rail
    return None


_warned = False


def _warn_nemo_failed(exc: Exception) -> None:
    global _warned
    if not _warned:
        _warned = True
        import logging

        logging.getLogger(__name__).warning("NeMo Guardrails로 2층을 돌릴 수 없어 자체 코드 경로를 씁니다: %s", type(exc).__name__)


def default_judge() -> Judge | None:
    """켜져 있으면 실제 LLM 점검을, 꺼져 있으면 None을 돌려줍니다. RAIL_ENGINE=nemo면 NeMo 경로를 씁니다."""
    if not enabled():
        return None
    return nemo_judge if engine() == "nemo" else judge_question
