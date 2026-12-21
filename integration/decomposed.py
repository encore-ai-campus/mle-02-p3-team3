"""독립적인 하위 질문으로 나누어 각각 기존 그래프를 돌립니다(기본은 꺼짐, 화면 토글로 켭니다).

기조: 독립적인 하위 질문은 분해해서 각각 검증하고, 앞 답에 의존하는 홉은 그래프 경로가 한 번에 처리합니다(분해 기준은
`members/reasoning/tools/decompose_question.py`).

- 하위 질문 하나하나가 평범한 질문이라 입력 레일, Gate 1·2, 출력 레일을 그대로 지납니다. 이 모듈은 판정하지 않고,
  하위 질문의 판정을 합쳐 새 판정을 만들지도 않습니다.
- 입력 레일(키워드, 2층이 켜져 있으면 LLM 점검까지)에 걸리는 질문은 분해하지 않고 원문 그대로 그래프에 보냅니다(거절은 원문 전체에 대해 한 번 합니다).
- 분해에는 LLM이 한 번 쓰이며 질문 원문이 OpenAI로 전송됩니다. 실패하면 원문 한 개로 처리합니다.
"""

from collections.abc import Callable
from typing import Any

from members.reasoning.tools.decompose_question import decompose_question
from members.verify.tools.input_rail import check_input
from members.verify.tools.input_rail_llm import default_judge


def run_decomposed(
    question: str,
    run_one: Callable[[str], dict[str, Any]],
    decompose: Callable[[str], list[str]] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """(하위 질문, 그 질문의 최종 State) 목록을 돌려줍니다. 나누지 않으면 원문 한 개입니다."""
    # 입력 레일 2층(LLM)이 켜져 있으면 원문 전체를 먼저 보게 합니다. 거절될 질문에는 분해 호출을 쓰지 않습니다.
    if check_input(question, default_judge()) is not None:
        parts = [question]
    else:
        parts = (decompose or decompose_question)(question)
    return [(part, run_one(part)) for part in parts]
