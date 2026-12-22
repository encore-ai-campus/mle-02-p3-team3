"""NeMo가 레일 흐름에서 부르는 action입니다.

- 1층(키워드): 기존 키워드 규칙을 그대로 감쌉니다(`keyword/rails.co`).
- 2층(LLM 점검): NeMo 설정의 모델과 지시문(`llm/config.yml`, `llm/prompts.yml`)으로 LLM에 묻고 레일 ID를 돌려줍니다(`llm/rails.co`).
  출력 2층은 문장 여러 개를 한 번에 보내므로, 걸린 문장의 번호·레일 ID 목록을 JSON 문자열로 돌려줍니다.
  NeMo 기본 `self check input`은 막을지 말지만 돌려주지만, 화면은 어느 레일인지로 안내 문구를 고르므로 레일 ID를 받습니다.
"""

from __future__ import annotations

import json
from typing import Any

from nemoguardrails.actions import action
from nemoguardrails.llm.call import llm_call

from members.verify.tools.input_rail import keyword_input
from members.verify.tools.input_rail_llm import MAX_QUESTION_CHARS, RAIL_IDS, SCHEMA
from members.verify.tools.output_rail import check_output
from members.verify.tools.output_rail_llm import RAIL_IDS as OUTPUT_RAIL_IDS
from members.verify.tools.output_rail_llm import SCHEMA as OUTPUT_SCHEMA

# LLM 호출·응답 해석이 실패했다는 표시입니다. 레일 ID와 겹치지 않는 값이며 nemo_runner가 '거절을 더하지 않음'으로 바꿉니다.
FAILED = "FAILED"
INPUT_TASK = "self_check_input"
OUTPUT_TASK = "self_check_output"


@action(name="keyword_input_check")
async def keyword_input_check(context: dict | None = None) -> str:
    """걸린 입력 레일 ID를, 안 걸리면 빈 문자열을 돌려줍니다."""
    rail = keyword_input((context or {}).get("user_message", ""))
    return rail.rail_id if rail else ""


@action(name="keyword_output_check")
async def keyword_output_check(context: dict | None = None) -> str:
    """걸린 출력 레일 ID를, 안 걸리면 빈 문자열을 돌려줍니다."""
    rail = check_output((context or {}).get("bot_message", ""))
    return rail.rail_id if rail else ""


@action(name="llm_input_check")
async def llm_input_check(llm: Any = None, llm_task_manager: Any = None, context: dict | None = None) -> str:
    """2층: LLM이 고른 레일 ID(I1~I6), 거절할 것이 없으면 빈 문자열, 호출·해석이 실패하면 FAILED를 돌려줍니다.

    자체 코드 경로(`judge_question`)와 같은 입력(질문을 JSON으로 감싸 앞 MAX_QUESTION_CHARS자)과 같은 응답 스키마를 씁니다.
    """
    text = ((context or {}).get("user_message") or "").strip()
    if not text:
        return ""
    payload = json.dumps({"question": text[:MAX_QUESTION_CHARS]}, ensure_ascii=False)
    try:
        prompt = llm_task_manager.render_task_prompt(task=INPUT_TASK, context={"user_input": payload})
        response_format = {"type": "json_schema", "json_schema": {"name": "input_rail", "strict": True, "schema": SCHEMA}}
        response = await llm_call(llm, prompt, llm_params={"response_format": response_format})
        rail = json.loads(response.content)["rail"]
    except Exception:  # noqa: BLE001 — 키 없음, 네트워크, 형식 오류를 모두 '실패'로 다룹니다(거절을 더하지 않음).
        return FAILED
    return rail if rail in RAIL_IDS else ""


@action(name="llm_output_check")
async def llm_output_check(llm: Any = None, llm_task_manager: Any = None, context: dict | None = None) -> str:
    """출력 2층: 걸린 문장의 번호와 레일 ID 목록(JSON 문자열), 걸린 문장이 없으면 빈 문자열, 호출·해석이 실패하면 FAILED.

    bot_message는 nemo_runner가 만든 문장 목록 JSON(`output_rail_llm.payload`)이며 그대로 user 메시지로 보냅니다.
    자체 코드 경로(`judge_sentences`)와 같은 지시문·응답 스키마를 씁니다. 번호 범위는 부르는 쪽(`output_rail_llm`)이 다시 확인합니다.
    """
    payload = ((context or {}).get("bot_message") or "").strip()
    if not payload:
        return ""
    try:
        prompt = llm_task_manager.render_task_prompt(task=OUTPUT_TASK, context={"bot_response": payload})
        response_format = {"type": "json_schema", "json_schema": {"name": "output_rail", "strict": True, "schema": OUTPUT_SCHEMA}}
        response = await llm_call(llm, prompt, llm_params={"response_format": response_format})
        results = json.loads(response.content)["results"]
        flagged = [
            {"index": item["index"], "rail": item["rail"]}
            for item in results
            if isinstance(item, dict) and isinstance(item.get("index"), int) and item.get("rail") in OUTPUT_RAIL_IDS
        ]
    except Exception:  # noqa: BLE001 — 키 없음, 네트워크, 형식 오류를 모두 '실패'로 다룹니다(아무것도 더하지 않음).
        return FAILED
    return json.dumps(flagged) if flagged else ""
