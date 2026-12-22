"""검수 승인된 제품-성분 연결(CONTAINS)을 적재합니다. 기본은 드라이런이며 DB에 연결하지 않습니다.

    python -m shared.graph.load_contains            # 드라이런(연결 없음)
    python -m shared.graph.load_contains --check    # 대상 DB를 읽기만 해서 예정 건수 확인
    python -m shared.graph.load_contains --write --confirm-host <호스트> [--allow-remote] \
        --run-id <회차> --expect-database <DB> --expect-hash <해시> --expect-links <건수>

검수 파일에서 ``review_status=APPROVED``이고 ``decision=MATCH``인 행만 올립니다. 제품·성분 노드는 만들지 않고,
하나라도 없으면 아무것도 쓰지 않습니다. 이미 있는 관계는 바꾸지 않습니다.
되돌릴 때는 이번 회차가 만든 관계만 지웁니다. 먼저 건수를 세어 보고하고 승인받은 뒤 삭제합니다.

    MATCH ()-[e:CONTAINS {created_run: $run_id}]->() RETURN count(e)
    MATCH ()-[e:CONTAINS {created_run: $run_id}]->() DELETE e
접속 정보는 환경변수 ``NEO4J_URI``, ``NEO4J_USERNAME``, ``NEO4J_PASSWORD``에서만 읽고 출력하지 않습니다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from neo4j.exceptions import DriverError, Neo4jError

from shared.graph.run_load import (
    ID_MAP,
    PRODUCTS,
    ROOT,
    UsageError,
    _default_driver,
    check_write_target,
)

LINKS = (
    ROOT / "docs/review/2026-12-18_golden4_product_ingredient_link_review.csv",
    ROOT / "docs/review/2026-12-15_product_ingredient_link_review_worklist.csv",
    ROOT / "docs/review/2026-12-20_ai_spelling_link_review.csv",  # 표기 단위 AI 검수
    ROOT / "docs/review/2026-12-21_human_spelling_link_review.csv",  # AI가 보류한 표기 55개의 사람 재검토
    ROOT / "docs/review/2026-12-22_human_paren_spelling_link_review.csv",  # 괄호가 붙은 표기 213개의 사람 검수
)
MAX_ROWS = 10_000
BATCH_ROWS = 500  # 배치는 나누되 건수 대조를 위해 한 트랜잭션에서 커밋합니다

_PRODUCTS = "MATCH (p:Product) WHERE p.product_id IN $ids RETURN count(p) AS n"
_INGREDIENTS = "MATCH (i:Ingredient) WHERE i.canonical_id IN $ids RETURN count(i) AS n"
_EXISTING = """
UNWIND $rows AS row
MATCH (:Product {product_id: row.product_id})-[e:CONTAINS]->(:Ingredient {canonical_id: row.canonical_id})
RETURN count(e) AS n
"""
# 이미 있는 관계의 검수 상태나 원천 행이 다르면 ON CREATE라 고치지 못하므로 쓰기 전에 멈춥니다.
_STALE = """
UNWIND $rows AS row
MATCH (:Product {product_id: row.product_id})-[e:CONTAINS]->(:Ingredient {canonical_id: row.canonical_id})
WHERE coalesce(e.reviewed, false) <> true OR coalesce(e.source_record_id, '') <> row.source_record_id
   OR coalesce(e.match_tier, 0) <> row.match_tier
RETURN count(e) AS n
"""
_MERGE = """
UNWIND $rows AS row
MATCH (p:Product {product_id: row.product_id})
MATCH (i:Ingredient {canonical_id: row.canonical_id})
MERGE (p)-[e:CONTAINS]->(i)
ON CREATE SET e.match_tier = row.match_tier, e.reviewed = true,
    e.source_record_id = row.source_record_id, e.label_ko = '포함 성분', e.created_run = $run_id
RETURN count(*) AS processed
"""


@dataclass(frozen=True)
class Plan:
    input_hash: str
    rows: list[dict]


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def build_plan(
    links: tuple[Path, ...] = LINKS, products: Path = PRODUCTS, id_map: Path = ID_MAP
) -> Plan:
    """승인 행을 원천과 대조해 적재할 행을 만듭니다. 어긋난 행이 있으면 전체를 거부합니다."""
    source = {
        f"MFDS-PRD-{row['SELF_IMPORT_SEQ']}": row
        for row in json.loads(products.read_text(encoding="utf-8"))
    }
    approved_ids = {
        row["canonical_id"]
        for row in _csv_rows(id_map)
        if row["review_status"] == "APPROVED"
    }
    rows: dict[tuple[str, str], dict] = {}
    for line in (row for path in links for row in _csv_rows(path)):
        if (line["review_status"], line["decision"]) != ("APPROVED", "MATCH"):
            continue
        product_id, canonical_id = line["product_id"], line["candidate_canonical_id"]
        label = f"{product_id} -> {canonical_id}"
        product = source.get(product_id)
        if (
            product is None
            or product["INGR_NM_LST"] != line["product_source_ingredients"]
        ):
            raise ValueError(f"원천 제품이 없거나 검수 당시 원재료와 다릅니다: {label}")
        if canonical_id not in approved_ids:
            raise ValueError(f"승인되지 않은 성분입니다: {label}")
        if line["match_tier"] not in {"1", "2", "3", "4"}:
            raise ValueError(f"match_tier는 1~4입니다: {label}")
        if (product_id, canonical_id) in rows:
            raise ValueError(f"중복된 승인 연결입니다: {label}")
        rows[product_id, canonical_id] = {
            "product_id": product_id,
            "canonical_id": canonical_id,
            "match_tier": int(line["match_tier"]),
            "source_record_id": str(product["SELF_IMPORT_SEQ"]),
        }
    if not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError(f"승인 연결은 1~{MAX_ROWS}건이어야 합니다: {len(rows)}건")
    ordered = [rows[key] for key in sorted(rows)]
    canonical = json.dumps(ordered, ensure_ascii=False, sort_keys=True)
    return Plan(hashlib.sha256(canonical.encode()).hexdigest()[:16], ordered)


def _count(tx: Any, query: str, **parameters: object) -> int:
    return tx.run(query, **parameters).single()["n"]


def _read_state(tx: Any, plan: Plan) -> tuple[int, list[str]]:
    """새로 생길 관계 건수와, 쓰기 전에 해결할 문제 목록을 돌려줍니다."""
    problems = []
    for name, query, key in (
        ("Product", _PRODUCTS, "product_id"),
        ("Ingredient", _INGREDIENTS, "canonical_id"),
    ):
        ids = sorted({row[key] for row in plan.rows})
        found = _count(tx, query, ids=ids)
        if found != len(ids):
            problems.append(f"{name} {len(ids)}개가 필요한데 {found}개입니다")
    stale = _count(tx, _STALE, rows=plan.rows)
    if stale:
        problems.append(f"속성이 다른 CONTAINS {stale}건이 이미 있습니다")
    return len(plan.rows) - _count(tx, _EXISTING, rows=plan.rows), problems


def _write(tx: Any, plan: Plan, run_id: str, expected: int) -> None:
    """확인과 쓰기를 한 트랜잭션에서 합니다. 예외가 나면 전부 롤백됩니다."""
    new, problems = _read_state(tx, plan)
    if problems:
        raise UsageError("; ".join(problems))
    if new != expected:
        raise UsageError(
            "승인받은 건수와 지금 예정 건수가 다릅니다. 다시 확인받아야 합니다"
        )
    processed = created = 0
    for start in range(0, len(plan.rows), BATCH_ROWS):
        result = tx.run(
            _MERGE, rows=plan.rows[start : start + BATCH_ROWS], run_id=run_id
        )
        processed += result.single()["processed"]
        created += result.consume().counters.relationships_created
    if (processed, created) != (len(plan.rows), expected):
        raise UsageError(
            f"처리 {processed}건, 생성 {created}건이 승인 내용과 달라 롤백했습니다"
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="DB를 읽기만 합니다")
    mode.add_argument("--write", action="store_true", help="DB에 씁니다")
    parser.add_argument("--confirm-host")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--run-id")
    parser.add_argument("--expect-database")
    parser.add_argument("--expect-hash")
    parser.add_argument("--expect-links", type=int)
    parser.add_argument("--database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    return parser


def main(
    argv: list[str] | None = None,
    *,
    driver_factory: Callable[[str], Any] = _default_driver,
    out=None,
) -> int:
    args = _parser().parse_args(argv)
    out = out or sys.stdout
    try:
        plan = build_plan()
        print(f"입력 해시 {plan.input_hash}: CONTAINS {len(plan.rows)}건", file=out)
        if not (args.check or args.write):
            print("드라이런(DB 연결 없음)", file=out)
            return 0
        uri = os.environ.get("NEO4J_URI")
        if not uri:
            raise UsageError("NEO4J_URI가 필요합니다")
        if args.write:
            check_write_target(uri, args.confirm_host, args.allow_remote)
            if not args.run_id or args.expect_hash != plan.input_hash:
                raise UsageError(
                    "--run-id가 필요하고 --expect-hash가 이번 입력 해시와 같아야 합니다"
                )
            if args.expect_database != args.database:
                raise UsageError(
                    "--expect-database가 승인받은 database이고 --database와 같아야 합니다"
                )
        driver = driver_factory(uri)
        try:
            with driver.session(database=args.database) as session:
                new, problems = session.execute_read(_read_state, plan)
                print(f"대상 database {args.database}: 새 관계 {new}건", file=out)
                for problem in problems:
                    print(f"주의: {problem}", file=out)
                if args.check:
                    return 0
                session.execute_write(_write, plan, args.run_id, args.expect_links)
                left, problems = session.execute_read(_read_state, plan)
                if left or problems:
                    print(
                        f"쓰기 후 확인 실패: 빠진 관계 {left}, 주의 {problems}",
                        file=sys.stderr,
                    )
                    return 3
                print(f"회차 {args.run_id}: 적재 확인 {len(plan.rows)}건", file=out)
        finally:
            driver.close()
    except Neo4jError as exc:
        # 메시지에는 접속 주소가 들어갈 수 있어 코드만 출력합니다.
        print(f"중단: Neo4j가 요청을 거부했습니다({exc.code})", file=sys.stderr)
        return 2
    except DriverError as exc:
        print(f"중단: Neo4j 연결 실패({type(exc).__name__})", file=sys.stderr)
        return 2
    except (UsageError, ValueError, KeyError, OSError) as exc:
        print(f"중단: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
