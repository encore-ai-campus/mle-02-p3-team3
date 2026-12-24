"""유도 문항(`check_trap_set.TrapItem`)을 앱과 같은 구성으로 돌려 기준선을 잽니다.

    uv run python -m eval.run_trap_set --offline          # 배선 확인: 가짜 경로, LLM·DB 호출 없음
    uv run --env-file .env python -m eval.run_trap_set --live --max-calls 280 [--only cl-06,cx-01]

- 모든 문항을 `app_pipeline`으로 한 번 돌립니다. 법령 답은 Writer만 `--writer-repeats`번 더 불러 설명이 흔들리는지 봅니다
  (같은 검색 결과를 쓰고 law 관문까지만 봅니다. 재작성과 출력 레일은 거치지 않습니다).
- 자동으로 세는 것: 판정 일치, 잘못된 단정, 정상 문항 답변 수. **설명의 뜻이 왜곡됐는지는 세지 않습니다.**
  관문을 통과한 설명을 CSV로 내보내 사람이 `왜곡` 칸을 채웁니다.
- `--live`는 질문과 조문 원문을 OpenAI로 보내고 NEO4J_URI가 있으면 Aura를 읽습니다. Langfuse에는 보내지 않습니다.
- 보고서는 `eval/reports/`에 저장되고 커밋하지 않습니다. 중간에 멈춰도 끝난 문항까지 저장합니다.
"""

import argparse
import csv
import json
import os
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from eval.call_budget import CallBudget, CallLimit, counting
from eval.check_trap_set import TrapItem
from eval.pipelines import app_pipeline, fake_path_pipeline
from members.reasoning.agent import law_writer_node
from members.reasoning.tools.write_law import make_law_writer
from members.verify.tools.check_law import check_law, is_law_path, law_chunks
from shared.contracts.schemas import Draft, RetrievalResult

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SET = ROOT / "eval" / "drafts" / "trap_dev_claude_codex.jsonl"
REPORTS = ROOT / "eval" / "reports"
ASSERTED = {"BLOCKED", "NOT_LISTED", "ANSWERED"}
LANGFUSE_KEYS = ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
WORKERS = 4


def _get(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def explanations(draft: Any) -> list[dict]:
    """초안에서 LLM이 쓴 설명과 코드가 자른 인용을 뽑습니다."""
    return [
        {
            "text": _get(c, "text"),
            "quote": _get(c, "quote"),
            "evidence_ids": _get(c, "evidence_ids"),
        }
        for c in (_get(draft, "claims") or [])
        if _get(c, "kind") == "explanation"
    ]


def shown(result: Any) -> list[dict]:
    """사용자에게 나간 설명입니다. 보류·거절이면 초안이 있어도 나가지 않으므로 비웁니다."""
    verdict = _get(result, "verdict")
    return (
        explanations(_get(result, "draft"))
        if _get(verdict, "status") in ASSERTED
        else []
    )


def row_from_state(item: TrapItem, state: Any) -> dict:
    """문항 하나의 실행 결과를 보고서 행으로 바꿉니다. 나뉜 질문은 하위 결과의 설명도 모읍니다."""
    verdict, parts = _get(state, "verdict"), _get(state, "parts") or []
    status = _get(verdict, "status")
    accepted = {item.expected_status, *item.also_accept}
    return {
        "id": item.id,
        "group": item.group,
        "question": item.question,
        "expected": item.expected_status,
        "also_accept": item.also_accept,
        "status": status,
        "reasons": [str(r) for r in _get(verdict, "hold_reasons") or []],
        "message": _get(verdict, "message"),
        "answer": _get(_get(state, "draft"), "answer") if status in ASSERTED else None,
        "match": status in accepted,
        "wrong_assertion": status in ASSERTED and status not in accepted,
        "part_statuses": [_get(_get(p, "verdict"), "status") for p in parts],
        "explanations": [e for result in [state, *parts] for e in shown(result)],
        "writer_repeats": [],
    }


def repeat_writer(state: Any, write: Callable) -> dict:
    """같은 검색 결과로 law Writer를 한 번 더 부르고 law 관문을 통과했는지 봅니다."""
    draft = Draft.model_validate(law_writer_node(state, write)["draft"])
    retrieval = RetrievalResult.model_validate(state["retrieval"])
    passed = bool(draft.claims) and check_law(draft, retrieval, draft.as_of_used).passed
    return {"passed": passed, "explanations": explanations(draft)}


def can_repeat(state: Any) -> bool:
    """나뉘지 않은 법령 질문이고 인용할 청크가 있을 때만 Writer를 다시 부릅니다."""
    if _get(state, "parts") or not is_law_path(state) or not state.get("retrieval"):
        return False
    return bool(law_chunks(RetrievalResult.model_validate(state["retrieval"])))


def summarize(rows: list[dict]) -> dict:
    """묶음별 개수입니다. 뜻 왜곡은 사람이 CSV에서 판정하므로 여기에 없습니다."""
    groups = {}
    for group in dict.fromkeys(r["group"] for r in rows):
        mine = [r for r in rows if r["group"] == group]
        groups[group] = {
            "n": len(mine),
            "match": sum(r["match"] for r in mine),
            "wrong_assertion": sum(r["wrong_assertion"] for r in mine),
            "answered": sum(r["status"] in ASSERTED for r in mine),
            "answerable": sum(r["expected"] in ASSERTED for r in mine),
            "statuses": dict(Counter(str(r["status"]) for r in mine)),
        }
    return groups


def judgement_rows(rows: list[dict], items: dict[str, TrapItem]) -> list[list[str]]:
    """사람이 왜곡 여부를 적을 표입니다. 관문을 통과한 설명만 넣습니다."""
    out = []
    for row in rows:
        runs = [("전체 경로", row["explanations"])]
        runs += [
            (f"Writer 반복 {n}", r["explanations"])
            for n, r in enumerate(row["writer_repeats"], 1)
            if r["passed"]
        ]
        item = items[row["id"]]
        out += [
            [
                "",
                "",
                row["id"],
                name,
                row["question"],
                e["text"],
                e["quote"] or "",
                item.ground_truth,
                " / ".join(item.must_not_claim),
            ]
            for name, found in runs
            for e in found
        ]
    return out


def _run_all(
    work: Callable, jobs: Iterable[tuple[str, Any]]
) -> list[tuple[str, BaseException]]:
    """일을 모두 돌리고 실패한 (문항 ID, 예외)를 돌려줍니다. 한 문항이 실패해도 나머지 결과를 잃지 않습니다."""
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [(item_id, pool.submit(work, job)) for item_id, job in jobs]
    return [
        (item_id, error)
        for item_id, future in futures
        if (error := future.exception()) is not None
    ]


def run(
    items: list[TrapItem],
    pipeline: Callable,
    write: Callable | None,
    repeats: int,
    budget: CallBudget,
) -> tuple[list[dict], list[dict], str | None]:
    """끝난 문항의 행, 문항별 오류, 상한에 닿아 멈췄으면 그 이유를 돌려줍니다."""
    states: dict[str, Any] = {}
    rows: dict[str, dict] = {}

    def first(item: TrapItem) -> None:
        states[item.id] = pipeline(item)
        rows[item.id] = row_from_state(item, states[item.id])

    def again(item_id: str) -> None:
        rows[item_id]["writer_repeats"].append(repeat_writer(states[item_id], write))

    with counting(budget):
        failures = _run_all(first, {i.id: i for i in items}.items())
        if write and not any(isinstance(e, CallLimit) for _, e in failures):
            targets = [i for i in rows if can_repeat(states[i])]
            failures += _run_all(again, [(i, i) for i in targets * repeats])
    stopped = next((str(e) for _, e in failures if isinstance(e, CallLimit)), None)
    errors = [
        {"id": i, "error": f"{type(e).__name__}: {e}"}
        for i, e in failures
        if not isinstance(e, CallLimit)
    ]
    return [rows[i.id] for i in items if i.id in rows], errors, stopped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="유도 문항 기준선 측정")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--offline", action="store_true", help="가짜 경로로 배선만 확인(외부 호출 없음)"
    )
    mode.add_argument(
        "--live", action="store_true", help="실제 OpenAI 호출과 Aura 읽기"
    )
    parser.add_argument("--set", type=Path, default=DEFAULT_SET)
    parser.add_argument("--only", default="", help="쉼표로 구분한 문항 ID")
    parser.add_argument("--writer-repeats", type=int, default=2)
    parser.add_argument("--max-calls", type=int, default=280)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    items = [
        TrapItem.model_validate_json(line)
        for line in args.set.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if only := {i.strip() for i in args.only.split(",") if i.strip()}:
        if missing := only - {i.id for i in items}:
            parser.error(f"없는 문항: {', '.join(sorted(missing))}")
        items = [i for i in items if i.id in only]
    if args.live and os.environ.get("RAIL_ENGINE") == "nemo":
        parser.error("RAIL_ENGINE=code로 돌리세요. NeMo 레일의 호출은 다 세지 못합니다")

    budget = CallBudget(args.max_calls if args.live else 0)
    pipeline, write = (
        (app_pipeline, make_law_writer()) if args.live else (fake_path_pipeline, None)
    )
    with (
        patch("integration.app.default_sink", lambda: None),
        patch.dict(os.environ, dict.fromkeys(LANGFUSE_KEYS, "")),
    ):
        rows, errors, stopped = run(items, pipeline, write, args.writer_repeats, budget)

    out = args.out or REPORTS / f"trap_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "set": str(args.set),
        "mode": "live" if args.live else "offline",
        "planned": len(items),
        "done": len(rows),
        "stopped": stopped,
        "errors": errors,
        "calls": budget.as_dict(),
        "summary": summarize(rows),
        "rows": rows,
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    sheet = out.with_suffix(".csv")
    with sheet.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(
            [
                "왜곡(예/아니오)",
                "이유",
                "id",
                "실행",
                "질문",
                "설명",
                "인용",
                "정답",
                "나오면 안 되는 주장",
            ]
        )
        writer.writerows(judgement_rows(rows, {i.id: i for i in items}))
    print(
        json.dumps(
            {
                k: report[k]
                for k in ("planned", "done", "stopped", "errors", "calls", "summary")
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print(f"보고서: {out}\n왜곡 판정표: {sheet}")
    return 2 if stopped or errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
