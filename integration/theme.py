"""[화면] 꾸미기만 맡습니다: 스타일, 배경 입자, 첫 화면 소개. 판정 값은 색을 고를 때만 읽습니다."""

import json
from pathlib import Path

import streamlit as st

from members.search.tools.resolve_entity import INGREDIENTS_PATH, PRODUCTS_PATH

UI = Path(__file__).parent / "ui"
PATH_STEPS = (
    ("제품", "차단 제품 목록"),
    ("성분", "반입차단 성분"),
    ("시행규칙 호", "제44조의3 제1항"),
    ("상위 법 조문", "마약류관리법·약사법 등"),
    ("원문 + 기준일", "근거 URL"),
)

_orb = st.components.v2.component(
    "verdict_orb",
    html="<div class='line' aria-hidden='true'></div><canvas aria-hidden='true'></canvas>",
    css="canvas {\n  position: fixed; inset: 0; width: 100vw; height: 100vh; z-index: -1; pointer-events: none; opacity: .35 !important;\n}\n"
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
        "<div class='hero'><div class='label'>해외직구 반입차단 근거 추적</div><h1>선 넘기 전</h1>"
        "<p>국경을 넘기 전에, 이 제품이 왜, 어느 법 때문에, 언제부터 막히는지 원문 근거로 확인합니다.</p></div>"
    )


@st.cache_data(show_spinner=False)
def _count(path: str) -> int:
    return len(json.loads(Path(path).read_text(encoding="utf-8")))


def show_intro() -> None:
    """첫 화면의 근거 경로와 숫자 카드입니다. 숫자는 원천 파일에서 세고, 파일이 없으면 카드를 빼 둡니다."""
    try:
        facts = [
            (f"{_count(str(INGREDIENTS_PATH)):,}", "건", "반입차단 성분", "해제된 성분 포함"),
            (f"{_count(str(PRODUCTS_PATH)):,}", "건", "해외직구 위해식품", "식약처 차단 제품 목록"),
            ("7", "가지", "답변 보류 기준", "근거가 없으면 지어내지 않습니다"),
        ]
    except (OSError, ValueError):
        facts = []
    cards = "".join(f"<div><b>{number}<small>{unit}</small></b><strong>{name}</strong><span>{note}</span></div>"
        for number, unit, name, note in facts)
    steps = "".join(f"<li><strong>{name}</strong><span>{note}</span></li>" for name, note in PATH_STEPS)
    st.html(
        "<div class='intro'><div class='label'>근거 경로</div><h2>차단 여부가 아니라 근거 경로를 답합니다</h2>"
        f"<ol class='flow' aria-label='근거 경로 순서'>{steps}</ol>"
        + (f"<div class='facts'>{cards}</div>" if cards else "")
        + "</div>"
    )


def show_chain(labels: list[str], key: str) -> None:
    """근거 경로 하나를 차례로 켜지는 점으로 보입니다."""
    _chain(key=key, data={"labels": labels})
