"""근거를 묻는 질문에서 벡터만 쓴 검색과 그래프 검색이 정답 근거를 얼마나 찾는지 비교합니다. 답은 만들지 않습니다.

    uv run --env-file .env python -m eval.compare_retrieval [--only v01,v02] [--max-calls 36]

방식: vector(질문과 조문 청크 전체의 코사인 순위), graph(질문 해석 → 검색 노드), hybrid(같은 해석, 경로 청크를 질문
가까운 순으로 정렬). 실제 OpenAI를 부르며(문항당 해석 1회, 임베딩 1회) 질문 원문이 외부로 나갑니다. Aura는 읽기만 합니다.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path

from eval.call_budget import CallBudget, counting
from eval.golden import load_golden
from members.search import agent as search_agent
from members.search.tools.chunk_law import LawChunk, build_chunks
from members.search.tools.law_embeddings import load_vectors
from members.search.tools.law_search import _cosine
from shared.contracts.schemas import Decision
from shared.graph.law import ARTICLES

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "eval/drafts/mh_ingredient_dev_seungwoo.jsonl",
    "eval/drafts/mh_product_dev_seungwoo.jsonl",
    "eval/sets/verify_new20.jsonl",
)
# 근거를 묻는 개발용 문항입니다. 시험용(holdout)은 넣지 않습니다.
IDS = (
    "mhi-01", "mhi-02", "mhi-04", "mhi-07",
    "mhp-07", "mhp-08", "mhp-09", "mhp-10", "mhp-11",
    "v01", "v02", "v04", "v05", "v06", "v08",
)  # fmt: skip
RULE_WORK = "LAW-IMPORT_RULE-제44조의3-ALL"
# 호가 근거로 인용한 상위 법 조문(시행규칙 제44조의3 제1항 원문 기준). 제외로만 인용한 조문은 넣지 않습니다.
CITED = {
    "1": ("LAW-NARCOTICS-제2조-ALL", "LAW-NARCOTICS-제5조의2-ALL"),
    "2": ("LAW-PHARM-제2조-ALL",),
    "3": ("LAW-FOOD_SANIT-제7조-ALL",),
}
RULE_PREFIX = "44조의3①-"
METHODS = ("vector", "graph", "hybrid")


def work_of(version_id: str) -> str:
    """조문 버전 ID에서 시행일 토막을 뺀 조문 ID입니다."""
    return version_id.rsplit("-", 1)[0]


def gold_items(expected_path: Iterable[str]) -> list[str]:
    """정답 경로에서 제44조의3 제1항의 호 번호를 뽑습니다(중복 없이, 나온 순서)."""
    items = [x.removeprefix(RULE_PREFIX) for x in expected_path if x.startswith(RULE_PREFIX)]
    return list(dict.fromkeys(items))


def gold_units(items: Sequence[str]) -> set[str]:
    """정답 근거 단위: 호(`호:n`)와 그 호가 인용한 상위 법 조문."""
    return {f"호:{n}" for n in items} | {work for n in items for work in CITED[n]}


def unit_of(chunk: LawChunk) -> str | None:
    """청크가 채우는 근거 단위. 제44조의3은 제1항의 호 청크만 셉니다."""
    work = work_of(chunk.version_id)
    if work != RULE_WORK:
        return work
    return f"호:{chunk.item}" if chunk.paragraph == 1 and chunk.item else None


def recall(ranked: Sequence[str], gold: set[str], chunks: dict[str, LawChunk], k: int) -> float:
    found = {unit_of(chunks[i]) for i in ranked[:k] if i in chunks}
    return len(found & gold) / len(gold)


def rule_hit(ranked: Sequence[str], items: Sequence[str], chunks: dict[str, LawChunk]) -> bool:
    """호 청크 중 가장 위의 (정답 수)개가 정답 호와 같은지 봅니다."""
    units = [unit_of(chunks[i]) for i in ranked if i in chunks]
    ranked_rules = list(dict.fromkeys(u for u in units if u and u.startswith("호:")))
    return set(ranked_rules[: len(items)]) == {f"호:{n}" for n in items}


def score(ranked: Sequence[str], items: Sequence[str], chunks: dict[str, LawChunk], n: int) -> dict:
    gold = gold_units(items)
    return {
        "rule_hit": rule_hit(ranked, items, chunks),
        "recall_at_5": recall(ranked, gold, chunks, 5),
        # 그래프가 청크를 못 가져온 문항은 맞출 개수가 없어 재지 않습니다. 0점으로 세면 벡터가 부당하게 깎입니다.
        "recall_at_n": recall(ranked, gold, chunks, n) if n else None,
    }


def summarize(rows: Sequence[dict]) -> dict:
    out = {}
    for method in METHODS:
        scored = [r["scores"][method] for r in rows]
        at_n = [s["recall_at_n"] for s in scored if s["recall_at_n"] is not None]
        out[method] = {
            "n": len(scored),
            "rule_hit": sum(s["rule_hit"] for s in scored),
            "recall_at_5": round(sum(s["recall_at_5"] for s in scored) / len(scored), 3),
            "recall_at_n": round(sum(at_n) / len(at_n), 3) if at_n else None,
            "n_at_n": len(at_n),
        }
    return out


def load_items(ids: Sequence[str]) -> list:
    found = {item.id: item for f in FILES for item in load_golden(ROOT / f)}
    if held := [i for i in ids if found[i].holdout]:
        raise ValueError(f"시험용 문항은 쓰지 않습니다: {held}")
    return [found[i] for i in ids]


def _graph_chunks(state: dict, mode: str) -> tuple[list[str], str | None, list[str]]:
    """(청크 ID 순서, 실제로 쓴 방식, 확정한 ID). 검색 노드를 그대로 부릅니다."""
    decision = Decision(point="first_search", action="search", search_mode=mode)
    retrieval = search_agent.search_node({**state, "decisions": [decision]})["retrieval"]
    return [c.evidence_id for c in retrieval.chunks], retrieval.search_mode, list(retrieval.entities)


def run(ids: Sequence[str]) -> list[dict]:
    from members.reasoning.agent import interpret_node

    chunks = {c.doc_id: c for c in build_chunks(ARTICLES)}
    vectors = load_vectors(ARTICLES, search_agent.EMBEDDINGS)
    embed, memo = search_agent.embed_texts, {}

    def embed_once(texts: list[str]) -> list[list[float]]:
        """벡터 방식과 hybrid가 같은 질문 임베딩을 나눠 쓰게 합니다."""
        if missing := [t for t in texts if t not in memo]:
            memo.update(zip(missing, embed(missing), strict=True))
        return [memo[t] for t in texts]

    search_agent.embed_texts = embed_once
    rows = []
    try:
        for item in load_items(ids):
            state = {"question": item.question, "as_of": item.as_of}
            state |= interpret_node(state)
            [query] = embed_once([item.question])
            similarity = {i: _cosine(query, vectors[i]) for i in chunks}
            ranked = {"vector": sorted(chunks, key=lambda i: (-similarity[i], i))}
            used, entities = {}, []
            if state["verdict"] is None:  # 해석이 보류하면 그래프 검색은 빈 결과입니다(실제 흐름과 같습니다).
                for mode in ("graph", "hybrid"):
                    ranked[mode], used[mode], entities = _graph_chunks(state, mode)
            else:
                ranked |= {"graph": [], "hybrid": []}
            items = gold_items(item.expected_path)
            n = len(ranked["graph"])
            rows.append({
                "id": item.id,
                "question": item.question,
                "gold_rules": items,
                "entities": entities,
                "used_mode": used,
                "graph_chunk_count": n,
                "scores": {m: score(ranked[m], items, chunks, n) for m in METHODS},
                "top5": {m: ranked[m][:5] for m in METHODS},
            })
            marks = " ".join(
                f"{m}={'O' if s['rule_hit'] else 'X'}/{s['recall_at_5']:.2f}/{s['recall_at_n']}"
                for m, s in rows[-1]["scores"].items()
            )
            print(f"{item.id} N={n} 호/R@5/R@N {marks}")
    finally:
        search_agent.embed_texts = embed
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--only", default=None, help="쉼표로 구분한 문항 ID(시험 실행용)")
    parser.add_argument("--max-calls", type=int, default=36, help="OpenAI 논리 호출 상한")
    args = parser.parse_args(argv)
    ids = args.only.split(",") if args.only else list(IDS)
    budget = CallBudget(limit=args.max_calls)
    with counting(budget):
        rows = run(ids)
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    report = {"commit": commit, "call_budget": budget.as_dict(), "summary": summarize(rows), "items": rows}
    out = ROOT / "eval/reports" / f"compare_retrieval_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    print(f"호출 {budget.as_dict()} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
