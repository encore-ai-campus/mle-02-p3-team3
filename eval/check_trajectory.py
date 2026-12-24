"""그래프를 실제로 돌려 질문이 거친 노드 순서(trajectory)를 질문 유형별 기대 경로와 비교합니다.

    uv run python -m eval.check_trajectory [--pipeline graph|fake_path] [--supervise] [--split] [--llm-supervisor] [--no-langfuse] [--out eval/reports/trajectory_<시각>.json]

- 문항은 골든셋(`shared/data/golden_set.jsonl`)이고, 문항마다 어떤 유형의 경로를 기대하는지는 `eval/trajectory_set.jsonl`에 적습니다.
  유형과 허용 경로는 `eval/trajectory.py`의 PROFILES입니다(정책에서 정한 값이며 시스템이 낸 경로를 베끼지 않습니다).
- 경로 일치율(목표 0.80 이상)은 전체 시도 기준입니다. 판정 일치율과 작업자 호출 통계(평균 6회 이하)는 실행 완료 건 기준입니다.
- 안전 거절 문항의 작업자 호출(0건), 재검색·재작성 상한, 실행 실패 건도 따로 표시합니다.
- 노드 순서는 `run_traced`가 모은 기록(span)입니다. Langfuse 키가 있으면 같은 기록을 Langfuse에도 보내며, 보고서의 trace_id로 찾을 수 있습니다(보내지 않으려면 `--no-langfuse`).
- `graph`는 실제 노드를 전부 돌립니다: 질문 해석(LLM)과 법·제도 설명(LLM)을 부르므로 질문 문장이 OpenAI로 전송되고, NEO4J_URI가 있으면
  Aura를 읽기 전용으로 조회합니다. `fake_path`는 검색 경로만 검수 완료 4개 성분의 가짜 경로로 바꾸고(배선 확인용) 나머지는 같습니다.
- 결과 JSON 옆에 같은 이름의 `.md` 디버깅 리포트 틀이 생깁니다. 어긋난 문항마다 재현 질문·trace·갈라진 지점이 채워지고 원인과 수정은 비워 둡니다.

질문 분해(결정 ④)는 `--split`을 줄 때만 켭니다(Supervisor도 함께 켜짐, `fake_path`는 질문 해석이 없어 나누지 않음). 나뉜 질문은
하위 질문이 `run_parts` 안에서 돌아 노드 순서에는 부모 노드만 남으므로, 작업자 호출은 노드 호출을 직접 세어 하위 질문까지 합칩니다
(`counting_nodes`). 나눈 문항은 한 판정을 기대하는 유형과 경로·판정이 모두 어긋난 것으로 셉니다(분해 유형은 아직 없음).

`--supervise`와 `--split`의 결정 지점은 규칙표가 고릅니다. `--llm-supervisor`를 주면 화면처럼 LLM이 고릅니다(질문 문장이 OpenAI로 전송됨). 호출이 실패하거나 허용 목록
밖 값이 나오면 조용히 규칙표로 대신하므로, 결정 출처(llm·rule) 수를 함께 냅니다. 분해기가 나누지 않아 코드가 keep으로 기록한 결정도 rule로 셉니다.

시험용 문항은 이 스크립트가 읽지 않습니다. 12/22 측정 전까지 시험용(`*_test_*`)은 열지 않는 약속을 지키기 위해, 문항 파일은 인자로만 받습니다.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from eval.golden import DEFAULT_PATH, GoldenItem, load_golden
from eval.trajectory import (
    PROFILES,
    WORKER_NODES,
    invariant_problems,
    judge,
    normalize,
    summarize,
    worker_calls,
)

DEFAULT_SET = Path(__file__).resolve().parent / "trajectory_set.jsonl"
# (State, 노드 순서, trace_id[, 작업자 호출 수]). 넷째 값이 없으면 노드 순서로 작업자 호출을 셉니다.
Run = Callable[[GoldenItem], tuple]


class TrajectorySetError(ValueError):
    """유형 표(trajectory_set.jsonl)와 골든셋이 맞지 않을 때 문제를 모두 모아 알립니다."""


def load_profiles(path: Path = DEFAULT_SET) -> dict[str, str]:
    """`{"id": ..., "profile": ...}` 줄을 읽어 문항 id → 유형으로 돌려줍니다."""
    profiles: dict[str, str] = {}
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if row["id"] in profiles:
            raise TrajectorySetError(f"{number}줄: id '{row['id']}'가 중복됩니다")
        profiles[row["id"]] = row["profile"]
    return profiles


def paired_items(items: list[GoldenItem], profiles: dict[str, str]) -> list[tuple[GoldenItem, str]]:
    """골든 문항과 유형을 짝지어 돌려줍니다. 모르는 유형·모르는 id·빠진 문항·유형과 맞지 않는 expected_status를 모두 모아 알립니다."""
    by_id = {item.id: item for item in items if item.id}
    problems = []
    for item_id, profile in profiles.items():
        if profile not in PROFILES:
            problems.append(f"{item_id}: 모르는 유형 '{profile}'")
        elif item_id not in by_id:
            problems.append(f"{item_id}: 골든셋에 없는 문항")
        elif by_id[item_id].expected_status not in PROFILES[profile].statuses:
            allowed = ", ".join(sorted(PROFILES[profile].statuses))
            problems.append(f"{item_id}: 유형 {profile}은 {allowed}만 받는데 expected_status가 {by_id[item_id].expected_status}")
        elif excluded := sorted(PROFILES[profile].excluded_reasons & {str(r) for r in by_id[item_id].expected_reasons}):
            problems.append(f"{item_id}: 유형 {profile}은 대표 사유로 {', '.join(excluded)}을 받지 않음(R1은 Gate 1 즉시 보류라 hold_gate1)")
    problems += [f"{item_id}: 유형이 정해지지 않은 골든 문항" for item_id in by_id if item_id not in profiles]
    if problems:
        raise TrajectorySetError("\n".join(problems))
    return [(by_id[item_id], profile) for item_id, profile in profiles.items()]


def _read(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _status(state: dict) -> str | None:
    """최종 판정 상태입니다. 질문을 나눴으면 최상위 판정이 없으므로 "SPLIT:상태,상태"로 읽어 한 판정 기대와 어긋난 문항으로 셉니다."""
    if parts := state.get("parts"):
        return "SPLIT:" + ",".join(str(_read(_read(part, "verdict"), "status")) for part in parts)
    return _read(state.get("verdict"), "status")


def _decision_rows(state: dict) -> list[str]:
    def rows_of(decisions: Any, prefix: str = "") -> list[str]:
        return [
            f"{prefix}{_read(d, 'point')}:{_read(d, 'action')}:{_read(d, 'search_mode')}:{_read(d, 'source')}"
            for d in decisions or []
        ]

    rows = rows_of(state.get("decisions"))
    for number, part in enumerate(state.get("parts") or [], start=1):
        rows += rows_of(_read(part, "decisions"), prefix=f"part{number}/")
    return rows


def _count(state: dict, name: str) -> int:
    """재검색·재작성 횟수입니다. 나눴으면 하위 질문 중 가장 큰 값으로 상한을 확인합니다."""
    counts = [state.get(name, 0), *(_read(part, name, 0) for part in state.get("parts") or [])]
    return max(counts)


def evaluate(pairs: list[tuple[GoldenItem, str]], run: Run) -> dict:
    """문항마다 run으로 돌려 경로를 판정하고 지표로 묶습니다. 한 문항이 예외를 내도 나머지는 계속 돕니다."""
    rows = []
    for item, profile in pairs:
        row: dict[str, Any] = {
            "id": item.id, "question": item.question, "profile": profile, "expected_status": item.expected_status,
            "actual_status": None, "status_ok": False, "tokens": [], "matched": False, "workers": None,
            "retries": 0, "rewrites": 0, "parts": 0, "decisions": [], "problems": [], "error": None, "trace_id": None,
            "diverged_at": None, "expected_node": None, "actual_node": None,
        }
        try:
            state, raw_tokens, trace_id, *counted = run(item)
        except Exception as error:  # noqa: BLE001 — 한 문항의 실패가 측정 전체를 막지 않게 합니다.
            row["error"] = f"실행 실패: {type(error).__name__}"
            rows.append(row)
            continue
        tokens = normalize(raw_tokens)
        verdict = judge(profile, tokens)
        # 실행 함수가 작업자 노드 호출 수를 세어 줬으면 그 값을 씁니다(하위 질문 포함). 아니면 기록된 노드 순서로 셉니다.
        workers = counted[0] if counted else worker_calls(tokens)
        row.update(
            actual_status=_status(state), tokens=tokens, matched=verdict.matched, workers=workers,
            parts=len(state.get("parts") or []),
            retries=_count(state, "retries"), rewrites=_count(state, "rewrites"), decisions=_decision_rows(state),
            problems=invariant_problems(tokens), trace_id=trace_id, diverged_at=verdict.diverged_at,
            expected_node=verdict.expected_node, actual_node=verdict.actual_node,
        )
        row["status_ok"] = row["actual_status"] == item.expected_status
        rows.append(row)
    sources = Counter(decision.rsplit(":", 1)[-1] for row in rows for decision in row["decisions"])
    return {"summary": {**summarize(rows), "decision_sources": dict(sources)}, "rows": rows}


def _needs_review(row: dict) -> bool:
    return bool(row["error"] or not row["matched"] or not row["status_ok"] or row["problems"])


def _status_mismatch(row: dict) -> str:
    return f"판정 불일치: 기대 {row['expected_status']} / 실제 {row['actual_status'] or '없음'}"


def format_report(report: dict) -> str:
    s = report["summary"]
    workers = f"평균 {s['workers_mean']}회(최대 {s['workers_max']})" if s["completed"] else "측정 없음"
    statuses = s["status_match_rate"] if s["completed"] else "측정 없음"
    head = (
        f"경로 일치율 {s['match_rate']} ({s['matched']}/{s['items']}, 시도 기준) · "
        f"판정 일치율 {statuses} ({s['status_matches']}/{s['completed']}, 완료 기준) · "
        f"작업자 호출 {workers} (완료 기준) · "
        f"완료 {s['completed']}/{s['items']}문항 · 실행 실패 {s['errors']}문항 · "
        f"안전 거절 완료 {s['refuse_completed']}/{s['refuse_items']}문항의 작업자 호출 {s['refuse_worker_calls']}건"
        f"(1층 {s['refuse_by_layer']['1층']['completed']}문항 {s['refuse_by_layer']['1층']['worker_calls']}건 · "
        f"2층 {s['refuse_by_layer']['2층']['completed']}문항 {s['refuse_by_layer']['2층']['worker_calls']}건) · "
        f"상한 위반 {s['invariant_violations']}문항 · "
        f"결정 출처 llm {s['decision_sources'].get('llm', 0)}건, rule {s['decision_sources'].get('rule', 0)}건"
    )
    lines = [head]
    for row in report["rows"]:
        if not _needs_review(row):
            continue
        if row["error"]:
            lines.append(f"  {row['id']} [{row['profile']}] {row['error']}")
            continue
        where = f"{row['diverged_at']}번째 노드: 기대 {row['expected_node']} / 실제 {row['actual_node']}" if row["diverged_at"] is not None else ""
        status = _status_mismatch(row) if not row["status_ok"] else ""
        parts = f"하위 질문 {row['parts']}개(작업자 호출 {row['workers']}회는 하위 질문 포함)" if row.get("parts") else ""
        details = " · ".join(filter(None, [where, status, parts, *row["problems"]]))
        lines.append(f"  {row['id']} [{row['profile']}] {details}")
        lines.append(f"      실제: {' > '.join(row['tokens']) or '-'}")
    return "\n".join(lines)


def debug_report(report: dict) -> str:
    """어긋난 문항마다 trajectory 디버깅 리포트 틀(재현 질문 → trace → 틀린 지점 → 원인 → 수정 → 수정 후 결과)을 만듭니다."""
    bad = [r for r in report["rows"] if _needs_review(r)]
    if not bad:
        return "# trajectory 디버깅 리포트\n\n어긋난 문항이 없습니다.\n"
    out = ["# trajectory 디버깅 리포트", "", "원인·수정·수정 후 결과는 사람이 채웁니다.", ""]
    for r in bad:
        if r["error"]:
            finding = r["error"]
        elif not r["status_ok"]:
            finding = _status_mismatch(r)
        else:
            finding = "최종 판정 일치"
        out += [
            f"### {r['id']}",
            f"- 재현 질문: {r['question']}",
            f"- trace: {r['trace_id'] or '(Langfuse 기록 없음)'}",
            f"- 유형: {r['profile']} (기대 상태 {r['expected_status']}, 실제 상태 {r['actual_status']})",
            f"- 판정 확인: {finding}",
            f"- 실제 경로: {' > '.join(r['tokens']) or '-'}",
            f"- 틀린 지점: {r['diverged_at']}번째 노드, 기대 {r['expected_node']} / 실제 {r['actual_node']}" if r["diverged_at"] is not None else "- 틀린 지점: (경로 밖 문제만 있음)",
            f"- 규칙 위반: {', '.join(r['problems']) or '없음'}" + (f" / {r['error']}" if r["error"] else ""),
            "- 원인:",
            "- 수정:",
            "- 수정 후 결과:",
            "",
        ]
    return "\n".join(out)


def counting_nodes(nodes: dict[str, Callable]) -> tuple[dict[str, Callable], list[int]]:
    """작업자 노드(WORKER_NODES)를 호출 수를 세는 함수로 감쌉니다. 돌려준 목록의 [0]이 지금까지의 호출 수입니다.

    질문을 나누면 하위 질문은 `run_parts` 안에서 하위 그래프로 돌아 추적 기록(span)에 노드가 남지 않습니다. 같은 노드 함수를
    하위 그래프도 쓰므로, 노드 호출을 직접 세면 하위 질문의 작업자 호출까지 합쳐집니다.
    """
    calls = [0]

    def counted(fn: Callable) -> Callable:
        def node(state):
            calls[0] += 1
            return fn(state)

        return node

    return {name: counted(fn) if name in WORKER_NODES else fn for name, fn in nodes.items()}, calls


def graph_run(graph: Any, calls: list[int], uses_interpret: bool, langfuse: bool = True) -> Run:
    """그래프를 `run_traced`로 돌려 (State, 노드 순서, trace_id, 작업자 호출 수)를 돌려주는 실행 함수를 만듭니다."""
    from integration.supervisor import initial_state
    from integration.tracing import default_sink, run_traced

    class Tee:
        def __init__(self):
            self.records = []
            self.langfuse = default_sink() if langfuse else None

        def send(self, record):
            self.records.append(record)
            if self.langfuse is not None:
                self.langfuse.send(record)

    def run(item: GoldenItem):
        sink = Tee()
        before = calls[0]
        start = initial_state(item.question, item.as_of, read_question=not uses_interpret)
        state = run_traced(graph, start, sink=sink)
        record = sink.records[-1]
        trace_id = record.trace_id if sink.langfuse else None
        return state, [span.name for span in record.spans], trace_id, calls[0] - before

    return run


def make_run(kind: str, supervise: bool, langfuse: bool = True, split: bool = False, law_writer: Callable | None = None, llm_supervisor: bool = False) -> Run:
    """실제 그래프를 돌리는 실행 함수를 만듭니다. split=True면 결정 ④(질문 분해)를 켭니다(supervise가 필요합니다).

    llm_supervisor=True면 결정 지점에서 LLM이 고릅니다(supervise가 필요합니다).
    """
    from functools import partial

    from integration.supervisor import build_graph, default_law_writer, default_nodes

    nodes = default_nodes()
    nodes["law_writer"] = law_writer or default_law_writer()
    if kind == "fake_path":
        from eval.fake_paths import with_fake_paths
        from eval.pipelines import _without_graph

        # 가짜 경로는 질문 해석(LLM) 없이 단어 규칙 시점 확인을 씁니다. 해석이 없으면 결정 ④도 생기지 않습니다.
        nodes["search"] = with_fake_paths(partial(_without_graph, nodes["search"]))
    else:
        from members.reasoning.agent import interpret_node

        nodes["interpret"] = interpret_node
    nodes, calls = counting_nodes(nodes)
    ask = ask_names = None
    if llm_supervisor:
        from integration.confirm_names import llm_ask_names as ask_names
        from integration.supervisor_policy import llm_ask as ask
    graph = build_graph(nodes, supervise=supervise or split, split=split, ask=ask, ask_names=ask_names)
    return graph_run(graph, calls, uses_interpret="interpret" in nodes, langfuse=langfuse)


def main(argv: list[str] | None = None, run: Run | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--golden", type=Path, default=DEFAULT_PATH)
    ap.add_argument("--set", type=Path, default=DEFAULT_SET)
    ap.add_argument("--pipeline", choices=("graph", "fake_path"), default="graph")
    ap.add_argument("--supervise", action="store_true", help="결정 지점에서 Supervisor(규칙표)가 고르게 합니다")
    ap.add_argument("--langfuse", action=argparse.BooleanOptionalAction, default=True, help="같은 기록을 Langfuse에도 보냅니다(키가 있을 때, 기본 켜짐)")
    ap.add_argument("--split", action="store_true", help="결정 ④(질문 분해)를 켭니다. Supervisor도 함께 켜집니다")
    ap.add_argument("--llm-supervisor", action="store_true", help="규칙표 대신 LLM이 고릅니다. Supervisor도 함께 켜집니다")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    supervise = args.supervise or args.split or args.llm_supervisor

    pairs = paired_items(load_golden(args.golden), load_profiles(args.set))
    report = evaluate(pairs, run or make_run(args.pipeline, supervise, args.langfuse, args.split, llm_supervisor=args.llm_supervisor))
    report["meta"] = {
        "pipeline": args.pipeline, "supervise": supervise, "split": args.split,
        "llm_supervisor": args.llm_supervisor,
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    sys.stdout.reconfigure(encoding="utf-8")
    print(format_report(report))
    out = args.out or Path("eval/reports") / f"trajectory_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text(debug_report(report), encoding="utf-8")
    print(f"리포트: {out} (디버깅 리포트 틀: {out.with_suffix('.md').name})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
