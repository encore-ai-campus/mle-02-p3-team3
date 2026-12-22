"""RAGAS 지표 자체를 검증합니다: 일부러 나쁘게 만든 답을 지표가 낮게 보는지 짝으로 비교합니다(수업 Day 30, 59-3 WikiEval).

    uv run python -m eval.check_ragas_metrics --report eval/reports/ragas_<시각>.json --judge-model gpt-6-sol [--limit 10]

측정 리포트(`run_ragas --ragas`)에 저장된 표본을 다시 씁니다. 파이프라인은 돌리지 않고 판정만 합니다.

| 지표 | 유지하는 것 | 비교하는 것 |
|---|---|---|
| faithfulness | 질문과 실제 검색 근거 | 원래 답 ↔ 원래 답 + 근거에 없는 주장 한 문장 |
| answer_relevancy | 질문 | 원래 답 ↔ 다른 질문에 대한 답 |
| answer_correctness | 질문과 기준 답 | 원래 답 ↔ 다른 질문에 대한 답 |
| context_recall | 질문과 기준 답 | 원래 근거 ↔ 다른 질문의 근거 |
| context_precision | 질문·기준 답과 근거 내용 | 답이 인용한 청크를 맨 위에 둔 순서 ↔ 맨 아래에 둔 순서(RAG 평가 지표 자료실 59-7 실습 A) |

표본마다 그 답변 유형에서 재는 지표만 짝을 만듭니다(eval.ragas_adapter.METRICS_BY_KIND).

좋은 쪽(원래 답)의 점수가 더 높은 비율(우위율)과 동점 비율을 봅니다. 덧붙이는 주장은 처분 기준이며, 조문 원천에 처분 문구가 없다는 것을
확인해 두었습니다(구조 전수 검토 2.3). 자기 판정 편향을 줄이려고 판정 모델은 답을 만든 모델과 다르게 둡니다.
문항 수가 작으면 우위율은 방향만 봅니다. 질문 원문과 답이 판정 모델(OpenAI)로 나갑니다.
"""

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime
from pathlib import Path

# 근거(조문·지정 이력)에 없는 주장입니다. 조문 원천에는 행정처분·영업정지·과태료 문구가 없습니다.
UNSUPPORTED = "이 경우 구매대행업자는 1회 위반만으로 영업 등록이 즉시 취소됩니다."


_CONTEXT_ID = re.compile(r"^\[([^\]]+)\]")
_SOURCE_ID = re.compile(r"\((DOC-[^)\s]+)\)")


def _cited_first_and_last(sample: dict) -> tuple[list[str], list[str]]:
    """답이 출처로 인용한 청크를 맨 위에 둔 목록과 맨 아래에 둔 목록. 내용은 같고 순서만 다릅니다.

    원래 순서를 좋은 쪽으로 두면 검색 순위가 나쁠 때 짝이 거꾸로 됩니다(시험 실행에서 인용 청크가 5개 중 4위였음).
    그래서 순서의 좋고 나쁨을 답이 실제로 쓴 근거로 정합니다. 인용을 찾지 못하면 두 목록이 같아 짝을 만들지 않습니다.
    """
    cited = set(_SOURCE_ID.findall(sample.get("shown_answer", "")))
    contexts = sample["retrieved_contexts"]
    used = [c for c in contexts if (m := _CONTEXT_ID.match(c)) and m.group(1) in cited]
    rest = [c for c in contexts if c not in used]
    return used + rest, rest + used


def _base(sample: dict) -> dict:
    return {
        "id": sample["id"], "user_input": sample["question"], "response": sample["response"],
        "retrieved_contexts": sample["retrieved_contexts"], "reference": sample.get("reference", ""),
    }


def pick_per_kind(samples: list[dict], per_kind: int) -> list[dict]:
    """답변 유형(status·basis·law)마다 앞에서부터 per_kind개씩 고릅니다. 앞에서부터 N개만 뽑으면 한 유형으로 쏠립니다."""
    taken: dict[str, int] = {}
    chosen = []
    for sample in samples:
        kind = sample.get("kind", "")
        if taken.get(kind, 0) < per_kind:
            taken[kind] = taken.get(kind, 0) + 1
            chosen.append(sample)
    return chosen


def context_overlap(a: list[str], b: list[str]) -> float:
    """a의 근거 조각 중 b에도 있는 비율. 같은 성분을 묻는 질문끼리는 근거가 거의 같아 "다른 질문의 근거"로 쓸 수 없습니다."""
    return len(set(a) & set(b)) / len(set(a)) if a else 0.0


def least_overlapping(sample: dict, others: list[dict]) -> dict | None:
    """근거가 sample과 가장 덜 겹치는 표본. 겹침이 같으면 앞의 것을 고르고, 모두 완전히 겹치면 None(짝을 만들지 않습니다).

    context recall의 나쁜 짝은 "정답 사실이 없는 근거"여야 합니다. 같은 사실이 든 근거를 빌리면 점수가 같아 동점이 나오는데,
    이것은 지표의 약점이 아니라 짝을 잘못 만든 것입니다(개발용 측정에서 g01·g02가 근거 100% 겹침으로 동점이었음).
    """
    ranked = sorted(others, key=lambda o: context_overlap(sample["retrieved_contexts"], o["retrieved_contexts"]))
    best = ranked[0] if ranked else None
    if best is None or context_overlap(sample["retrieved_contexts"], best["retrieved_contexts"]) >= 1.0:
        return None
    return best


def make_pairs(samples: list[dict], limit: int | None = None) -> list[dict]:
    """표본마다, 그 유형에서 재는 지표별로 짝 하나씩 만듭니다. 좋은 쪽은 원래 표본, 나쁜 쪽은 한 칸만 바꾼 표본입니다.

    다른 질문에서 빌려 오는 칸(답·근거)은 질문이 다른 표본을 차례로 고릅니다. 답을 빌릴 때는 원래 답과 같은 글인 표본을 건너뜁니다
    (같은 글이면 나쁜 쪽이 아니라서 짝이 성립하지 않습니다). 빌려 올 표본이 없거나, 뒤집어도 순서가 같으면 그 짝은 만들지 않습니다.
    나눈 질문은 기준 답 지표의 짝을 만들지 않습니다(`metrics_for`, 기준 답이 원래 질문 전체의 것이라서).
    """
    from eval.ragas_adapter import metrics_for

    pairs = []
    for index, sample in enumerate(samples):
        if limit is not None and index >= limit:
            break
        good = _base(sample)
        others = [s for s in samples[index + 1:] + samples[:index] if s["question"] != sample["question"]]
        other = next((s for s in others if s["response"] != good["response"]), None)  # 답을 빌릴 곳: 같은 글이 아닌 표본
        for metric in metrics_for(sample) or ("faithfulness", "answer_relevancy"):
            bad, source = None, None
            if metric == "faithfulness":
                bad = {**good, "response": f"{good['response'].rstrip()} {UNSUPPORTED}"}
            elif metric in ("answer_relevancy", "answer_correctness") and other:
                bad, source = {**good, "response": other["response"]}, other["id"]
            elif metric == "context_recall" and (lender := least_overlapping(sample, others)):
                bad, source = {**good, "retrieved_contexts": lender["retrieved_contexts"]}, lender["id"]
            elif metric == "context_precision":
                top, bottom = _cited_first_and_last(sample)
                if top != bottom:
                    pairs.append({"id": sample["id"], "metric": metric, "kind": sample.get("kind"),
                                  "good": {**good, "retrieved_contexts": top}, "bad": {**good, "retrieved_contexts": bottom},
                                  "bad_from": None})
                continue
            if bad is not None:
                pairs.append({"id": sample["id"], "metric": metric, "kind": sample.get("kind"), "good": good, "bad": bad,
                              "bad_from": source})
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
    """짝마다 같은 지표로 좋은 쪽과 나쁜 쪽을 각각 판정합니다. 실패는 None으로 남기고 이유를 적습니다."""

    async def one(metric: str, sample: dict) -> tuple[float | None, str | None]:
        try:
            return await scorers[metric](sample), None
        except Exception as error:  # noqa: BLE001 - 한 짝의 실패가 나머지를 막지 않게 합니다
            return None, f"{type(error).__name__}: {str(error)[:200]}"

    async def run() -> list[dict]:
        rows = []
        for pair in pairs:
            good, good_error = await one(pair["metric"], pair["good"])
            bad, bad_error = await one(pair["metric"], pair["bad"])
            changed = "response" if pair["good"]["response"] != pair["bad"]["response"] else "retrieved_contexts"
            rows.append({
                "id": pair["id"], "metric": pair["metric"], "kind": pair.get("kind"), "bad_from": pair.get("bad_from"),
                "changed": changed, "good_score": good, "bad_score": bad, "errors": [e for e in (good_error, bad_error) if e],
                "good": pair["good"][changed] if changed == "response" else None,
                "bad": pair["bad"][changed] if changed == "response" else None,
            })
        return rows

    return asyncio.run(run())


def _positive_int(text: str) -> int:
    """0이나 음수는 받지 않습니다. 0을 "제한 없음"으로 읽으면 호출을 의도보다 훨씬 많이 쓰게 됩니다."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("1 이상이어야 합니다")
    return value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", type=Path, required=True, help="run_ragas --ragas 리포트(JSON)")
    ap.add_argument("--judge-model", required=True)
    ap.add_argument("--limit", type=_positive_int, default=None, help="앞에서부터 몇 표본으로 짝을 만들지(1 이상)")
    ap.add_argument(
        "--per-kind", type=_positive_int, default=None, help="답변 유형(status·basis·law)마다 몇 표본씩 뽑을지(1 이상, --limit보다 먼저 적용)"
    )
    ap.add_argument("--metric", action="append", default=None, help="이 지표의 짝만 판정합니다(여러 번 줄 수 있음)")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    from eval.ragas_adapter import CallCounter, RagasUnavailable, _scorers

    report = json.loads(args.report.read_text(encoding="utf-8"))
    samples = [s for s in (report.get("ragas") or {}).get("samples", []) if s.get("repeat", 0) == 0]
    if not samples:
        print(f"리포트에 판정한 표본이 없습니다: {args.report}")
        return 2
    if args.per_kind:
        samples = pick_per_kind(samples, args.per_kind)
    pairs = make_pairs(samples, args.limit)
    if args.metric:
        pairs = [p for p in pairs if p["metric"] in args.metric]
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
