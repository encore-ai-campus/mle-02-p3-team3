"""README 2장의 처리 흐름 그림(architecture.png)을 만듭니다.

그림에는 질문이 답이 되는 흐름만 담습니다. 구현 현황·담당·PR 번호는 금방 낡으므로 넣지 않습니다(README 표와 4장에 있습니다).
흐름이 바뀌면 아래 좌표와 문구를 고친 뒤 다시 만드세요. 추가 패키지는 필요 없고, Edge나 Chrome과 Noto Sans KR 글꼴을 씁니다.

    uv run python docs/images/make_architecture.py
"""

import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

W, H = 1710, 800
BROWSERS = (
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
)

INK, SUB, LINE = "#1b2333", "#566076", "#8791a5"
# 종류별 (채움, 테두리, 제목 색): 코드가 하는 일, LLM이 하는 일, 통과해야 하는 관문
KINDS = {
    "code": ("#ffffff", "#c5ccd9", INK),
    "llm": ("#eeebff", "#8b7cf0", "#4331b0"),
    "gate": ("#0f5f5c", "#0f5f5c", "#ffffff"),
}
HOLD = ("#fff4dc", "#e2a93b", "#855400")

out: list[str] = []


def text(x, y, value, size=20, color=INK, weight=400, anchor="middle"):
    out.append(
        f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" '
        f'text-anchor="{anchor}">{escape(value)}</text>'
    )


def rect(x, y, w, h, fill, stroke="none", r=14, width=2):
    out.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{width}"/>'
    )


def box(x, y, w, h, kind, title, lines=()):
    fill, stroke, color = KINDS[kind]
    rect(x, y, w, h, fill, stroke)
    top = y + (h - 26 - 27 * len(lines)) / 2 + 22
    text(x + w / 2, top, title, 23, color, 700)
    for i, line in enumerate(lines):
        text(x + w / 2, top + 33 + 27 * i, line, 18.5, "#d3ecea" if kind == "gate" else SUB)


def path(d, color=LINE, dash=False, head=True):
    extra = ' stroke-dasharray="7 7"' if dash else ""
    marker = f' marker-end="url(#h{color[1:]})"' if head else ""
    out.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2.6" stroke-linejoin="round"{extra}{marker}/>')


COL = [490, 704, 918, 1132]  # 찾기, 근거 확인, 답변 쓰기, 답변 대조
CW, BOX_H = 184, 136
A, MID, B = 262, 410, 558  # 세 줄의 가운데 높이: 성분·제품, 보류, 법·제도
LOOP = "#7a6ae6"


def lane(center, fill, label, steps, label_y):
    rect(470, center - 88, 866, 176, fill, r=20)
    text(490, label_y, label, 20, INK, 700, "start")
    for x, (kind, title, lines) in zip(COL, steps, strict=True):
        box(x, center - BOX_H / 2, CW, BOX_H, kind, title, lines)
    for x in COL[:3]:
        path(f"M{x + CW} {center} H{x + CW + 26}")


def draw() -> str:
    rect(0, 0, W, H, "#ffffff", r=0)
    lane(A, "#f1f4f9", "성분·제품 질문", [
        ("code", "근거 경로 찾기", ("제품 → 성분 →", "규칙 → 상위 법")),
        ("gate", "Gate 1", ("성분·날짜·조건·충돌", "확인")),
        ("code", "코드가 작성", ("정해진 문장 틀에", "사실만 채움")),
        ("gate", "Gate 2", ("근거와 글자까지", "같은지 대조")),
    ], A - 104)
    lane(B, "#f1f4f9", "법·제도 질문", [
        ("code", "조문 찾기", ("글자와 의미로", "함께 검색")),
        ("gate", "Gate 1", ("조문이 있는지,", "시행 중인지")),
        ("llm", "LLM이 설명", ("짧게만 쓰고", "인용은 원문 그대로")),
        ("gate", "law 관문", ("인용·숫자·날짜·조항", "원문과 대조")),
    ], B + 122)

    # 왼쪽: 질문을 이해하기
    rect(60, 152, 150, 54, INK, r=27)
    text(135, 187, "질문", 23, "#ffffff", 700)
    path("M135 206 V252")
    box(30, 258, 210, 128, "code", "입력 레일", ("복용·우회 질문은", "여기서 거절"))
    path("M135 386 V432")
    box(30, 438, 210, 160, "llm", "질문 해석", ("성분·제품·날짜와", "질문 유형을 뽑음"))

    # Supervisor
    rect(290, A - 88, 142, B - A + 176, *KINDS["llm"][:2])
    text(361, 318, "Supervisor", 21.5, KINDS["llm"][2], 700)
    for i, line in enumerate(("다음 행동을", "고름")):
        text(361, 350 + 26 * i, line, 18.5, SUB)
    for i, line in enumerate(("질문 나누기", "검색 방식", "이름 고르기", "다시 찾기", "다시 쓰기", "보류")):
        text(361, 424 + 29 * i, line, 18.5, KINDS["llm"][2], 500)
    path("M240 518 H284")
    path(f"M432 {A} H484")
    path(f"M432 {B} H484")

    # 되돌아가기: 관문에서 Supervisor로
    for center, side in ((A, -1), (B, 1)):
        edge, far = center + side * BOX_H / 2, 84 if side < 0 else 720
        for x in (COL[1], COL[3]):
            path(f"M{x + CW / 2} {edge} V{far}", LOOP, True, False)
        path(f"M{COL[3] + CW / 2} {far} H361 V{center + side * 94}", LOOP, True)
    text(792, 36, "이름을 못 정하면 후보에서 골라 다시 찾기 · 근거가 모자라면 다시 찾기 · 안 맞으면 다시 쓰기", 19.5, "#4331b0", 600)
    text(792, 66, "다시 찾기는 모두 합쳐 1회, 다시 쓰기도 1회", 18.5, SUB)

    # 가운데: 보류
    rect(COL[1], MID - 31, 612, 62, *HOLD[:2], r=31)
    text(COL[1] + 306, MID + 7, "근거가 없거나 충돌하면 보류 — 사유와 다음 할 일 안내", 20.5, HOLD[2], 700)
    for x in (COL[1], COL[3]):
        path(f"M{x + CW / 2} {A + BOX_H / 2} V{MID - 37}", HOLD[1])
        path(f"M{x + CW / 2} {B - BOX_H / 2} V{MID + 37}", HOLD[1])

    # 근거 저장소
    rect(COL[0], MID - 31, CW, 62, "#ffffff", INK, r=31)
    text(COL[0] + CW / 2, MID + 7, "Neo4j · 원문", 20.5, INK, 700)
    path(f"M{COL[0] + CW / 2} {MID - 31} V{A + BOX_H / 2 + 6}")
    path(f"M{COL[0] + CW / 2} {MID + 31} V{B - BOX_H / 2 - 6}")

    # 오른쪽: 내보내기
    rect(1368, A - 88, 118, B - A + 176, *KINDS["code"][:2])
    text(1427, 388, "출력 레일", 23, INK, 700)
    for i, line in enumerate(("단정 표현을", "마지막으로", "검사")):
        text(1427, 420 + 26 * i, line, 18.5, SUB)
    path(f"M{COL[3] + CW} {A} H1362")
    path(f"M{COL[3] + CW} {B} H1362")
    path(f"M{COL[1] + 612} {MID} H1362", HOLD[1])
    for y, label, fill, color in (
        (A - 34, "차단 대상", "#fde8e6", "#a3261b"),
        (A + 34, "해당 없음", "#e3f4e8", "#1d6b38"),
        (MID, "보류·거절", HOLD[0], HOLD[2]),
        (B, "법령 안내", "#e4effc", "#1d4f91"),
    ):
        path(f"M1486 {y} H1522")
        rect(1528, y - 27, 152, 54, fill, r=27)
        text(1604, y + 7, label, 20.5, color, 700)

    # 범례
    x = 490
    for kind, label in (("code", "코드가 함"), ("llm", "LLM이 함"), ("gate", "통과해야 답이 나가는 관문")):
        rect(x, 752, 30, 22, *KINDS[kind][:2], r=6)
        text(x + 42, 770, label, 19, SUB, 400, "start")
        x += 175
    return svg(W, H)


def svg(width: int, height: int) -> str:
    """지금까지 `out`에 그린 도형을 SVG 하나로 묶습니다."""
    heads = "".join(
        f'<marker id="h{c[1:]}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" '
        f'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{c}"/></marker>'
        for c in (LINE, LOOP, HOLD[1])
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f"font-family=\"'Noto Sans KR','Malgun Gothic',sans-serif\"><defs>{heads}</defs>{''.join(out)}</svg>"
    )


def render(drawing: str, width: int, height: int, default: str) -> None:
    """SVG를 브라우저로 열어 PNG로 저장합니다. 명령에 경로를 주면 그곳에 저장합니다."""
    target = Path(sys.argv[1] if len(sys.argv) > 1 else default).resolve()
    browser = next((b for b in BROWSERS if Path(b).exists()), None)
    if browser is None:
        raise SystemExit("Edge나 Chrome을 찾지 못했습니다. BROWSERS에 경로를 더해 주세요.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        page = Path(folder) / "flow.html"
        page.write_text(f'<meta charset="utf-8"><body style="margin:0">{drawing}', encoding="utf-8")
        subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={folder}/profile",
             "--force-device-scale-factor=2", f"--window-size={width},{height}", f"--screenshot={target}", page.as_uri()],
            check=True, capture_output=True, timeout=90,
        )
    print(target)


def main() -> None:
    render(draw(), W, H, "docs/images/architecture.png")


if __name__ == "__main__":
    main()
