"""[오너 1] Streamlit 화면: 질문과 기준일을 받아 판정, 보류 사유, 근거 경로를 보여 줍니다.

실행(저장소 루트): `uv run streamlit run integration/app.py`
그래프 경로를 보려면 NEO4J_URI·NEO4J_USERNAME·NEO4J_PASSWORD 환경 변수가 필요합니다(.env는 검색이 읽지 않음).
"""

import re
import sys
from datetime import date
from pathlib import Path
from threading import Thread
from typing import Any, NamedTuple

# `streamlit run`은 이 파일의 폴더만 import 경로에 넣으므로 저장소 루트를 더합니다.
ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import streamlit as st

from integration import theme
from integration.confirm_names import llm_ask_names
from integration.display import (
    cited_sources,
    decision_rows,
    readable,
    rule_name,
    rule_text,
    search_label,
)
from integration.supervisor import build_graph, default_nodes, initial_state
from integration.supervisor_policy import llm_ask
from integration.tracing import LangfuseSink, default_sink, run_traced
from members.reasoning.agent import INTERPRET_FAILED_MESSAGE
from members.search.tools.suggest_names import (
    FollowUp,
    follow_up_for_question,
    list_date,
    name_in_question,
    names_beside_released,
    products_for_question,
    released_dates,
    suggest_for_question,
    unlisted_names,
)
from members.verify.tools.check_claims import APPROVED_LINKS_LABEL
from shared.answer import is_basis_article
from shared.contracts.schemas import Interpretation

EXAMPLES = (
    "에보디아민 제품 직구해도 되나요?",
    "석류씨는 2024년 5월 1일 기준 반입차단 대상인가요?",
    "라즈베리 케톤은 2024년 4월 14일 기준 반입차단 대상인가요?",
)
# 일괄 승인 연결도 섞여 있어 화면에는 '검수' 없이 적습니다. 원문은 Gate 2가 읽습니다.
SHOWN_LINKS_LABEL = "; 승인 성분: "
REPLIES = {  # 되묻기의 답 → 같은 뜻으로 받는 말(띄어쓰기와 문장 부호는 빼고 봅니다)
    "예": {"예", "네", "넵", "응", "맞아요", "맞습니다", "예맞아요", "네맞아요", "예맞습니다", "네맞습니다"},
    "아니요": {"아니요", "아니오", "아뇨", "아니", "아니에요", "아닙니다"},
    "모름": {"모름", "몰라요", "모르겠어요", "잘모르겠어요", "모르겠습니다", "잘모르겠습니다"},
}
STATUS_LABELS = {
    "BLOCKED": "반입차단 대상",
    "NOT_LISTED": "반입차단 목록에 해당 없음",
    "ANSWERED": "법령 근거 안내 (반입 가능 여부 판정 아님)",
    "HOLD": "보류 (확정하지 않음)",
    "REFUSED": "답변 거절",
}
STATUS_LOOKS = {  # 상태 → (배지 색, 아이콘)
    "BLOCKED": ("red", ":material/block:"),
    "NOT_LISTED": ("green", ":material/playlist_remove:"),
    "ANSWERED": ("blue", ":material/gavel:"),
    "HOLD": ("orange", ":material/hourglass_empty:"),
    "REFUSED": ("gray", ":material/do_not_disturb_on:"),
}


LAW_NAMES = {
    "IMPORT_ACT": "수입식품안전관리 특별법",
    "IMPORT_RULE": "수입식품안전관리 특별법 시행규칙",
    "NARCOTICS": "마약류 관리에 관한 법률",
    "PHARM": "약사법",
    "FOOD_SANIT": "식품위생법",
    "HEALTH_FOOD": "건강기능식품에 관한 법률",
}
_VERSION_ID = re.compile(r"LAW-([A-Z_]+)-(제[0-9조의]+)-ALL-(\d{4})(\d{2})(\d{2})")
_RULE_ID = re.compile(r"\d+조(의\d+)?[①-⑳]-\d+")


MAX_PRODUCT_BUTTONS = 3


def label(node_id: str, names: dict[str, str]) -> str:
    """내부 ID를 사람이 읽는 이름으로 바꿉니다. 모르는 ID는 그대로 둡니다."""
    if node_id in names:
        return names[node_id]
    version = _VERSION_ID.fullmatch(node_id)
    if version and version[1] in LAW_NAMES:
        return f"{LAW_NAMES[version[1]]} {version[2]} ({version[3]}-{version[4]}-{version[5]} 시행)"
    if _RULE_ID.fullmatch(node_id):
        return f"시행규칙 {node_id}"
    return node_id


class BackgroundSink:
    """기록 전송을 뒤에서 해서 답변이 전송을 기다리지 않게 합니다."""

    def __init__(self, sink: LangfuseSink):
        self._sink = sink

    def send(self, record: Any) -> None:
        Thread(target=self._sink.send, args=(record,)).start()  # daemon이면 평가처럼 바로 끝나는 실행에서 마지막 기록이 빠집니다


def run_graph(graph: Any, state: Any) -> dict:
    """그래프를 실행하고 질문 한 번을 Langfuse 기록 하나로 남깁니다. 화면과 평가가 모두 이 길을 지납니다.

    키는 환경 변수, 없으면 저장소 루트 .env에서 찾습니다. 세 값이 다 없으면 기록 없이 실행합니다.
    """
    sink = default_sink()
    return graph.invoke(state) if sink is None else run_traced(graph, state, sink=BackgroundSink(sink))


def ask_confirmed(
    question: str, confirmed: Interpretation, as_of: date | None, use_llm: bool, as_of_start: date | None = None
) -> dict:
    """사용자가 확인한 성분이나 제품 이름을 해석 결과로 넘겨 처음부터 검사합니다.

    해석 LLM을 부르지 않습니다. 입력 레일, 검색, 검증 관문, 출력 레일은 그대로 지납니다.
    """

    def confirmed_interpretation(state: dict) -> dict:
        return {
            "interpretation": confirmed,
            "as_of": state.get("as_of") or date.today(),
            "as_of_start": as_of_start,  # 기간을 물은 질문이면 시작일도 그대로 검사합니다
            "verdict": None,
        }

    graph = build_graph(
        {**default_nodes(), "interpret": confirmed_interpretation},
        supervise=True,
        ask=llm_ask if use_llm else None,
    )
    return run_graph(graph, initial_state(question, as_of, read_question=False))


def ask(question: str, as_of: date | None, use_llm: bool) -> dict:
    """그래프를 한 번 실행합니다. Supervisor는 항상 켜 두고 결정을 `decisions`에 남깁니다.

    LLM을 켜면 Supervisor도 LLM이 고르고(실패하면 규칙표), 끄면 규칙표만 씁니다. 끈 실행은 단어 규칙만 쓰고
    법령 질문은 분류하지 않으며, LLM 호출이 나가지 않습니다(`NEO4J_URI`가 있으면 Neo4j는 조회합니다).
    LLM을 켜면 질문 해석 뒤에 Supervisor가 질문을 나눌지 정하고(결정 ④), 나누면 결과의 `parts`에 하위 질문별 결과가 담깁니다.
    """
    if use_llm:
        # 지연 import: LLM을 끈 실행은 Writer를 읽지 않습니다.
        from members.reasoning.agent import interpret_node
        from members.reasoning.tools.write_law import llm_law_writer_node

        graph = build_graph(
            {
                **default_nodes(),
                "interpret": interpret_node,
                "law_writer": llm_law_writer_node,
            },
            supervise=True,
            ask=llm_ask,
            ask_names=llm_ask_names,  # 이름을 확정하지 못한 보류(R1)에서 Supervisor가 후보를 한 번 확정합니다
            split=True,  # 질문 해석 뒤에 Supervisor가 질문을 독립 하위 질문으로 나눌지 정합니다(LLM을 켠 실행만)
        )
    else:
        graph = build_graph(default_nodes(), supervise=True)
    return run_graph(graph, initial_state(question, as_of, read_question=not use_llm))


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def show_search_and_decisions(retrieval: Any, decisions: Any) -> None:
    """검색 방식 한 줄과 Supervisor 결정 표입니다. 결정 기록이 없으면 없다고 알립니다."""
    if (method := search_label(retrieval)) is not None:
        st.caption(f"검색 방식: {method}")
    with st.expander("Supervisor 결정", expanded=True):
        if rows := decision_rows(decisions):
            st.table(rows)
        else:
            st.caption("결정 기록이 없습니다.")


def not_basis_nodes(retrieval: Any) -> set[str]:
    """경로의 규칙이 제외·면제로만 인용한 조문 버전입니다(예: ①-2의 식품위생법 제2조). 다른 규칙의 근거이면 빼지 않습니다."""
    basis, excluded = set(), set()
    for path in _get(retrieval, "paths") or []:
        nodes = _get(path, "node_ids") or []
        rules = [node for node in nodes if _RULE_ID.fullmatch(node)]
        for node in nodes:
            if rules and _VERSION_ID.fullmatch(node):
                (basis if any(is_basis_article(rule, node) for rule in rules) else excluded).add(node)
    return excluded - basis


def show_cited_sources(draft: Any, hidden: set[str]) -> None:
    """답변이 인용한 법령 조문의 출처를 누를 수 있는 링크로 보입니다. 답변 문장은 바꾸지 않습니다."""
    cited = [e for e in _get(draft, "evidence_path") or [] if not {_get(e, "evidence_id"), _get(e, "node_id")} & hidden]
    if not (sources := cited_sources({"evidence_path": cited})):
        return
    st.subheader("인용 근거")
    for source in sources:
        date_text = f" · 시행일 {source['effective_date']}" if source["effective_date"] else ""
        if source["url"]:
            st.markdown(f"- [{source['label']}]({source['url']}){date_text}")
        else:
            st.markdown(f"- {source['label']} (원문 URL 없음){date_text}")


def node_names(retrieval: Any) -> dict[str, str]:
    """성분·제품 번호 → 이름. 검색 근거의 첫 항목이 이름입니다(검색 노드의 원천 행)."""
    names = {}
    for node in _get(retrieval, "nodes") or []:
        if _get(node, "source") in ("block_ingredient", "block_product"):
            name = _get(node, "text").split("; ")[0]
            if _get(node, "source") == "block_ingredient":
                name = name.split("*")[0].strip()
            names[_get(node, "evidence_id")] = name
    return names


def show_why(state: dict) -> None:
    """차단 답변 아래에 "왜 안 되나요?"를 접어 둡니다. 지정일, 규칙 원문, 상위 법 조문을 State와 법령 원천에서 읽기만 합니다."""
    claims = _get(state.get("draft"), "claims") or []
    rule_ids = list(dict.fromkeys(
        evidence_id for claim in claims if _get(claim, "kind") == "rule"
        for evidence_id in _get(claim, "evidence_ids") or [] if rule_name(evidence_id) != evidence_id
    ))
    if not rule_ids:
        return
    retrieval = state.get("retrieval")
    names = node_names(retrieval)
    with st.expander("왜 안 되나요?"):
        for path in _get(retrieval, "paths") or []:
            edge = _get(path, "edge")
            if _get(edge, "relation") == "BLOCKED_BY" and _get(edge, "valid_from"):
                ingredient = _get(edge, "ingredient_id")
                st.text(f"{names.get(ingredient, ingredient)}: {_get(edge, 'valid_from')}에 반입차단 성분으로 지정되었습니다.")
        for rule_id in rule_ids:
            st.markdown(f"**{rule_name(rule_id)}**")
            if (rule := rule_text(rule_id)) is None:
                st.text("규칙 원문을 불러오지 못했습니다.")
                continue
            st.text(rule["text"])
            if state.get("as_of") and str(state["as_of"]) < rule["effective_from"]:
                st.caption(f"위 문구는 {rule['effective_from']}부터 시행 중인 조문입니다. 기준일 당시 문구와 다를 수 있습니다.")
            if rule["url"]:
                st.markdown(f"[원문 보기]({rule['url']}) · 시행일 {rule['effective_from']}")


class Confirmed(NamedTuple):
    """확인받은 이름으로 다시 검사할 질문입니다."""

    question: str
    read: Interpretation
    as_of: Any
    as_of_start: Any
    split_of: tuple[dict, int] | None = None  # 나눈 질문에서 눌렀으면 (나눈 결과 전체, 누른 하위 질문의 번호)


def confirm_name(name: str, state: dict, product: bool = False) -> None:
    """확인 버튼의 콜백: 확인받은 성분·제품을 같은 기준일(기간)의 새 질문으로 처음부터 다시 검사합니다."""
    question = f"{name} 반입되나요?"
    split_of = state.get("split_of")
    if not split_of:  # 나눈 질문은 하위 결과 하나만 바뀌므로 질문 칸을 원래 질문으로 둡니다.
        st.session_state["question"] = question
    read = Interpretation(**({"products": [name]} if product else {"included": [name]}), question_type="status")
    st.session_state["confirmed"] = Confirmed(question, read, state.get("as_of"), state.get("as_of_start"), split_of)


def show_confirm_button(text: str, name: str, state: dict, product: bool = False) -> None:
    """확인 버튼을 그립니다. 하위 질문끼리 문장이 같아질 수 있어 key에 하위 질문의 번호를 넣습니다."""
    number = state["split_of"][1] if state.get("split_of") else 0
    st.button(
        text, key=f"confirm-{number}-{state.get('question')}-{name}", on_click=confirm_name, args=(name, state, product)
    )


def replace_part(confirmed: Confirmed, result: dict) -> dict:
    """나눈 질문에서 확인 버튼을 누른 하위 결과만 새 결과로 바꿉니다. 다른 하위 결과는 그대로 둡니다."""
    split, number = confirmed.split_of
    kind, names = ("제품", confirmed.read.products) if confirmed.read.products else ("성분", confirmed.read.included)
    parts = list(split["parts"])
    asked = _get(parts[number - 1], "question")
    parts[number - 1] = {**result, "note": f"'{asked}'에서 확인하신 '{names[0]}' {kind}으로 다시 검사한 결과입니다."}
    return {**split, "parts": parts}


def show_product_choices(names: list[str], state: dict) -> None:
    """상품명 일부만 적었을 때 전체 상품명을 고르게 합니다. 누르면 그 이름으로 처음부터 다시 검사합니다."""
    if len(names) > MAX_PRODUCT_BUTTONS:
        st.info(f"적으신 말이 든 상품이 {len(names)}개라 고를 수 없습니다. 상품명을 끝까지 적어 다시 질문해 주세요.")
        return
    st.info("이 제품을 물으신 건가요? 맞으면 아래 버튼을 눌러 주세요. 아니면 상품명을 끝까지 적어 다시 질문해 주세요.")
    for name in names:
        show_confirm_button(f"{name} 제품으로 확인하기", name, state, product=True)


def read_reply(text: str) -> str | None:
    """되묻기에 적은 답이 예·아니요·모름 중 무엇인지 봅니다. 물음표나 다른 말이 있으면 답이 아니라 새 질문입니다."""
    word = re.sub(r"[\s.,!~]", "", text)
    return next((reply for reply, words in REPLIES.items() if word in words), None)


def answer_follow_up(asked: FollowUp, as_of: Any, as_of_start: Any, reply: str | None = None) -> None:
    """되묻기의 콜백: "예"면 이름을 바꾼 질문을 처음부터 다시 검사하고, 아니요·모름이면 보류로 둡니다."""
    text = reply or st.session_state["follow-up-reply"]
    reply = read_reply(text)
    if reply == "예":
        # 질문 칸은 원래 질문으로 둡니다. 접속이 실패해도 그대로 다시 누를 수 있습니다.
        st.session_state["confirmed"] = Confirmed(asked.question, asked.interpretation, as_of, as_of_start)
    elif reply:
        st.session_state["declined"] = (asked.written, reply)
    else:
        st.session_state["question"] = text
        st.session_state["typed"] = True


def show_follow_up(asked: FollowUp, as_of: Any, as_of_start: Any) -> None:
    """목록의 이름과 조금 다르게 적은 성분을 한 번 되묻습니다. 답하기 전에는 확정하지 않습니다."""
    name_en = f" ({asked.name_en})" if asked.name_en else ""
    st.info(
        f"목록에서 앞부분이 '{asked.written}'인 이름은 **{asked.name}**{name_en} 하나입니다. 이 성분을 물으신 건가요?\n\n"
        "종이나 부위가 다르면 '아니요'를 골라 주세요."
    )
    with st.container(horizontal=True, gap="small"):
        for reply in REPLIES:
            st.button(reply, key=f"follow-up-{reply}", on_click=answer_follow_up, args=(asked, as_of, as_of_start, reply))
    st.chat_input(
        "예, 아니요, 모름으로 답하거나 새 질문을 적어 주세요",
        key="follow-up-reply", on_submit=answer_follow_up, args=(asked, as_of, as_of_start),
    )


def show_declined(written: str, reply: str) -> None:
    """되묻기에 아니요·모름으로 답하면 다시 검색하지 않고 보류로 끝냅니다."""
    st.warning(STATUS_LABELS["HOLD"], icon=STATUS_LOOKS["HOLD"][1])
    found = "이 목록에서 확인되지 않은 성분입니다" if reply == "아니요" else "어떤 성분인지 확인하지 못했습니다"
    st.info(
        f"{found}: {written}\n\n반입할 수 있다는 뜻은 아닙니다. 제품 성분표에 적힌 이름 그대로 다시 질문해 주세요."
    )


def show_released_guidance(name: str, state: dict) -> None:
    """질문에 적힌 해제 성분의 이력을 보여 줍니다. 판정은 보류 그대로입니다.

    다른 부위나 그 성분이 든 제품을 물은 질문에도 나오므로, 안내가 이 성분에만 해당한다고 함께 적습니다.
    """
    dates = released_dates(name)
    history = f"{dates[0]}에 반입차단 성분으로 지정됐다가 {dates[1]}에 해제됐습니다." if dates else "반입차단 성분 지정이 해제됐습니다."
    text = (
        f"**{name}** 성분은 {history}\n\n"
        f"이 안내는 {name} 성분에만 해당합니다. 제품에 든 다른 원료, 이름이 비슷한 성분이나 다른 부위는 따로 확인해야 합니다."
    )
    since = str(state.get("as_of_start") or state.get("as_of") or "")
    until = str(state.get("as_of") or "")
    if dates and until and until < dates[0]:
        # 지정 전 날짜는 다시 검사해도 보류로 끝나므로, 버튼 없이 이력으로 바로 답합니다.
        st.info(f"{text}\n\n지정되기 전 날짜를 물으셨습니다. 그때는 아직 반입차단 성분으로 지정되지 않은 상태였습니다.")
        return
    if dates and since and since <= dates[1]:  # 해제일 당일까지는 지정 중입니다.
        text += "\n\n해제되기 전 날짜를 물으셨습니다. 그때의 상태는 아래 버튼으로 확인해 주세요."
    st.info(text)
    show_confirm_button(f"{name} 성분만 확인하기", name, state)


def show_released_scope(retrieval: Any, names: dict[str, str]) -> None:
    """해제 성분의 "해당 없음"이 함께 물은 다른 원료나 제품까지 괜찮다고 읽히지 않게 판정의 범위를 적습니다."""
    entities = _get(retrieval, "entities") or []
    name = names.get(entities[0]) if len(entities) == 1 else None
    if name and released_dates(name):
        st.markdown(
            f"**이 판정은 {name} 성분 하나에 대한 것입니다.** "
            "제품에 든 다른 원료, 이름이 비슷한 성분이나 다른 부위까지 괜찮다는 뜻은 아닙니다."
        )


def show_names_beside(names: list[tuple[str, str]], state: dict) -> None:
    """해제 성분과 함께 적힌 목록 이름이 제품에 든 성분인지 되묻습니다. 누르기 전에는 보류 그대로입니다."""
    st.info(
        f"질문에 목록의 다른 성분으로 읽히는 말이 있습니다: **{', '.join(shown for shown, _ in names)}**. "
        "이 성분도 제품에 들어 있나요?\n\n"
        "들어 있으면 아래 버튼으로 그 성분부터 확인해 주세요. 다른 뜻으로 적으신 말이면 누르지 않아도 됩니다."
    )
    for shown, name in names:
        show_confirm_button(f"{shown} 성분으로 확인하기", name, state)


def show_name_guidance(state: dict, typo_hint: list[str], asked: FollowUp | None = None) -> None:
    """성분 미확인(R1) 보류에 다음에 할 일을 안내합니다. 판정은 바꾸지 않습니다."""
    question = state.get("question") or ""
    released_name, beside = names_beside_released(question)
    if beside:
        show_names_beside(beside, state)
        if released_name:
            show_released_guidance(released_name, state)
        return
    name, listed, released = name_in_question(question)
    if name and released:
        show_released_guidance(name, state)
    elif name:
        st.info(
            f"'{name}' 성분 자체를 물으신 건가요? 맞으면 아래 버튼을 눌러 주세요. "
            "이름이 비슷한 다른 성분이나 제품을 물으신 것이라면 성분표에 적힌 이름 그대로 다시 질문해 주세요."
        )
        show_confirm_button(f"{name} 성분으로 확인하기", name, state)
    else:
        # 성분 오타 후보와 상품 후보는 함께 보입니다. 상품 버튼이 오타 안내를 가리면 안 됩니다.
        products = [] if listed else products_for_question(question)
        if asked:
            show_follow_up(asked, state.get("as_of"), state.get("as_of_start"))
        elif typo_hint:
            # 안내만 합니다. 후보를 확정하거나 판정에 쓰지 않고, 다시 질문하면 새 질문으로 처음부터 확인합니다.
            st.info(
                "혹시 이 중 하나인가요? 정확한 이름으로 다시 질문해 주세요: " + ", ".join(typo_hint)
                + "\n\n입력하신 이름이 맞다면 이 목록에서 확인되지 않은 성분입니다(반입할 수 있다는 뜻은 아닙니다)."
            )
        if products:
            show_product_choices(products, state)
        elif not asked and not typo_hint and not listed:
            st.info(
                "질문에서 목록의 성분 이름을 찾지 못했습니다(반입할 수 있다는 뜻은 아닙니다). "
                "제품에 든 다른 원료 때문에 막힐 수도 있으니, "
                "성분표에 적힌 성분명을 한 번에 하나씩 넣어 다시 질문해 주세요."
            )


def show_parts(state: dict) -> None:
    """Supervisor가 나눈 질문을 하위 질문마다 따로 보입니다. 합친 판정은 없고, 결정 표에는 나눈 결정을 먼저 보입니다."""
    parts = state["parts"]
    st.info(f"서로 독립적인 질문 {len(parts)}개로 나누어 각각 확인했습니다. 판정을 합치지 않고 따로 보여 드립니다.")
    with st.expander("Supervisor 결정 (질문 분해)"):
        st.table(decision_rows(state.get("decisions")))
    for number, part in enumerate(parts, start=1):
        st.header(f"{number}. {_get(part, 'question')}")
        if note := _get(part, "note"):
            st.caption(note)
        shown = {name: _get(part, name) for name in ("question", "as_of", "interpretation", "decisions", "retrieval", "draft", "verdict")}
        show({**shown, "split_of": (state, number)}, number)


def show(state: dict, number: int = 0) -> None:
    """결과를 그립니다. `number`는 나눈 질문의 번호로, 화면 칸의 key가 겹치지 않게 합니다."""
    verdict = state.get("verdict")
    status = _get(verdict, "status")
    answered = status in ("BLOCKED", "NOT_LISTED", "ANSWERED")
    reasons = [str(r) for r in _get(verdict, "hold_reasons") or []]
    multiple_ingredients = False
    same_name = None
    if status == "HOLD" and "R1" in reasons:
        from members.search.agent import (
            has_multiple_ingredient_mentions,
            same_name_product_hint,
        )

        interpretation = state.get("interpretation")
        included = _get(interpretation, "included", []) or []
        # 해제 성분 하나와 다른 이름이 함께 적힌 질문은 "한 번에 한 성분씩" 대신 걸린 이름을 보여 주고 되묻습니다.
        asks_back = _get(verdict, "message") != INTERPRET_FAILED_MESSAGE and all(names_beside_released(state.get("question") or ""))
        multiple_ingredients = not asks_back and has_multiple_ingredient_mentions(state.get("question") or "", included)
        if not asks_back and not multiple_ingredients:
            same_name = same_name_product_hint(state.get("question") or "")
    read = state.get("interpretation")
    unlisted = unlisted_names(state.get("question") or "", Interpretation.model_validate(read) if read else None)
    # 확정하지 않은 판정에서는 초안 문장을 보여 주지 않습니다.
    text = _get(state.get("draft"), "answer") if answered else _get(verdict, "message")
    if multiple_ingredients:
        text = "여러 성분이 함께 입력되어 성분별 판정을 보류했습니다. 한 번에 한 성분씩 질문해 주세요."
    elif same_name:
        text = (
            "같은 이름의 제품이 있어 판정을 보류했습니다. "
            f'성분을 물으신 것이면 "{same_name} 반입되나요?"처럼 국문 성분명으로 질문해 주세요.'
        )
    elif (
        status == "HOLD"
        and "R1" in reasons
        and text != INTERPRET_FAILED_MESSAGE
        and names_beside_released(state.get("question") or "")[1]
    ):
        text = "질문에 다른 성분 이름도 보여, 그 성분이 제품에 들어 있는지 확인할 때까지 판정을 보류했습니다."
    elif (
        status == "HOLD"
        and "R1" in reasons
        and text != INTERPRET_FAILED_MESSAGE
        and name_in_question(state.get("question") or "")[2]
    ):
        # 바로 아래에 그 성분의 해제 이력을 보여 주므로 "성분명을 확인하지 못했습니다"와 어긋나지 않게 합니다.
        text = "해제된 성분의 이름은 찾았지만, 그 성분만 물으신 것인지 확실하지 않아 판정을 보류했습니다."
    elif status == "HOLD" and "R1" in reasons and text != INTERPRET_FAILED_MESSAGE and unlisted:
        text = (
            f"반입차단 성분 목록({list_date()} 기준)에서 다음 이름을 찾지 못했습니다: {', '.join(unlisted)}. "
            "반입할 수 있다는 뜻은 아닙니다."
        )

    box = {"BLOCKED": st.error, "NOT_LISTED": st.success, "ANSWERED": st.info}.get(status, st.warning)
    retrieval = state.get("retrieval")
    names = node_names(retrieval)
    nodes = _get(retrieval, "nodes") or []
    # 조문 청크는 조문 본문의 일부라 따로 늘어놓지 않고 그 조문 아래에 모읍니다.
    node_ids = {_get(node, "evidence_id") for node in nodes}
    folded: dict[str, list[str]] = {}
    items = []
    for chunk in _get(retrieval, "chunks") or []:
        if _get(chunk, "node_id") in node_ids:
            folded.setdefault(_get(chunk, "node_id"), []).append(_get(chunk, "evidence_id"))
        else:
            items.append(chunk)
    hidden = not_basis_nodes(retrieval)
    # 규칙이 제외·면제로만 인용한 조문은 근거가 아니라서 화면에서 뺍니다. 판정은 바꾸지 않습니다.
    sources = [item for item in [*nodes, *items] if _get(item, "evidence_id") not in hidden]  # 이름이 있는 성분·규칙·조문을 먼저 보입니다.
    result_tab, source_tab, process_tab = st.tabs(["판정 결과", f"근거 원문 ({len(sources)})", "확인 과정"])
    with result_tab:
        answer_side, path_side = st.columns([3, 2], gap="medium")
        with answer_side.container(key=f"result-answer-{number}"):
            color, icon = STATUS_LOOKS.get(status, ("gray", ":material/help:"))
            with st.container(key=f"verdict-{number}"):
                st.badge(str(status), color=color)
                box(STATUS_LABELS.get(status, f"알 수 없는 상태: {status}"), icon=icon)
            if status == "NOT_LISTED":
                show_released_scope(retrieval, names)
            if text:
                st.text(readable(text, names))
            if status == "BLOCKED":
                show_why(state)
                if unlisted:
                    st.caption(f"함께 적으신 이름은 성분 목록에서 찾지 못했습니다: {', '.join(unlisted)}. 위 판정은 제품에 든 다른 성분 때문입니다.")
            if reasons:
                st.caption(f"보류 사유: {', '.join(reasons)}")
            if (
                not multiple_ingredients
                and not same_name
                and status == "HOLD"
                and "R1" in reasons
                and _get(verdict, "message") != INTERPRET_FAILED_MESSAGE
            ):
                question = state.get("question") or ""
                # 나눈 질문에서는 되묻지 않습니다. 답을 어느 질문에 이을지 정할 수 없어 글로만 안내합니다.
                asked = None if number else follow_up_for_question(
                    question, state.get("interpretation"), state.get("as_of_start") or state.get("as_of")
                )
                show_name_guidance(state, suggest_for_question(question), asked)
            if state.get("as_of"):
                st.caption(f"기준일: {state['as_of']}")
            for warning in _get(verdict, "warnings") or []:
                st.warning(readable(warning, names))
            if answered:
                show_cited_sources(state.get("draft"), hidden)

        with path_side.container(key=f"result-path-{number}"):
            st.subheader("근거 경로")
            paths = _get(retrieval, "paths") or []
            if not paths:
                st.write("조회된 경로가 없습니다.")
            for position, path in enumerate(paths):
                node_ids = [node_id for node_id in _get(path, "node_ids") if node_id not in hidden]
                theme.show_chain([label(node_id, names) for node_id in node_ids], key=f"chain-{number}-{position}")
                edge = _get(path, "edge")
                if edge:
                    st.caption(
                        f"{_get(edge, 'relation')} · 시작 {_get(edge, 'valid_from') or '-'} · 종료 {_get(edge, 'valid_to') or '-'}"
                    )
                if _get(path, "condition_text"):
                    st.text(f"조건: {_get(path, 'condition_text')}")
                with st.expander("내부 ID 보기"):
                    st.code(" → ".join(node_ids), language=None, wrap_lines=True)
    with process_tab.container(key=f"result-process-{number}"):
        show_search_and_decisions(retrieval, state.get("decisions"))
    with source_tab.container(key=f"result-source-{number}"):
        if not sources:
            st.write("조회된 근거가 없습니다.")
        for item in sources:
            with st.expander(label(_get(item, "evidence_id"), names)):
                st.text(_get(item, "text").replace(APPROVED_LINKS_LABEL, SHOWN_LINKS_LABEL))
                if url := _get(item, "url") or (rule_text(_get(item, "evidence_id")) or {}).get("url"):
                    st.text(url)
                if chunk_ids := folded.get(_get(item, "evidence_id")):
                    st.caption(f"원문 조각 {len(chunk_ids)}개: {', '.join(chunk_ids)}")


def main() -> None:
    st.set_page_config(page_title="반입차단 성분 근거 추적", page_icon=":material/policy:", layout="wide")
    theme.show_style()
    background = st.container(key="orb-slot")
    status = "idle"
    try:
        status = page()
    finally:
        with background:
            theme.show_background(status)


def fill_example(example: str) -> None:
    """예시 버튼의 콜백: 입력칸보다 아래에 있어, 입력칸이 그려지기 전에 값을 넣습니다."""
    st.session_state["question"] = example
    st.session_state["as_of"] = None  # 앞 질문에 넣은 날짜가 예시의 날짜를 덮지 않게 비웁니다.


def page() -> str:
    """질문 칸과 답변을 그리고, 배경 색을 고를 판정 상태를 돌려줍니다(질문 전에는 "idle")."""
    use_llm = st.sidebar.toggle("LLM 사용 (질문 해석·법령 설명)", value=False)
    hero = st.empty()

    with st.container(key="ask-card"):
        with st.form("ask"):
            question = st.text_input("질문", key="question", placeholder="예: 게르마늄이 든 제품을 직구해도 되나요?")
            # 대부분은 질문에 적은 날짜나 오늘이면 충분해 접어 둡니다. 여기에 넣은 날짜는 질문 속 날짜보다 우선합니다.
            # 넣은 날짜는 다음 질문에도 남으므로, 있으면 제목에 적고 펼쳐 둡니다.
            chosen = st.session_state.get("as_of")
            with st.expander(
                f"날짜 직접 지정: {chosen}" if chosen else "날짜 직접 지정 (선택)", expanded=chosen is not None
            ):
                as_of = st.date_input(
                    "기준일",
                    key="as_of",
                    value=None,
                    min_value=date(2000, 1, 1),
                    help="비우면 질문에 적은 날짜, 없으면 오늘을 씁니다. 넣으면 질문 속 날짜보다 우선합니다.",
                )
            submitted = st.form_submit_button("확인")

        with st.container(key="examples", horizontal=True, gap="small"):
            for example in EXAMPLES:
                st.button(example, on_click=fill_example, args=(example,))

    confirmed = st.session_state.pop("confirmed", None)
    declined = st.session_state.pop("declined", None)
    submitted = st.session_state.pop("typed", False) or submitted
    asked = bool(confirmed or declined or (submitted and question.strip()))
    with hero:
        theme.show_hero(small=asked)
    if not asked:
        theme.show_intro()
        return "idle"
    if declined:
        show_declined(*declined)
        return "HOLD"
    try:
        with st.spinner("국경을 넘기 전에 확인하고 있습니다."):
            if confirmed:
                state = ask_confirmed(
                    confirmed.question, confirmed.read, confirmed.as_of, use_llm, confirmed.as_of_start
                )
                if confirmed.split_of:
                    state = replace_part(confirmed, state)
            else:
                state = ask(question.strip(), as_of, use_llm)
    except Exception as exc:  # noqa: BLE001 - 접속 주소·키가 화면에 나오지 않게 종류만 보입니다.
        st.error(f"실행하지 못했습니다 ({type(exc).__name__}). 원천 데이터(shared/data/raw)와 환경 변수를 확인해 주세요.")
        if not (confirmed and confirmed.split_of):
            return "idle"
        state = confirmed.split_of[0]  # 다시 검사하지 못해도 앞서 보인 하위 결과는 그대로 둡니다.
    if state.get("parts"):
        show_parts(state)
        return "PARTS"  # 하위 질문마다 판정이 달라 배경은 한 색으로 정하지 않습니다.
    if confirmed and confirmed.question != question:
        st.caption(f"확인하신 '{confirmed.read.included[0]}' 성분으로 다시 검사한 결과입니다.")
    show(state)
    return str(_get(state.get("verdict"), "status") or "idle")


if __name__ == "__main__":
    main()
