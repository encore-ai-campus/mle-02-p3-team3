"""막대가 아닌 그래프: 실행 흐름, 판정 변화, 히트맵, 버전별 산점도. HTML·SVG 문자열만 돌려줍니다(입출력 없음)."""

from collections import Counter, defaultdict
from datetime import timedelta, timezone
from html import escape
from urllib.parse import urlencode

import stats
from model import Batch, Run

KST = timezone(timedelta(hours=9))
WIDTH = 420  # viewBox 폭. 휴대폰에서도 글자가 줄지 않는 크기입니다.
STAGES = {
    "input_rail": "입력 레일(코드)", "input_rail_llm": "입력 레일(LLM)", "input_join": "질문 해석 뒤",
    "decide_first": "첫 검색 결정", "check_period": "기준일 확인", "gate1": "Gate 1", "gate2": "Gate 2", "output_rail": "출력 레일",
}
BLUES = ("#16283d", "#1b3d63", "#1b5798", "#2370cd", "#84b9f3")  # 어두운 배경이라 클수록 밝습니다


def _color(key: str) -> str:
    return stats.COLORS.get(key.split()[0], stats.OTHER)


def _svg(height: float, body: str, label: str) -> str:
    return f'<svg class="wide" viewBox="0 0 {WIDTH} {height:.0f}" font-size="12" role="img" aria-label="{escape(label)}">{body}</svg>'


def _link(hours: int, **query) -> str:
    return escape("?" + urlencode({"hours": hours, **query}))


def _spread(items: list[tuple[float, str]], gap: float) -> list[float]:
    """이름표가 겹치지 않게 아래로 밀어낸 y 좌표입니다."""
    placed, last = [], -gap
    for y, _ in items:
        last = max(y, last + gap)
        placed.append(last)
    return placed


def funnel(runs: list[Run], hours: int) -> str:
    """질문이 단계를 내려가며 어디서 빠지는지입니다. 띠의 폭이 실행 건수입니다."""
    title = "<h4>1. 질문이 어디서 빠져나가나</h4>"
    if not runs:
        return title + "<p>기록이 없습니다.</p>"
    exits: dict[str, Counter] = defaultdict(Counter)
    ends: Counter = Counter()
    for run in runs:
        if run.view.status in stats.STOPPED:
            exits[stats.origin(run.view)][stats.outcome(run.view)] += 1
        else:
            ends[stats.outcome(run.view)] += 1
    known = [s for s in STAGES if s in exits]
    stages = [*known, *sorted(s for s in exits if s not in STAGES)]
    scale, left, label_x = 150 / len(runs), 14, 268
    y, remaining, body = 26.0, len(runs), f'<text x="{left}" y="16" font-weight="bold">질문 {len(runs)}건</text>'
    for stage in stages:
        leaving = sorted(exits[stage].items(), key=lambda item: -item[1])
        gone = sum(count for _, count in leaving)
        height = max(58, 20 * len(leaving) + 24)
        stay = (remaining - gone) * scale
        body += f'<rect x="{left}" y="{y}" width="{max(stay, 0.5):.1f}" height="{height}" fill="#3c4643"><title>계속 진행 {remaining - gone}건</title></rect>'
        # 바깥쪽 띠가 위로 빠져야 띠끼리 엇갈리지 않습니다.
        edge = left + remaining * scale
        for index, (key, count) in enumerate(leaving):
            width = count * scale
            edge -= width
            end = y + 18 + index * 20
            thick = max(2.0, min(width, 16))
            body += (
                f'<a href="{_link(hours, key=key, node=stage)}"><path d="M{edge:.1f} {y}h{width:.1f}C{edge + width:.1f} {end - thick / 2:.1f} {edge + width + 20:.1f} {end - thick / 2:.1f} {label_x - 6} {end - thick / 2:.1f}'
                f'v{thick:.1f}C{edge + 20:.1f} {end + thick / 2:.1f} {edge:.1f} {end + thick / 2:.1f} {edge:.1f} {y}Z" fill="{_color(key)}" fill-opacity="0.8"><title>{escape(key)} {count}건</title></path>'
                f'<text x="{label_x}" y="{end + 4}">{escape(key)} <tspan font-weight="bold">{count}</tspan></text></a>'
            )
        body += f'<text x="{left + 4}" y="{y + height - 8}" font-weight="bold">{escape(STAGES.get(stage, stage))}</text>'
        y += height
        remaining -= gone
        body += f'<path d="M{left} {y}h{max(remaining * scale, 0.5):.1f}" stroke="var(--card)" stroke-width="2"/>'
    x = float(left)
    marks = []
    for key, count in sorted(ends.items(), key=lambda item: -item[1]):
        width = count * scale
        body += f'<rect x="{x:.1f}" y="{y}" width="{max(width - 1, 1):.1f}" height="34" fill="{_color(key)}"><title>{escape(key)} {count}건</title></rect>'
        marks.append((key, count))
        x += width
    for index, (key, count) in enumerate(marks):
        row = y + 54 + 20 * index
        body += (
            f'<a href="{_link(hours, key=key)}"><rect x="{left}" y="{row - 10}" width="11" height="11" rx="2" fill="{_color(key)}"/>'
            f'<text x="{left + 18}" y="{row}">{escape(key)} <tspan font-weight="bold">{count}</tspan></text></a>'
        )
    body += f'<text x="{label_x}" y="{y + 21}">끝까지 간 질문 <tspan font-weight="bold">{remaining}</tspan></text>'
    note = "<p><small>회색 띠가 계속 진행한 질문이고, 오른쪽으로 빠지는 띠가 그 단계에서 멈춘 질문입니다. 누르면 해당 기록이 열립니다.</small></p>"
    return title + note + _svg(y + 60 + 20 * len(marks), body, "단계별로 멈춘 질문의 흐름")


def changes(runs: list[Run], hours: int) -> str:
    """두 번 이상 물은 질문의 첫 판정과 마지막 판정을 잇습니다."""
    title = "<h4>2. 같은 질문의 판정이 어떻게 바뀌었나</h4>"
    groups: dict[tuple, list] = defaultdict(list)
    for run in runs:
        groups[(run.view.question, run.view.as_of)].append(run.view)
    pairs: Counter = Counter()
    for views in groups.values():
        if len(views) > 1:
            views.sort(key=lambda v: v.start)
            pairs[(stats.outcome(views[0]), stats.outcome(views[-1]))] += 1
    total = sum(pairs.values())
    if not total:
        return title + "<p>두 번 이상 물은 질문이 없습니다.</p>"
    sides = [Counter(), Counter()]
    for (first, last), count in pairs.items():
        sides[0][first] += count
        sides[1][last] += count
    order = sorted(sides[0] | sides[1], key=lambda k: (list(stats.COLORS).index(k.split()[0]) if k.split()[0] in stats.COLORS else 99, k))
    unit, gap = max(5.0, 170 / total), 16
    tops: list[dict[str, float]] = [{}, {}]
    height = 0.0
    for side in (0, 1):
        y = 30.0
        for key in order:
            if sides[side][key]:
                tops[side][key] = y
                y += sides[side][key] * unit + gap
        height = max(height, y)
    x0, x1, body = 122, 288, '<text x="122" y="16" text-anchor="end" font-weight="bold">처음</text><text x="298" y="16" font-weight="bold">마지막</text>'
    used: list[Counter] = [Counter(), Counter()]
    for first in order:
        for last in order:
            if not (count := pairs[(first, last)]):
                continue
            a, b, thick = tops[0][first] + used[0][first] * unit, tops[1][last] + used[1][last] * unit, count * unit
            used[0][first] += count
            used[1][last] += count
            same = first == last
            body += (
                f'<path d="M{x0 + 10} {a:.1f}C{(x0 + x1) / 2 + 5} {a:.1f} {(x0 + x1) / 2 + 5} {b:.1f} {x1} {b:.1f}v{thick:.1f}'
                f'C{(x0 + x1) / 2 + 5} {b + thick:.1f} {(x0 + x1) / 2 + 5} {a + thick:.1f} {x0 + 10} {a + thick:.1f}Z" '
                f'fill="{"#5a6662" if same else _color(last)}" fill-opacity="{0.7 if same else 0.75}"><title>{escape(first)} → {escape(last)} {count}개</title></path>'
            )
    for side, x, text_x, anchor in ((0, x0, x0 - 6, "end"), (1, x1, x1 + 16, "start")):
        for key, top in tops[side].items():
            tall = sides[side][key] * unit
            body += (
                f'<rect x="{x}" y="{top:.1f}" width="10" height="{tall:.1f}" fill="{_color(key)}"/>'
                f'<text x="{text_x}" y="{top + tall / 2 + 4:.1f}" text-anchor="{anchor}">{escape(key)} <tspan font-weight="bold">{sides[side][key]}</tspan></text>'
            )
    moved = sum(count for (a, b), count in pairs.items() if a != b)
    rows = "".join(
        f"<li>{escape(a)} → {escape(b)}: {count}개</li>" for (a, b), count in sorted(pairs.items(), key=lambda item: -item[1]) if a != b
    )
    note = (
        f"<p>반복한 질문 {total}개 중 <b>{moved}개</b>의 처음과 마지막 판정이 다릅니다.<br><small>회색은 그대로, 색 띠는 바뀐 질문입니다. "
        "실행 조건(LLM 켬·끔 등)이 달랐을 수 있어 코드가 바뀐 탓이라고 단정할 수 없습니다.</small></p>"
    )
    return title + note + _svg(height, body, "처음 판정과 마지막 판정의 연결") + (f"<ul>{rows}</ul>" if rows else "")


def heatmap(runs: list[Run], hours: int) -> str:
    """날짜 × 결과. 밝을수록 그날 실행에서 차지하는 몫이 큽니다."""
    days: dict[str, Counter] = {}
    for run in sorted(runs, key=lambda r: r.view.start):
        day = run.started.astimezone(KST).strftime("%m/%d") if run.started else "시각 없음"
        days.setdefault(day, Counter())[stats.outcome(run.view)] += 1
    title = "<h4>3. 날짜별로 몰린 결과</h4>"
    if not days:
        return title + "<p>기록이 없습니다.</p>"
    sums: Counter = sum(days.values(), Counter())
    head = "".join(f"<th>{day}<br><small>{sum(c.values())}건</small></th>" for day, c in days.items())
    body = ""
    for key, _ in sums.most_common():
        cells = ""
        for day, counts in days.items():
            count, total = counts[key], sum(counts.values())
            if not count:
                cells += "<td></td>"
                continue
            step = min(4, int(5 * count / total / 0.5))  # 40% 이상이 가장 밝은 칸
            ink = "#111413" if step == 4 else "#fff"
            cells += f'<td style="background:{BLUES[step]};color:{ink}" title="{day} {escape(key)} {count}/{total}">{count}</td>'
        body += f'<tr><th><a href="{_link(hours, key=key)}">{escape(key)}</a></th>{cells}</tr>'
    scale = "".join(f'<span><i style="background:{c}"></i>{"40% 이상" if i == 4 else f"{10 * i}~{10 * i + 10}%"}</span>' for i, c in enumerate(BLUES))
    note = f"<p><small>칸의 숫자는 건수, 색은 그날 실행에서 차지하는 몫입니다. 실행이 적은 날은 색보다 숫자를 보세요.</small></p><p class=legend>{scale}</p>"
    return title + note + f'<div class="scroll"><table class="heat"><tr><th></th>{head}</tr>{body}</table></div>'


def flow_page(runs: list[Run], hours: int) -> str:
    return f"<p>실행 {len(runs)}건</p>" + funnel(runs, hours) + changes(runs, hours) + heatmap(runs, hours)


def tradeoff(batches: list[Batch]) -> str:
    """버전마다 점 하나: 가로 정상 보류율, 세로 함정 통과율. 왼쪽 아래가 좋습니다."""
    left, top, size_x, size_y = 52, 20, 340, 210
    body = "".join(
        f'<path d="M{left} {top + size_y * (1 - t / 100)}H{left + size_x}" stroke="var(--line)"/><text x="{left - 6}" y="{top + size_y * (1 - t / 100) + 4}" text-anchor="end" fill="var(--sub)">{t}%</text>'
        f'<text x="{left + size_x * t / 100}" y="{top + size_y + 17}" text-anchor="middle" fill="var(--sub)">{t}%</text>'
        for t in (0, 25, 50, 75, 100)
    )
    body += f'<path d="M{left} {top + size_y}H{left + size_x}" stroke="{stats.COLORS["NOT_LISTED"]}" stroke-width="4"><title>함정 통과 0: 지켜야 하는 선</title></path>'
    points = []
    for batch in batches:
        valid = [t for t in batch.trials if not t.failed]
        traps = [t.passed for t in valid if t.expected == "함정"]
        normal = [not t.passed for t in valid if t.expected == "정상"]
        if traps and normal:
            points.append((sum(normal) / len(normal), sum(traps) / len(traps), batch.version, f"정상 보류 {sum(normal)}/{len(normal)}, 함정 통과 {sum(traps)}/{len(traps)}"))
    xy = [(left + size_x * h, top + size_y * (1 - p)) for h, p, _, _ in points]
    if len(xy) > 1:
        body += f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in xy)}" fill="none" stroke="var(--sub)" stroke-width="2" stroke-dasharray="4 4"/>'
    labels = _spread(sorted((y - 10, name) for (_, y), (_, _, name, _) in zip(xy, points, strict=True)), 14)
    order = sorted(range(len(points)), key=lambda i: (xy[i][1] - 10, points[i][2]))
    for spot, index in zip(labels, order, strict=True):
        (x, y), (_, _, name, detail) = xy[index], points[index]
        end = x > left + size_x * 0.7
        body += (
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="#338ced" stroke="var(--card)" stroke-width="2"><title>{escape(name)}: {escape(detail)}</title></circle>'
            f'<text x="{x + (-11 if end else 11):.1f}" y="{spot:.1f}" text-anchor="{"end" if end else "start"}" font-weight="bold">{escape(name)}</text>'
        )
    body += f'<text x="{left}" y="12" fill="var(--sub)">↑ 함정 통과</text><text x="{left + size_x}" y="{top + size_y + 34}" text-anchor="end" fill="var(--sub)">정상 보류 →</text>'
    note = "<p><small>점 하나가 규칙 버전 하나입니다. <b>초록 선 위에 있으면서 왼쪽일수록</b> 좋습니다. 점선은 측정한 순서입니다."
    note += " 버전이 하나뿐이라 아직 비교할 수 없습니다.</small></p>" if len(points) < 2 else "</small></p>"
    return note + _svg(top + size_y + 42, body, "버전별 함정 통과율과 정상 보류율")
