"""[오너 3] Langfuse 읽기 도구: 질문 하나가 어느 노드를 거쳐 어디서 끝났는지 화면 없이 봅니다.

Langfuse Hobby 플랜은 사용자가 2명까지라 팀원 모두가 화면에 들어갈 수 없습니다. 이 도구는 `.env`의 프로젝트 키로
읽기(GET) 요청만 보내므로 계정 없이도 `integration/tracing.py`가 남긴 기록을 볼 수 있습니다.

    python -m integration.trace_reader                  # 최근 1시간의 질문 10개를 새것부터
    python -m integration.trace_reader --hours 24 --limit 20
    python -m integration.trace_reader --status HOLD    # 보류로 끝난 질문만
    python -m integration.trace_reader 8363b574         # 한 질문의 노드별 기록 (ID는 앞 8자리 이상)

주의
- 읽기만 합니다. 키가 있으면 쓰기·삭제도 되지만, 이 도구는 GET 외의 요청을 보내지 않습니다.
- 질문 원문과 답변이 그대로 보입니다. 화면 캡처나 공유 전에 확인해 주세요.
- Hobby 플랜은 기록을 30일만 보여 줍니다.
- 키, 응답 본문, 예외 메시지는 출력하지 않습니다(요청 내용이 되돌아올 수 있습니다).
"""

import argparse
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TextIO

from integration.tracing import LangfuseSink, _env_with_dotenv

STATUSES = ("BLOCKED", "NOT_LISTED", "HOLD", "REFUSED", "ERROR")
MAX_ROWS = 5000  # 가져올 스팬 수의 상한. 넘으면 오래된 것은 읽지 않습니다.
PAGE_SIZE = 1000


@dataclass
class NodeView:
    name: str
    start: str
    end: str
    output: dict
    error: str | None = None


@dataclass
class TraceView:
    trace_id: str
    start: str
    question: str | None
    as_of: str | None
    status: str | None
    text: str | None
    trajectory: list[str]
    nodes: list[NodeView] = field(default_factory=list)
    hold_reasons: list[str] = field(default_factory=list)
    rail: str | None = None
    verdict_node: str | None = None


# --- 해석 ---------------------------------------------------------------------------------------------------------


def _loads(value: Any) -> dict:
    """Langfuse는 입력·출력을 JSON 글자로 돌려줍니다. 읽을 수 없으면 빈 값입니다."""
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _node(row: Mapping) -> NodeView:
    error = row.get("statusMessage") if row.get("level") == "ERROR" else None
    return NodeView(
        name=str(row.get("name")), start=str(row.get("startTime") or ""), end=str(row.get("endTime") or ""),
        output=_loads(row.get("output")), error=error or None,
    )


def _build(root: Mapping, children: list[Mapping]) -> TraceView:
    nodes = sorted((_node(r) for r in children), key=lambda n: (n.start, n.end))
    metadata = _loads(root.get("metadata"))
    recorded = [part.strip() for part in str(metadata.get("trajectory") or "").split(">") if part.strip()]
    given, out = _loads(root.get("input")), _loads(root.get("output"))

    view = TraceView(
        trace_id=str(root.get("traceId")), start=str(root.get("startTime") or ""),
        question=given.get("question"), as_of=given.get("as_of"),
        status=out.get("status"), text=out.get("text"),
        trajectory=recorded or [n.name for n in nodes], nodes=nodes,
    )
    for node in nodes:  # 마지막으로 판정을 낸 노드가 최종 판정을 만든 곳입니다
        if node.output.get("status") not in (None, "PASS"):
            view.hold_reasons = [str(r) for r in node.output.get("hold_reasons") or []]
            view.verdict_node = node.name
        if node.output.get("rail"):
            view.rail = str(node.output["rail"])
    if view.status is None and any(n.error for n in nodes):
        view.status = "ERROR"
    return view


def parse_traces(rows: list[Mapping]) -> list[TraceView]:
    """관찰(observation) 목록을 질문 단위로 묶어 새것부터 돌려줍니다. 루트 스팬이 없는 것은 건너뜁니다."""
    by_trace: dict[str, dict] = {}
    for row in rows:
        entry = by_trace.setdefault(str(row.get("traceId")), {"root": None, "children": []})
        if row.get("parentObservationId"):
            entry["children"].append(row)
        else:
            entry["root"] = row
    views = [_build(e["root"], e["children"]) for e in by_trace.values() if e["root"] is not None]
    return sorted(views, key=lambda v: v.start, reverse=True)


# --- 화면 ---------------------------------------------------------------------------------------------------------


def _local_time(iso: str) -> str:
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return iso or "-"
    return moment.astimezone().strftime("%m/%d %H:%M:%S")


def _verdict_label(view: TraceView) -> str:
    parts = [view.status or "-"]
    if view.hold_reasons:
        parts.append("+".join(view.hold_reasons))
    if view.rail:
        parts.append(f"레일 {view.rail}")
    return " ".join(parts)


def format_list(traces: list[TraceView]) -> str:
    if not traces:
        return "조건에 맞는 질문이 없습니다. --hours로 기간을 늘려 보세요."
    lines = []
    for view in traces:
        lines.append(f"[{_local_time(view.start)}] {_verdict_label(view)}   ID {view.trace_id[:8]}")
        lines.append(f"  질문: {view.question or '(질문 없음)'}" + (f"  (기준일 {view.as_of})" if view.as_of else ""))
        lines.append(f"  흐름: {' > '.join(view.trajectory) or '-'}")
    return "\n".join(lines)


def _describe(output: dict) -> str:
    """노드가 State에 쓴 값의 요약을 한 줄로 풉니다. 아는 칸만 풀고 나머지는 건너뜁니다."""
    parts = []
    if "path_count" in output or "entities" in output:
        entities = ", ".join(output.get("entities") or []) or "없음"
        unmatched = ", ".join(output.get("unmatched_mentions") or [])
        parts.append(f"성분 {entities}")
        if unmatched:
            parts.append(f"못 찾은 이름 {unmatched}")
        parts.append(f"경로 {output.get('path_count', 0)}개")
        parts.append(f"근거 {len(output.get('doc_ids') or [])}개")
    if "status" in output:
        parts.append(f"판정 {output['status']}")
        if output.get("hold_reasons"):
            parts.append("사유 " + "+".join(output["hold_reasons"]))
        if output.get("rail"):
            parts.append(f"레일 {output['rail']}")
        if output.get("unsupported_claims"):
            parts.append("근거 없는 주장 " + ", ".join(output["unsupported_claims"]))
    if "claim_count" in output:
        parts.append(f"주장 {output['claim_count']}개")
    for counter, label in (("retries", "재검색"), ("rewrites", "재작성")):
        if output.get(counter):
            parts.append(f"{label} {output[counter]}회")
    return ", ".join(parts) or "-"


def format_detail(view: TraceView) -> str:
    lines = [
        f"ID {view.trace_id}",
        f"시각 {_local_time(view.start)}   질문: {view.question or '(질문 없음)'}"
        + (f"   기준일 {view.as_of}" if view.as_of else ""),
        "",
    ]
    for number, node in enumerate(view.nodes, 1):
        line = f"  {number}. {node.name:<12} {_describe(node.output)}"
        if node.error:
            line += f"  ⚠ 오류 {node.error}"
        lines.append(line)
        if node.output.get("answer"):
            lines.append(f"       답변: {node.output['answer']}")
    lines += ["", f"최종: {_verdict_label(view)}"]
    if view.verdict_node:
        lines[-1] += f"  (판정을 낸 노드: {view.verdict_node})"
    if view.text:
        lines.append(f"화면에 보인 문장: {view.text}")
    return "\n".join(lines)


def _render_list(traces: list[TraceView], out: TextIO) -> None:
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    if not traces:
        print("╭─ Langfuse ─────────────────────────────────────────╮", file=out)
        print("│ 조건에 맞는 질문이 없습니다. --hours로 기간을 늘려 보세요. │", file=out)
        print("╰────────────────────────────────────────────────────╯", file=out)
        return
    print("\n  LANGFUSE · 최근 질문", file=out)
    print("  ──────────────────────────────────────────────────────────────────────", file=out)
    for view in traces:
        status = view.status or "-"
        color = {"BLOCKED": "31", "NOT_LISTED": "32", "HOLD": "33", "REFUSED": "35", "ERROR": "1;31"}.get(status, "36")
        verdict = _verdict_label(view)
        if is_tty:
            verdict = f"\033[{color}m{verdict}\033[0m"
        print(f"  ● {_local_time(view.start)}  {verdict}  ID {view.trace_id[:8]}", file=out)
        print(f"    질문  {view.question or '(질문 없음)'}", file=out)
        print(f"    흐름  {'  ›  '.join(view.trajectory) or '-'}", file=out)
        print("  ──────────────────────────────────────────────────────────────────────", file=out)


def _render_detail(view: TraceView, out: TextIO) -> None:
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    status_color = {"HOLD": "33", "ERROR": "1;31", "BLOCKED": "31", "NOT_LISTED": "32"}.get(view.status, "36")
    verdict = _verdict_label(view)
    if is_tty:
        verdict = f"\033[{status_color}m{verdict}\033[0m"
    print(f"\n  TRACE  {view.trace_id}", file=out)
    print(f"  {_local_time(view.start)}  ·  {verdict}", file=out)
    print("  ┌─ 질문 ──────────────────────────────────────────────────────────────", file=out)
    print(f"  │ {view.question or '(질문 없음)'}", file=out)
    print("  └─────────────────────────────────────────────────────────────────────", file=out)
    for index, node in enumerate(view.nodes, 1):
        print(f"  {'└' if index == len(view.nodes) else '├'}─ {index:02d}  {node.name:<12} {_describe(node.output)}", file=out)
        if node.output.get("answer"):
            print(f"  {' ' if index == len(view.nodes) else '│'}      답변: {node.output['answer']}", file=out)
        if node.error:
            print(f"  {' ' if index == len(view.nodes) else '│'}      ⚠ 오류: {node.error}", file=out)
    if view.text:
        print(f"\n  화면 문장  {view.text}", file=out)


# --- 가져오기 -----------------------------------------------------------------------------------------------------


def fetch_observations(client: Any, since: datetime, *, max_rows: int = MAX_ROWS) -> list[dict]:
    """since 이후의 스팬을 읽습니다. 다음 쪽 표시(cursor)가 있으면 이어서 읽고, GET만 보냅니다."""
    params: dict[str, Any] = {
        "fromStartTime": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "limit": PAGE_SIZE,
        "fields": "core,basic,io,metadata",
    }
    rows: list[dict] = []
    while len(rows) < max_rows:
        response = client.get("/api/public/v2/observations", params=params)
        response.raise_for_status()
        body = response.json()
        rows += body.get("data", [])
        cursor = (body.get("meta") or {}).get("cursor")
        if not cursor:
            break
        params = {**params, "cursor": cursor}
    return rows


# --- 실행 ---------------------------------------------------------------------------------------------------------


def _make_sink(env: Mapping[str, str], transport: Any) -> LangfuseSink | None:
    values = [env.get(k, "") for k in ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")]
    return LangfuseSink(*values, transport=transport) if all(values) else None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m integration.trace_reader", description="Langfuse 기록 읽기(읽기 전용)")
    parser.add_argument("trace_id", nargs="?", help="한 질문의 노드별 기록을 볼 ID(앞 8자리 이상)")
    parser.add_argument("--hours", type=float, help="몇 시간 전까지 볼지 (목록 1, ID 조회 168)")
    parser.add_argument("--limit", type=int, default=10, help="목록에 보일 질문 수 (기본 10)")
    parser.add_argument("--status", choices=STATUSES, help="이 판정으로 끝난 질문만")
    return parser


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    transport: Any = None,
    out: TextIO | None = None,
) -> int:
    import httpx

    out = out or sys.stdout
    args = _parser().parse_args(argv)
    if env is None:
        root = Path(__file__).resolve().parents[1]
        env = _env_with_dotenv(root / ".env") if os.environ.get("LANGFUSE_PUBLIC_KEY") is None else dict(os.environ)
    sink = _make_sink(env, transport)
    if sink is None:
        print(".env에 LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL을 채운 뒤 다시 실행해 주세요.", file=out)
        return 2

    hours = args.hours if args.hours is not None else (168 if args.trace_id else 1)
    try:
        with sink.client() as client:
            rows = fetch_observations(client, datetime.now(UTC) - timedelta(hours=hours))
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        print(f"키가 거부됐습니다 (HTTP {code})." if code in (401, 403) else f"Langfuse가 오류를 돌려줬습니다 (HTTP {code}).", file=out)
        return 1
    except httpx.HTTPError as exc:
        print(f"Langfuse에 연결하지 못했습니다 ({type(exc).__name__}).", file=out)
        return 1

    traces = parse_traces(rows)
    if args.trace_id:
        matches = [t for t in traces if t.trace_id.startswith(args.trace_id)]
        if not matches:
            print(f"ID {args.trace_id}로 시작하는 질문을 찾지 못했습니다. --hours로 기간을 늘려 보세요.", file=out)
            return 1
        if len(matches) > 1:
            print(f"ID {args.trace_id}로 시작하는 질문이 {len(matches)}개입니다. 더 길게 입력해 주세요.", file=out)
            return 1
        _render_detail(matches[0], out)
        return 0

    if args.status:
        traces = [t for t in traces if t.status == args.status]
    _render_list(traces[: args.limit], out)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
