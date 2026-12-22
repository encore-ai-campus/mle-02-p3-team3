"""출력 레일 LLM 점검 층: 키워드 규칙이 놓친 문장을 LLM이 한 번 더 봅니다 (기획서 수정본 7장).

키워드 규칙(`output_rail.py`)은 적어 둔 표현만 잡습니다. 이 층은 **그 위에 더 엄격하게만** 얹습니다.
- LLM이 걸었다고 한 문장은 키워드 결과와 합쳐 더 앞선 레일(O5 → O1 → O4 → O3)을 씁니다. 키워드가 잡은 것을 LLM이 풀어 주지는 못합니다.
- 키가 없거나 호출·응답이 잘못되면 아무것도 더하지 않습니다(키워드 결과 그대로). 단, 법 질문 답변(ANSWERED)의 LLM 설명 문장은
  점검하지 못한 채 내보내지 않고 뺍니다(fail-closed, `Unchecked`, law 관문 명세 7절). 다 빠지면 근거 없음 보류(R2)입니다.
- 기본은 꺼져 있습니다. 환경 변수(또는 저장소 루트 `.env`) `OUTPUT_RAIL_LLM=1`일 때만 켜집니다. 시험과 개발 PC에서 의도치 않게 외부 호출이 나가지 않게 하려는 것입니다.
- 사용자에게 보일 답변 문장만 보냅니다. 질문 원문은 보내지 않습니다. 단, 이 전제는 지금 문장에 들어가는 값이 질문이 아니라
  법령·그래프·날짜에서 온다는 데 기대고 있습니다(자리표시자는 condition·detail·as_of뿐, 시험이 확인합니다).
  질문에서 온 글자가 문장에 들어가게 바꾸면 그 문장이 OpenAI로 전송되니 먼저 이 점을 다시 따져야 합니다.
- 호출이 성공했는지는 Langfuse 점수 `output_rail_llm`(ok / failed)로 남습니다(`status_log`). 사용자 화면에는 아무것도 더하지 않습니다.
  점수가 없으면 꺼져 있거나 보낼 문장이 없었던 것입니다. 켠 채 측정할 때는 failed가 없는지 먼저 확인하세요(failed면 키워드 결과뿐입니다).
- 지시문은 NeMo 설정(`guardrails/llm/prompts.yml`, task self_check_output) 한 곳에 둡니다. `RAIL_ENGINE=nemo`이면 같은 지시문·스키마로
  NeMo Guardrails가 점검하고(`nemo_judge`), 어느 쪽이 돌았는지는 점수 `output_rail_engine`(nemo / fallback)으로 남습니다. 입력 레일 2층과 같은 스위치입니다.
"""

import json
import os
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from pathlib import Path
from typing import Any

# 예외 클래스만 가져옵니다. nemo_runner는 표준 라이브러리만 바로 import하고 NeMo 패키지는 쓸 때 불러옵니다.
from members.verify.guardrails.nemo_runner import LLMRailFailed

ENV_FLAG = "OUTPUT_RAIL_LLM"
ENGINE_FLAG = "RAIL_ENGINE"  # nemo면 2층을 NeMo Guardrails로 돌립니다(입력 레일 2층과 같은 스위치).
_ROOT = Path(__file__).resolve().parents[3]
_ON = {"1", "true", "on", "yes"}

RAIL_IDS = ("O1", "O3", "O4", "O5")

# 지시문은 NeMo 설정(guardrails/llm/prompts.yml) 한 곳에 둡니다. 자체 코드 경로와 NeMo 경로가 같은 지시문을 씁니다.
PROMPTS = _ROOT / "members/verify/guardrails/llm/prompts.yml"
PROMPT_TASK = "self_check_output"


def _load_system_prompt(path: Path = PROMPTS, task: str = PROMPT_TASK) -> str:
    import yaml

    prompts = yaml.safe_load(path.read_text(encoding="utf-8"))["prompts"]
    messages = next(p["messages"] for p in prompts if p["task"] == task)
    return next(m["content"] for m in messages if m["type"] == "system").rstrip("\n")


SYSTEM_PROMPT = _load_system_prompt()

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "rail": {"type": "string", "enum": ["none", *RAIL_IDS]},
                },
                "required": ["index", "rail"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}

# run_traced가 한 번 실행하는 동안 호출 결과("ok"/"failed")를 모으는 목록입니다. 추적 밖에서는 None이라 아무것도 남기지 않습니다.
# 노드가 다른 스레드의 복사된 문맥에서 돌아도 같은 목록 객체를 보므로, 값을 바꾸지 않고 목록에 덧붙입니다.
status_log: ContextVar[list[str] | None] = ContextVar("output_rail_llm_status", default=None)

Complete = Callable[..., dict]


class Unchecked(dict):
    """점검하지 못함(호출·응답 해석 실패). 빈 결과와 똑같이 쓰이지만, 법 질문 답변의 LLM 설명 문장은 이 표시를 보고 뺍니다(fail-closed).

    성분 판정 답변 등 다른 곳은 지금처럼 빈 결과로 다룹니다(fail-open). 명세: docs/review/2026-12-19_law_관문_명세_초안.md 7절.
    """

Judge = Callable[[Sequence[str]], dict[str, str]]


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
    """OUTPUT_RAIL_LLM이 켜져 있는지 봅니다. 환경 변수가 먼저고, 없으면 저장소 루트 .env를 읽습니다."""
    return _setting(ENV_FLAG, env, dotenv).lower() in _ON


def engine(env: dict[str, str] | None = None, dotenv: Path | None = None) -> str:
    """2층을 돌릴 곳: "nemo"(NeMo Guardrails) 또는 "code"(자체 코드, 기본)."""
    return "nemo" if _setting(ENGINE_FLAG, env, dotenv).lower() == "nemo" else "code"


def payload(texts: Sequence[str]) -> str:
    """LLM에 보낼 user 메시지: 문장 목록을 번호와 함께 JSON으로 감쌉니다(자체 코드 경로와 NeMo 경로가 같은 값을 보냄)."""
    return json.dumps({"sentences": [{"index": i, "text": t} for i, t in enumerate(texts)]}, ensure_ascii=False)


def _hits(results: Any, texts: Sequence[str]) -> dict[str, str]:
    """LLM 응답(results) → 문장별 레일 ID. 모르는 레일 ID나 범위 밖 번호는 버립니다."""
    hits: dict[str, str] = {}
    for item in results if isinstance(results, list) else []:
        index, rail = item.get("index") if isinstance(item, dict) else None, item.get("rail") if isinstance(item, dict) else None
        if isinstance(index, int) and 0 <= index < len(texts) and rail in RAIL_IDS:
            hits[texts[index]] = rail
    return hits


def judge_sentences(sentences: Sequence[str], complete: Complete | None = None) -> dict[str, str]:
    """문장 → 걸린 레일 ID. 걸리지 않은 문장은 담지 않습니다.

    호출이나 응답 해석이 실패하면 빈 `Unchecked`입니다(키워드 결과만 쓰고, 법 질문 설명 문장은 뺍니다). 모르는 레일 ID나 범위 밖 번호는 버립니다.
    """
    texts = [s for s in sentences if s and s.strip()]
    if not texts:
        return {}
    log = status_log.get()
    try:
        if complete is None:
            from shared.llm import complete_json as complete
        results = complete(SYSTEM_PROMPT, payload(texts), SCHEMA, name="output_rail")["results"]
    except Exception:  # noqa: BLE001 — 키 없음, 네트워크, 형식 오류를 모두 '더하지 않음'으로 다룹니다.
        if log is not None:
            log.append("failed")
        return Unchecked()
    if log is not None:
        log.append("ok")
    return _hits(results, texts)


def nemo_judge(sentences: Sequence[str]) -> dict[str, str]:
    """`judge_sentences`와 같은 판단을 NeMo Guardrails 설정(guardrails/llm/)으로 합니다. 기록(ok/failed)도 같습니다.

    - LLM 호출·응답 해석이 실패하면 빈 `Unchecked`입니다(failed 기록, 키워드 결과 그대로, 법 질문 설명 문장은 뺌).
    - NeMo 자체를 쓸 수 없으면(패키지·설정 오류, 키 없음 등) 자체 코드 경로로 대체합니다(engine:fallback 기록).
    """
    texts = [s for s in sentences if s and s.strip()]
    if not texts:
        return {}
    log = status_log.get()
    try:
        from members.verify.guardrails import nemo_runner

        results = nemo_runner.judge_output_llm(texts)
    except LLMRailFailed:  # NeMo는 돌았지만 LLM 호출·해석이 실패함 → 자체 코드 경로와 같게 Unchecked(법 질문 설명은 뺌)
        if log is not None:
            log.extend(["engine:nemo", "failed"])
        return Unchecked()
    except Exception as exc:  # noqa: BLE001 — NeMo 자체를 쓸 수 없음(패키지·설정·키) → 자체 코드 경로로 대체
        _warn_nemo_failed(exc)
        if log is not None:
            log.append("engine:fallback")
        return judge_sentences(sentences)
    if log is not None:
        log.extend(["engine:nemo", "ok"])
    return _hits(results, texts)


_warned = False


def _warn_nemo_failed(exc: Exception) -> None:
    global _warned
    if not _warned:
        _warned = True
        import logging

        logging.getLogger(__name__).warning("NeMo Guardrails로 출력 2층을 돌릴 수 없어 자체 코드 경로를 씁니다: %s", type(exc).__name__)


def default_judge() -> Judge | None:
    """켜져 있으면 실제 LLM 점검을, 꺼져 있으면 None을 돌려줍니다. RAIL_ENGINE=nemo면 NeMo 경로를 씁니다."""
    if not enabled():
        return None
    return nemo_judge if engine() == "nemo" else judge_sentences
