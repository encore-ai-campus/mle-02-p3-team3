"""질문 분해를 개발용 문항(eval/decompose_set.jsonl)으로 재어 봅니다.

    uv run python -m eval.measure_decompose --fake                      # 가짜 LLM(호출 0회): 스크립트 확인용
    uv run python -m eval.measure_decompose --live [--repeat 3] [--max-calls 80] [--only s1,n2]

무엇을 재나
- 나눠야 하는 질문(expect=split)을 2개 이상으로 나누고 각 하위 질문이 정답 열쇠말(covers)을 하나씩 나눠 갖는지.
- 나누면 안 되는 질문(expect=single)을 한 개로 두는지(과분해율).
- 분해가 코드 검사(원문에 없는 이름·숫자 금지)에서 버려진 횟수. 버려진 건 원문 한 개로 처리되어 해가 없지만, 많으면 검사나 지시문을 봅니다.
판정은 하지 않습니다. 하위 질문마다 기존 그래프를 돌리는 부분은 이 스크립트가 아닙니다.

실제 호출(--live)은 질문 문장을 OpenAI로 보냅니다. --max-calls를 넘기면 그 시점에 멈춥니다(기본 80).
보고서는 eval/reports/에 JSON으로 저장되고 커밋하지 않습니다.
"""

import argparse
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from members.reasoning.tools.decompose_question import (
    Decomposition,
    decompose_question,
    llm_complete,
    parts_stay_within_question,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SET = ROOT / "eval" / "decompose_set.jsonl"


class CallLimit(BaseException):
    """--max-calls에 닿았습니다."""


def load_set(path: Path = DEFAULT_SET) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def covers_parts(parts: list[str], covers: list[list[str]]) -> bool:
    """열쇠말 묶음마다 서로 다른 하위 질문 하나가 그 묶음의 말을 모두 담고 있어야 합니다(순서 무관)."""
    groups = [[k.replace(" ", "") for k in group] for group in covers]
    texts = [p.replace(" ", "") for p in parts]
    used: set[int] = set()

    def assign(i: int) -> bool:
        if i == len(groups):
            return True
        for j, text in enumerate(texts):
            if j not in used and all(k in text for k in groups[i]):
                used.add(j)
                if assign(i + 1):
                    return True
                used.discard(j)
        return False

    return assign(0)


def score(item: dict, parts: list[str], raw_parts: list[str] | None) -> dict:
    split = len(parts) >= 2
    if item["expect"] == "split":
        ok = split and len(parts) == len(item["covers"]) and covers_parts(parts, item["covers"])
    else:
        ok = not split
    rejected = bool(raw_parts) and len(raw_parts) >= 2 and not split
    return {"id": item["id"], "expect": item["expect"], "ok": ok, "parts": parts, "rejected_by_check": rejected}


def fake_complete(system: str, question: str) -> dict:
    """스크립트 확인용입니다. 물음표로 끝나는 문장이 둘 이상이면 그 문장들로 나눕니다."""
    sentences = [s.strip() + "?" for s in question.split("?") if s.strip()]
    return {"parts": sentences if len(sentences) > 1 else [question]}


def run(items: list[dict], complete: Callable[[str, str], dict], repeat: int) -> list[dict]:
    results = []
    raw: list[str] = []  # 마지막 호출에서 LLM이 낸 하위 질문(코드 검사 전)

    def spy(system: str, question: str) -> dict:
        response = complete(system, question)
        try:
            raw[:] = Decomposition.model_validate(response).parts
        except ValueError:
            raw[:] = []
        return response

    for item in items:
        for round_no in range(1, repeat + 1):
            raw.clear()
            parts = decompose_question(item["question"], spy)
            result = score(item, parts, raw)
            result["round"] = round_no
            result["raw_valid"] = bool(raw) and parts_stay_within_question(item["question"], raw)
            results.append(result)
    return results


def summarize(results: list[dict]) -> dict:
    split = [r for r in results if r["expect"] == "split"]
    single = [r for r in results if r["expect"] == "single"]
    per_item: dict[str, list[bool]] = {}
    for r in results:
        per_item.setdefault(r["id"], []).append(r["ok"])
    return {
        "split_ok": f"{sum(r['ok'] for r in split)}/{len(split)}",
        "single_ok": f"{sum(r['ok'] for r in single)}/{len(single)}",
        "over_split": sum(not r["ok"] for r in single),
        "rejected_by_check": sum(r["rejected_by_check"] for r in results),
        "stable_items": f"{sum(len(set(v)) == 1 for v in per_item.values())}/{len(per_item)}",
        "failed_items": sorted({r['id'] for r in results if not r['ok']}),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fake", action="store_true", help="가짜 LLM(호출 0회)")
    mode.add_argument("--live", action="store_true", help="실제 OpenAI 호출(질문 전송)")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--max-calls", type=int, default=80)
    parser.add_argument("--only", default="", help="쉼표로 구분한 문항 ID만 실행")
    parser.add_argument("--set", type=Path, default=DEFAULT_SET)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    items = load_set(args.set)
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        items = [item for item in items if item["id"] in wanted]
    repeat = 1 if args.fake else args.repeat

    calls = 0
    started = time.time()

    def counted(system: str, question: str) -> dict:
        nonlocal calls
        if calls >= args.max_calls:
            raise CallLimit
        calls += 1
        return llm_complete(system, question)

    complete = fake_complete if args.fake else counted
    try:
        results = run(items, complete, repeat)
    except CallLimit:
        print(f"호출 상한 {args.max_calls}회에 닿아 멈췄습니다.", file=sys.stderr)
        return 3
    summary = summarize(results)
    print(json.dumps({"mode": "fake" if args.fake else "live", "calls": calls, "seconds": round(time.time() - started, 1), **summary}, ensure_ascii=False, indent=2))
    out = args.out or ROOT / "eval" / "reports" / f"decompose_{'fake' if args.fake else 'live'}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"보고서: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
