"""NeMo가 레일 흐름에서 부르는 action. 기존 키워드 규칙을 그대로 감쌉니다."""

from __future__ import annotations

from nemoguardrails.actions import action

from members.verify.tools.input_rail import keyword_input
from members.verify.tools.output_rail import check_output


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
