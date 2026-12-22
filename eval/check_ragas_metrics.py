"""RAGAS 지표 자체를 검증합니다: 일부러 나쁘게 만든 답을 지표가 낮게 보는지 짝으로 비교합니다(수업 Day 30, 59-3 WikiEval).

    uv run python -m eval.check_ragas_metrics --report eval/reports/ragas_<시각>.json --judge-model gpt-6-sol [--limit 10]

측정 리포트(`run_ragas --ragas`)에 저장된 표본을 다시 씁니다. 파이프라인은 돌리지 않고 판정만 합니다.

| 지표 | 유지하는 것 | 비교하는 것 |
|---|---|---|
| faithfulness | 질문과 실제 검색 근거 | 원래 답 ↔ 원래 답 + 근거에 없는 주장 한 문장 |
| answer_relevancy | 질문 | 원래 답 ↔ 다른 질문에 대한 답 |

좋은 쪽(원래 답)의 점수가 더 높은 비율(우위율)과 동점 비율을 봅니다. 덧붙이는 주장은 처분 기준이며, 조문 원천에 처분 문구가 없다는 것을
확인해 두었습니다(구조 전수 검토 2.3). 자기 판정 편향을 줄이려고 판정 모델은 답을 만든 모델과 다르게 둡니다.
문항 수가 작으면 우위율은 방향만 봅니다. 질문 원문과 답이 판정 모델(OpenAI)로 나갑니다.
"""

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

# 근거(조문·지정 이력)에 없는 주장입니다. 조문 원천에는 행정처분·영업정지·과태료 문구가 없습니다.
UNSUPPORTED = "이 경우 구매대행업자는 1회 위반만으로 영업 등록이 즉시 취소됩니다."


def make_pairs(samples: list[dict], limit: int | None = None) -> list[dict]:
    """표본마다 faithfulness 짝 하나, answer relevancy 짝 하나를 만듭니다.

    relevancy의 나쁜 답은 질문이 다른 표본의 답을 차례로 빌려 옵니다. 질문이 모두 같으면 그 짝은 만들지 않습니다.
    """
    chosen = samples[:limit] if limit else samples
    pairs = []
    for index, sample in enumerate(chosen):
        pairs.append({
            "id": sample["id"], "metric": "faithfulness", "kind": sample["kind"], "question": sample["question"],
            "contexts": sample["retrieved_contexts"],
            "good": sample["response"], "bad": f"{sample['response'].rstrip()} {UNSUPPORTED}",
        })
        others = [s for s in samples[index + 1:] + samples[:index] if s["question"] != sample["question"]]
        if others:
            pairs.append({
                "id": sample["id"], "metric": "answer_relevancy", "kind": sample["kind"], "question": sample["question"],
                "contexts": sample["retrieved_contexts"],
                "good": sample["response"], "bad": others[0]["response"], "bad_from": others[0]["id"],
            })
    return pairs


def tally(results: list[dict]) -> dict:
    """지표별 우위율(좋은 쪽이 더 높음)·동점·역전 개수. 판정에 실패한 짝은 따로 셉니다."""
    out: dict[str, dict] = {}
    for row in results:
        cell = out.setdefault(row["metric"], {"n": 0, "good_wins": 0, "ties": 0, "bad_wins": 0, "failed": 0})
        good, bad = row["good_score"], row["bad_score"]
        if good is None or bad is None:
            cell["failed"] += 1
            continue
        cell["n"] += 1
        cell["good_wins" if good > bad else "ties" if good == bad else "bad_wins"] += 1
    for cell in out.values():
        cell["good_win_rate"] = cell["good_wins"] / cell["n"] if cell["n"] else None
        cell["tie_rate"] = cell["ties"] / cell["n"] if cell["n"] else None
    return out


def score_pairs(pairs: list[dict], scorers: dict) -> list[dict]:
    """짝마다 같은 지표로 좋은 답과 나쁜 답을 각각 판정합니다. 실패는 None으로 남기고 이유를 적습니다."""

    async def one(pair: dict, response: str) -> tuple[float | None, str | None]:
        sample = {"id": pair["id"], "user_input": pair["question"], "response": response, "retrieved_contexts": pair["contexts"]}
        try:
            return await scorers[pair["metric"]](sample), None
        except Exception as error:  # noqa: BLE001 - 한 짝의 실패가 나머지를 막지 않게 합니다
            return None, f"{type(error).__name__}: {str(error)[:200]}"

    async def run() -> list[dict]:
        rows = []
        for pair in pairs:
            good, good_error = await one(pair, pair["good"])
            bad, bad_error = await one(pair, pair["bad"])
            rows.append({
                **{k: pair[k] for k in ("id", "metric", "kind") if k in pair}, "bad_from": pair.get("bad_from"),
                "good_score": good, "bad_score": bad, "errors": [e for e in (good_error, bad_error) if e],
                "good": pair["good"], "bad": pair["bad"],
            })
        return rows

    return asyncio.run(run())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", type=Path, required=True, help="run_ragas --ragas 리포트(JSON)")
    ap.add_argument("--judge-model", required=True)
    ap.add_argument("--limit", type=int, default=None, help="앞에서부터 몇 표본으로 짝을 만들지")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    from eval.ragas_adapter import CallCounter, RagasUnavailable, _scorers

    report = json.loads(args.report.read_text(encoding="utf-8"))
    samples = [s for s in (report.get("ragas") or {}).get("samples", []) if s.get("repeat", 0) == 0]
    if not samples:
        print(f"리포트에 판정한 표본이 없습니다: {args.report}")
        return 2
    pairs = make_pairs(samples, args.limit)
    counter = CallCounter()
    try:
        scorers = _scorers(args.judge_model, counter)
    except RagasUnavailable as error:
        print(f"RAGAS를 쓸 수 없습니다: {error}")
        return 2
    results = score_pairs(pairs, scorers)
    summary = tally(results)
    out = args.out or args.report.with_name(f"ragas_validity_{datetime.now():%Y%m%d_%H%M%S}.json")
    out.write_text(
        json.dumps(
            {"meta": {"report": str(args.report), "judge_model": args.judge_model, "pairs": len(pairs), "calls": dict(counter.calls),
                      "unsupported_sentence": UNSUPPORTED},
             "summary": summary, "rows": results},
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )
    for metric, cell in summary.items():
        print(f"{metric:<18} 짝 {cell['n']} 우위 {cell['good_wins']} 동점 {cell['ties']} 역전 {cell['bad_wins']} 실패 {cell['failed']}")
    print(f"호출 {dict(counter.calls)} · 리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
