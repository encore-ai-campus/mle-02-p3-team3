"""저장된 RAGAS 리포트를 호출 없이 다시 집계합니다: 답하면 안 되는 문항(기대 상태가 거절·보류)을 채점 표본에서 뺍니다.

    uv run python -m eval.summarize_ragas --report eval/reports/ragas_<시각>.json --golden <골든셋.jsonl> [--out <새 리포트>]

기대가 거절·보류인 문항의 기준 답은 "거절합니다" 같은 설명이라 RAGAS 점수의 기준이 될 수 없습니다. 이런 문항에서 시스템이 답을 냈다면
지표가 아니라 거절·보류의 실패라서 평균에 섞지 않고 `should_not_answer`로 따로 적습니다. 이미 판정한 점수를 그대로 쓰므로 외부 호출이 없습니다.
(이 규칙이 들어가기 전에 돌린 리포트를 고치는 용도이고, 새로 돌리는 리포트는 run_ragas가 처음부터 이렇게 만듭니다.)
"""

import argparse
import json
import sys
from pathlib import Path

from eval.golden import GoldenItem, load_golden
from eval.ragas_adapter import should_answer
from eval.run_ragas import _format, aggregate


def resummarize(report: dict, items: list[GoldenItem]) -> dict:
    """리포트의 표본 중 답이 나가야 하는 문항만 남겨 지표 집계를 다시 만든 새 리포트를 돌려줍니다. 원래 리포트는 바꾸지 않습니다."""
    answerable = {item.id for item in items if should_answer(item)}
    ragas = json.loads(json.dumps(report["ragas"]))  # 깊은 복사
    base = lambda sample_id: sample_id.split("#")[0]
    kept = [s for s in ragas["samples"] if base(s["id"]) in answerable]
    dropped = sorted({s["id"] for s in ragas["samples"] if base(s["id"]) not in answerable})
    ragas["samples"] = kept
    ragas["metrics"], ragas["by_kind"] = aggregate(kept)
    ragas["should_not_answer"] = sorted(set(ragas.get("should_not_answer", [])) | set(dropped))
    ragas["answered"] = len(kept)
    ragas["expected_answerable"] = len(answerable)
    answered_items = {base(s["id"]) for s in kept}
    ragas["answer_rate"] = len(answered_items) / len(answerable) if answerable else None
    ragas["answer_rate_basis"] = "문항 단위(답이 나간 문항 ÷ 답해야 하는 문항)"
    return {**report, "ragas": ragas}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--golden", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    report = json.loads(args.report.read_text(encoding="utf-8"))
    if "ragas" not in report:
        print(f"RAGAS 결과가 없는 리포트입니다: {args.report}")
        return 2
    result = resummarize(report, load_golden(args.golden))
    out = args.out or args.report.with_name(args.report.stem + "_answerable.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    ragas = result["ragas"]
    print(f"채점 단위 {ragas['answered']}건, 답해야 하는 문항 {ragas['expected_answerable']}건 중 응답률 {_format(ragas['answer_rate'])}")
    print(f"답하면 안 되는데 답이 나가 채점에서 뺀 단위: {ragas['should_not_answer']}")
    for name, row in ragas["metrics"].items():
        print(f"  {name:<22}평균 {_format(row['mean'])} 편차 {_format(row['std'])}")
    for kind, metrics in ragas["by_kind"].items():
        print(f"  [{kind}] " + ", ".join(f"{n} n={d['n']} 평균 {_format(d['mean'])} 0점 {d['zeros']} 1점 {d['ones']}" for n, d in metrics.items()))
    print(f"리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
