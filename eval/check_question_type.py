"""질문 해석의 질문 유형(question_type) 분류를 문장 세트로 잽니다.

    uv run python -m eval.check_question_type [--repeat 3] [--out eval/reports/question_type_<시각>.json]

문장 세트(eval/interpretation_set.jsonl)는 구현자가 쓴 것이라 지시문을 맞춰 가며 점수가 오르기 쉽습니다.
구현자가 아닌 사람이 쓴 문장(eval/question_type_independent.jsonl, `--set`으로 지정)으로 다시 확인하기 전에는 최종 성능으로 쓰지 않습니다.

실제 OpenAI를 부르며(키는 shared/llm.py가 .env에서 읽음) 질문 문장이 전송됩니다. 키가 없으면 해석 실패로 셉니다.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

from members.reasoning.tools.interpret_question import (
    Parse,
    interpret_question,
    llm_parse,
)

DEFAULT_SET = Path(__file__).resolve().parent / "interpretation_set.jsonl"
# 구현자가 아닌 사람(종혁)이 지시문을 보지 않고 쓴 문장입니다. 지시문을 고치는 쪽은 이 파일을 열어 보지 않습니다.
INDEPENDENT_SET = Path(__file__).resolve().parent / "question_type_independent.jsonl"
TYPES = ("status", "basis", "law", "unclear")
TODAY = date(2026, 12, 19)  # 시점 해석이 날짜에 흔들리지 않도록 고정합니다. 이 도구는 질문 유형만 잽니다.


def load_set(path: Path = DEFAULT_SET) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        if row["question_type"] not in TYPES:
            raise ValueError(f"{row['id']}: 알 수 없는 question_type {row['question_type']!r}")
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("id가 겹칩니다")
    return rows


def evaluate(rows: list[dict], parse: Parse, repeat: int = 1, workers: int = 8) -> dict:
    """문장마다 repeat번 해석해 정답과 비교합니다. 호출 실패(failed)는 'failed'로 셉니다."""

    def one(row: dict) -> str:
        result = interpret_question(row["question"], parse, today=TODAY)
        return "failed" if result.failed else result.question_type

    jobs = [row for row in rows for _ in range(repeat)]
    with ThreadPoolExecutor(workers) as pool:
        got = list(pool.map(one, jobs))

    per_row: dict[str, list[str]] = {}
    for row, answer in zip(jobs, got, strict=True):
        per_row.setdefault(row["id"], []).append(answer)

    by_type = {t: {"n": 0, "correct": 0} for t in TYPES}
    confusion: Counter = Counter()
    misses = []
    for row in rows:
        answers = per_row[row["id"]]
        expected = row["question_type"]
        by_type[expected]["n"] += len(answers)
        by_type[expected]["correct"] += sum(a == expected for a in answers)
        for a in answers:
            if a != expected:
                confusion[(expected, a)] += 1
        if any(a != expected for a in answers):
            misses.append({"id": row["id"], "question": row["question"], "expected": expected, "answers": answers})

    total = sum(v["n"] for v in by_type.values())
    correct = sum(v["correct"] for v in by_type.values())
    return {
        "sentences": len(rows),
        "repeat": repeat,
        "accuracy": correct / total if total else 0.0,
        "all_repeats_correct": sum(all(a == r["question_type"] for a in per_row[r["id"]]) for r in rows),
        "by_type": by_type,
        # 판정이 필요한 질문(status·basis)을 법·제도 질문(law)으로 본 횟수. 이 경우 Supervisor가 벡터만 고를 수 있습니다.
        "decision_as_law": sum(n for (exp, got_), n in confusion.items() if exp in ("status", "basis") and got_ == "law"),
        "failed": sum(n for (_, got_), n in confusion.items() if got_ == "failed"),
        "confusion": {f"{exp}->{got_}": n for (exp, got_), n in sorted(confusion.items())},
        "misses": misses,
    }


def format_report(report: dict) -> str:
    lines = [
        (
            f"문장 {report['sentences']}개 x {report['repeat']}회: 정확도 {report['accuracy']:.1%}, "
            f"모든 회차 정답 {report['all_repeats_correct']}/{report['sentences']}, 호출 실패 {report['failed']}회"
        ),
        f"판정 질문(status·basis)을 법·제도(law)로 본 횟수: {report['decision_as_law']}",
    ]
    for t, v in report["by_type"].items():
        if v["n"]:
            lines.append(f"  {t:8s} {v['correct']}/{v['n']}")
    if report["confusion"]:
        lines.append("혼동: " + ", ".join(f"{k} {n}" for k, n in report["confusion"].items()))
    lines += [f"  {m['id']} 기대 {m['expected']} → {','.join(m['answers'])} | {m['question']}" for m in report["misses"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None, parse: Callable | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", type=Path, default=DEFAULT_SET)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    report = evaluate(load_set(args.set), parse or llm_parse, args.repeat)
    sys.stdout.reconfigure(encoding="utf-8")
    print(format_report(report))
    out = args.out or Path("eval/reports") / f"question_type_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
