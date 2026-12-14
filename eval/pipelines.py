"""평가가 부르는 파이프라인: 문항 하나를 받아 최종 State(verdict 포함)를 돌려줍니다.

실제 그래프가 만들어지면 `--pipeline 모듈:함수`로 연결합니다. 그 전에는 fixture 파이프라인으로 배선만 확인합니다.
"""

import importlib
from collections.abc import Callable

from eval.golden import GoldenItem
from members.verify.agent import DEFAULT_FIXTURE, load_state, verify_node
from shared.contracts.state import GraphState

Pipeline = Callable[[GoldenItem], GraphState]


def fixture_pipeline(item: GoldenItem) -> GraphState:
    """샘플 State에 문항의 질문·기준일을 넣고 검증만 돌립니다. 모든 문항에 같은 답이 나와 배선 확인용입니다."""
    state = load_state(DEFAULT_FIXTURE)
    state["question"] = item.question
    if item.as_of:
        state["as_of"] = item.as_of
    state["verdict"] = verify_node(state)["verdict"]
    return state


def resolve_pipeline(spec: str) -> Pipeline:
    """'fixture' 또는 '모듈:함수' 문자열을 파이프라인 함수로 바꿉니다."""
    if spec == "fixture":
        return fixture_pipeline
    module_name, _, function_name = spec.partition(":")
    if not function_name:
        raise ValueError("파이프라인은 'fixture' 또는 '모듈:함수' 형식이어야 합니다")
    return getattr(importlib.import_module(module_name), function_name)
