"""Langfuse 기록을 브라우저에서 보는 개인용 읽기 전용 화면 (http://127.0.0.1:8799).

해석은 팀 저장소의 trace_reader를 씁니다. 이미지에는 start.cmd가 복사한 main의 코드(vendor/)가 들어갑니다.
GET 요청만 보냅니다. 초안 문장(노드 출력의 answer)은 화면에 내보내지 않습니다.
"""

import gzip
import json
import os
import re
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

REPO = Path(os.environ.get("REPO") or Path(__file__).resolve().parent / "vendor")
BIND = os.environ.get("BIND", "127.0.0.1")
EXPECTED = Path(os.environ.get("EXPECTED") or Path(__file__).resolve().parent / "expected")
MEASUREMENTS = Path(os.environ.get("MEASUREMENTS") or Path(__file__).resolve().parent / "measurements")
REPORT = Path(os.environ.get("REPORT") or Path(__file__).resolve().parent / "reports" / "llm.json")
PANEL = Path(__file__).resolve().parent / "llm.html"
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import compare  # noqa: E402
import flow  # noqa: E402
import httpx  # noqa: E402
import judge  # noqa: E402
import model  # noqa: E402
import stats  # noqa: E402
from sources import MAX_PAGES, Langfuse, RateLimited, read_batches, read_expected, read_report, retry_after  # noqa: E402, F401

from integration import trace_reader as reader  # noqa: E402
from integration.tracing import default_sink  # noqa: E402

PORT = 8799
# Tailscale serve의 /langfuse 경로로 들어오는 요청은 Host가 이 이름입니다(tailnet 안에서만 열림).
HOSTS = (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
RANGES = ((1, "1시간"), (24, "24시간"), (168, "7일"), (720, "30일"))
STATUSES = ("BLOCKED", "NOT_LISTED", "ANSWERED", "HOLD", "REFUSED", "SPLIT", "ERROR")
BOX_W, BOX_H, GAP_X, GAP_Y = 250, 62, 14, 26
STYLE = """/* 화면은 흑백이고 색은 판정에만 씁니다. */
:root{color-scheme:dark;--bg:#111413;--card:#181c1b;--raise:#222826;--ink:#eef0ea;--sub:#a4aca7;--line:#2e3634;--good:#5fd473;--warn:#fbc85a;--bad:#ff8f8f;--good-bg:#17301b;--warn-bg:#33290f;--bad-bg:#3d1d1d}
*{box-sizing:border-box}
body{font:15px/1.6 Pretendard,"Noto Sans KR","Apple SD Gothic Neo","Malgun Gothic",sans-serif;margin:0 auto;max-width:1320px;padding:20px 24px 72px;background:var(--bg);color:var(--ink);word-break:keep-all;overflow-wrap:anywhere}
::selection{background:var(--ink);color:var(--bg)}:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
svg{fill:var(--ink)}td svg{vertical-align:middle}button,select,input{font:inherit;color:inherit}
.top{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 18px;padding-bottom:14px;border-bottom:1px solid var(--line)}
.top h1{font-size:22px;font-weight:700;margin:0}.brand{font-weight:900;font-size:22px;text-decoration:none;margin:0;padding-right:18px;border-right:3px solid var(--ink);line-height:1.1}
a{color:var(--ink);margin-right:10px;text-decoration-color:#6d7671;text-underline-offset:3px}a:hover{text-decoration-color:var(--ink)}a.on{font-weight:bold}small{color:var(--sub);font-size:13px}
h4{font-size:18px;font-weight:700;margin:36px 0 8px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}th{font-weight:600}
p.warn{background:var(--warn-bg);border-left:3px solid var(--warn);border-radius:0 6px 6px 0;padding:8px 12px}
.box{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin:8px 0}
.bar{display:flex;gap:2px;height:16px}.bar span{min-width:3px;border-radius:2px}
.track{background:var(--raise);height:16px;border-radius:2px}.track span{display:block;height:16px;border-radius:2px}
.legend span{margin-right:14px;white-space:nowrap}.legend i{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:5px}
.fit th{width:32%}
.wide{width:100%;max-width:720px;background:var(--card);border:1px solid var(--line);border-radius:8px}.heat{width:auto}.heat th{white-space:nowrap}.heat td{text-align:center;min-width:38px;border:2px solid var(--bg)}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}.pair>div{border-left:3px solid var(--line);padding-left:12px;overflow-wrap:anywhere}
nav{margin:14px 0;display:flex;flex-wrap:wrap;gap:6px}nav a{margin:0;text-decoration:none;color:var(--sub);border:1px solid var(--line);border-radius:6px;padding:5px 12px}nav a:hover{color:var(--ink);border-color:var(--sub)}
nav a.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.tabs{gap:0 22px;margin:0 0 18px;border-bottom:1px solid var(--line)}.tabs a{border:0;border-radius:0;padding:12px 0 10px;border-bottom:3px solid transparent;margin-bottom:-1px}.tabs a.on{background:none;color:var(--ink);border-color:var(--ink)}
.day{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:10px 0}.day summary{padding:12px 16px;cursor:pointer}.day[open] summary{border-bottom:1px solid var(--line)}
.q{padding:10px 16px;border-bottom:1px solid var(--line)}.q:last-child{border-bottom:0}.q>a{text-decoration:none}.q>a:hover{text-decoration:underline}.q .run{margin:0 1px 0 0;text-decoration:none;font-size:16px}
.dot{font-size:18px;margin-right:4px}details{margin:14px 0}summary{cursor:pointer}
.scroll{overflow-x:auto}.chart{width:auto}.chart td,.chart th{white-space:nowrap}
@media(max-width:600px){body{padding:14px 14px 48px}.brand{border:0;width:100%;font-size:17px}.tabs{flex-wrap:nowrap;overflow-x:auto}.tabs a{white-space:nowrap;margin-bottom:0}}"""


def _moment(iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        return None


def columns(nodes: list) -> list[list]:
    """서로 모두 시간이 겹치는 노드끼리 한 단으로 묶습니다. 같은 단의 노드 사이에는 선후가 없습니다."""
    ordered = sorted(nodes, key=lambda n: (_moment(n.start) or datetime.min.replace(tzinfo=UTC), _moment(n.end) or datetime.min.replace(tzinfo=UTC)))
    groups: list[list] = []
    first_end: datetime | None = None
    for node in ordered:
        start, stop = _moment(node.start), _moment(node.end)
        if groups and start and first_end and start < first_end:
            groups[-1].append(node)
            first_end = min(first_end, stop or first_end)
        else:
            groups.append([node])
            first_end = stop
    return groups


def _duration(node) -> str:
    start, stop = _moment(node.start), _moment(node.end)
    if not start or not stop:
        return "시간 없음"
    ms = (stop - start).total_seconds() * 1000
    return f"{ms / 1000:.2f}초" if ms >= 1000 else f"{ms:.0f}ms"


def _summary(node) -> str:
    """판정·사유 코드·건수만 냅니다. 주장 문장과 오류 메시지 원문은 내지 않습니다."""
    if node.error:
        kind = str(node.error)
        return f"오류 {kind}" if re.fullmatch(r"[A-Za-z_]\w{0,60}", kind) else "오류"
    decision = node.output.get("decision")
    if isinstance(decision, dict):
        return f"결정 {decision.get('point')}: {decision.get('action')}"
    output = dict(node.output)
    unsupported = output.pop("unsupported_claims", None)
    text = reader._describe(output)
    text = "" if text == "-" else text
    if unsupported:
        text = ", ".join(x for x in (text, f"근거 없는 주장 {len(unsupported)}개") if x)
    return text


def _clip(text: str, width: int = 34) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def graph(nodes: list) -> str:
    """기록된 관찰만 그립니다. 방문 1회가 상자 1개이고, 화살표는 단 사이의 시간 순서입니다."""
    if not nodes:
        return "<p>노드 기록이 없습니다.</p>"
    groups = columns(nodes)
    width = max(len(g) for g in groups) * (BOX_W + GAP_X)
    height = len(groups) * (BOX_H + GAP_Y)
    seen: dict[str, int] = {}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" font-size="12">']
    for row, group in enumerate(groups):
        y = row * (BOX_H + GAP_Y)
        if row:
            x = width / 2
            parts.append(f'<path d="M{x} {y - GAP_Y + 3}V{y - 7}" stroke="#888"/><path d="M{x - 4} {y - 9}h8l-4 7z" fill="#888"/>')
        left = (width - len(group) * (BOX_W + GAP_X) + GAP_X) / 2
        for col, node in enumerate(group):
            x = left + col * (BOX_W + GAP_X)
            seen[node.name] = seen.get(node.name, 0) + 1
            name = f"{node.name} ({seen[node.name]}회차)" if seen[node.name] > 1 else node.name
            status = node.output.get("status")
            stroke = stats.COLORS["ERROR"] if node.error else stats.COLORS.get(status, "#777")
            summary = _summary(node)
            parts.append(
                f'<g><title>{escape(name)}&#10;{escape(summary)}</title>'
                f'<rect x="{x}" y="{y}" width="{BOX_W}" height="{BOX_H}" rx="8" fill="var(--card)" stroke="{stroke}" stroke-width="2"/>'
                f'<text x="{x + 10}" y="{y + 20}" font-weight="bold">{escape(_clip(name, 30))}</text>'
                f'<text x="{x + BOX_W - 10}" y="{y + 20}" text-anchor="end" fill="var(--sub)">{_duration(node)}</text>'
                f'<text x="{x + 10}" y="{y + 44}" fill="var(--sub)">{escape(_clip(summary))}</text></g>'
            )
    return "".join(parts) + "</svg>"


def split_parts(rows: list[dict]) -> list[dict]:
    """분할 질문의 하위 결과입니다. 루트 출력에만 있고 하위 노드 기록은 없습니다."""
    for row in rows:
        if not row.get("parentObservationId"):
            parts = reader._loads(row.get("output")).get("parts")
            return parts if isinstance(parts, list) else []
    return []


def unique(rows: list[dict]) -> list[dict]:
    """쪽을 합칠 때 같은 관찰이 두 번 오면 한 번만 남깁니다."""
    seen: set = set()
    kept = []
    for row in rows:
        key = row.get("id") or (row.get("traceId"), row.get("name"), row.get("startTime"), row.get("parentObservationId"))
        if key not in seen:
            seen.add(key)
            kept.append(row)
    return kept


_PART = re.compile(r"part(\d+)/(.+)")


def _extra(row: dict) -> bool:
    name = str(row.get("name") or "")
    return bool(row.get("parentObservationId")) and (name.startswith("llm:") or bool(_PART.fullmatch(name)))


def views(rows: list[dict]) -> list:
    """질문 단위 요약입니다. 하위 질문 노드와 LLM 호출은 최상위 판정에 섞지 않습니다."""
    return reader.parse_traces([r for r in rows if not _extra(r)])


def part_nodes(rows: list[dict]) -> dict[int, list]:
    parts: dict[int, list] = {}
    for row in rows:
        if row.get("parentObservationId") and (match := _PART.fullmatch(str(row.get("name") or ""))):
            parts.setdefault(int(match[1]), []).append(reader._node({**row, "name": match[2]}))
    return parts


def llm_calls(rows: list[dict]) -> str:
    calls = sorted((r for r in rows if _extra(r) and str(r.get("name")).startswith("llm:")), key=lambda r: str(r.get("startTime")))
    if not calls:
        return ""
    body, total_in, total_out = "", 0, 0
    for row in calls:
        output = reader._loads(row.get("output"))
        usage = output.get("usage") if isinstance(output.get("usage"), dict) else {}
        used_in, used_out = (v if isinstance(v := usage.get(k), int) else 0 for k in ("input", "output"))
        total_in, total_out = total_in + used_in, total_out + used_out
        body += (
            f"<tr><td>{escape(str(row.get('name'))[4:])}</td><td>{escape(str(output.get('model') or '-'))}</td>"
            f"<td>{_duration(reader._node(row))}</td><td>입력 {used_in} · 출력 {used_out}</td></tr>"
        )
    return f"<h4>LLM 호출 {len(calls)}번 · 토큰 입력 {total_in} · 출력 {total_out}</h4><div class=\"scroll\"><table>{body}</table></div>"


def environment(rows: list[dict], trace_id: str) -> str:
    return next((str(r["environment"]) for r in rows if str(r.get("traceId")) == trace_id and r.get("environment")), "")


FILTER_SLOT = "<!--filters-->"
KST = timezone(timedelta(hours=9))
WEEKDAYS = "월화수목금토일"
ERAS = (("", "모두"), ("new", "기준일 이후"), ("old", "이전 자료"))
VIEWS = (("", "질문 목록"), ("compare", "대답 비교"), ("flow", "흐름"), ("stats", "그래프"), ("judge", "판단 주체"), ("llm", "LLM 판단"), ("measure", "측정 비교"))


def day_of(run: model.Run) -> str:
    return run.started.astimezone(KST).strftime("%Y-%m-%d") if run.started else ""


def day_name(day: str) -> str:
    """12/24(목) 모양이고, 오늘과 어제는 앞에 적습니다."""
    if not day:
        return "시각 없음"
    date = datetime.strptime(day, "%Y-%m-%d").date()
    near = {0: "오늘 ", 1: "어제 "}.get((datetime.now(KST).date() - date).days, "")
    return f"{near}{date:%m/%d}({WEEKDAYS[date.weekday()]})"


def select(rows: list[dict], purpose: str, era: str, day: str) -> tuple[list[dict], Counter]:
    """(고른 용도·자료·날짜의 행, 날짜별 실행 건수). 건수는 날짜를 고르기 전의 것입니다."""
    runs = [r for r in model.runs(rows, views(rows)) if not purpose or r.purpose == purpose]
    if era:
        runs = [r for r in runs if model.is_new(r) == (era == "new")]
    days = Counter(day_of(r) for r in runs)
    keep = {r.view.trace_id for r in runs if not day or day_of(r) == day}
    return [r for r in rows if str(r.get("traceId")) in keep], days


def with_filters(page: str, chosen: dict[str, str], hours: int, view: str, days: Counter | None = None) -> str:
    """페이지 안의 링크가 고른 조건을 유지하게 하고, 탭과 날짜 단추를 넣습니다."""
    chosen = {k: v for k, v in chosen.items() if v}
    if chosen:
        page = page.replace('href="?', f'href="?{escape(urlencode(chosen))}&amp;')

    def link(text: str, on: bool, **query) -> str:
        return f'<a{' class="on"' if on else ""} href="?{escape(urlencode({k: v for k, v in query.items() if v}))}">{text}</a>'

    tabs = "".join(link(text, view == name, hours=hours, view=name, **chosen) for name, text in VIEWS)
    head = f'<nav class="tabs">{tabs}</nav>'
    if days is None:
        return page.replace(FILTER_SLOT, head)
    base = {"hours": hours, "view": view}
    day = chosen.get("day", "")
    chips = link(f"전체 {sum(days.values())}", not day, **{**base, **chosen, "day": ""}) + "".join(
        link(f"{day_name(d)} {days[d]}", d == day, **{**base, **chosen, "day": d}) for d in sorted(days, reverse=True) if d
    )
    purposes = "".join(
        link(text, chosen.get("purpose", "") == value, **{**base, **chosen, "purpose": value})
        for value, text in (("", "전체"), *model.PURPOSE_NAMES.items())
    )
    eras = "".join(link(text, chosen.get("era", "") == value, **{**base, **chosen, "era": value}) for value, text in ERAS)
    more = f'<details{" open" if chosen.get("purpose") or chosen.get("era") else ""}><summary>더 거르기</summary><p>용도: {purposes}<br>자료: {eras}</p></details>'
    return page.replace(FILTER_SLOT, f'{head}<nav class="chips">{chips}</nav>{more}')


def label(view) -> str:
    rail = f"레일 {view.rail}" if view.rail else ""
    return " ".join(x for x in (view.status or "-", "+".join(view.hold_reasons), rail) if x)


def _badge(view) -> str:
    return f'<span style="color:{stats.COLORS.get(view.status, "#777")}">●</span> <b>{escape(label(view))}</b>'


def _document(title: str, body: str) -> str:
    return (
        f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Langfuse 기록</title><style>{STYLE}</style>"
        f'<header class="top"><a class="brand" href="https://{HOSTS[2]}/" title="메인으로">선 넘기 전</a><h1>{title}</h1></header>{FILTER_SLOT}{body}'
        # 좁은 화면에서는 탭이 옆으로 밀리므로, 고른 탭이 보이게 합니다.
        '<script>document.querySelector(".tabs .on")?.scrollIntoView({inline:"center",block:"nearest"})</script>'
    )


def _truncated(cut: bool) -> str:
    return '<p class="warn">기록이 많아 일부만 읽었습니다. 기간을 줄여 주세요. 목록과 상세가 빠져 있을 수 있습니다.</p>' if cut else ""


def stats_page(rows: list[dict], cut: bool, hours: int) -> str:
    rows = unique(rows)
    found = views(rows)
    body = _truncated(cut) + stats.page(found, hours) + judge.trend(model.runs(rows, found))
    return _document("Langfuse 기록 · 그래프", body)


def flow_page(rows: list[dict], cut: bool, hours: int) -> str:
    rows = unique(rows)
    body = _truncated(cut) + flow.flow_page(model.runs(rows, views(rows)), hours)
    return _document("Langfuse 기록 · 흐름", body)


def judge_page(rows: list[dict], cut: bool, hours: int) -> str:
    rows = unique(rows)
    body = _truncated(cut) + judge.judge_page(model.runs(rows, views(rows)))
    return _document("Langfuse 기록 · 판단 주체", body)


def llm_page(report: str | None) -> str:
    """개발용 문항을 돌려 남긴 LLM 응답 화면입니다. 자료는 팀 저장소의 my-notes/langfuse/report.py가 만듭니다."""
    title = "Langfuse 기록 · LLM 판단"
    if report is None:
        return _document(title, '<p class="warn">자료 파일을 읽지 못했습니다. my-notes/langfuse/report.py를 한 번 돌리면 생깁니다.</p>')
    # </script>가 자료에 있어도 페이지가 끊기지 않게 합니다.
    return _document(title, PANEL.read_text(encoding="utf-8").replace("__DATA__", report.replace("<", "\\u003c")))


def pulse(source: Langfuse, hours: int = 720) -> dict:
    """메인 화면이 그리는 목록입니다. 기준일 이후 기록에서 질문마다 가장 최근 1건만 내고, 그 전 기록은 건수(old)만 냅니다."""
    rows, cut = source.rows(hours)
    rows = unique(rows)
    runs = model.runs(rows, views(rows))
    latest = {}
    for view in sorted((r.view for r in runs if model.is_new(r)), key=lambda v: v.start):
        question = (view.question or "").strip()
        latest.pop(question, None)  # 다시 물은 질문은 마지막에 물은 자리로 옮깁니다
        latest[question] = view
    return {
        "cut": cut,
        "old": sum(not model.is_new(r) for r in runs),
        "runs": [{"id": v.trace_id, "status": v.status, "question": q or "(질문 없음)"} for q, v in latest.items()],
    }


def _question_row(found: list[model.Run], hours: int, status: str) -> str:
    """같은 날 같은 질문은 한 줄입니다. 점 하나가 실행 1회이고 왼쪽이 먼저입니다."""
    latest = found[0]

    def href(run: model.Run) -> str:
        return f'?{urlencode({"hours": hours, "status": status, "id": run.view.trace_id})}'

    dots = "".join(
        f'<a class="run" href="{href(r)}" title="{escape(reader._local_time(r.view.start))} {escape(label(r.view))}" '
        f'style="color:{stats.COLORS.get(r.view.status, stats.OTHER)}">●</a>'
        for r in reversed(found)
    )
    changed = " · <b>판정이 갈림</b>" if len({stats.outcome(r.view) for r in found}) > 1 else ""
    note = "" if latest.purpose == model.Purpose.UNKNOWN else f" · {model.PURPOSE_NAMES[latest.purpose]}"
    when = latest.started.astimezone(KST).strftime("%H:%M") if latest.started else "-"
    return (
        f'<div class="q"><a href="{href(latest)}">{escape(latest.view.question or "(질문 없음)")}</a>'
        f'<div>{dots} <b>{escape(label(latest.view))}</b> <small>{when}{f" · {len(found)}회" if len(found) > 1 else ""}{note}{changed}</small></div></div>'
    )


def list_page(rows: list[dict], cut: bool, hours: int, status: str, key: str = "", origin: str = "") -> str:
    """날짜마다 한 묶음입니다. 가장 최근 날짜만 펼쳐 둡니다."""
    runs = model.runs(rows, views(rows))
    if key:  # 그래프에서 누른 항목만
        runs = [r for r in runs if stats.outcome(r.view) == key and (not origin or stats.origin(r.view) == origin)]
    counts = Counter(r.view.status for r in runs)
    runs = [r for r in runs if not status or r.view.status == status]

    def link(text: str, value: str) -> str:
        return f'<a{' class="on"' if value == status else ""} href="?{urlencode({"hours": hours, "status": value})}">{text}</a>'

    chosen = f"<p>그래프에서 고른 항목: <b>{escape(key)} {escape(origin)}</b></p>" if key else ""
    filters = link(f"모든 판정 {sum(counts.values())}", "") + "".join(link(f"{v} {counts[v]}", v) for v in STATUSES if counts[v] or v == status)
    days: dict[str, dict[str, list[model.Run]]] = {}
    for run in sorted(runs, key=lambda r: r.view.start, reverse=True):
        days.setdefault(day_of(run), {}).setdefault(run.view.question or "", []).append(run)
    body = ""
    for index, (day, questions) in enumerate(days.items()):
        total = Counter(r.view.status for found in questions.values() for r in found)
        mix = " · ".join(f"{escape(str(k or '-'))} {n}" for k, n in total.most_common())
        body += (
            f'<details class="day"{" open" if not index else ""}><summary><b>{day_name(day)}</b> 실행 {sum(total.values())}건 · 질문 {len(questions)}개'
            f"<br><small>{mix}</small></summary>" + "".join(_question_row(found, hours, status) for found in questions.values()) + "</details>"
        )
    return _document(
        f"Langfuse 기록 · {len(runs)}건",
        f'{chosen}<nav class="chips">{filters}</nav>{_truncated(cut)}' + (body or "<p>조건에 맞는 기록이 없습니다.</p>")
        + "<p><small>점 하나가 실행 1회입니다. 누르면 그 실행의 상세가 열립니다. 새 기록은 최대 1분 늦게 보입니다(새로고침).</small></p>",
    )


def detail_page(rows: list[dict], cut: bool, hours: int, trace_id: str, status: str = "") -> str:
    back = f'<p><a href="?{urlencode({"hours": hours, "status": status})}">← 목록</a></p>'
    rows = unique([r for r in rows if str(r.get("traceId")) == trace_id])
    found = views(rows)
    if not found:
        return _document("Langfuse 기록", back + _truncated(cut) + "<p>이 기간에서 찾지 못했습니다.</p>")
    view = found[0]
    subgraphs = part_nodes(rows)
    body = [back, _truncated(cut), f'<p class="box">{escape(view.question or "(질문 없음)")}<br>{_badge(view)}']
    body.append(f" <small>{escape(reader._local_time(view.start))} · {escape(environment(rows, trace_id))} · {escape(view.trace_id)}</small>")
    if view.text:
        body.append(f"<br>기록된 답변(앱 화면에서는 ING- 번호가 이름으로 보입니다): {escape(view.text)}")
    body.append("</p>")
    body.append(f'<h4>실행 그래프</h4><p><small>위에서 아래가 시간 순서이고, 나란한 상자는 시간이 겹친 노드입니다.</small></p><div class="scroll">{graph(view.nodes)}</div>')
    missing = len(view.trajectory) - len(view.nodes) - sum(len(n) for n in subgraphs.values())
    if missing > 0:
        body.append(f'<p class="warn">노드 기록 {missing}개가 빠졌습니다. 기록된 순서: {escape(" > ".join(view.trajectory))}</p>')
    if parts := split_parts(rows):
        items = ""
        for number, part in enumerate(parts, start=1):
            inner = subgraphs.get(number)
            drawing = f'<div class="scroll">{graph(inner)}</div>' if inner else "<p><small>이 하위 질문의 노드 기록이 없습니다.</small></p>"
            items += (
                f"<li><b>{escape(str(part.get('status') or '-'))}</b> {escape(str(part.get('question') or ''))}"
                f"<br>{escape(str(part.get('text') or ''))}{drawing}</li>"
            )
        body.append(f"<h4>나눈 질문의 결과</h4><ol>{items}</ol>")
    body.append(llm_calls(rows))
    return _document("Langfuse 기록 · 상세", "".join(body))


def render(source: Langfuse, query: str) -> str:
    values = {k: v[0] for k, v in parse_qs(query).items()}
    hours = values.get("hours", "")
    hours = int(hours) if hours.isdigit() and int(hours) in dict(RANGES) else 720
    status = values.get("status", "")
    status = status if status in STATUSES else ""
    trace_id = values.get("id", "")
    purpose = values.get("purpose", "")
    purpose = purpose if purpose in list(model.Purpose) else ""
    era = values.get("era", "")
    era = era if era in dict(ERAS) else ""
    view = values.get("view", "")
    view = view if view in {name for name, _ in VIEWS} else ""
    day = values.get("day", "")
    day = day if re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])-([0-2]\d|3[01])", day) and _moment(day) else ""
    chosen = {"purpose": purpose, "era": era, "day": day}

    if view == "measure":  # Langfuse를 부르지 않습니다
        page = _document("Langfuse 기록 · 측정 비교", judge.measure_page(*read_batches(MEASUREMENTS)))
        return with_filters(page, chosen, hours, view)
    if view == "llm":  # Langfuse를 부르지 않습니다
        return with_filters(llm_page(read_report(REPORT)), chosen, hours, view)
    try:
        if trace_id:
            return with_filters(detail_page(*source.rows(hours, trace_id), hours, trace_id, status), chosen, hours, "")
        rows, cut = source.rows(hours)
        rows, days = select(unique(rows), purpose, era, day)
        if view == "compare":
            show = values.get("show", "")
            show = show if show in dict(compare.SHOWS) else ""
            body = _truncated(cut) + compare.compare_page(model.runs(rows, views(rows)), *read_expected(EXPECTED), hours, show)
            page = _document("Langfuse 기록 · 대답 비교", body)
        elif view:
            page = {"flow": flow_page, "stats": stats_page, "judge": judge_page}[view](rows, cut, hours)
        else:
            page = list_page(rows, cut, hours, status, values.get("key", ""), values.get("node", ""))
        return with_filters(page, chosen, hours, view, days)
    except RateLimited as exc:
        message = f"Langfuse 호출 제한에 걸렸습니다. {exc.seconds}초 뒤에 새로고침해 주세요."
    except httpx.HTTPError as exc:
        # 예외 메시지는 요청 내용을 담을 수 있어 종류 이름만 보입니다.
        message = f"가져오지 못했습니다 ({type(exc).__name__})."
    return _document("Langfuse 기록 · 오류", f'<p class="warn">{message}</p>')


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        url = urlsplit(self.path)
        # 다른 도메인 이름으로 들어온 요청은 거절합니다(DNS 리바인딩 방지).
        if self.headers.get("Host") not in HOSTS or url.path.rstrip("/") != "":
            self.send_error(404)
            return
        status, kind = 200, "text/html"
        if parse_qs(url.query).get("view") == ["pulse"]:
            kind = "application/json"
            try:
                text = json.dumps(pulse(self.server.source), ensure_ascii=False)
            except (RateLimited, httpx.HTTPError) as exc:
                status, text = 503, json.dumps({"error": type(exc).__name__})
        else:
            text = render(self.server.source, url.query)
        data = text.encode("utf-8")
        self.send_response(status)
        if "gzip" in self.headers.get("Accept-Encoding", ""):
            data = gzip.compress(data, 5)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


def main() -> None:
    sink = default_sink(REPO / ".env")
    if sink is None:
        raise SystemExit("LANGFUSE 키 3개가 필요합니다.")
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    server.source = Langfuse(sink.client)
    server.serve_forever()


if __name__ == "__main__":
    main()
