"""약한 곳을 찾는 그래프 4개. 판독한 트레이스를 받아 HTML·SVG 문자열을 돌려줍니다(입출력 없음).

값이 무엇을 센 것인지: 실행 1건이 1이고, 반복 질문의 영향을 보도록 서로 다른 질문 수를 함께 냅니다.
"""

from datetime import datetime
from html import escape
from statistics import median
from urllib.parse import urlencode

UNKNOWN = "미확인"
NORMAL = ("BLOCKED", "NOT_LISTED", "ANSWERED", "SPLIT")  # 판정을 냈거나 하위 질문으로 나눈 결과
STOPPED = ("HOLD", "REFUSED", "ERROR")
# 색각 이상에서도 이웃한 조각이 구분되는지 검증한 순서입니다. 누적 막대도 이 순서로 쌓습니다.
COLORS = {
    "BLOCKED": "#338ced", "HOLD": "#e76624", "NOT_LISTED": "#00a888", "REFUSED": "#d28e05",
    "ANSWERED": "#e24d8b", "SPLIT": "#0aac23", "ERROR": "#9887ef",
}
OTHER = "#8a918d"
PLOT_W = 260


def outcome(view) -> str:
    """판정과 대표 사유(HOLD의 첫 사유) 또는 레일입니다."""
    if view.status == "HOLD" and view.hold_reasons:
        return f"HOLD {view.hold_reasons[0]}"
    if view.status == "REFUSED" and view.rail:
        return f"REFUSED {view.rail}"
    return view.status or UNKNOWN


def origin(view) -> str:
    """그 판정을 처음 낸 노드입니다. 뒤 노드는 같은 판정을 넘겨받을 뿐입니다."""
    for node in sorted(view.nodes, key=lambda n: n.start):
        if view.status == "ERROR" and node.error:
            return node.name
        if view.status and node.output.get("status") == view.status:
            return node.name
    return UNKNOWN


def _color(key: str) -> str:
    return COLORS.get(key.split()[0], OTHER)


def _href(**query) -> str:
    return escape("?" + urlencode(query))


def _questions(views: list) -> int:
    return len({(v.question, v.as_of) for v in views})


def bars(views: list, hours: int) -> str:
    groups: dict[str, list] = {}
    for view in views:
        groups.setdefault(outcome(view), []).append(view)
    top = max((len(g) for g in groups.values()), default=1)

    def rows(normal: bool) -> str:
        chosen = [(k, g) for k, g in groups.items() if (k.split()[0] in NORMAL) == normal]
        return "".join(
            f'<tr><td><a href="{_href(hours=hours, key=key)}">{escape(key)}</a></td>'
            f'<td><svg width="{PLOT_W}" height="16"><rect width="{max(3, PLOT_W * len(g) / top):.0f}" height="16" fill="{_color(key)}"/></svg></td>'
            f"<td>{len(g)}건 (질문 {_questions(g)}개)</td></tr>"
            for key, g in sorted(chosen, key=lambda item: -len(item[1]))
        )

    return (
        f'<h4>1. 판정·사유</h4><div class="scroll"><p><b>판정을 낸 결과</b></p><table class="chart">{rows(True)}</table>'
        f"<p><b>멈춘 결과 (보류·거절·오류·{UNKNOWN})</b></p><table class=chart>{rows(False)}</table></div>"
    )


def matrix(views: list, hours: int) -> str:
    stopped = [v for v in views if v.status in STOPPED]
    title = "<h4>2. 어느 단계에서 멈췄나</h4>"
    if not stopped:
        return title + "<p>멈춘 실행이 없습니다.</p>"
    cells: dict[tuple[str, str], int] = {}
    for view in stopped:
        cell = (origin(view), outcome(view))
        cells[cell] = cells.get(cell, 0) + 1
    names = sorted({n for n, _ in cells}, key=lambda n: -sum(c for (node, _), c in cells.items() if node == n))
    keys = sorted({k for _, k in cells})
    top = max(cells.values())
    head = "".join(f"<th>{escape(k)}</th>" for k in keys)
    body = ""
    for name in names:
        body += f"<tr><th>{escape(name)}</th>"
        for key in keys:
            count = cells.get((name, key), 0)
            size = 8 + 20 * (count / top) ** 0.5
            body += (
                f'<td><a href="{_href(hours=hours, key=key, node=name)}"><svg width="30" height="30">'
                f'<circle cx="15" cy="15" r="{size / 2:.0f}" fill="{_color(key)}"/></svg>{count}</a></td>'
                if count else "<td></td>"
            )
        body += "</tr>"
    return title + f'<div class="scroll"><table><tr><th>처음 판정한 노드</th>{head}</tr>{body}</table></div>'


def repeats(views: list, hours: int) -> str:
    groups: dict[tuple, list] = {}
    for view in views:
        groups.setdefault((view.question, view.as_of), []).append(view)
    repeated = sorted((g for g in groups.values() if len(g) > 1), key=lambda g: (len({outcome(v) for v in g}) == 1, -len(g)))
    title = "<h4>3. 같은 질문의 판정</h4><p><small>왼쪽이 먼저 실행한 것입니다. 점을 누르면 상세. 한 번만 물은 질문은 뺐습니다.</small></p>"
    if not repeated:
        return title + "<p>두 번 이상 물은 질문이 없습니다.</p>"
    body = ""
    for group in repeated:
        group = sorted(group, key=lambda v: v.start)
        kinds = sorted({outcome(v) for v in group})
        dots = "".join(
            f'<a href="{_href(hours=hours, id=v.trace_id)}" title="{escape(outcome(v))}">'
            f'<span style="color:{_color(outcome(v))}">●</span></a>'
            for v in group
        )
        note = f"<b>판정이 갈림</b>: {escape(', '.join(kinds))}" if len(kinds) > 1 else escape(kinds[0])
        as_of = f" <small>기준일 {escape(str(group[0].as_of))}</small>" if group[0].as_of else ""
        body += f"<tr><td>{escape(group[0].question or '(질문 없음)')}{as_of}</td><td>{dots}</td><td>{len(group)}회 · {note}</td></tr>"
    return title + f'<div class="scroll"><table>{body}</table></div>'


def _seconds(node) -> float | None:
    try:
        return (datetime.fromisoformat(node.end) - datetime.fromisoformat(node.start)).total_seconds()
    except ValueError:
        return None


def latency(views: list) -> str:
    visits: dict[str, list[float]] = {}
    for view in views:
        for node in view.nodes:
            if (seconds := _seconds(node)) is not None:
                visits.setdefault(node.name, []).append(seconds)
    title = "<h4>4. 노드별 소요 시간</h4>"
    if not visits:
        return title + "<p>시간 기록이 없습니다.</p>"
    top = max(max(v) for v in visits.values()) or 1.0
    body = ""
    for name, values in sorted(visits.items(), key=lambda item: -median(item[1])):
        dots = "".join(f'<circle cx="{6 + (PLOT_W - 12) * s / top:.1f}" cy="10" r="4" fill-opacity="0.45"/>' for s in values)
        body += (
            f'<tr><th>{escape(name)}</th><td><svg width="{PLOT_W}" height="20"><path d="M6 10H{PLOT_W - 6}" stroke="var(--line)"/>{dots}</svg></td>'
            f"<td>{len(values)}회 · 중앙 {median(values):.2f}초 · 최대 {max(values):.2f}초</td></tr>"
        )
    scale = f"<p><small>점 1개가 방문 1회입니다. 가로축은 0 ~ {top:.2f}초이고 모든 줄이 같습니다. 중앙값이 긴 순서.</small></p>"
    return title + scale + f'<div class="scroll"><table class="chart">{body}</table></div>'


def page(views: list, hours: int) -> str:
    """그래프 4개를 이어 붙인 본문입니다."""
    summary = f"<p>실행 {len(views)}건 · 서로 다른 질문 {_questions(views)}개</p>"
    return summary + bars(views, hours) + matrix(views, hours) + repeats(views, hours) + latency(views)
