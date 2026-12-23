"""[화면] 꾸미기만 맡습니다: 스타일, 배경 입자, 첫 화면 소개. 판정 값은 색을 고를 때만 읽습니다."""

import json
from pathlib import Path

import streamlit as st

from members.search.tools.resolve_entity import INGREDIENTS_PATH, PRODUCTS_PATH

UI = Path(__file__).parent / "ui"
STEPS = ("질문 검사", "질문 해석", "근거 검색", "근거 확인", "답변 작성", "문장 대조")

_orb = st.components.v2.component(
    "verdict_orb",
    html="<div class='line' aria-hidden='true'></div><canvas aria-hidden='true'></canvas>",
    css="canvas {\n  position: fixed; inset: 0; width: 100vw; height: 100vh; z-index: -1; pointer-events: none;\n}\n"
    ".line {\n  position: fixed; left: 0; top: 0; width: 2px; height: 100vh; z-index: -1; pointer-events: none; color: transparent;\n"
    "  background: linear-gradient(transparent, currentColor 18%, currentColor 82%, transparent); box-shadow: 0 0 26px 1px currentColor;\n}\n",
    js=(UI / "orb.js").read_text(encoding="utf-8"),
)

_chain = st.components.v2.component(
    "evidence_chain",
    html="<div class='path'><button type='button'>경로 다시 보기</button><ol></ol></div>",
    css=(UI / "chain.css").read_text(encoding="utf-8"),
    js=(UI / "chain.js").read_text(encoding="utf-8"),
)


def show_background(mode: str) -> None:
    """배경 입자를 그립니다. `mode`는 판정 상태이고, 아직 질문이 없으면 "idle", 질문을 나눴으면 "PARTS"입니다(기본 색)."""
    _orb(key="orb", data={"mode": mode})


def show_style() -> None:
    st.html(UI / "style.css")


def show_hero(small: bool) -> None:
    """발표 표지처럼 팀명을 크게 보입니다. 답변이 있으면 한 줄로 줄입니다."""
    if small:
        st.html("<div class='hero small'><h1>선 넘기 전</h1><span>반입차단 성분 근거 추적</span></div>")
        return
    st.html(
        "<div class='hero'><h1>선 넘기 전</h1><p><strong>국경을 넘기 전에 확인합니다.</strong><br>"
        "해외직구 식품의 성분이 반입차단 대상인지, 근거 법령까지 이어서 보여 줍니다. "
        "근거가 부족하면 답하지 않고 이유를 알려 줍니다.</p></div>"
    )


@st.cache_data(show_spinner=False)
def _count(path: str) -> int:
    return len(json.loads(Path(path).read_text(encoding="utf-8")))


def show_intro() -> None:
    """첫 화면의 숫자 카드와 확인 순서입니다. 숫자는 원천 파일에서 세고, 파일이 없으면 카드를 빼 둡니다."""
    try:
        facts = [
            (f"{_count(str(INGREDIENTS_PATH)):,}", "차단 성분 (해제 포함)"),
            (f"{_count(str(PRODUCTS_PATH)):,}", "해외직구 위해식품 제품"),
            ("7", "답변을 보류하는 기준"),
        ]
    except (OSError, ValueError):
        facts = []
    cards = "".join(f"<div><b>{number}</b><span>{name}</span></div>" for number, name in facts)
    steps = "".join(f"<li>{step}</li>" for step in STEPS)
    st.html((f"<div class='facts'>{cards}</div>" if cards else "") + f"<ol class='flow' aria-label='확인 순서'>{steps}</ol>")


def show_chain(labels: list[str], key: str) -> None:
    """근거 경로 하나를 차례로 켜지는 점으로 보입니다."""
    _chain(key=key, data={"labels": labels})
