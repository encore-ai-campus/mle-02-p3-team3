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
    score_with_ragas,
)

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
    parser.add_argument("--ragas-max-samples", type=int, default=200, help="판정할 답변 수 상한(판정 반복 포함). 넘으면 판정하지 않습니다")
    parser.add_argument(
        "--judge-repeats", type=int, default=1,
        help="같은 답을 판정만 다시 하는 횟수(권장 3). 파이프라인 반복(--repeats)과 따로 셉니다",
    )
    parser.add_argument("--out", type=Path, default=None, help="리포트 JSON 경로")
    return parser.parse_args(argv)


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
    """
    per_repeat: dict[str, list[float]] = {}
    by_kind: dict[str, dict[str, list[float]]] = {}
    batches: dict[int, list[dict]] = {}
    for row in rows:
        batches.setdefault(row.get("repeat", 0), []).append(row)
        for name, values in row["scores"].items():
            by_kind.setdefault(row["kind"], {}).setdefault(name, []).extend(v for v in values if v is not None)
    for _, batch in sorted(batches.items()):
        names = {name for row in batch for name in row["scores"]}
        judge_repeats = max((len(values) for row in batch for values in row["scores"].values()), default=0)
        for repeat in range(judge_repeats):
            for name in sorted(names):
                scored = [row["scores"][name][repeat] for row in batch if repeat < len(row["scores"].get(name, [])) and row["scores"][name][repeat] is not None]
                if scored:
                    per_repeat.setdefault(name, []).append(mean(scored))
    metrics = {
        name: {"per_repeat_mean": means, "mean": mean(means), "std": stdev(means) if len(means) > 1 else None}
        for name, means in per_repeat.items()
    }
    distribution = {
        kind: {name: _distribution(values) for name, values in found.items() if values} for kind, found in sorted(by_kind.items())
    }
    return metrics, distribution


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
    batches = [build_samples([i for i, _ in rows], [s for _, s in rows]) for _, rows in sorted(repeats.items())]
    statuses: dict[str, int] = {}
    for _, rows in sorted(repeats.items()):
        for status, count in final_statuses([i for i, _ in rows], [s for _, s in rows]).items():
            statuses[status] = statuses.get(status, 0) + count
    audit = {"expected_answerable": 0, "should_not_answer": []}
    for _, rows in sorted(repeats.items()):
        found = answer_audit([i for i, _ in rows], [s for _, s in rows])
        audit["expected_answerable"] += found["expected_answerable"]
        audit["should_not_answer"] += found["should_not_answer"]
    answered = sum(map(len, batches))
    total = answered * judge_repeats
    report = {
        "meta": _reproduction_meta(judge_model, judge_repeats) if scorers is None else {"judge_model": judge_model},
        "judge_model": judge_model,
        "runs": len(runs),
        "statuses": statuses,
        "answered": answered,
        # 응답률: 답이 나가야 하는 단위 중 실제로 답이 나간 비율. 나가면 안 되는데 나간 단위는 따로 적습니다(RAGAS 평균에 섞지 않음).
        "expected_answerable": audit["expected_answerable"],
        "answer_rate": answered / audit["expected_answerable"] if audit["expected_answerable"] else None,
        "should_not_answer": audit["should_not_answer"],
        "metrics": {},
        "by_kind": {},
        "samples": [],
        "errors": [],
        "calls": {},
    }
    if total > max_samples:
        report["errors"].append(f"판정 {total}건(답변 {answered} x 판정 {judge_repeats}회)이 상한 {max_samples}건을 넘어 판정하지 않았습니다")
        return report
    counter = CallCounter()
    for batch_index, samples in enumerate(batches):
        rows = {
            sample["id"]: {"id": sample["id"], "kind": sample["kind"], "status": sample["status"], "repeat": batch_index,
                           "question": sample["user_input"], "response": sample["response"], "shown_answer": sample["shown_answer"], "reference": sample["reference"],
                           "retrieved_contexts": sample["retrieved_contexts"], "scores": {}}
            for sample in samples
        }
        for _ in range(judge_repeats):
            result = score_with_ragas(samples, judge_model, scorers=scorers, counter=counter)
            report["errors"].extend(result["errors"])
            for name, values in result["scores"].items():
                for sample, value in zip(samples, values, strict=True):
                    rows[sample["id"]]["scores"].setdefault(name, []).append(value)
        report["samples"].extend(rows.values())
    report["metrics"], report["by_kind"] = aggregate(report["samples"])
    report["calls"] = dict(counter.calls)
    return report


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    sys.stdout.reconfigure(encoding="utf-8")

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

    runs: list = []
    calls = 0

    def recorded(item):
        nonlocal calls
        # evaluate는 문항마다 repeats번 부른다. 실패한 실행도 세어야 뒤 실행의 회차가 밀리지 않는다.
        repeat = calls % args.repeats
        calls += 1
        state = pipeline(item)
        runs.append((repeat, item, state))
        return state

    result = evaluate(items, recorded, metric_set, repeats=args.repeats)
    report = {
        "meta": {
            "golden": str(args.golden), "n_items": len(items), "repeats": args.repeats,
            "pipeline": args.pipeline, "started_at": datetime.now().isoformat(timespec="seconds"),
        },
        **result,
    }
    if args.ragas:
        report["ragas"] = _ragas_report(runs, args.judge_model, args.ragas_max_samples, args.judge_repeats)
    out = args.out or REPORT_DIR / f"ragas_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_summary(report)
    if args.ragas:
        ragas = report["ragas"]
        rate = ragas["answer_rate"]
        print(
            f"RAGAS 판정 {ragas['judge_model']}: 실행 {ragas['runs']}건, 채점한 단위 {ragas['answered']}건"
            f"(답해야 하는 {ragas['expected_answerable']}건 중 응답률 {_format(rate)}), 판정 실패 {len(ragas['errors'])}건, 호출 {ragas['calls']}"
        )
        if ragas["should_not_answer"]:
            print(f"  답하면 안 되는데 답이 나간 단위(채점에서 뺌): {ragas['should_not_answer']}")
        print(f"  최종 상태: {ragas['statuses']}")
        for name, row in ragas["metrics"].items():
            print(f"  {name:<22}평균 {_format(row['mean'])} 편차 {_format(row['std'])} (판정 반복별 평균 {len(row['per_repeat_mean'])}개)")
        for kind, metrics in ragas["by_kind"].items():
            cells = ", ".join(
                f"{name} n={d['n']} 평균 {_format(d['mean'])} 0점 {d['zeros']} 1점 {d['ones']}" for name, d in metrics.items()
            )
            print(f"  [{kind}] {cells}")
    print(f"리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
