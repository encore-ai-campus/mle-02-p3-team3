"""[오너 2] Supervisor: 재검색·재작성·보류만 고르는 얇은 라우터와 LangGraph 연결.

흐름 (수정본 "Verifier → Writer" 순서에 맞춰 검증을 초안 전후 두 번 부릅니다):

    input_rail ─┬ 거절(REFUSED) → output_rail
                └ 통과 → check_as_of ─┬ 시점을 확정할 수 없음(HOLD R4) → output_rail
                                      └ 통과 → search → check_period ─┬ 말한 기간 중 기준이 바뀜(HOLD R4) → output_rail
                                                                     └ 통과 → gate1

    search → gate1 ─┬ 통과(verdict=None) → reasoning → gate2 ─┬ BLOCKED·NOT_LISTED·HOLD → output_rail
                    ├ RETRY → count_retry → search             ├ RETRY(R5) → count_rewrite → reasoning
                    └ HOLD  → output_rail                      └ RETRY(그 외) → count_retry → search

    LLM을 켠 실행은 처음 나온 HOLD(R1)를 decide_names로 보냅니다(이름 확정, 질문당 1회):
        decide_names ─┬ 이름을 확정함 → count_retry → search(확정한 후보로) → … → gate1
                      └ 보류 → output_rail

    output_rail(출력 레일 O1·O3·O4·O5) → 끝

출력 레일은 입력 레일처럼 고정 노드입니다. 어느 길로 끝나든 사용자에게 보이는 문장은 마지막에 한 번 검사를 받습니다.

State는 각자 자기 칸만 씁니다. 이 파일이 쓰는 칸은 `retries`, `rewrites`(카운터 노드)와 `decisions`(결정 노드)뿐이고,
재검색 카운터 노드는 낡은 `draft`를 비웁니다(아래 `count_retry`).
예외로 `force_hold`는 상한을 넘은 RETRY가 새어 나왔을 때만 verdict를 HOLD로 바꿉니다(무한 루프 방지용 안전망).
`output_rail`(검증 담당, members/verify)은 마지막에 `verdict`를 쓰고, 문장을 낮추거나 지웠을 때는 `draft`도 씁니다.
이렇게 고친 draft는 Gate 2를 다시 거치지 않습니다(설명 문장을 LLM이 쓰게 되면 다시 논의).

route는 부작용 없는 순수 함수입니다. LangGraph의 조건부 엣지는 State를 바꿀 수 없어서, 횟수 증가는
카운터 노드가 맡습니다.
"""

from collections.abc import Callable, Mapping
from datetime import date
from typing import TYPE_CHECKING, Any, Literal, TypedDict

from members.reasoning.tools.resolve_as_of import (
    describe_changes,
    has_unresolved_date,
    period_in_question,
    resolve_as_of,
)
from shared.contracts.schemas import (
    Decision,
    PartResult,
    ReasonCode,
    RetrievalResult,
    Verdict,
)
from shared.contracts.state import GraphState

if TYPE_CHECKING:
    from integration.confirm_names import AskNames
    from integration.supervisor_policy import Ask
    from members.verify.tools.input_rail_llm import Judge

MAX_RETRIES = 2  # 재검색은 질문당 최대 2회 (수정본 4장). 검증의 MAX_RETRIES와 같아야 하며 테스트가 확인합니다.
MAX_REWRITES = 1  # 재작성은 1회 (수정본 4장 R5)

Destination = Literal["reasoning", "search", "rewrite", "hold", "end"]

HOLD_MESSAGE = "근거를 확인하지 못해 확정하지 않습니다."
UNKNOWN_DATE_MESSAGE = "어느 날짜 기준인지 확정할 수 없어 보류합니다. 2024년 4월 14일처럼 연·월·일을 알려 주세요."

NodeFn = Callable[[Any], dict]


def initial_state(question: str, as_of: date | None = None, *, read_question: bool = True) -> GraphState:
    """그래프를 시작할 State입니다. 카운터를 0으로 두는 책임은 Supervisor에 있습니다.

    as_of를 주지 않으면 질문에 적힌 날짜, 그것도 없으면 오늘을 기준일로 씁니다.
    월·연도로 말했으면 as_of_start~as_of에 그 기간을 담고, 검색 뒤 check_period가 확인합니다.
    그 밖에 날짜를 확정할 수 없으면 None으로 두고 check_as_of가 보류합니다.

    질문 해석 노드(interpret)를 쓰는 그래프는 `read_question=False`로 시작합니다. 그러면 as_of에는 화면에서 사용자가
    직접 입력한 날짜만 담기고(없으면 None), 질문 속 날짜는 해석 노드가 읽습니다. 입력하지 않았는데 오늘 날짜를 넣으면
    해석 노드가 그것을 사용자가 입력한 날짜로 보고 질문 속 날짜를 무시합니다.
    """
    if not read_question:
        return {
            "question": question, "as_of": as_of, "as_of_start": None,
            "retrieval": None, "draft": None, "verdict": None, "retries": 0, "rewrites": 0,
        }
    period = None if as_of else period_in_question(question)
    return {
        "question": question,
        "as_of": period[1] if period else resolve_as_of(question, as_of),
        "as_of_start": period[0] if period else None,
        "retrieval": None,
        "draft": None,
        "verdict": None,
        "retries": 0,
        "rewrites": 0,
    }


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """Verdict 객체와 dict(직렬화된 State)를 같은 방식으로 읽습니다."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def route(state: GraphState) -> Destination:
    """verdict와 카운터만 보고 다음 목적지를 고릅니다. State를 바꾸지 않습니다.

    - verdict가 없고 draft도 없음: 검증 통과, 초안을 쓰러 감 → "reasoning"
    - RETRY이고 사유가 R5(주장↔근거 불일치): 재작성, 상한 안이면 "rewrite", 넘으면 "hold"
    - RETRY이고 그 외 사유: 재검색, 상한 안이면 "search", 넘으면 "hold"
    - BLOCKED·NOT_LISTED·HOLD·REFUSED: 끝 → "end"
    - verdict가 없는데 draft가 있음: 검증이 판정하지 못한 비정상 상태 → "hold"
    """
    verdict = state.get("verdict")
    status = _field(verdict, "status")

    if verdict is None:
        return "reasoning" if state.get("draft") is None else "hold"

    if status == "RETRY":
        reasons = {str(r) for r in _field(verdict, "hold_reasons", [])}
        if str(ReasonCode.R5) in reasons:
            return "rewrite" if state.get("rewrites", 0) < MAX_REWRITES else "hold"
        return "search" if state.get("retries", 0) < MAX_RETRIES else "hold"

    return "end"


def count_retry(state: GraphState) -> dict:
    """재검색 횟수를 1 올리고, 이전 검색 결과로 쓴 초안을 비웁니다. 이전 verdict는 새 검증이 덮어씁니다.

    초안을 비우지 않으면, Gate 2가 근거 부족(또는 Supervisor가 fallback)으로 다시 찾게 한 뒤 Gate 1이 통과했을 때 route가
    "판정이 없는데 초안이 있다"(비정상)로 읽어 항상 보류로 닫습니다. 새 검색 결과로는 추론이 초안을 다시 씁니다.
    """
    return {"retries": state.get("retries", 0) + 1, "draft": None}


def count_rewrite(state: GraphState) -> dict:
    """재작성 횟수를 1 올립니다."""
    return {"rewrites": state.get("rewrites", 0) + 1}


def force_hold(state: GraphState) -> dict:
    """상한을 넘었는데도 RETRY가 남아 있을 때 보류로 닫습니다. 직전 verdict의 사유와 주장 목록은 보존합니다."""
    previous = state.get("verdict")
    reasons = [ReasonCode(str(r)) for r in _field(previous, "hold_reasons", [])]
    unsupported = list(_field(previous, "unsupported_claims", []))
    warnings = list(_field(previous, "warnings", []))
    return {
        "verdict": Verdict(
            status="HOLD",
            hold_reasons=reasons,
            unsupported_claims=unsupported,
            message=_field(previous, "message") or HOLD_MESSAGE,
            warnings=warnings,
        )
    }


def check_as_of(state: GraphState) -> dict:
    """시점을 말했는데 날짜도 기간도 알 수 없으면 오늘로 판정하지 않고 보류합니다."""
    question = state.get("question") or ""
    if state.get("as_of") is None and has_unresolved_date(question):
        return {"verdict": Verdict(status="HOLD", hold_reasons=[ReasonCode.R4], message=UNKNOWN_DATE_MESSAGE)}
    return {"verdict": None}


def check_period(state: GraphState) -> dict:
    """월·연도로 물은 질문: 그 기간 중에 기준이 바뀌었으면 무엇이 바뀌었는지 알리고 날짜를 되묻습니다.

    재검색으로 성분이 늘 수 있어 검색할 때마다 확인합니다. 검색은 성분의 지정 이력을 전부 돌려줘야 합니다.
    검색이 경로를 못 찾았으면 판단하지 않고 검증 관문에 넘깁니다.
    """
    since, until, raw = state.get("as_of_start"), state.get("as_of"), state.get("retrieval")
    retrieval = RetrievalResult.model_validate(raw) if since and until and raw is not None else None
    if retrieval is None or not retrieval.paths:
        return {"verdict": None}
    changes = describe_changes(retrieval, since, until)
    if not changes:
        return {"verdict": None}
    message = f"말씀하신 기간 중에 기준이 바뀌었습니다. {' '.join(changes)} 어느 날짜 기준인지 연·월·일로 알려 주세요."
    # 화면이 날짜를 다시 받을 수 있게 비웁니다.
    return {
        "as_of": None,
        "as_of_start": None,
        "verdict": Verdict(status="HOLD", hold_reasons=[ReasonCode.R4], message=message),
    }


def make_decide_nodes(ask: "Ask | None" = None) -> dict[str, NodeFn]:
    """결정 지점 ①②③을 기록하는 노드입니다. ask가 없으면 규칙표, 있으면 LLM이 고르고 코드가 허용 목록을 지킵니다.

    각 노드는 `decisions`에 Decision을 하나 덧붙입니다. 첫 검색에서 hold를 고르면 R1로 닫습니다.
    (검색 노드가 마지막 Decision의 search_mode를 읽는 연결은 검색 담당과 합의한 뒤에 붙입니다.)
    """
    # supervisor_policy가 이 모듈의 상수를 쓰므로 늦게 가져옵니다.
    from integration.supervisor_policy import decide

    def _record(point: str, state: GraphState) -> dict:
        decision = decide(point, state, ask)
        return {"decisions": [*(state.get("decisions") or []), decision]}

    def decide_first(state: GraphState) -> dict:
        update = _record("first_search", state)
        if update["decisions"][-1].action == "hold":
            update["verdict"] = Verdict(status="HOLD", hold_reasons=[ReasonCode.R1], message=HOLD_MESSAGE)
        return update

    return {
        "decide_first": decide_first,
        "decide_gate1": lambda state: _record("gate1", state),
        "decide_gate2": lambda state: _record("gate2", state),
        "decide_split": lambda state: _record("split", state),
    }


def after_split_decision(state: GraphState) -> Literal["split", "search"]:
    """결정 ④의 행동을 목적지로 바꿉니다. split이면 질문을 나누고, 그 밖에는 원문 그대로 첫 검색으로 갑니다."""
    decisions = state.get("decisions") or []
    return "split" if decisions and _field(decisions[-1], "point") == "split" and _field(decisions[-1], "action") == "split" else "search"


def make_run_parts(subgraph: Any, decompose: Callable[[str], list[str]] | None = None) -> NodeFn:
    """결정 ④가 split일 때 질문을 나누고 하위 질문마다 하위 그래프를 돌리는 노드입니다.

    나누는 문장은 `decompose_question`(LLM)이 내고, 코드 검사를 통과하지 못하면 원문 한 개가 돌아옵니다. 그러면 나누지 않은 것으로
    기록(keep)하고 원문 그대로 첫 검색으로 갑니다(fail-closed). 질문 해석이 읽은 이름이 나눈 문장에서 하나라도 사라지거나,
    "A 이외의 제품은"처럼 이름을 대고 그 밖의 것을 묻는 질문이어도 같습니다.
    하위 그래프는 분해를 끈 같은 그래프라서 하위 질문마다 입력 레일, Gate 1·2, 출력 레일을 지나고, 다시 나누지 않습니다. 판정은 합치지 않고
    하위 질문마다 `PartResult`로 담습니다.
    기준일: 부모가 질문 해석으로 정한 기준일을 하위 질문에 그대로 넘깁니다(분해 검사가 날짜를 하나로 맞춥니다). 월·연도로 물은 기간 질문은
    하위 질문이 기간의 시작일을 다시 만들지 못하므로 결정 ④에서 나누지 않습니다(`_can_split`).
    """
    from members.reasoning.tools.decompose_question import (
        asks_beyond_names,
        decompose_question,
        parts_keep_names,
    )

    decompose = decompose or decompose_question

    def run_parts(state: GraphState) -> dict:
        question, read = state["question"], state.get("interpretation")
        names = [name for field in ("included", "unclear", "excluded", "products") for name in _field(read, field, [])]
        parts = [question] if asks_beyond_names(question, names) else decompose(question)
        if len(parts) < 2 or not parts_keep_names(question, parts, names):
            keep = Decision(
                point="split", action="keep", reason="나눈 문장이 검사를 통과하지 못해 원문 한 개로 진행합니다", source="rule"
            )
            return {"decisions": [*(state.get("decisions") or []), keep]}
        results = []
        for part in parts:
            start = initial_state(part, state.get("as_of"), read_question=False)
            results.append(_part_result(part, subgraph.invoke(start)))
        return {"parts": results}

    return run_parts


def _part_result(question: str, final: Mapping[str, Any]) -> PartResult:
    return PartResult(
        question=question,
        as_of=final.get("as_of"),
        interpretation=final.get("interpretation"),
        decisions=list(final.get("decisions") or []),
        retrieval=final.get("retrieval"),
        draft=final.get("draft"),
        verdict=final.get("verdict"),
        retries=final.get("retries", 0),
        rewrites=final.get("rewrites", 0),
    )


def after_decision(state: GraphState) -> Literal["hold", "rewrite", "search"]:
    """마지막 결정을 다음 목적지로 바꿉니다. hold면 닫고, rewrite면 재작성, 그 밖(fallback)은 재검색입니다."""
    decisions = state.get("decisions") or []
    action = _field(decisions[-1], "action") if decisions else "hold"
    return "hold" if action == "hold" else "rewrite" if action == "rewrite" else "search"


def route_after_gate1(state: GraphState) -> str:
    """Gate 1 뒤 목적지입니다. 통과한 질문이 law 경로(법·제도 일반 질문)면 추론 대신 law Writer로 갑니다.

    law 판단은 검증 쪽 `is_law_path` 한 곳만 씁니다. 두 gate 노드도 같은 함수로 law 경로를 정합니다.
    """
    from members.verify import is_law_path

    destination = route(state)
    return "law" if destination == "reasoning" and is_law_path(state) else destination


def after_rewrite(state: GraphState) -> Literal["law", "reasoning"]:
    """재작성할 때도 law 경로는 law Writer로, 그 밖은 추론으로 돌아갑니다."""
    from members.verify import is_law_path

    return "law" if is_law_path(state) else "reasoning"


# ---- 입력 레일 2층과 질의 분석을 동시에 돌리는 진입 (2층이 켜졌을 때만) ----
# 1층(키워드)은 먼저 돌려, 키워드로 걸리는 거절은 지금처럼 작업자 호출 0회로 끝냅니다. 1층을 지난 질문만 2층(LLM 점검)과 질의 분석(LLM)을
# 동시에 돌리고, 합류(input_join)에서 레일 결과를 먼저 적용합니다. 질의 분석의 결과는 합류만 읽는 내부 칸(entry_interpret)에 담았다가
# 2층이 통과시켰을 때만 옮기므로, 2층이 거절하면 분석 결과(interpretation, as_of 등)가 State에 남지 않고 as_of도 원래 값 그대로입니다.
# 두 노드가 같은 단계에 verdict를 함께 쓰면 LangGraph가 멈추기 때문에(InvalidUpdateError) 분석 쪽은 이 내부 칸에만 씁니다.


class _EntryOnly(TypedDict, total=False):
    entry_interpret: dict  # 병렬 구간의 질의 분석 결과(합류 노드만 읽고, 최종 결과에는 나오지 않음)


class _JoinState(GraphState, _EntryOnly):
    pass


def _keyword_only(question: str) -> None:
    """1층만 보게 하는 판단입니다(2층에 묻지 않음)."""
    return


def make_input_rail_llm(judge: "Judge") -> NodeFn:
    """2층만 보는 노드입니다. 거절이면 REFUSED와 레일 ID·문장, 통과면 None을 verdict에 씁니다."""
    from members.verify.tools.input_rail import judge_input

    def input_rail_llm(state: GraphState) -> dict:
        rail = judge_input(state.get("question"), judge)
        if rail is None:
            return {"verdict": None}
        return {"verdict": Verdict(status="REFUSED", rail=rail.rail_id, message=rail.message)}

    return input_rail_llm


def deferred_interpret(interpret: NodeFn) -> NodeFn:
    """질의 분석 노드가 낸 값을 공용 칸에 바로 쓰지 않고 내부 칸에 담습니다. 합류 노드가 레일 결과를 보고 적용하거나 버립니다."""

    def interpret_in_parallel(state: GraphState) -> _EntryOnly:
        return {"entry_interpret": dict(interpret(state))}

    return interpret_in_parallel


def input_join(state: _JoinState) -> dict:
    """2층이 거절했으면 분석 결과를 버리고(아무것도 쓰지 않음), 통과했으면 분석 결과(해석·기준일·보류 판단)를 그대로 적용합니다."""
    if _field(state.get("verdict"), "status") == "REFUSED":
        return {}
    return dict(state.get("entry_interpret") or {})


def after_keyword_rail(state: GraphState) -> str | list[str]:
    """1층이 거절하면 출력 레일, 통과하면 2층과 질의 분석을 동시에 돌립니다."""
    return "output_rail" if state.get("verdict") else ["input_rail_llm", "interpret"]


# ---- 이름 확정 (Gate 1이 처음 R1로 보류했을 때, 이름을 묻는 함수를 준 그래프에서만) ----
# Gate 1의 판정은 바꾸지 않습니다. 고른 후보는 검색 노드만 읽는 내부 칸(confirmed)으로 넘깁니다.
# invoke 결과에는 나오지 않습니다. 추적(run_traced)을 켠 결과에는 entry_interpret처럼 남지만 읽는 곳이 없습니다.


class _ConfirmState(GraphState, total=False):
    confirmed: dict  # {"ids": 확정한 후보, "unresolved": 확인하지 못한 이름}


def can_confirm_names(state: GraphState) -> bool:
    """이름을 확정하지 못한 첫 보류인가. 질문당 한 번만, 성분·제품 질문에만 엽니다."""
    from members.verify import is_law_path

    verdict = state.get("verdict")
    reasons = [str(r) for r in _field(verdict, "hold_reasons", [])]
    return (
        _field(verdict, "status") == "HOLD" and reasons == [str(ReasonCode.R1)]
        and state.get("retries", 0) == 0 and not is_law_path(state)
    )


def route_or_confirm(state: GraphState) -> str:
    """이름 확정을 켠 그래프의 Gate 1 뒤 목적지입니다."""
    return "names" if can_confirm_names(state) else route_after_gate1(state)


def make_decide_names(ask_names: "AskNames") -> NodeFn:
    """후보 중 사용자가 물은 것을 고르고 `decisions`에 남기는 노드입니다. 보류를 고르면 Gate 1의 판정을 그대로 둡니다."""
    from integration.confirm_names import confirm_names

    def decide_names(state: GraphState) -> _ConfirmState:
        decision, ids, unresolved = confirm_names(state, ask_names)
        update: dict[str, Any] = {"decisions": [*(state.get("decisions") or []), decision]}
        return {**update, "confirmed": {"ids": ids, "unresolved": unresolved}} if ids else update

    return decide_names


def search_or_confirmed(search: NodeFn) -> NodeFn:
    """확정한 후보가 있으면 그 후보로, 없으면 원래 검색 노드로 찾습니다."""

    def run(state: _ConfirmState) -> dict:
        if not (confirmed := state.get("confirmed")):
            return search(state)
        from members.search.confirm import confirmed_search

        return confirmed_search(state, confirmed["ids"], confirmed["unresolved"])

    return run


def default_nodes() -> dict[str, NodeFn]:
    """실제 에이전트 노드입니다. 검색 노드의 그래프 경로(paths)는 `NEO4J_URI`가 있을 때만 채워지고, 없으면 성분·제품 질문은 R2로 보류됩니다."""
    from members.reasoning.agent import reasoning_node
    from members.search.agent import search_node
    from members.verify.agent import gate1_node, gate2_node

    return {"search": search_node, "gate1": gate1_node, "reasoning": reasoning_node, "gate2": gate2_node}


def default_law_writer() -> NodeFn:
    """law 경로의 초안 노드입니다. LLM Writer가 붙기 전에는 빈 초안을 내고, law 관문이 근거 없음(R2)으로 닫습니다."""
    from members.reasoning.agent import law_writer_node

    return law_writer_node


def build_graph(
    nodes: Mapping[str, NodeFn] | None = None,
    *,
    supervise: bool = False,
    ask: "Ask | None" = None,
    split: bool = False,
    decompose: Callable[[str], list[str]] | None = None,
    input_judge: "Judge | None" = None,
    ask_names: "AskNames | None" = None,
):
    """LangGraph를 조립해 컴파일합니다. nodes로 search·gate1·reasoning·gate2를 바꿔 끼울 수 있습니다(테스트·mock).

    supervise=True이면 결정 지점 ①②③에서 Supervisor가 행동을 고르고 `decisions`에 기록합니다. ask를 주지 않으면 규칙표입니다.
    fallback은 질문당 1회라서 재검색이 연속으로 RETRY여도 두 번째는 보류됩니다. 기본(False)은 이전 동작 그대로입니다.

    split=True이면 질문 해석 뒤에 결정 ④(질문을 서로 독립적인 하위 질문으로 나눌지)를 둡니다. supervise=True가 필요하고, 질문 해석 노드가
    없는 그래프에서는 나눌 근거가 없어 결정 ④를 두지 않습니다. 나누면 하위 질문마다 분해를 끈 같은 그래프를 돌려 `parts`에 담고, 최상위
    판정은 만들지 않습니다. `decompose`는 나누는 함수(기본은 LLM 분해기)이며 시험에서 바꿔 끼웁니다.

    입력 레일 2층(LLM 점검)이 켜져 있고(`input_judge`, 주지 않으면 `INPUT_RAIL_LLM` 설정) 질문 해석 노드가 있으면, 1층(키워드) 뒤에
    2층과 질의 분석을 동시에 돌리고 합류(input_join)에서 레일 결과를 먼저 적용합니다. 2층이 꺼져 있거나 해석 노드가 없으면 이전과 같습니다.

    ask_names를 주면 Gate 1이 처음 R1로 보류했을 때 Supervisor가 후보 중 사용자가 물은 이름을 확정하고 한 번 다시 찾습니다(supervise=True 필요).
    주지 않으면 R1은 이전처럼 바로 보류입니다.
    """
    if split and not supervise:
        raise ValueError("split=True에는 supervise=True가 필요합니다")
    if ask_names and not supervise:
        raise ValueError("ask_names에는 supervise=True가 필요합니다")
    from langgraph.graph import END, START, StateGraph

    from members.reasoning.agent import today_note_node
    from members.verify.tools.input_rail import after_input_rail, input_rail_node
    from members.verify.tools.input_rail_llm import default_judge
    from members.verify.tools.output_rail import output_rail_node

    chosen = default_nodes() if nodes is None else _require_all(nodes)
    # 질문 해석(LLM)은 기본 그래프(nodes=None)에서만 씁니다. nodes로 바꿔 끼울 때는 "interpret"를 직접 넣어야 하고,
    # 넣지 않으면 단어 규칙 시점 확인(check_as_of)을 씁니다(테스트가 LLM을 부르지 않도록).
    if nodes is None:
        from members.reasoning.agent import interpret_node

        interpret = interpret_node
    else:
        interpret = nodes.get("interpret")
    first = "interpret" if interpret else "check_as_of"
    judge = input_judge if input_judge is not None else default_judge()
    parallel = interpret is not None and judge is not None
    graph = StateGraph(GraphState)
    if parallel:
        # 입력 레일은 그대로 고정 노드입니다. 1층은 먼저, 2층은 질의 분석과 동시에 돌고, 합류에서 레일 결과가 먼저 적용됩니다.
        graph.add_node("input_rail", lambda state: input_rail_node(state, judge=_keyword_only))
        graph.add_node("input_rail_llm", make_input_rail_llm(judge))
        graph.add_node(first, deferred_interpret(interpret))
        graph.add_node("input_join", input_join)
    else:
        graph.add_node("input_rail", input_rail_node)  # 고정 노드: nodes로 바꿔 끼우지 않습니다
        graph.add_node(first, interpret or check_as_of)
    graph.add_node("check_period", check_period)
    graph.add_node("today_note", today_note_node)
    graph.add_node("output_rail", output_rail_node)  # 고정 노드: 모든 끝은 여기를 지납니다
    for name in ("search", "gate1", "reasoning", "gate2"):
        graph.add_node(name, search_or_confirmed(chosen[name]) if name == "search" and ask_names else chosen[name])
    # nodes로 바꿔 끼울 때 "law_writer"는 넣어도 되고 빼도 됩니다. 빼면 기본 law Writer를 씁니다(다른 네 노드와 다릅니다).
    graph.add_node("law_writer", (nodes or {}).get("law_writer") or default_law_writer())
    graph.add_node("count_retry", count_retry)
    graph.add_node("count_rewrite", count_rewrite)
    graph.add_node("force_hold", force_hold)
    split = split and interpret is not None
    if supervise:
        for name, fn in make_decide_nodes(ask).items():
            if name != "decide_split" or split:
                graph.add_node(name, fn)
    if ask_names:
        graph.add_node("decide_names", make_decide_names(ask_names))
    if split:
        # 하위 질문은 분해를 끈 같은 그래프로 돌립니다(다시 나누지 않고, 각자 레일과 Gate를 지납니다).
        graph.add_node(
            "run_parts",
            make_run_parts(
                build_graph(nodes, supervise=True, ask=ask, input_judge=input_judge, ask_names=ask_names), decompose
            ),
        )

    after_verify = {
        "reasoning": "reasoning",
        "law": "law_writer",
        "search": "count_retry",
        "rewrite": "count_rewrite",
        "hold": "force_hold",
        "end": "today_note",
    }
    graph.add_edge(START, "input_rail")
    if parallel:
        graph.add_conditional_edges("input_rail", after_keyword_rail, ["input_rail_llm", first, "output_rail"])
        graph.add_edge(["input_rail_llm", first], "input_join")
        entry = "input_join"
    else:
        graph.add_conditional_edges("input_rail", after_input_rail, {"search": first, "end": "output_rail"})
        entry = first
    to_search = "decide_first" if supervise else "search"
    graph.add_conditional_edges(
        entry,
        lambda s: "end" if s.get("verdict") else "search",
        {"search": "decide_split" if split else to_search, "end": "output_rail"},
    )
    if split:
        graph.add_conditional_edges(
            "decide_split", after_split_decision, {"split": "run_parts", "search": to_search}
        )
        # 나눴으면 하위 질문이 각자 출력 레일까지 지났으므로 곧바로 끝냅니다. 나누지 못했으면 원문 그대로 첫 검색입니다.
        graph.add_conditional_edges(
            "run_parts", lambda s: "end" if s.get("parts") else "search", {"end": "output_rail", "search": to_search}
        )
    if supervise:
        graph.add_conditional_edges(
            "decide_first", lambda s: "end" if s.get("verdict") else "search", {"search": "search", "end": "output_rail"}
        )
    graph.add_edge("search", "check_period")
    graph.add_conditional_edges(
        "check_period", lambda s: "end" if s.get("verdict") else "gate1", {"gate1": "gate1", "end": "output_rail"}
    )
    if supervise:
        # Gate 1의 재검색과 Gate 2의 RETRY는 모두 Supervisor를 거칩니다. Gate 2가 R5(문장 문제)면 재작성·fallback·보류를,
        # 그 밖의 사유(근거 부족)면 Gate 1과 같이 fallback·보류를 고릅니다(허용 목록은 retry_kind로 코드가 계산합니다).
        gate1_verify = {**after_verify, "search": "decide_gate1"}
        gate2_verify = {**after_verify, "rewrite": "decide_gate2", "search": "decide_gate2"}
        after_decide = {"hold": "force_hold", "rewrite": "count_rewrite", "search": "count_retry"}
        graph.add_conditional_edges("decide_gate1", after_decision, after_decide)
        graph.add_conditional_edges("decide_gate2", after_decision, after_decide)
    else:
        gate1_verify = gate2_verify = after_verify
    if ask_names:
        gate1_verify = {**gate1_verify, "names": "decide_names"}
        # 보류를 고르면 Gate 1의 R1 판정 그대로 끝냅니다(force_hold를 지나지 않음).
        graph.add_conditional_edges("decide_names", after_decision, {"hold": "today_note", "search": "count_retry"})
    graph.add_conditional_edges("gate1", route_or_confirm if ask_names else route_after_gate1, gate1_verify)
    graph.add_edge("reasoning", "gate2")
    graph.add_edge("law_writer", "gate2")
    graph.add_conditional_edges("gate2", route, gate2_verify)
    graph.add_edge("count_retry", "search")
    graph.add_conditional_edges(
        "count_rewrite", after_rewrite, {"law": "law_writer", "reasoning": "reasoning"}
    )
    graph.add_edge("force_hold", "today_note")
    graph.add_edge("today_note", "output_rail")
    graph.add_edge("output_rail", END)
    return graph.compile()


def _require_all(nodes: Mapping[str, NodeFn]) -> dict[str, NodeFn]:
    """nodes에 네 노드가 모두 있어야 합니다. 빠진 노드를 실제 구현으로 몰래 채우지 않습니다."""
    missing = {"search", "gate1", "reasoning", "gate2"} - set(nodes)
    if missing:
        raise ValueError(f"노드가 빠졌습니다: {sorted(missing)}")
    return dict(nodes)
