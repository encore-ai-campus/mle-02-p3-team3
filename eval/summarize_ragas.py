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
from eval.ragas_adapter import REFERENCE_METRICS, item_key, should_answer
from eval.run_ragas import aggregate, format_ragas


def resummarize(report: dict, items: list[GoldenItem]) -> dict:
    """리포트의 표본 중 답이 나가야 하는 문항만 남겨 지표 집계를 다시 만든 새 리포트를 돌려줍니다. 원래 리포트는 바꾸지 않습니다."""
    answerable = {item_key(item, index) for index, item in enumerate(items) if should_answer(item)}
    ragas = json.loads(json.dumps(report["ragas"]))  # 깊은 복사
    base = lambda sample_id: sample_id.split("#")[0]
    kept = [s for s in ragas["samples"] if base(s["id"]) in answerable]
    dropped = sorted({s["id"] for s in ragas["samples"] if base(s["id"]) not in answerable})
    for row in kept:
        if "#" in row["id"]:  # 나눈 질문: 기준 답은 원래 질문 전체의 것이라 기준 답 지표는 하위 질문 하나에서 의미가 없습니다
            for name in REFERENCE_METRICS & set(row["scores"]):
                row["scores"][name] = [None] * len(row["scores"][name])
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
    print(format_ragas(ragas))
    print(f"리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
