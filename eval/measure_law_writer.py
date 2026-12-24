"""law Writer(LLM)를 실제 관문(L1~L8)에 통과시켜 답변율·반려 사유·위치 유효율을 잽니다.

    uv run python -m eval.measure_law_writer --fake                       # 가짜 LLM(호출 0회): 스크립트 확인용
    uv run python -m eval.measure_law_writer --live [--repeat 3] [--max-calls 120] [--only l1,l2]

무엇을 하나
- eval/law_writer_set.jsonl의 문항마다 청크 5개를 골라 Writer에 줍니다. 검색은 아직 없어서 로컬에서 만든 법령 청크 125개
  (members.search.tools.load_chunks.build_plan, DB 연결 없음)에서 글자 겹침으로 고릅니다. 정답 청크가 있는 문항은 정답 청크(최대 3개)를 넣고
  나머지는 겹침이 큰 다른 청크로 채웁니다. 정답이 없는 문항(expect=none)은 겹침 상위 5개입니다. 5개의 순서는 문항별로 고정된 난수로 섞습니다.
- 그래프의 law 경로(Gate 1 → law_writer → Gate 2 → 출력 레일, 재작성 1회)를 실제 코드로 돌립니다. 해석과 검색만 가짜입니다.
- 정답 청크를 인용했는지, 정답이 없는 문항에서 억지로 답하지 않는지를 셉니다. 설명이 인용의 뜻을 넘는지는 코드로 못 보므로
  ANSWERED가 난 답변을 보고서에 모두 적습니다(사람이 읽고 판정).

원천 `shared/data/raw/law/articles.json`이 있어야 합니다(gitignore라 새 체크아웃에는 없습니다).

실제 호출(--live)은 질문 문장과 공개된 법령 조문 원문을 OpenAI로 보냅니다. --max-calls를 넘기면 그 시점에 멈춥니다(기본 120).
보고서는 eval/reports/에 JSON으로 저장되고 커밋하지 않습니다.
"""

import argparse
import json
import random
import sys
import time
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from functools import partial
from pathlib import Path

from integration.supervisor import build_graph, initial_state
from integration.tracing import run_traced
from members.reasoning.agent import law_writer_node
from members.reasoning.tools.write_law import (
    LawPicks,
    claims_from_picks,
    llm_complete,
    make_law_writer,
)
from members.search.tools.chunk_law import build_chunks
from members.verify.agent import gate1_node, gate2_node
from shared.contracts.schemas import Draft, Evidence, Interpretation, RetrievalResult
from shared.graph.law import ARTICLES, build_law

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SET = ROOT / "eval" / "law_writer_set.jsonl"
AS_OF = date(2026, 12, 20)
CONTEXT_CHUNKS = 5  # 지난 측정과 비교하려고 고정합니다. Writer의 상한(MAX_CHUNKS_IN_PROMPT)을 따르지 않습니다.
GOLD_IN_CONTEXT = 3
POSITION_VALID_TARGET = 0.8  # 이보다 낮으면 위치 방식을 문구 방식으로 바꾸는 것을 검토합니다(계획).


class CallLimit(BaseException):
    """--max-calls에 닿았습니다."""


def load_set(path: Path = DEFAULT_SET) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_evidence() -> tuple[list[Evidence], dict[str, tuple]]:
    """청크 125개를 Evidence로 바꾸고, 청크 ID → (법령, 조, 항, 호)를 함께 돌려줍니다."""
    versions = {v.version_id: v for v in build_law(ARTICLES)[1]}
    evidence, keys = [], {}
    for chunk in build_chunks(ARTICLES):
        version = versions[chunk.version_id]
        evidence.append(
            Evidence(
                evidence_id=chunk.doc_id,
                source="law_article",
                text=chunk.text,
                url=chunk.url,
                effective_date=version.effective_from,
                node_id=chunk.version_id,
            )
        )
        keys[chunk.doc_id] = (chunk.law_name, chunk.article, chunk.paragraph, chunk.item)
    return evidence, keys


def _grams(text: str) -> set[str]:
    text = "".join(ch for ch in text if ch.isalnum())
    return {text[i : i + 2] for i in range(len(text) - 1)}


def overlap(question: str, chunk: Evidence) -> int:
    return len(_grams(question) & _grams(chunk.text))


def gold_ids(item: dict, keys: dict[str, tuple]) -> set[str]:
    wanted = {(g["law"], g["article"], g["paragraph"], g["item"]) for g in item["gold"]}
    return {evidence_id for evidence_id, key in keys.items() if key in wanted}


def pick_context(item: dict, evidence: list[Evidence], keys: dict[str, tuple]) -> list[Evidence]:
    gold = gold_ids(item, keys)
    by_overlap = sorted(evidence, key=lambda c: (-overlap(item["question"], c), c.evidence_id))
    chosen = [c for c in by_overlap if c.evidence_id in gold][:GOLD_IN_CONTEXT]
    chosen += [c for c in by_overlap if c.evidence_id not in {x.evidence_id for x in chosen}][: CONTEXT_CHUNKS - len(chosen)]
    random.Random(item["id"]).shuffle(chosen)
    return chosen


def fake_complete(system: str, user: str) -> dict:
    """호출 0회 확인용: 첫 청크의 첫 문장 조각을 그대로 인용하고 짧게 풀어 씁니다."""
    chunk_id = user.split("[chunk_id=", 1)[1].split("]", 1)[0]
    return {"answerable": True, "picks": [{"chunk_id": chunk_id, "from_segment": 0, "to_segment": 0, "explanation": "해당 조문에 규정되어 있습니다."}]}


class Recorder:
    """Writer가 부른 LLM 호출을 기록하고 호출 상한을 지킵니다."""

    def __init__(self, complete: Callable[[str, str], dict], budget: list[int]):
        self.complete, self.budget, self.calls = complete, budget, []

    def __call__(self, system: str, user: str) -> dict:
        if self.budget[0] <= 0:
            raise CallLimit("호출 상한")
        self.budget[0] -= 1
        started = time.perf_counter()
        try:
            raw = self.complete(system, user)
            error = None
        except Exception as exc:  # noqa: BLE001
            raw, error = None, type(exc).__name__
        self.calls.append({"seconds": round(time.perf_counter() - started, 2), "raw": raw, "error": error})
        if error:
            raise RuntimeError(error)
        return raw


def run_one(item: dict, context: list[Evidence], recorder: Recorder) -> dict:
    retrieval = RetrievalResult(entities=[], match_tier=None, chunks=context, nodes=[], paths=[])
    writer = make_law_writer(recorder)
    graph = build_graph(
        {
            "interpret": lambda s: {"interpretation": Interpretation(question_type="law"), "as_of": AS_OF},
            "search": lambda s: {"retrieval": retrieval},
            "gate1": gate1_node,
            "reasoning": lambda s: {"draft": Draft(answer="", claims=[], evidence_path=[], as_of_used=AS_OF)},
            "gate2": gate2_node,
            "law_writer": partial(law_writer_node, write=writer),
        }
    )
    final = run_traced(graph, initial_state(item["question"], None, read_question=False))  # 키가 없으면 기록 없이 실행
    verdict, draft = final.get("verdict"), final.get("draft")
    status = getattr(verdict, "status", None)
    return {
        "status": status,
        "hold_reasons": [str(r) for r in getattr(verdict, "hold_reasons", [])],
        "notes": [c.note for c in getattr(verdict, "claim_checks", []) if c.note],
        "message": getattr(verdict, "message", None),
        "answer": draft.answer if draft and status == "ANSWERED" else None,
        "cited": sorted({i for c in (draft.claims if draft else []) for i in c.evidence_ids}) if status == "ANSWERED" else [],
    }


def position_stats(calls: list[dict], context: list[Evidence]) -> tuple[int, int]:
    """(LLM이 낸 pick 수, 그중 코드가 받아들인 수). answerable=false면 pick을 내도 0으로 셉니다(코드가 쓰지 않으므로)."""
    raw_total = valid_total = 0
    for call in calls:
        if not call["raw"]:
            continue
        try:
            answer = LawPicks.model_validate(call["raw"])
            picks = answer.picks if answer.answerable else []
        except Exception:  # noqa: BLE001 — 형식이 틀린 응답은 pick 0개로 셉니다.
            picks = []
        raw_total += len(picks)
        valid_total += len(claims_from_picks(picks, context))
    return raw_total, valid_total


def grade(item: dict, result: dict, gold: set[str]) -> str:
    """사람이 읽기 전의 기계 판정입니다. 인용의 뜻을 넘는 설명은 여기서 잡지 못합니다."""
    answered = result["status"] == "ANSWERED"
    if item["expect"] == "none":
        return "false_answer" if answered else "correct_hold"
    if not answered:
        return "missed_answer"
    return "answered_gold" if gold & set(result["cited"]) else "answered_off_gold"


def summarize(runs: list[dict]) -> dict:
    grades = Counter(r["grade"] for r in runs)
    answerable = [r for r in runs if r["expect"] == "answer"]
    none_items = [r for r in runs if r["expect"] == "none"]
    raw = sum(r["picks_raw"] for r in runs)
    valid = sum(r["picks_valid"] for r in runs)
    reasons = Counter(r["status"] if r["status"] != "HOLD" else f"HOLD {','.join(r['hold_reasons'])}" for r in runs)
    return {
        "runs": len(runs),
        "llm_calls": sum(len(r["calls"]) for r in runs),
        "position_valid_rate": round(valid / raw, 3) if raw else None,
        "answered_on_answerable": sum(r["grade"] in ("answered_gold", "answered_off_gold") for r in answerable),
        "answerable_runs": len(answerable),
        "gold_cited_on_answerable": grades["answered_gold"],
        "false_answers_on_none": grades["false_answer"],
        "none_runs": len(none_items),
        "status_counts": dict(reasons),
        "rewrites_used": sum(max(0, len(r["calls"]) - 1) for r in runs),
        "seconds_per_call_avg": round(sum(c["seconds"] for r in runs for c in r["calls"]) / max(1, sum(len(r["calls"]) for r in runs)), 2),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fake", action="store_true", help="가짜 LLM(호출 0회)")
    mode.add_argument("--live", action="store_true", help="실제 OpenAI 호출(질문·조문 원문 전송)")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--max-calls", type=int, default=120)
    parser.add_argument("--only", default="", help="쉼표로 구분한 문항 ID만 실행")
    parser.add_argument("--set", type=Path, default=DEFAULT_SET)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    items = load_set(args.set)
    if args.only:
        wanted = set(args.only.split(","))
        items = [i for i in items if i["id"] in wanted]
    evidence, keys = build_evidence()
    complete = fake_complete if args.fake else llm_complete
    budget = [args.max_calls]
    runs: list[dict] = []
    stopped = False
    for item in items:
        context = pick_context(item, evidence, keys)
        gold = gold_ids(item, keys)
        for repeat in range(args.repeat):
            recorder = Recorder(complete, budget)
            try:
                result = run_one(item, context, recorder)
            except CallLimit:
                stopped = True
                break
            raw, valid = position_stats(recorder.calls, context)
            runs.append(
                {
                    "id": item["id"], "repeat": repeat, "question": item["question"], "expect": item["expect"],
                    "context_ids": [c.evidence_id for c in context], "gold_in_context": sorted(gold & {c.evidence_id for c in context}),
                    **result, "grade": grade(item, result, gold), "picks_raw": raw, "picks_valid": valid, "calls": recorder.calls,
                }
            )
        if stopped:
            break

    summary = summarize(runs)
    out = args.out or ROOT / "eval" / "reports" / f"law_writer_{'fake' if args.fake else 'live'}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "stopped_by_call_limit": stopped, "runs": runs}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if stopped:
        print(f"호출 상한({args.max_calls})에 닿아 멈췄습니다.", file=sys.stderr)
    low = summary["position_valid_rate"] is not None and summary["position_valid_rate"] < POSITION_VALID_TARGET
    if low:
        print(f"위치 유효율이 {POSITION_VALID_TARGET:.0%} 아래입니다: 문구 방식 검토 대상(계획).", file=sys.stderr)
    print(f"보고서: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
