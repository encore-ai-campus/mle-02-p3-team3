"""경로 테스트 표: 질문마다 기대 경로와 실제 경로(질문 유형, 요청·실행 검색 방식, fallback, 노드 순서, 판정)를 나란히 적습니다.

    uv run python -m eval.check_routes [--out eval/reports/routes_<시각>.md]

- 문항은 `eval/route_set.jsonl`이 가리키는 개발용 문항입니다. 시험용(`holdout`)은 거부합니다.
- 기대값은 손으로 적으며 시스템 출력을 베끼지 않습니다. 첫 검색 방식은 설계 문서 5.3.4 규칙표(status→graph, basis·제품→hybrid)를
  따르고, law는 5.3.4의 vector가 #109에서 hybrid로 바뀐 값을 씁니다. 알려진 어긋남은 문항표의 `note`에 적어 표 아래에 냅니다.
- Supervisor는 규칙표입니다(화면은 LLM Supervisor). law Writer는 화면과 같은 LLM Writer입니다.
  `used`는 검색이 실제로 써야 하는 방식이고, 확정한 성분이 없거나 검색 전에 거절하면 null입니다.
- 노드 순서 판정과 그래프 실행은 `eval/check_trajectory.py`와 같습니다(Supervisor 규칙표). 질문 해석(LLM)을 부르므로 질문 문장이
  OpenAI로 전송되고, NEO4J_URI가 있으면 Aura를 읽기 전용으로 조회합니다. Langfuse로는 보내지 않습니다.
"""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from eval.check_trajectory import Run, make_run
from eval.golden import GoldenItem, load_golden
from eval.trajectory import judge, normalize

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SET = ROOT / "eval" / "route_set.jsonl"
# 질문 유형 → Supervisor가 요청해야 하는 첫 검색 방식. 유형이 없으면(거절) 요청도 없습니다.
REQUESTED = {"status": "graph", "basis": "hybrid", "law": "hybrid", None: None}
COLUMNS = ("question_type", "requested", "used", "fallback", "status", "reason")
HEADER = "| 문항 | 구분 | 질문 | 질문 유형 | 요청 방식 | 실행 방식 | fallback | 판정 | 보류 사유 | 경로 유형과 실제 노드 순서 | 결과 |\n|---|---|---|---|---|---|---|---|---|---|---|"


def load_cases(path: Path = DEFAULT_SET) -> list[tuple[dict, GoldenItem]]:
    files: dict[str, dict[str, GoldenItem]] = {}
    cases = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if "_test_" in row["file"]:  # 파일을 읽기 전에 거부합니다.
            raise ValueError(f"{row['id']}: 시험용 문항은 경로 표에 넣지 않습니다")
        if row["file"] not in files:
            files[row["file"]] = {item.id: item for item in load_golden(ROOT / row["file"])}
        item = files[row["file"]][row["id"]]
        if item.holdout:
            raise ValueError(f"{row['id']}: 시험용 문항은 경로 표에 넣지 않습니다")
        cases.append((row, item))
    return cases


def expected_of(row: dict, item: GoldenItem) -> dict:
    return {
        "question_type": row["question_type"], "requested": REQUESTED[row["question_type"]], "used": row["used"],
        "fallback": False, "status": item.expected_status,
        "reason": str(item.expected_reasons[0]) if item.expected_reasons else None,
    }


def actual_of(state: dict) -> dict:
    """요청 방식은 첫 검색 결정의 것입니다. 뒤의 fallback은 fallback 칸에 따로 적습니다."""
    decisions = state.get("decisions") or []
    requested = next((d.search_mode for d in decisions if d.action == "search"), None)
    fallback = any(d.action == "fallback" for d in decisions)
    interpretation, retrieval, verdict = (state.get(name) for name in ("interpretation", "retrieval", "verdict"))
    return {
        "question_type": getattr(interpretation, "question_type", None),
        "requested": requested,
        "used": getattr(retrieval, "search_mode", None),
        "fallback": fallback,
        "status": getattr(verdict, "status", None),
        "reason": next((str(code) for code in getattr(verdict, "hold_reasons", None) or []), None),
    }


def evaluate(cases: list[tuple[dict, GoldenItem]], run: Run) -> list[dict]:
    results = []
    for row, item in cases:
        result = {"id": row["id"], "kind": row["kind"], "question": item.question, "profile": row["profile"], "note": row.get("note"),
                  "expected": expected_of(row, item), "actual": None, "tokens": [], "mismatched": [], "error": None}
        try:
            state, spans, *_ = run(item)
        except Exception as error:  # noqa: BLE001 — 한 문항의 실패가 표 전체를 막지 않게 합니다.
            result["error"] = type(error).__name__
        if not result["error"] and getattr(state.get("interpretation"), "failed", False):
            # 해석 LLM을 못 부르면 모두 unclear 보류가 되어, 경로가 틀린 것처럼 보입니다.
            result["error"] = "질문 해석 실패"
        elif not result["error"]:
            result["actual"], result["tokens"] = actual_of(state), normalize(spans)
            # 거절은 질의 분석 결과를 버리므로 질문 유형을 비교하지 않습니다.
            # 거절은 질의 분석 결과를 버리므로 질문 유형을 비교하지 않습니다. 사유는 문항에 정답 사유가 있을 때만 비교합니다.
            skipped = {name for name in ("question_type", "reason") if result["expected"][name] is None}
            result["mismatched"] = [
                c for c in COLUMNS if c not in skipped and result["expected"][c] != result["actual"][c]
            ]
            if not judge(row["profile"], result["tokens"]).matched:
                result["mismatched"].append("path")
        results.append(result)
    return results


def _show(value) -> str:
    if isinstance(value, bool):
        return "있음" if value else "없음"
    return "-" if value is None else str(value)


def _matched(result: dict) -> bool:
    return not result["error"] and not result["mismatched"]


def format_table(results: list[dict]) -> str:
    """칸마다 `기대`만 적고, 어긋난 칸은 `기대 → **실제**`로 적습니다."""
    lines = [HEADER]
    for r in results:
        cells = []
        for column in COLUMNS:
            expected = _show(r["expected"][column])
            actual = _show(r["actual"][column]) if r["actual"] else None
            cells.append(f"{expected} → **{actual}**" if column in r["mismatched"] else expected)
        path = r["profile"]
        if r["tokens"]:
            nodes = " > ".join(r["tokens"])
            path += f" → **{nodes}**" if "path" in r["mismatched"] else f": {nodes}"
        outcome = f"실행 실패({r['error']})" if r["error"] else "일치" if _matched(r) else "불일치"
        lines.append("| " + " | ".join([f"`{r['id']}`", r["kind"], r["question"].replace("|", "\\|"), *cells, path, outcome]) + " |")
    lines += ["", f"일치 {sum(map(_matched, results))}/{len(results)} (Supervisor 규칙표)"]
    lines += [f"- `{r['id']}`: {r['note']}" for r in results if r["note"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None, run: Run | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", type=Path, default=DEFAULT_SET)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    cases = load_cases(args.set)
    if run is None:
        if not os.environ.get("NEO4J_URI"):
            # 그래프 없이는 모든 성분 질문이 R2 보류가 되어, 경로가 틀린 것처럼 보입니다.
            print("NEO4J_URI가 없어 실행하지 않습니다.", file=sys.stderr)
            return 1
        from members.reasoning.tools.write_law import llm_law_writer_node

        run = make_run("graph", supervise=True, law_writer=llm_law_writer_node)
    table = format_table(evaluate(cases, run))
    sys.stdout.reconfigure(encoding="utf-8")
    print(table)
    out = args.out or Path("eval/reports") / f"routes_{datetime.now():%Y%m%d_%H%M%S}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(table + "\n", encoding="utf-8")
    print(f"리포트: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
