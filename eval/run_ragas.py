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

from eval.golden import DEFAULT_PATH, GoldenSetError, load_golden
from eval.metrics import discover_metrics, evaluate
from eval.pipelines import resolve_pipeline
from eval.ragas_adapter import RagasUnavailable, score_with_ragas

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
    parser.add_argument("--ragas", action="store_true", help="RAGAS 지표도 잽니다 (연결 전)")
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
            score_with_ragas([], judge_model=None)
        except RagasUnavailable as error:
            print(f"RAGAS를 쓸 수 없습니다: {error}")
            return 2

    result = evaluate(items, pipeline, metric_set, repeats=args.repeats)
    report = {
        "meta": {
            "golden": str(args.golden), "n_items": len(items), "repeats": args.repeats,
            "pipeline": args.pipeline, "started_at": datetime.now().isoformat(timespec="seconds"),
        },
        **result,
    }
    out = args.out or REPORT_DIR / f"ragas_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_summary(report)
    print(f"리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
