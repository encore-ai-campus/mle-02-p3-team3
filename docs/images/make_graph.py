"""README 6장의 그래프 구조 그림(graph.png)을 만듭니다.

위는 노드와 관계, 아래는 실제 예시(게르마늄)입니다. 기준은 `shared/contracts/graph_schema.md`이고,
개수와 예시는 2026-12-26에 Aura에서 읽은 값입니다. 다시 적재하면 COLUMNS의 값을 확인하세요.

    uv run python docs/images/make_graph.py
"""

from make_architecture import INK, SUB, path, rect, render, svg, text

W, H = 1710, 504
BOX_W, STEP, LEFT, TOP, BOX_H = 150, 292, 50, 98, 116
MFDS = ("#e4effc", "#4b83c9", "#1d4f91")  # 식약처 목록
LAW = ("#e3f1ef", "#0f5f5c", "#0f5f5c")  # 법령

# (색, 이름, 라벨, 개수, 예시 두 줄)
COLUMNS = (
    (MFDS, "제품", "Product", "5,395개", ("jarrow formula", "germanium")),
    (MFDS, "성분", "Ingredient", "318개", ("게르마늄", "Germanium")),
    (LAW, "시행규칙의 호", "Rule", "5개", ("제44조의3", "제1항 제3호")),
    (LAW, "상위 법 조문", "Article", "10개", ("식품위생법", "제7조")),
    (LAW, "시행일별 조문", "ArticleVersion", "16개", ("2026-10-08", "시행본")),
    (LAW, "조문 구절", "Chunk", "125개", ("원문 구절", "+ 원문 URL")),
)
# (관계, 뜻)
EDGES = (
    ("CONTAINS", "들어 있음"),
    ("BLOCKED_BY", "지정일·해제일"),
    ("BASED_ON", "인용한 법"),
    ("HAS_VERSION", "시행 기간"),
    ("EVIDENCED_BY", "원문 근거"),
)


def draw() -> str:
    rect(0, 0, W, H, "#ffffff", r=0)
    middle = TOP + BOX_H / 2
    # 출처별 묶음
    for first, last, label, (_, _, color) in ((0, 1, "식약처 목록", MFDS), (2, 5, "법령 원문", LAW)):
        x = LEFT + first * STEP - 22
        rect(x, 24, (last - first) * STEP + BOX_W + 44, 214, "#f6f8fb", r=20)
        text(x + 22, 62, label, 20, color, 700, "start")
    for i, ((fill, stroke, color), name, label, count, example) in enumerate(COLUMNS):
        x, center = LEFT + i * STEP, LEFT + i * STEP + BOX_W / 2
        rect(x, TOP, BOX_W, BOX_H, fill, stroke)
        text(center, TOP + 38, name, 21.5, color, 700)
        text(center, TOP + 66, label, 17, SUB)
        text(center, TOP + 95, count, 18.5, INK, 600)
        # 예시
        path(f"M{center} {TOP + BOX_H} V336", "#c5ccd9", True, False)
        rect(x - 4, 336, BOX_W + 8, 86, "#ffffff", "#c5ccd9")
        for line, value in enumerate(example):
            text(center, 372 + 29 * line, value, 18.5, INK, 600 if line == 0 else 500)
        if i < len(EDGES):
            relation, meaning = EDGES[i]
            start, end = x + BOX_W, x + STEP
            path(f"M{start + 4} {middle} H{end - 5}")
            text((start + end) / 2, middle - 14, relation, 15, INK, 700)
            text((start + end) / 2, middle + 28, meaning, 16.5, SUB)
            path(f"M{start + 8} 379 H{end - 9}")
    text(LEFT - 4, 310, "실제 예", 20, INK, 700, "start")
    between = LEFT + 1.5 * STEP + BOX_W / 2
    text(between, 365, "2023-07-03", 16.5, SUB)
    text(between, 407, "지정", 16.5, SUB)
    text(W / 2, 472, "왼쪽에서 오른쪽으로 따라가면 “왜, 어느 법 때문에, 언제부터 막혔는지”가 원문까지 이어집니다", 20, SUB)
    return svg(W, H)


if __name__ == "__main__":
    render(draw(), W, H, "docs/images/graph.png")
