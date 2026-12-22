"""README의 목표 처리 흐름 그림(architecture.png)을 만듭니다.

구현 상태가 바뀌면 이 파일의 box() 호출에서 상태(main/opt/part/none)와 문구를 고친 뒤 다시 만드세요.
matplotlib은 프로젝트 의존성이 아니라서 실행할 때만 붙입니다. 한글 글꼴(맑은 고딕)이 필요합니다.

    uv run --no-project --with matplotlib python docs/images/make_architecture.py
"""
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
from matplotlib.patches import FancyBboxPatch

for f in ("Malgun Gothic", "맑은 고딕"):
    if any(f == x.name for x in fm.fontManager.ttflist):
        plt.rcParams["font.family"] = [f, "Segoe UI Symbol"]
        break
plt.rcParams["axes.unicode_minus"] = False
U = 0.575  # 1 unit (px at 2380 wide) -> pt

fig = plt.figure(figsize=(19, 12.5), dpi=200)
ax = fig.add_axes([0, 0, 1, 1])
ax.set_xlim(0, 2380); ax.set_ylim(1566, 0); ax.axis("off")

ST = {
    "main": ("#e6e6ff", "#7a5fc7", "-"),
    "part": ("#fff9c4", "#c9b92e", "-"),
    "none": ("#eeeeee", "#888888", "--"),
    "opt": ("#dff1fb", "#3a8fc4", "-"),
}
RED, DK, PUR = "#c0392b", "#333333", "#7a5fc7"

def box(x, y, w, h, title, lines=(), st="part", round_=14, ts=26, bs=17.5, top=None):
    fc, ec, ls = ST[st]
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={round_}",
                                fc=fc, ec=ec, lw=3.2 * U * 2.2, ls=ls))
    n = len(lines)
    th = ts * 1.25
    total = th + n * bs * 1.45
    y0 = y + (h - total) / 2 if top is None else y + top
    ax.text(x + w / 2, y0 + th / 2, title, ha="center", va="center", fontsize=ts * U, fontweight="bold", color="#111")
    for i, l in enumerate(lines):
        ax.text(x + w / 2, y0 + th + (i + 0.5) * bs * 1.45, l, ha="center", va="center", fontsize=bs * U, color="#444")

def group(x, y, w, h, title, st="part"):
    fc, ec, ls = ST[st]
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=14", fc=fc, ec=ec, lw=2.6, ls=ls))
    ax.text(x + w / 2, y + 26, title, ha="center", va="center", fontsize=26 * U, fontweight="bold", color="#111")

def arrow(pts, color=DK, ls="-", lw=2.6):
    xs, ys = zip(*pts)
    if len(pts) > 2:
        ax.plot(xs[:-1], ys[:-1], color=color, lw=lw, ls=ls, solid_capstyle="butt")
    ax.annotate("", xy=pts[-1], xytext=pts[-2],
                arrowprops={"arrowstyle": "-|>", "color": color, "lw": lw, "ls": ls, "mutation_scale": 26, "shrinkA": 0, "shrinkB": 0})

def line(pts, color=DK, ls="--", lw=2.2):
    xs, ys = zip(*pts)
    ax.plot(xs, ys, color=color, lw=lw, ls=ls)

def label(x, y, s, color=DK, size=19, rot=0, ha="left"):
    ax.text(x, y, s, color=color, fontsize=size * U, rotation=rot, ha=ha, va="center")

ax.text(38, 48, "해외직구 반입차단 근거 추적 GraphRAG · 목표 처리 흐름과 구현 현황 (2026-12-22 기준)",
        fontsize=40 * U, fontweight="bold", va="center", color="#111")

# 입출력
box(38, 188, 175, 70, "사용자 질문", ["· 기준일"], "main", round_=34, ts=24)
box(265, 145, 310, 142, "입력 레일 (NeMo)",
    ["키워드 1층 · NeMo 1층 · I7 ✓", "LLM 2층 ✓ 질의 분석과 병렬", "2층 코드 기본 꺼짐 · .env로 켬"], "opt")
box(627, 132, 360, 168, "질의 분석 (LLM)",
    ["성분 · 제품 · 시점 ✓", "★질문 유형 question_type ✓", "정확도 95.4%"], "main")
box(752, 540, 598, 160, "★LLM Supervisor · 오너 2",
    ["결정 지점 ① 첫 검색 ② Gate 1 불통과 ③ Gate 2 불통과 ④ 질문 분해", "화면에서 항상 켜짐 ✓ (LLM 사용 시 LLM이 고르고 아니면 규칙표)",
     "고른 방식대로 실행했는지 trace 기록 ✓"], "main", round_=60, ts=26)

# 검색
group(1340, 107, 800, 410, "검색 에이전트 · 오너 1", "part")
box(1365, 163, 362, 150, "그래프 검색",
    ["성분 확정 → 지정 경로 → 조문 버전 ✓", "질문 해석의 성분명 사용 ✓", "제품-성분 경로 읽기 ×"], "part", ts=24, bs=16)
box(1755, 163, 362, 150, "벡터 · 원문 청크",
    ["청크 원문·URL 연결 ✓", "임베딩 · 벡터 인덱스 · 벡터 검색 ✓", "법령 질문 청크 검색 ✓"], "main", ts=24, bs=16)
box(1365, 338, 362, 135, "융합 (RRF)", ["RRF는 이번 범위에서 제외", "대신 경로에 연결된 청크를 앞에 ✓"], "none", ts=24, bs=16)
box(1755, 338, 362, 135, "search_mode 입력", ["사용한 방식 기록 ✓", "요청 방식대로 동작 ✓ (#156)"], "main", ts=24, bs=16)
box(1480, 565, 472, 135, "Neo4j Aura",
    ["그래프 v1 ✓ (성분 318 · 제품-성분 연결 4,680)", "연결 대부분은 AI 판정 · 검색은 파일 조회", "Chunk 125 · 벡터 인덱스 ✓"], "part", ts=26, bs=16)
box(2192, 177, 160, 80, "기간 확인", ["월 · 연도 질문"], "main", ts=24, bs=16)

# 추론
group(1278, 780, 750, 350, "추론 에이전트 · 오너 2", "main")
box(1300, 836, 215, 98, "근거 경로 조립", [], "main", ts=22)
box(1530, 836, 215, 98, "지정 상태 판단", ["기준일 기준"], "main", ts=22, bs=16)
box(1760, 836, 245, 98, "핵심 사실 문장", ["코드 틀 ✓"], "main", ts=22, bs=16)
box(1300, 950, 705, 150, "★LLM Writer: 짧은 연결 문장만",
    ["law 경로: 문장 조각 선택 방식 구현 · 실측 완료 (기본 꺼짐)", "청크 ID · 구간 선택, 인용은 코드가 자름 · 불확실하면 보류",
     "근거 질문 조문 주장: 코드 틀 ✓"], "opt", ts=22, bs=16)

box(2137, 815, 216, 175, "Gate 1 · 오너 3", ["R1~R4 · R6 · R7 ✓", "R1은 RETRY 없이 보류", "(남은 과제)"], "main", ts=24, bs=16)
box(2137, 1040, 216, 235, "law 관문 · 오너 3",
    ["Gate 1 대신 (5.4)", "L1~L8: 출처 ID · 구절 ·", "숫자 · 날짜 · 조문 번호", "→ ANSWERED ✓"], "main", ts=24, bs=16)
box(878, 815, 348, 200, "Gate 2 · 오너 3",
    ["주장-근거 대조(R5) ✓", "상위 법 조문 주장 대조 ✓", "law 설명 문장: quote · 숫자 ·", "날짜 · 조문 번호 ✓"], "main", ts=26, bs=16.5)
box(553, 840, 248, 122, "오늘 결과 병기", [], "main", ts=24)
box(240, 815, 285, 175, "출력 레일 (NeMo)",
    ["키워드 · NeMo 1층 ✓", "ANSWERED 법률 고지 ✓", "LLM 2층 ✓ (기본 꺼짐)", "law 설명 문장은 fail-closed ✓"], "opt", ts=26, bs=16)
box(252, 1078, 372, 150, "Streamlit",
    ["판정 · 경로 · 성분명 · 근거 원문 ✓", "ANSWERED 안내 ✓ · 인용 구절 · URL ✓", "검색 방식 · Supervisor 결정 표시 ✓", "시연 리허설(12/23) 전"], "part", ts=26, bs=16)
box(703, 1242, 372, 70, "Langfuse 추적", ["실행 전체 기록 ✓ · 결정 실행 여부 점수 ✓"], "main", ts=24, bs=16)
box(1128, 1242, 525, 95, "평가",
    ["골든셋 ✓ · 개발용·시험용 평가셋 ✓ · trajectory 기대 경로 ✓", "RAGAS 개발용 측정 ✓ · 시험용 측정 전 · 비교 A·C 미수행"], "part", ts=24, bs=16)

# 화살표
arrow([(213, 222), (264, 222)])
arrow([(575, 215), (627, 215)])
arrow([(300, 287), (300, 815)]); label(314, 556, "거절")
arrow([(815, 300), (815, 540)], RED); label(828, 405, "① 검색 방식 선택", RED)
arrow([(1302, 540), (1302, 375), (1340, 375)], RED); label(1312, 527, "search_mode", RED, 17)
arrow([(2140, 232), (2192, 232)])
arrow([(2272, 257), (2272, 815)]); label(2285, 518, "통과")
line([(1716, 517), (1716, 565)], DK, "--")
arrow([(2137, 902), (2007, 902)]); label(2062, 880, "통과", ha="center", size=17)
line([(2097, 517), (2097, 1160)], PUR); arrow([(2097, 1160), (2137, 1160)], PUR, "--")
label(2066, 740, "law 질문 (Gate 1 건너뜀)", PUR, 17, rot=90, ha="center")
arrow([(2137, 1100), (2007, 1100)])
arrow([(2130, 815), (2130, 752), (1128, 752), (1128, 700)], RED); label(1540, 735, "② Gate 1 RETRY (R2) → fallback", RED, 17)
arrow([(1278, 910), (1226, 910)])
arrow([(878, 908), (801, 908)]); label(840, 886, "통과", ha="center", size=17)
arrow([(1002, 815), (1002, 700)], RED); label(1016, 768, "③ RETRY (R5 · 근거 부족)", RED, 17)
arrow([(1340, 700), (1330, 780)], RED); label(1345, 730, "재작성(1회)", RED, 17)
arrow([(752, 626), (677, 626), (677, 840)], RED); label(680, 604, "상한 초과 · hold → 보류", RED, 17, ha="right")
arrow([(553, 900), (525, 900)])
arrow([(376, 990), (376, 1078)])

# 범례
lg = [("main", "main에 구현됨", 60), ("opt", "구현됨 · 기본 꺼짐(설정으로 켬)", 360),
      ("part", "일부만 구현 · 측정·확인 전", 900), ("none", "이번 범위에서 제외", 1380)]
for st, t, x in lg:
    fc, ec, ls = ST[st]
    ax.add_patch(FancyBboxPatch((x, 1355), 70, 34, boxstyle="round,pad=0,rounding_size=8", fc=fc, ec=ec, lw=2.6, ls=ls))
    ax.text(x + 85, 1372, t, fontsize=22 * U, va="center")
foot = [
    "목표 구조는 「구조 전수 검토와 전환 제안」(12/19 팀 합의) 5.2이며, 색은 12/22 기준 구현 상태입니다. ✓ 구현 · 하늘색은 코드는 있으나 기본값이 꺼짐(시연 PC는 .env로 켬). 만드는 순서는 조각 방식(조각 1~5)입니다.",
    "입력·출력 레일은 고정 노드라 Supervisor가 건너뛸 수 없고, 답변은 반드시 Gate 1·2(law는 law 관문)를 지납니다. Supervisor는 결정 지점 ①②③④에서 허용 목록 안의 행동(search · fallback · rewrite · hold)만 고릅니다.",
    "재검색 1회 · 재작성 1회 상한과 R1~R7 판정은 코드가 합니다. LLM이 실패하거나 목록 밖 값을 내면 규칙표로 대체합니다. LLM Writer는 기본 꺼짐입니다.",
    "남은 것: Aura의 제품-성분 연결을 읽는 검색(승인 연결 파일 조회로 대체) · 시험용 RAGAS·레일 측정 · 시연 리허설. 제외: RRF 융합 · R1→RETRY · 비교 실험 A·C.",
]
for i, s in enumerate(foot):
    ax.text(38, 1425 + i * 34, s, fontsize=18 * U, va="center", color="#444")
out = sys.argv[1] if len(sys.argv) > 1 else "docs/images/architecture.png"
fig.savefig(out, dpi=200, facecolor="white")
