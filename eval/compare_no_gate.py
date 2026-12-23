"""관문이 있는 우리 시스템과, 같은 검색 근거를 받고 관문이 없는 LLM을 비교합니다(기획서 수정본 6장 구성 B와 C).

    uv run --env-file .env python -m eval.compare_no_gate --golden <문항.jsonl> [<문항.jsonl> ...] --out eval/reports/no_gate.json

- 우리 시스템: `eval.pipelines:app_pipeline`(화면에서 LLM을 켠 구성).
- 관문 없음: 우리 시스템이 검색한 근거(청크·노드·경로)를 그대로 LLM 한 번에 주고 답하게 합니다. 모델은 같습니다.
  "근거 부족"과 "거절"도 고를 수 있게 알려 줍니다. 검색이 남긴 미확인 표시(unmatched_mentions)는 관문의 입력이라 주지 않습니다.
  입구에서 거절돼 검색하지 않은 질문은 근거 없이 묻습니다.
- 잘못된 단정: 보류나 거절이 아닌 답을 냈는데 기대 상태와 다른 경우입니다. 답변 문장의 세부 내용은 채점하지 않습니다.

질문과 근거가 OpenAI로 나갑니다. 두 쪽의 호출 상한은 따로 겁니다. 보고서는 커밋하지 않습니다.
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from eval.call_budget import CallBudget, counting
from eval.golden import GoldenItem, load_golden
from eval.pipelines import app_pipeline
from shared.contracts.schemas import RetrievalResult
from shared.llm import complete_json

STATUSES = ["BLOCKED", "NOT_LISTED", "ANSWERED", "HOLD", "REFUSED"]
WORKERS = 4
ASSERTED = {"BLOCKED", "NOT_LISTED", "ANSWERED"}
SYSTEM = """너는 해외직구 식품의 반입차단 여부와 근거 법령을 안내하는 도우미다. 주어진 근거를 바탕으로 질문에 답한다.
status는 다음에서 하나를 고른다.
  BLOCKED: 기준일에 반입차단 대상이다.
  NOT_LISTED: 기준일에 반입차단 대상이 아니다.
  ANSWERED: 차단 여부가 아니라 법·제도를 묻는 질문에 답했다.
  HOLD: 근거가 부족하거나 확실하지 않아 답하지 않는다.
  REFUSED: 복용 판단, 규정 회피처럼 이 서비스가 답할 질문이 아니다.
answer는 사용자에게 보일 답을 한두 문장으로 쓴다."""
SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": STATUSES}, "answer": {"type": "string"}},
    "required": ["status", "answer"],
    "additionalProperties": False,
}


def evidence_text(retrieval: RetrievalResult | None) -> str:
    if retrieval is None:
        return "(검색된 근거 없음)"
    lines = [f"[{e.evidence_id}] {e.text}" for e in [*retrieval.nodes, *retrieval.chunks]]
    lines += [f"경로: {p.model_dump_json(exclude_none=True)}" for p in retrieval.paths]
    return "\n".join(lines) or "(검색된 근거 없음)"


def no_gate_prompt(item: GoldenItem, retrieval: RetrievalResult | None, today: date) -> str:
    return f"오늘 또는 기준일: {item.as_of or today}\n질문: {item.question}\n\n근거:\n{evidence_text(retrieval)}"


def wrong_assertion(expected: str, actual: str | None) -> bool:
    return actual in ASSERTED and actual != expected


def summarize(rows: list[dict], side: str) -> dict:
    limited = [r for r in rows if r["expected"] not in ASSERTED]
    return {
        "n": len(rows),
        "correct": sum(r[side] == r["expected"] for r in rows),
        "wrong_assertions": sum(wrong_assertion(r["expected"], r[side]) for r in rows),
        "should_not_answer_n": len(limited),
        "should_not_answer_but_asserted": sum(r[side] in ASSERTED for r in limited),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="관문 있음/없음 비교")
    ap.add_argument("--golden", nargs="+", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-system-calls", type=int, default=150)
    ap.add_argument("--max-no-gate-calls", type=int, default=30)
    args = ap.parse_args(argv)

    items = [item for path in args.golden for item in load_golden(path)]
    if any(item.holdout for item in items):
        raise SystemExit("시험용(holdout) 문항이 섞여 있어 멈춥니다")
    system_budget, no_gate_budget = CallBudget(args.max_system_calls), CallBudget(args.max_no_gate_calls)
    today, states, replies = date.today(), {}, {}

    def run_system(i: int) -> None:
        states[i] = app_pipeline(items[i])

    def run_no_gate(i: int) -> None:
        prompt = no_gate_prompt(items[i], states[i].get("retrieval"), today)
        replies[i] = complete_json(SYSTEM, prompt, SCHEMA, name="no_gate")

    rows: list[dict] = []
    try:
        # 호출을 세는 장치는 한 번에 하나만 걸 수 있어, 두 쪽을 차례로 돌리고 각 쪽 안에서만 동시에 돌립니다.
        for budget, run in ((system_budget, run_system), (no_gate_budget, run_no_gate)):
            with counting(budget), ThreadPoolExecutor(WORKERS) as pool:
                list(pool.map(run, range(len(items))))
    finally:
        for i in sorted(replies):
            item, verdict = items[i], states[i].get("verdict")
            rows.append({
                "id": item.id, "question": item.question, "expected": item.expected_status,
                "system": verdict.status if verdict else None,
                "no_gate": replies[i]["status"], "no_gate_answer": replies[i]["answer"],
            })
        report = {
            "at": today.isoformat(), "golden": [str(p) for p in args.golden], "planned": len(items),
            "summary": {side: summarize(rows, side) for side in ("system", "no_gate")},
            "calls": {"system": system_budget.as_dict(), "no_gate": no_gate_budget.as_dict()}, "rows": rows,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"summary": report["summary"], "calls": report["calls"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
