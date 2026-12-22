"""승인된 스냅샷을 검증하고 적재합니다. 기본은 드라이런이며 DB에 연결하지 않습니다.

쓰기에는 세 가지가 모두 필요합니다.
  1. ``--write``
  2. ``--confirm-host``: 접속 주소의 호스트와 같은 값 (대상 확인)
  3. 로컬이 아닌 호스트(Aura 등)는 ``--allow-remote`` 추가

접속 정보는 환경변수 ``NEO4J_URI``, ``NEO4J_USERNAME``, ``NEO4J_PASSWORD``에서만 읽고
출력하지 않습니다. 실행 예:

    python -m shared.graph.run_load                      # 드라이런
    python -m shared.graph.run_load --write --confirm-host localhost

``--with-law``(기본 꺼짐)를 주면 제품·성분 적재 뒤에 조문(Article, ArticleVersion, HAS_VERSION, BASED_ON)과
관계 한글 캡션(label_ko)도 적재합니다. Rule이 없어 연결하지 못한 BASED_ON은 건수로 보고하고,
``--require-all-rules``를 주면 1건이라도 건너뛸 때 실패합니다. 조문 키 형식은 팀 결정 대기입니다.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from shared.graph.law import PAST_VERSIONS, build_law
from shared.graph.law_load import load_law
from shared.graph.loader import load_bundle
from shared.graph.transform import LoadBundle, transform_snapshot

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "shared/data/raw/block"
ALL_MANIFEST_ID = "block-2026-12-13-all"
PRODUCTS = RAW / "block_product_2026-12-13.json"
INGREDIENTS = RAW / "block_ingredient_2026-12-13.json"
ID_MAP = ROOT / "shared/data/processed/ingredient_id_map.csv"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_LABELS = ("Product", "Ingredient", "Rule")
_RELATIONSHIPS = ("BLOCKED_BY", "RELEASED_BY", "CONTAINS")
_LAW_LABELS = ("Article", "ArticleVersion")
_LAW_RELATIONSHIPS = ("HAS_VERSION", "BASED_ON")


class UsageError(Exception):
    """안전 확인에 실패했거나 입력이 잘못된 경우."""


def build_bundle(
    products: Path,
    ingredients: Path,
    ingredient_map: Path,
    *,
    include_pending: bool = False,
) -> LoadBundle:
    """원본 바이트를 승인 manifest의 해시와 대조해 변환합니다.

    include_pending=True면 PENDING 성분도 함께 적재합니다(manifest block-2026-12-13-all 사용).
    """
    kwargs = {"manifest_id": ALL_MANIFEST_ID, "include_pending": True} if include_pending else {}
    return transform_snapshot(
        products.read_bytes(), ingredients.read_bytes(), ingredient_map.read_bytes(), **kwargs
    )


def target_host(uri: str) -> str:
    host = urlparse(uri).hostname
    if not host:
        raise UsageError("NEO4J_URI에서 호스트를 읽을 수 없습니다")
    return host


def check_write_target(uri: str | None, confirm_host: str | None, allow_remote: bool) -> str:
    """쓰기 전 확인. 통과하면 대상 호스트를 돌려줍니다."""
    if not uri:
        raise UsageError("쓰기에는 NEO4J_URI가 필요합니다")
    host = target_host(uri)
    if confirm_host != host:
        raise UsageError(f"--confirm-host가 접속 대상과 같아야 합니다 (대상: {host})")
    if host not in LOCAL_HOSTS and not allow_remote:
        raise UsageError("로컬이 아닌 대상은 --allow-remote가 필요합니다")
    return host


def _default_driver(uri: str) -> Any:
    from neo4j import GraphDatabase  # 드라이런에는 필요 없어 지연 import

    auth = (os.environ.get("NEO4J_USERNAME", "neo4j"), os.environ.get("NEO4J_PASSWORD", ""))
    return GraphDatabase.driver(uri, auth=auth)


def _count_graph(driver: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    with driver.session() as session:
        for label in _LABELS:
            counts[label] = session.run(f"MATCH (n:{label}) RETURN count(n) AS c").single()["c"]
        for rel in _RELATIONSHIPS:
            counts[rel] = session.run(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c").single()["c"]
    return counts


def _count_law(driver: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    with driver.session() as session:
        for label in _LAW_LABELS:
            counts[label] = session.run(f"MATCH (n:{label}) RETURN count(n) AS c").single()["c"]
        for rel in _LAW_RELATIONSHIPS:
            counts[rel] = session.run(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c").single()["c"]
    return counts


def _law_plan(bundle: LoadBundle) -> tuple[dict[str, int], list[str]]:
    """DB 없이 조문 적재 계획 건수와, Rule이 없어 건너뛸 BASED_ON의 Rule ID를 구합니다."""
    arts, vers, based = build_law(past_versions=PAST_VERSIONS)
    have = {r.rule_id for r in bundle.rules}
    skipped = sorted({b.rule_id for b in based if b.rule_id not in have})
    plan = {"Article": len(arts), "ArticleVersion": len(vers), "HAS_VERSION": len(vers),
            "BASED_ON": sum(1 for b in based if b.rule_id in have)}
    return plan, skipped


def main(
    argv: list[str] | None = None,
    *,
    driver_factory: Callable[[str], Any] = _default_driver,
    out=None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--write", action="store_true", help="DB에 씁니다 (기본은 드라이런)")
    parser.add_argument("--confirm-host", help="쓰기 대상 호스트 확인용")
    parser.add_argument("--allow-remote", action="store_true", help="로컬이 아닌 대상 허용")
    parser.add_argument("--include-pending", action="store_true", help="PENDING 성분까지 전부 적재합니다")
    parser.add_argument("--with-law", action="store_true", help="조문과 관계 한글 캡션도 적재합니다 (기본 꺼짐)")
    parser.add_argument("--require-all-rules", action="store_true", help="--with-law에서 Rule이 없어 건너뛴 BASED_ON이 있으면 실패")
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--products", type=Path, default=PRODUCTS)
    parser.add_argument("--ingredients", type=Path, default=INGREDIENTS)
    parser.add_argument("--ingredient-map", type=Path, default=ID_MAP)
    args = parser.parse_args(argv)
    out = out or sys.stdout

    try:
        bundle = build_bundle(
            args.products, args.ingredients, args.ingredient_map, include_pending=args.include_pending
        )
        if not args.write:
            report = load_bundle(None, bundle, dry_run=True, batch_size=args.batch_size)
            print(f"드라이런 (DB 연결 없음): {report.planned_merges}", file=out)
            print(f"감사 전용(적재 안 함): {report.audit_counts}", file=out)
            if args.with_law:
                plan, skipped = _law_plan(bundle)
                print(f"조문 드라이런: {plan}, Rule이 없어 건너뛸 BASED_ON 인용 Rule: {skipped}", file=out)
                if skipped and args.require_all_rules:
                    print(f"중단: 누락 Rule {skipped}", file=sys.stderr)
                    return 2
            return 0

        uri = os.environ.get("NEO4J_URI")
        host = check_write_target(uri, args.confirm_host, args.allow_remote)
    except (UsageError, ValueError, OSError) as exc:
        print(f"중단: {exc}", file=sys.stderr)
        return 2

    law_result = None
    law_error = None
    driver = driver_factory(uri)
    try:
        driver.verify_connectivity()
        report = load_bundle(driver, bundle, dry_run=False, batch_size=args.batch_size)
        if args.with_law:  # Rule이 먼저 적재돼 있어야 하므로 반드시 load_bundle 뒤에 실행
            arts, vers, based = build_law(past_versions=PAST_VERSIONS)
            try:
                law_result = load_law(driver, arts, vers, based, require_all=args.require_all_rules)
            except RuntimeError as exc:
                law_error = exc
        after = _count_graph(driver)
        if args.with_law:
            after = after | _count_law(driver)
    finally:
        driver.close()
    print(f"대상: {host}", file=out)
    print(f"계획: {report.planned_merges}, 커밋한 배치: {report.committed_batches}", file=out)
    if law_result is not None:
        print(f"조문 적재: {law_result}", file=out)
    print(f"적재 후 DB 건수: {after}", file=out)
    if law_error is not None:
        print(f"중단: 조문 적재 실패 ({law_error}). 이미 적재된 항목은 되돌리지 않았습니다.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
