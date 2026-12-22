"""평가가 부르는 파이프라인: 문항 하나를 받아 최종 State(verdict 포함)를 돌려줍니다.

`--pipeline eval.pipelines:fake_path_pipeline`(가짜 경로 E2E), `eval.pipelines:graph_pipeline`(실제 노드),
`eval.pipelines:app_pipeline`(화면에서 LLM을 켠 실행과 같은 구성, RAGAS 측정용)으로 그래프를 돌립니다.
`fixture`는 검증만 돌리는 배선 확인용입니다.
"""

import importlib
import os
from collections.abc import Callable
from functools import partial
from unittest.mock import patch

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


def _run_graph(item: GoldenItem, nodes: dict | None) -> GraphState:
    """문항의 기준일(item.as_of)이 없으면 None으로 넘기고, 오늘 날짜를 채워 넣지 않습니다.

    질문 해석 노드(interpret)를 쓰는 그래프(기본 그래프, 또는 nodes에 "interpret"를 넣은 경우)는 질문 속 날짜를 그 노드가
    읽으므로 `read_question=False`로 시작합니다. 그렇지 않으면 단어 규칙(check_as_of)이 읽도록 기본값으로 시작합니다.
    """
    from integration.supervisor import build_graph, initial_state

    uses_interpret = nodes is None or "interpret" in nodes
    start = initial_state(item.question, item.as_of, read_question=not uses_interpret)
    return build_graph(nodes).invoke(start)


def graph_pipeline(item: GoldenItem) -> GraphState:
    """실제 노드 전체(입력 레일 → 검색 → 관문 → 추론 → 출력 레일)를 돌립니다. 검색의 경로가 비어 있으면 R2로 보류됩니다."""
    return _run_graph(item, None)


def app_pipeline(item: GoldenItem) -> GraphState:
    """화면에서 LLM을 켠 실행과 같은 구성으로 돌립니다(`integration.app.ask(..., use_llm=True)`를 그대로 부릅니다).

    질문 해석·law Writer·Supervisor(LLM)·질문 분해가 켜져 있어, law 질문도 인용 답변이 나옵니다(`graph_pipeline`은 law
    Writer가 없어 law 질문이 모두 근거 없음으로 보류됩니다). 질문 원문이 OpenAI로 나가고, NEO4J_URI가 있으면 Aura를 읽습니다.
    검색 노드는 .env를 읽지 않으므로 NEO4J_* 는 환경 변수로 주어야 합니다.
    """
    from integration.app import ask

    return ask(item.question, item.as_of, True)


def _without_graph(search: Callable, state: GraphState) -> dict:
    """NEO4J_URI가 있어도 가짜 경로에 실제 경로가 섞이지 않게 그래프 조회를 끄고 검색합니다."""
    with patch.dict(os.environ, {"NEO4J_URI": ""}):
        return search(state)


def fake_path_pipeline(item: GoldenItem) -> GraphState:
    """진짜 노드에 검수 완료 4개 성분의 가짜 경로만 덧붙여 돌립니다. 배선 확인용이라 점수는 최종 성능이 아닙니다."""
    from eval.fake_paths import with_fake_paths
    from integration.supervisor import default_nodes

    nodes = default_nodes()
    nodes["search"] = with_fake_paths(partial(_without_graph, nodes["search"]))
    return _run_graph(item, nodes)


def resolve_pipeline(spec: str) -> Pipeline:
    """'fixture' 또는 '모듈:함수' 문자열을 파이프라인 함수로 바꿉니다."""
    if spec == "fixture":
        return fixture_pipeline
    module_name, _, function_name = spec.partition(":")
    if not function_name:
        raise ValueError("파이프라인은 'fixture' 또는 '모듈:함수' 형식이어야 합니다")
    return getattr(importlib.import_module(module_name), function_name)
