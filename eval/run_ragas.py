"""RAGAS 공통 실행기.

예시:
    python -m eval.run_ragas --pipeline fixture --golden eval/tests/fixtures/golden_sample.jsonl
    python -m eval.run_ragas --pipeline integration.app:run --repeats 3 --full   (CP에서만 전체 실행)

기본은 앞 10문항을 1회 돌립니다. 60문항 전체를 3회 도는 것은 시간과 비용이 커서 CP에서만 합니다(업무분장 12쪽).
각 에이전트의 지표 함수는 members/<이름>/eval.py에서 읽어옵니다(eval/metrics.py 참고).
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from statistics import mean, stdev

from eval.call_budget import DEFAULT_LIMIT as DEFAULT_MAX_CALLS
from eval.call_budget import CallBudget, CallLimit, check_consistency, counting
from eval.golden import DEFAULT_PATH, GoldenSetError, load_golden
from eval.metrics import discover_metrics, evaluate
from eval.pipelines import resolve_pipeline
from eval.ragas_adapter import (
    METRICS_BY_KIND,
    CallCounter,
    RagasUnavailable,
    answer_audit,
    build_samples,
    check_ragas,
    final_statuses,
    item_key,
    score_with_ragas,
)
from members.verify.tools.input_rail_llm import engine as rail_engine

REPORT_DIR = Path(__file__).resolve().parent / "reports"
DEFAULT_LIMIT = 10


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="골든셋 평가 실행기")
    parser.add_argument("--golden", type=Path, default=DEFAULT_PATH, help="골든셋 JSONL 경로")
    parser.add_argument("--pipeline", default="fixture", help="'fixture' 또는 '모듈:함수'")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="앞에서부터 몇 문항을 돌릴지")
    parser.add_argument("--full", action="store_true", help="전체 문항을 돌립니다 (CP에서만)")
    parser.add_argument("--exclude-holdout", action="store_true", help="holdout 표시가 있는 시험용 문항을 뺍니다")
    parser.add_argument("--repeats", type=int, default=1, help="반복 횟수 (RAGAS 측정은 3회)")
    parser.add_argument("--ragas", action="store_true", help="RAGAS 지표도 잽니다 (OpenAI 호출 비용 발생)")
    parser.add_argument("--judge-model", default=None, help="RAGAS 판정 모델 (--ragas에 필요)")
    parser.add_argument("--ragas-max-samples", type=int, default=200, help="판정 건수(답이 나간 단위 x 판정 반복) 상한. 넘으면 판정하지 않습니다. API 호출 수 상한이 아닙니다: 판정 1건에 지표 수만큼 호출이 들며 "
             "(개발용 측정에서 판정·근거 답 약 3~5회, law 답 약 14회) 실제 호출 수는 리포트의 calls에 남습니다")
    parser.add_argument(
        "--judge-repeats", type=int, default=1,
        help="같은 답을 판정만 다시 하는 횟수(권장 3). 파이프라인 반복(--repeats)과 따로 셉니다",
    )
    parser.add_argument(
        "--max-calls", type=int, default=DEFAULT_MAX_CALLS,
        help="OpenAI 논리 호출 상한(재시도 제외, 파이프라인+판정+레일 합산). 닿으면 지금까지의 결과를 저장하고 멈춥니다(종료 코드 3). 재시도 포함 실제 요청 수는 리포트 call_budget에 따로 남습니다",
    )
    parser.add_argument("--out", type=Path, default=None, help="리포트 JSON 경로")
    return parser.parse_args(argv)


def _status_of(state) -> str | None:
    """실행 결과 State의 최종 상태. 파이프라인이 실패한 실행(상태 없음)이나 판정 전이면 None."""
    verdict = state.get("verdict") if isinstance(state, dict) else getattr(state, "verdict", None)
    return getattr(verdict, "status", None)


def _format(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def _print_summary(report: dict) -> None:
    meta = report["meta"]
    print(f"문항 {meta['n_items']}개 x {meta['repeats']}회, 파이프라인 {meta['pipeline']}, 오류 {report['errors']}건")
    if meta["pipeline"] == "fixture":
        print("※ fixture 파이프라인은 배선 확인용입니다. 모든 문항에 같은 답이 나와 점수는 의미가 없습니다.")
    print(f"{'지표':<24}{'문항수':>6}{'평균':>9}{'편차':>9}{'합계':>9}")
    for name, row in report["summary"].items():
        print(f"{name:<24}{row['n']:>6}{_format(row['mean']):>9}{_format(row['std']):>9}{_format(row['total']):>9}")


def _distribution(values: list[float]) -> dict:
    """평균만 보지 않도록 개수·평균·0점·1점 개수를 함께 남깁니다(Day 30 59-8: 0·1점에 몰린 문항부터 읽는다)."""
    return {
        "n": len(values),
        "mean": mean(values) if values else None,
        "zeros": sum(1 for v in values if v == 0),
        "ones": sum(1 for v in values if v == 1),
    }


def aggregate(rows: list[dict]) -> tuple[dict, dict]:
    """표본별 점수(rows)에서 (지표별 반복 평균·편차, 유형별 분포)를 만듭니다. 저장된 리포트를 다시 집계할 때도 같은 함수를 씁니다.

    반복 평균은 (파이프라인 반복, 판정 반복)마다 그 반복의 표본 평균을 하나씩 냅니다. 재지 않은 칸(None)은 건너뜁니다.

    첫째 값(전체)은 status·basis·law를 한데 섞은 평균이라 유형마다 달라지는 방향이 서로 상쇄돼 편차가 작게 보일 수 있습니다. 보고에는
    둘째 값(유형별)을 쓰고, 유형별 값에도 판정 반복 평균(`per_repeat_mean`)과 편차(`std`)를 둡니다.
    """
    pooled: dict[str, dict[str, list[float]]] = {}
    overall: dict[str, list[float]] = {}
    per_kind: dict[tuple[str, str], list[float]] = {}
    batches: dict[int, list[dict]] = {}
    for row in rows:
        batches.setdefault(row.get("repeat", 0), []).append(row)
        for name, values in row["scores"].items():
            pooled.setdefault(row["kind"], {}).setdefault(name, []).extend(v for v in values if v is not None)
    for _, batch in sorted(batches.items()):
        judge_repeats = max((len(values) for row in batch for values in row["scores"].values()), default=0)
        for repeat in range(judge_repeats):
            by_name: dict[str, list[float]] = {}
            by_kind_name: dict[tuple[str, str], list[float]] = {}
            for row in batch:
                for name, values in row["scores"].items():
                    if repeat < len(values) and values[repeat] is not None:
                        by_name.setdefault(name, []).append(values[repeat])
                        by_kind_name.setdefault((row["kind"], name), []).append(values[repeat])
            for name, scored in by_name.items():
                overall.setdefault(name, []).append(mean(scored))
            for key, scored in by_kind_name.items():
                per_kind.setdefault(key, []).append(mean(scored))

    def spread(means: list[float]) -> dict:
        return {"per_repeat_mean": means, "mean": mean(means), "std": stdev(means) if len(means) > 1 else None}

    metrics = {name: spread(means) for name, means in sorted(overall.items())}
    distribution = {
        kind: {
            name: {**_distribution(values), "per_repeat_mean": per_kind[(kind, name)], "std": spread(per_kind[(kind, name)])["std"]}
            for name, values in found.items() if values
        }
        for kind, found in sorted(pooled.items())
    }
    return metrics, distribution


def format_ragas(ragas: dict) -> str:
    """리포트의 RAGAS 절을 사람이 읽을 글로 만듭니다(실행기와 재집계 도구가 같은 모양으로 보여 줍니다). 유형별을 먼저 보입니다."""
    failed = ragas.get("failed_runs")  # 칸이 없는 옛 리포트는 0건이라고 하지 않고 기록이 없다고 알립니다
    failed_text = "실패 건수 기록 없음(옛 리포트)" if failed is None else f"파이프라인 실패 {len(failed)}건"
    head = (
        f"RAGAS 판정 {ragas.get('judge_model')}: 실행 {ragas['runs']}건({failed_text}), "
        f"채점한 단위 {ragas['answered']}건(답해야 하는 {ragas['expected_answerable']}건 중 응답률 {_format(ragas['answer_rate'])}), "
        f"판정 실패 {len(ragas['errors'])}건, 호출 {ragas.get('calls', {})}"
    )
    lines = [head]
    if ragas.get("failed_runs"):
        lines.append(f"  파이프라인이 실패한 실행(응답률 분모에는 넣음): {ragas['failed_runs']}")
    if ragas["should_not_answer"]:
        lines.append(f"  답하면 안 되는데 답이 나간 단위(채점에서 뺌): {ragas['should_not_answer']}")
    if ragas.get("statuses"):
        lines.append(f"  최종 상태: {ragas['statuses']}")
    lines.append("  유형별(보고에는 이 값을 씁니다):")
    for kind, found in ragas["by_kind"].items():
        for name, d in found.items():
            lines.append(
                f"    [{kind}] {name:<19} n={d['n']:<3} 평균 {_format(d['mean'])} 판정 반복 편차 {_format(d.get('std'))} 0점 {d['zeros']} 1점 {d['ones']}"
            )
    lines.append("  전체(세 유형을 섞은 평균이라 유형별 변화가 상쇄될 수 있습니다, 참고용):")
    for name, row in ragas["metrics"].items():
        lines.append(f"    {name:<22}평균 {_format(row['mean'])} 편차 {_format(row['std'])}")
    return "\n".join(lines)


def _reproduction_meta(judge_model: str, judge_repeats: int) -> dict:
    """재채점·비교에 필요한 조건(Day 30 59-4: 버전, 판정 모델, 임베딩, 코드 판)."""
    import importlib.metadata
    import subprocess

    from shared.llm import EMBEDDING_MODEL

    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = None
    return {
        "ragas_version": importlib.metadata.version("ragas"),
        "judge_model": judge_model,
        "embedding_model": EMBEDDING_MODEL,
        "commit": commit,
        "judge_repeats": judge_repeats,
        "metrics_by_kind": {kind: list(names) for kind, names in METRICS_BY_KIND.items()},
        "judged_text": "화면 답에서 주장 표시 [cN]·원문 인용 줄·출처 줄·법률 고지문을 뺀 본문(eval.ragas_adapter.judged_response)",
    }


def _ragas_report(
    runs: list, judge_model: str, max_samples: int, judge_repeats: int = 1, scorers: dict | None = None,
) -> dict:
    """사용자에게 답이 나간 단위만 판정합니다. 파이프라인 반복마다, 같은 답을 judge_repeats번 판정합니다.

    - 반복별 평균의 평균·편차(수정본 6장의 3회 평균·편차)
    - 답변 유형별(status·basis·law) 분포: 판정·근거 답은 코드 틀 문장이고 law 답만 LLM 설명이라 같이 평균하지 않습니다
    - 표본별 점수(판정 반복마다): 0점·1점에 몰린 문항과 지표가 엇갈리는 문항을 직접 읽기 위함
    - 응답률을 볼 최종 상태별 개수

    runs는 (회차, 문항, 상태)입니다. 회차는 호출 순서로 적혀 앞선 실행이 실패해도 뒤 실행의 회차가 밀리지 않습니다(#159).
    """
    repeats: dict[int, list] = {}
    for repeat, item, state in runs:
        repeats.setdefault(repeat, []).append((item, state))
    ordered = sorted(repeats.items())
    batches = [build_samples([i for i, _ in rows], [s for _, s in rows]) for _, rows in ordered]
    statuses: dict[str, int] = {}
    audit = {"expected_answerable": 0, "should_not_answer": []}
    failed: list[dict] = []  # 파이프라인이 예외를 낸 실행. 상태가 없어도 답해야 하는 문항이면 응답률 분모에 넣습니다
    for repeat, rows in ordered:
        batch_items, batch_states = [i for i, _ in rows], [s for _, s in rows]
        for status, count in final_statuses(batch_items, batch_states).items():
            statuses[status] = statuses.get(status, 0) + count
        found = answer_audit(batch_items, batch_states)
        audit["expected_answerable"] += found["expected_answerable"]
        audit["should_not_answer"] += found["should_not_answer"]
        failed += [{"id": item_key(item, n), "repeat": repeat} for n, (item, state) in enumerate(rows) if state is None]
    answered = sum(map(len, batches))
    total = answered * judge_repeats
    report = {
        "meta": _reproduction_meta(judge_model, judge_repeats) if scorers is None else {"judge_model": judge_model},
        "judge_model": judge_model,
        "runs": len(runs),
        "failed_runs": failed,
        "statuses": statuses,
        "answered": answered,
        # 응답률: 답이 나가야 하는 단위 중 실제로 답이 나간 비율. 실패한 실행도 분모에 들어갑니다. 나가면 안 되는데 나간 단위는
        # 따로 적습니다(RAGAS 평균에 섞지 않음).
        "expected_answerable": audit["expected_answerable"],
        "answer_rate": answered / audit["expected_answerable"] if audit["expected_answerable"] else None,
        "should_not_answer": audit["should_not_answer"],
        "metrics": {},
        "by_kind": {},
        "samples": [],
        "errors": [],
        "calls": {},
        "stopped": False,
    }
    if total > max_samples:
        report["errors"].append(f"판정 {total}건(답변 {answered} x 판정 {judge_repeats}회)이 상한 {max_samples}건을 넘어 판정하지 않았습니다")
        return report
    counter = CallCounter()
    for (repeat, _), samples in zip(ordered, batches, strict=True):
        # 표본 목록과 나란히 두는 행입니다. id로 찾지 않아서 id가 없거나 겹쳐도 한 행에 합쳐지지 않습니다.
        rows = [
            {"id": sample["id"], "kind": sample["kind"], "split": sample["split"], "status": sample["status"], "repeat": repeat,
             "question": sample["user_input"], "response": sample["response"], "shown_answer": sample["shown_answer"],
             "reference": sample["reference"], "retrieved_contexts": sample["retrieved_contexts"], "scores": {}}
            for sample in samples
        ]
        for _ in range(judge_repeats):
            try:
                result = score_with_ragas(samples, judge_model, scorers=scorers, counter=counter)
            except CallLimit as limit:  # 호출 상한: 이미 끝난 판정 반복의 점수는 남기고 멈춥니다
                report["stopped"] = True
                report["errors"].append(f"{limit}. 이 판정 반복부터는 하지 않았습니다")
                break
            report["errors"].extend(result["errors"])
            for name, values in result["scores"].items():
                for row, value in zip(rows, values, strict=True):
                    row["scores"].setdefault(name, []).append(value)
        report["samples"].extend(rows)
        if report["stopped"]:
            break
    report["metrics"], report["by_kind"] = aggregate(report["samples"])
    report["calls"] = dict(counter.calls)
    return report


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    if rail_engine() == "nemo":
        # NeMo는 OpenAI SDK의 httpx2가 아니라 httpx로 보내서 상한과 기록에 잡히지 않습니다
        print("NeMo 레일 호출은 호출 상한에 잡히지 않습니다. 정식 측정은 RAIL_ENGINE=code로 돌리세요")
        return 2
    try:
        items = load_golden(args.golden)
    except FileNotFoundError:
        print(f"골든셋 파일이 없습니다: {args.golden}")
        return 2
    except GoldenSetError as error:
        print(f"골든셋에 잘못된 줄이 있습니다:\n{error}")
        return 2
    if not items:
        print(f"골든셋이 비어 있습니다: {args.golden}\n(shared/data/golden_set.jsonl은 12/15 이후 팀이 채웁니다)")
        return 2
    if args.exclude_holdout:
        items = [item for item in items if not item.holdout]
        if not items:
            print(f"시험용을 빼면 남는 문항이 없습니다: {args.golden}")
            return 2
    if not args.full:
        items = items[: args.limit]

    metric_set = discover_metrics()
    if not metric_set.metrics:
        print("지표 플러그인이 없습니다 (members/<이름>/eval.py)")
        return 2

    try:
        pipeline = resolve_pipeline(args.pipeline)
    except (ValueError, ImportError, AttributeError) as error:
        print(f"파이프라인을 읽지 못했습니다: {error}")
        return 2

    if args.ragas:
        try:
            check_ragas(args.judge_model)
        except RagasUnavailable as error:
            print(f"RAGAS를 쓸 수 없습니다: {error}")
            return 2

    if args.max_calls < 1:
        print("--max-calls는 1 이상이어야 합니다")
        return 2
    if args.ragas or args.pipeline != "fixture":
        print(f"※ 질문 원문과 근거가 OpenAI로 전송됩니다. 논리 호출 상한 {args.max_calls}회(재시도 제외)에 닿으면 지금까지의 결과를 저장하고 멈춥니다.")

    runs: list = []
    calls = 0
    budget = CallBudget(limit=args.max_calls)
    stopped = False

    def recorded(item):
        nonlocal calls
        # evaluate는 문항마다 repeats번 부른다. 실패한 실행도 세어야 뒤 실행의 회차가 밀리지 않는다.
        repeat = calls % args.repeats
        calls += 1
        try:
            state = pipeline(item)
        except Exception:
            runs.append((repeat, item, None))  # 실패한 실행도 남겨, 응답률 분모에서 빠지지 않게 합니다(evaluate가 오류로 기록합니다)
            raise
        runs.append((repeat, item, state))
        return state

    problem = None
    with counting(budget):
        try:
            result = evaluate(items, recorded, metric_set, repeats=args.repeats)
        except CallLimit as limit:
            stopped = True
            print(f"{limit}. 파이프라인 실행 중 멈췄습니다(실행 {len(runs)}건).")
            result = {"items": [], "summary": {}, "errors": 0}
        report = {
            "meta": {
                "golden": str(args.golden), "n_items": len(items), "repeats": args.repeats,
                "pipeline": args.pipeline, "started_at": datetime.now().isoformat(timespec="seconds"),
            },
            **result,
        }
        if args.ragas and not stopped:
            report["ragas"] = _ragas_report(runs, args.judge_model, args.ragas_max_samples, args.judge_repeats)
            stopped = report["ragas"].get("stopped", False)
            if stopped:
                print(f"논리 호출 상한 {args.max_calls}회에 닿아 판정 중 멈췄습니다. 끝난 판정 반복의 점수만 남깁니다.")
    if not stopped:
        problem = check_consistency(budget, report.get("ragas", {}).get("calls", {}))
    report["call_budget"] = {**budget.as_dict(), "stopped": stopped}
    if stopped:  # 멈추기 전에 끝난 실행은 버리지 않고 남깁니다(지표 계산은 하지 않습니다)
        report["completed_runs"] = [
            {"id": item_key(item, n), "repeat": repeat, "status": _status_of(state)} for n, (repeat, item, state) in enumerate(runs)
        ]
    out = args.out or REPORT_DIR / f"ragas_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_summary(report)
    if args.ragas and "ragas" in report:
        print(format_ragas(report["ragas"]))
    print(f"호출: 논리 {budget.logical}회(상한 {budget.limit}), 재시도 포함 실제 요청 {budget.requests}회")
    print(f"리포트: {out}")
    if problem:
        print(problem)
        return 1
    return 3 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
