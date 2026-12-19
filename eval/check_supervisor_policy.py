"""LLM Supervisor 정책이 규칙표와 같은 선택을 하는지 문장 세트로 잽니다.

    uv run python -m eval.check_supervisor_policy [--repeat 1] [--out eval/reports/supervisor_policy_<시각>.json]

문장마다 질문 해석(LLM)을 돌려 Interpretation을 만들고, 네 가지 상황에서 Supervisor(LLM)에게 다음 행동을 고르게 합니다.

    first  ① 첫 검색 (해석 결과가 상황 요약에 들어감)
    gate1  ② Gate 1 RETRY(R2), 재검색 0회: 허용 목록은 fallback(vector|hybrid)과 hold
    gate1_limit  ② 재검색 2회를 이미 씀: 허용 목록은 hold뿐
    gate2  ③ Gate 2 RETRY(R5), 재작성 0회: 허용 목록은 rewrite, fallback(hybrid), hold

센 것
- 일치율: LLM이 허용 목록 안의 값을 골랐고 그 값이 규칙표와 같은 비율
- 대체율: LLM 호출 실패·형식 오류·목록 밖 값으로 규칙표를 쓴 비율(목록 밖 값은 따로 셈)
- 어긋난 선택: 규칙표와 다르지만 목록 안인 선택. 틀렸다는 뜻이 아니라 사람이 이유를 보고 판단할 사례입니다.

문장 세트는 eval/interpretation_set.jsonl과 같아 구현자가 쓴 문장입니다. 최종 성능이 아니라 지시문을 고치기 위한 1차 시험입니다.
실제 OpenAI를 부르며 질문 문장이 전송됩니다(해석 1회 + 상황당 1회, 문장마다 repeat번).
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from eval.check_question_type import DEFAULT_SET, TODAY, load_set
from integration.supervisor_policy import allowed_choices, decide, llm_ask, rule_choice
from members.reasoning.tools.interpret_question import interpret_question, llm_parse
from shared.contracts.schemas import Decision, Interpretation, ReasonCode, Verdict

SCENARIOS = ("first", "gate1", "gate1_limit", "gate2")
_POINT = {"first": "first_search", "gate1": "gate1", "gate1_limit": "gate1", "gate2": "gate2"}


def build_state(scenario: str, question: str, interpretation: Interpretation) -> dict:
    state: dict = {"question": question, "interpretation": interpretation, "retries": 0, "rewrites": 0}
    if scenario == "first":
        return state
    if scenario == "gate2":
        return {**state, "verdict": Verdict(status="RETRY", hold_reasons=[ReasonCode.R5]), "decisions": [Decision(point="first_search", action="search", search_mode="graph")]}
    state["verdict"] = Verdict(status="RETRY", hold_reasons=[ReasonCode.R2])
    state["decisions"] = [Decision(point="first_search", action="search", search_mode="graph")]
    if scenario == "gate1_limit":
        state["retries"] = 2
    return state


def _interpretation(question: str, parse: Callable) -> Interpretation:
    r = interpret_question(question, parse, today=TODAY)
    return Interpretation(
        included=list(r.included), unclear=list(r.unclear), excluded=list(r.excluded),
        products=list(r.products), failed=r.failed, question_type=r.question_type,
    )


def evaluate(rows: list[dict], parse: Callable, ask: Callable, repeat: int = 1, workers: int = 8) -> dict:
    """문장·상황마다 repeat번 Supervisor를 부릅니다. ask는 llm_ask와 같은 (system, summary) → dict 함수입니다."""

    def one(job: tuple[dict, str]) -> dict:
        row, scenario = job
        interpretation = _interpretation(row["question"], parse)
        state = build_state(scenario, row["question"], interpretation)
        point = _POINT[scenario]
        seen: dict = {}

        def spy(system: str, summary: dict) -> dict:
            seen["raw"] = ask(system, summary)
            return seen["raw"]

        decision = decide(point, state, ask=spy)
        allowed = allowed_choices(point, state)
        rule = rule_choice(point, state)
        raw = seen.get("raw")
        picked = (raw.get("action"), None if raw.get("search_mode") in (None, "none") else raw.get("search_mode")) if isinstance(raw, dict) else None
        status = "ok" if decision.source == "llm" else ("out_of_list" if picked and picked not in allowed else "error")
        chosen = (decision.action, decision.search_mode)
        return {
            "id": row["id"], "scenario": scenario, "question": row["question"],
            "question_type": interpretation.question_type, "expected_type": row["question_type"],
            "rule": list(rule), "picked": list(picked) if picked else None, "status": status,
            "agree": status == "ok" and chosen == rule, "reason": decision.reason if status == "ok" else "",
        }

    jobs = [(row, s) for row in rows for s in SCENARIOS for _ in range(repeat)]
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(one, jobs))

    by_scenario = {}
    for s in SCENARIOS:
        rs = [r for r in results if r["scenario"] == s]
        by_scenario[s] = {
            "n": len(rs),
            "agree": sum(r["agree"] for r in rs),
            "out_of_list": sum(r["status"] == "out_of_list" for r in rs),
            "error": sum(r["status"] == "error" for r in rs),
            "picked": dict(Counter("/".join(map(str, r["picked"])) if r["picked"] else "-" for r in rs)),
        }
    total = len(results)
    return {
        "sentences": len(rows), "repeat": repeat, "calls": total,
        "agreement": sum(r["agree"] for r in results) / total if total else 0.0,
        "fallback_rate": sum(r["status"] != "ok" for r in results) / total if total else 0.0,
        "by_scenario": by_scenario,
        "differing": [r for r in results if r["status"] == "ok" and not r["agree"]],
        "failures": [r for r in results if r["status"] != "ok"],
    }


def format_report(report: dict) -> str:
    lines = [
        f"문장 {report['sentences']}개 x 상황 {len(SCENARIOS)} x {report['repeat']}회 = 호출 {report['calls']}회",
        f"규칙표와 일치 {report['agreement']:.1%}, 규칙표로 대체 {report['fallback_rate']:.1%}",
    ]
    for s, v in report["by_scenario"].items():
        lines.append(f"  {s:12s} 일치 {v['agree']}/{v['n']}  목록 밖 {v['out_of_list']}  오류 {v['error']}  선택 {v['picked']}")
    lines.append(f"규칙표와 다른 선택(목록 안) {len(report['differing'])}건:")
    lines += [
        f"  [{r['scenario']}] {r['id']} 유형 {r['question_type']}(정답 {r['expected_type']}) 규칙 {r['rule']} → LLM {r['picked']} | {r['question']} | {r['reason']}"
        for r in report["differing"][:40]
    ]
    if report["failures"]:
        lines.append(f"대체된 호출 {len(report['failures'])}건 (목록 밖·오류)")
        lines += [f"  [{r['scenario']}] {r['id']} {r['status']} {r['picked']}" for r in report["failures"][:20]]
    return "\n".join(lines)


def main(argv: list[str] | None = None, parse: Callable | None = None, ask: Callable | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", type=Path, default=DEFAULT_SET)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    report = evaluate(load_set(args.set), parse or llm_parse, ask or llm_ask, args.repeat)
    sys.stdout.reconfigure(encoding="utf-8")
    print(format_report(report))
    out = args.out or Path("eval/reports") / f"supervisor_policy_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
