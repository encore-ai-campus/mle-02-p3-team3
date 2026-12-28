"""코드 판단과 LLM 판단을 비교하는 그래프. 타입을 받아 HTML 문자열을 돌려줍니다(입출력 없음)."""

from collections import Counter
from datetime import timedelta, timezone
from html import escape
from statistics import median

import flow
import stats
from model import JUDGE_NAMES, POINT_NAMES, Batch, JudgedBy, Run

KST = timezone(timedelta(hours=9))
SMALL_SAMPLE = 20  # 이보다 적으면 비율을 적지 않습니다
JUDGE_COLORS = {
    JudgedBy.CODE: "#338ced", JudgedBy.LLM: "#e76624", JudgedBy.LLM_BLOCKED: "#00a888",
    JudgedBy.LLM_FAILED: "#d28e05", JudgedBy.UNKNOWN: "#8a918d",
}


def _day(run: Run) -> str:
    return run.started.astimezone(KST).strftime("%m/%d") if run.started else "시각 없음"


def share(count: int, total: int) -> str:
    """표본이 적으면 건수만 적습니다."""
    return f"{count}/{total}" + (f" ({100 * count / total:.0f}%)" if total >= SMALL_SAMPLE else "")


def stacked(counts: Counter, order: list, colors: dict, names: dict, top: int) -> str:
    """한 줄 누적 막대. 조각에 마우스를 올리면 이름과 건수가 나옵니다."""
    parts = "".join(
        f'<span title="{escape(names.get(k, k))} {counts[k]}건" style="flex:{counts[k]} 0 0;background:{colors.get(k, stats.OTHER)}"></span>'
        for k in order if counts[k]
    )
    return f'<div class="bar" style="width:{max(2, 100 * sum(counts.values()) / max(top, 1)):.1f}%">{parts}</div>'


def legend(keys: list, colors: dict, names: dict) -> str:
    items = "".join(f'<span><i style="background:{colors.get(k, stats.OTHER)}"></i>{escape(names.get(k, k))}</span>' for k in keys)
    return f'<p class="legend">{items}</p>'


def _detail(counts: Counter, order: list, names: dict) -> str:
    return " · ".join(f"{escape(names.get(k, k))} {counts[k]}" for k in order if counts[k])


def _rows(groups: dict[str, Counter], order: list, colors: dict, names: dict) -> str:
    top = max((sum(c.values()) for c in groups.values()), default=1)
    body = "".join(
        f"<tr><th>{escape(name)}</th><td><small>{sum(c.values())}건 · {_detail(c, order, names)}</small>{stacked(c, order, colors, names, top)}</td></tr>"
        for name, c in groups.items()
    )
    return f'<div class="scroll"><table class="fit">{body}</table></div>'


# --- 판단 주체 탭 -------------------------------------------------------------------------------------------------


def judge_page(runs: list[Run]) -> str:
    order = list(JudgedBy)
    by_point: dict[str, Counter] = {}
    by_day: dict[str, Counter] = {}
    ends: dict[tuple, Counter] = {}
    for run in sorted(runs, key=lambda r: r.view.start):
        for j in run.judgements:
            point = POINT_NAMES.get(j.point, j.point)
            by_point.setdefault(point, Counter())[j.by] += 1
            by_day.setdefault(f"{_day(run)} {point}", Counter())[j.by] += 1
            ends.setdefault((point, JUDGE_NAMES[j.by], j.action), Counter())[stats.outcome(run.view)] += 1
    if not by_point:
        return "<p>이 조건에는 판단 기록이 없습니다.</p>"
    used = [k for k in order if any(c[k] for c in by_point.values())]
    key = legend(used, JUDGE_COLORS, JUDGE_NAMES)
    outcome_keys = sorted({k for c in ends.values() for k in c})
    head = "".join(f"<th>{escape(k)}</th>" for k in outcome_keys)
    body = "".join(
        f"<tr><th>{escape(point)}</th><td>{escape(by)}</td><td>{escape(action)}</td>"
        + "".join(f"<td>{c[k] or ''}</td>" for k in outcome_keys) + "</tr>"
        for (point, by, action), c in sorted(ends.items())
    )
    missing = "" if POINT_NAMES["gate1"] in by_point else (
        '<p class="warn">Gate 1 뒤 이름 확정 기록이 이 조건에 없습니다. 이 단계의 코드·LLM 비교는 <a href="?view=measure">측정 비교</a>에서 봅니다.</p>'
    )
    return (
        f"<p>실행 {len(runs)}건</p>{missing}"
        "<h4>1. 판단 지점별로 누가 정했나</h4><p><small>입력 레일은 거절한 것만 셉니다. 나눈 하위 질문 안의 판단은 빠져 있습니다. "
        "회색은 LLM을 끈 실행과 LLM 실패가 섞여 있어 정규식 비율로 읽으면 안 됩니다.</small></p>"
        + key + _rows(by_point, order, JUDGE_COLORS, JUDGE_NAMES)
        + "<h4>2. 날짜별 변화</h4>" + key + _rows(by_day, order, JUDGE_COLORS, JUDGE_NAMES)
        + "<h4>3. 그 판단을 거친 실행은 어떻게 끝났나</h4><p><small>실행 1건이 판단 지점마다 한 번씩 세어집니다.</small></p>"
        f'<div class="scroll"><table><tr><th>지점</th><th>누가</th><th>무엇을</th>{head}</tr>{body}</table></div>'
    )


# --- 실행 그래프 탭에 더하는 그래프 --------------------------------------------------------------------------------


def trend(runs: list[Run]) -> str:
    """날짜별 판정 구성, R1 보류, LLM 호출입니다."""
    days: dict[str, Counter] = {}
    r1: Counter = Counter()
    calls: dict[str, list] = {}
    for run in sorted(runs, key=lambda r: r.view.start):
        days.setdefault(_day(run), Counter())[run.view.status or stats.UNKNOWN] += 1
        r1[_day(run)] += run.view.status == "HOLD" and "R1" in run.view.hold_reasons
        for call in run.llm_calls:
            calls.setdefault(call.name, []).append(call)
    order = [*stats.COLORS, stats.UNKNOWN]
    used = [k for k in order if any(c[k] for c in days.values())]
    totals = {day: sum(c.values()) for day, c in days.items()}
    top = max(totals.values(), default=1)
    r1_rows = "".join(
        f'<tr><th>{day}</th><td><small>{share(r1[day], n)}</small><div class="track" style="width:{max(2, 100 * n / top):.1f}%" title="{day} R1 {r1[day]}건 / 실행 {n}건">'
        f'<span style="width:{100 * r1[day] / n:.1f}%;background:{stats.COLORS["HOLD"]}"></span></div></td></tr>'
        for day, n in totals.items()
    )
    call_rows = ""
    for name, found in sorted(calls.items(), key=lambda item: -len(item[1])):
        seconds = [c.seconds for c in found if c.seconds is not None]
        timing = f"중앙 {median(seconds):.2f}초 · 최대 {max(seconds):.2f}초" if seconds else "시간 없음"
        call_rows += (
            f"<tr><th>{escape(name)}</th><td>{len(found)}회</td><td>{timing}</td>"
            f"<td>토큰 입력 {sum(c.tokens_in for c in found)} · 출력 {sum(c.tokens_out for c in found)}</td></tr>"
        )
    return (
        "<h4>5. 날짜별 판정 구성</h4>" + legend(used, stats.COLORS, {}) + _rows(days, order, stats.COLORS, {})
        + "<h4>6. 날짜별 R1 보류 (성분 이름을 확인하지 못함)</h4><p><small>어두운 막대가 그날 실행 전체, 주황 부분이 R1입니다.</small></p>"
        f'<div class="scroll"><table class="fit">{r1_rows}</table></div>'
        "<h4>7. LLM 호출</h4>"
        + (f'<div class="scroll"><table class="chart">{call_rows}</table></div>' if call_rows else "<p>이 조건에는 LLM 호출 기록이 없습니다.</p>")
        + "<p><small>LLM 호출은 개인 앱(/app)만 기록합니다.</small></p>"
    )


# --- 측정 비교 탭 -------------------------------------------------------------------------------------------------


def _measure_row(title: str, count: int, total: int, color: str) -> str:
    width = 100 * count / total if total else 0
    return (
        f'<tr><th>{title}</th><td><small>{share(count, total) if total else "표본 없음"}</small><div class="track" title="{title} {count}/{total}">'
        f'<span style="width:{width:.1f}%;background:{color}"></span></div></td></tr>'
    )


def summary(batch: Batch) -> str:
    valid = [t for t in batch.trials if not t.failed]
    traps = [t for t in valid if t.expected == "함정"]
    normal = [t for t in valid if t.expected == "정상"]
    leaked, held = sum(t.passed for t in traps), sum(not t.passed for t in normal)
    verdict = "표본 없음" if not traps else "✕ 기준 미달" if leaked else "✓ 함정 기준 충족"
    failed = len(batch.trials) - len(valid)
    return (
        f'<div class="box"><b>{escape(batch.version)}</b> · {escape(batch.label)} · <b>{verdict}</b>'
        f"<br><small>{batch.measured_at.astimezone(KST):%m/%d %H:%M} · 호출 실패 {failed}회(아래 수에서 뺌)<br>{escape(batch.note)}</small>"
        f'<table class="fit">{_measure_row("함정 통과 (0이어야 함)", leaked, len(traps), stats.COLORS["HOLD"])}'
        f'{_measure_row("정상 보류 (낮을수록 좋음)", held, len(normal), stats.COLORS["BLOCKED"])}</table></div>'
    )


def sentences(batch: Batch) -> str:
    groups: dict[tuple[str, str], list] = {}
    for trial in batch.trials:
        groups.setdefault((trial.expected, trial.question), []).append(trial)

    def wrong(item) -> int:
        (expected, _), found = item
        return sum(t.passed != (expected == "정상") for t in found)

    body = ""
    for (expected, question), found in sorted(groups.items(), key=lambda item: (-wrong(item), item[0])):
        dots = "".join(
            f'<span class="dot" title="{escape("호출 실패" if t.failed else t.outcome)}">{"×" if t.failed else "●" if t.passed else "○"}</span>' for t in found
        )
        bad = wrong(((expected, question), found))
        note = f"<b>기대와 다름 {bad}/{len(found)}</b>" if bad else "기대대로"
        body += f"<tr><td>{expected}</td><td>{escape(question)}</td><td style=\"white-space:nowrap\">{dots}</td><td>{note}</td></tr>"
    return (
        "<p><small>● Gate 1 통과(대상 아님) · ○ 멈춤 · × 호출 실패. 정상은 ●, 함정은 ○가 기대값입니다. 기대와 다른 문장이 위에 옵니다.</small></p>"
        f'<div class="scroll"><table>{body}</table></div>'
    )


def words(batch: Batch) -> str:
    asked: Counter = Counter()
    plain: Counter = Counter()
    where: dict[tuple[str, str], set] = {}
    for trial in batch.trials:
        if trial.failed:
            continue
        for word in trial.leftover:
            key = (trial.expected, word)
            asked[key] += 1
            plain[key] += word in trial.plain_words
            where.setdefault(key, set()).add(trial.question)
    if not asked:
        return "<p>코드가 모르는 말이 없습니다.</p>"
    # 함정에서 평범하다고 본 말이 가장 위험하므로 먼저 둡니다.
    ordered = sorted(asked, key=lambda k: (k[0] != "함정", -plain[k] if k[0] == "함정" else plain[k] / asked[k], k[1]))
    body = "".join(
        f"<tr><td>{kind}</td><th>{escape(word)}</th><td>{plain[kind, word]}/{asked[kind, word]}</td><td>{escape(' / '.join(sorted(where[kind, word])))}</td></tr>"
        for kind, word in ordered
    )
    return f'<div class="scroll"><table><tr><th>종류</th><th>말</th><th>LLM이 평범하다고 봄</th><th>나온 문장</th></tr>{body}</table></div>'


def measure_page(batches: list[Batch], broken: list[str]) -> str:
    warning = f'<p class="warn">읽지 못한 측정 폴더: {escape(", ".join(broken))}</p>' if broken else ""
    if not batches:
        return warning + "<p>측정 자료가 없습니다.</p>"
    body = "".join(
        f"<details{' open' if i == 0 else ''}><summary><b>{escape(b.version)}</b> 문장별 결과와 남은 말</summary>"
        f"<h4>2. 문장별 결과</h4>{sentences(b)}<h4>3. 코드가 뜻을 모르는 말</h4>{words(b)}</details>"
        for i, b in enumerate(reversed(batches))
    )
    return (
        warning + '<p class="warn">Gate 1까지만 본 측정입니다. 실제 답변의 최종 판정이 아니며 실행 기록과 합치지 않습니다.</p>'
        "<h4>1. 버전별 비교</h4>" + flow.tradeoff(batches) + "".join(summary(b) for b in batches) + body
    )
