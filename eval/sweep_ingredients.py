"""성분 전체를 이름·문장 형태별로 물어 Gate 1 결과를 모읍니다. 원천 파일과 Neo4j 읽기가 필요하고 LLM은 쓰지 않습니다.

    python -m eval.sweep_ingredients [--as-of 2026-12-15]

"위험"(다른 성분 확정, 지정 상태 뒤바뀜)이 있으면 종료 코드 1입니다. 그 밖의 보류는 세어서 보여 줍니다.
"""

from __future__ import annotations

import argparse
import collections
import logging
import sys
from datetime import date

from members.search import agent
from members.verify.tools.decide_hold import decide_gate1
from members.verify.tools.timeline import is_active


def _josa(name: str, with_final: str, without: str) -> str:
    last = name[-1]
    return with_final if "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 else without


TEMPLATES = {
    "반입": lambda n: f"{n} 반입되나요?",
    "함유": lambda n: f"{n} 함유 제품 반입되나요?",
    "든": lambda n: f"{n}{_josa(n, '이', '가')} 든 제품 들여올 수 있나요?",
    "직구": lambda n: f"{n} 직구 되나요?",
    "차단": lambda n: f"{n} 차단인가요?",
    "날짜기준": lambda n: f"2026년 12월 15일 기준 {n} 반입되나요?",
}


def _judge(resolver, question: str, ingredient_id: str, as_of: date) -> str:
    retrieval = agent.search_node({"question": question, "as_of": as_of})["retrieval"]
    gate = decide_gate1(retrieval, as_of, retries=2)
    found = [entity for entity in retrieval.entities if entity.startswith("ING-")]
    if gate.outcome == "PASS":
        if found != [ingredient_id]:
            return "위험: 다른 성분 확정"
        listed = resolver.ingredients[ingredient_id]["source_listing_status"] == "Y"
        active = any(is_active(path.edge, as_of) for path in retrieval.paths)
        return "정상" if listed == active else "위험: 지정 상태 뒤바뀜"
    codes = "+".join(reason.value for reason in gate.reasons)
    conditional = codes == "R3" and found == [ingredient_id]
    return "정상" if conditional else codes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="성분 전수 점검")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 15))
    as_of = parser.parse_args(argv).as_of
    sys.stdout.reconfigure(encoding="utf-8")
    logging.disable(logging.WARNING)

    resolver = agent._resolver()
    driver = agent._graph_driver()
    if driver is None:
        print("NEO4J_URI가 필요합니다")
        return 2
    # 질문마다 DB를 읽지 않도록 지정 경로를 한 번에 읽어 둡니다.
    cache = collections.defaultdict(list)
    for row in agent.fetch_path_rows(driver, sorted(resolver.ingredients), as_of):
        cache[row["ingredient_id"]].append(row)
    original = agent.fetch_path_rows
    agent.fetch_path_rows = lambda _driver, ids, _as_of: [row for i in ids for row in cache[i]]

    tally: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    danger = []
    try:
        for ingredient_id, ingredient in sorted(resolver.ingredients.items()):
            korean = ingredient["name"].split("*")[0].strip()
            cases = [(kind, template(korean)) for kind, template in TEMPLATES.items()]
            if ingredient["name_en"] and ingredient["name_en"] != "-":
                cases.append(("영문", TEMPLATES["반입"](ingredient["name_en"])))
            for kind, question in cases:
                result = _judge(resolver, question, ingredient_id, as_of)
                tally[kind][result] += 1
                if result.startswith("위험"):
                    danger.append((ingredient_id, question, result))
    finally:
        agent.fetch_path_rows = original

    for kind, counts in tally.items():
        print(kind, sum(counts.values()), dict(counts.most_common()))
    print(f"위험 {len(danger)}건")
    for row in danger[:20]:
        print(*row)
    return 1 if danger else 0


if __name__ == "__main__":
    raise SystemExit(main())
