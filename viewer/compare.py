"""질문 · 실제 대답 · 예상 대답을 나란히 보입니다. HTML 문자열만 돌려줍니다(입출력 없음)."""

from collections import Counter
from html import escape
from urllib.parse import urlencode

import stats
from model import Expected, Run

SHOWS = (("", "전체"), ("diff", "다름"), ("same", "같음"), ("none", "예상 대답 없음"))


def expected_for(run: Run, answers: dict[str, list[Expected]]) -> Expected | None:
    """같은 질문의 예상 대답입니다. 기준일이 같은 것을 먼저 고릅니다."""
    found = answers.get((run.view.question or "").strip(), [])
    return next((e for e in found if e.asof and e.asof == run.view.as_of), found[0] if found else None)


def verdict(run: Run, expected: Expected | None) -> str:
    if expected is None:
        return "none"
    return "same" if run.view.status == expected.status else "diff"


def _side(title: str, status: str, text: str, note: str = "") -> str:
    dot = f'<span style="color:{stats.COLORS.get(status.split()[0], stats.OTHER)}">●</span>'
    return f'<div><small>{title}</small><br>{dot} <b>{escape(status)}</b><br>{escape(text)}{f"<br><small>{escape(note)}</small>" if note else ""}</div>'


def _card(found: list[Run], expected: Expected | None, hours: int) -> str:
    latest = found[0]
    state = verdict(latest, expected)
    badge = {"same": "✓ 같음", "diff": "✕ 다름", "none": "– 예상 대답 없음"}[state]
    kinds = Counter(stats.outcome(r.view) for r in found)
    history = f"{len(found)}회 물음" + (f" · 판정이 갈림({', '.join(kinds)})" if len(kinds) > 1 else "")
    actual = _side("실제 대답 (가장 최근)", stats.outcome(latest.view), latest.view.text or "(대답 기록 없음)", f"기준일 {latest.view.as_of or '기록 없음'} · {history}")
    if expected is None:
        wanted = '<div><small>예상 대답</small><br>아직 없습니다.</div>'
    else:
        checked = "사람이 확인함" if expected.reviewed else "초안 · 확인 전"
        note = " · ".join(x for x in (f"{expected.source}({checked})", expected.kind, f"기준일 {expected.asof}" if expected.asof else "", expected.why) if x)
        wanted = _side("예상 대답", expected.status, expected.answer, note)
    link = escape("?" + urlencode({"hours": hours, "id": latest.view.trace_id}))
    return (
        f'<div class="box qa"><p><b>{badge}</b> · <a href="{link}">{escape(latest.view.question or "(질문 없음)")}</a></p>'
        f'<div class="pair">{actual}{wanted}</div></div>'
    )


def compare_page(runs: list[Run], answers: dict[str, list[Expected]], broken: list[str], hours: int, show: str) -> str:
    groups: dict[str, list[Run]] = {}
    for run in sorted(runs, key=lambda r: r.view.start, reverse=True):
        groups.setdefault((run.view.question or "").strip(), []).append(run)
    rows = [(found, expected_for(found[0], answers)) for found in groups.values()]
    counts = Counter(verdict(found[0], expected) for found, expected in rows)
    drafts = sum(e is not None and not e.reviewed for _, e in rows)
    links = "".join(
        f'<a{" class=\"on\"" if show == key else ""} href="{escape("?" + urlencode({"view": "compare", "hours": hours, **({"show": key} if key else {})}))}">'
        f"{text} {counts[key] if key else len(rows)}</a>"
        for key, text in SHOWS
    )
    order = {"diff": 0, "same": 1, "none": 2}
    chosen = [row for row in rows if not show or verdict(row[0][0], row[1]) == show]
    chosen.sort(key=lambda row: order[verdict(row[0][0], row[1])])
    warning = f'<p class="warn">읽지 못한 예상 대답 파일: {escape(", ".join(broken))}</p>' if broken else ""
    if drafts:
        warning += f'<p class="warn">예상 대답 {drafts}개는 사람이 확인하기 전의 초안입니다. "다름"이 시스템의 오답이라는 뜻은 아닙니다.</p>'
    return (
        f"{warning}<p>{links}</p><p><small>질문마다 카드 하나입니다. 같음·다름은 판정(BLOCKED 등)만 비교하고 문장은 비교하지 않습니다.</small></p>"
        + ("".join(_card(found, expected, hours) for found, expected in chosen) or "<p>조건에 맞는 질문이 없습니다.</p>")
    )
