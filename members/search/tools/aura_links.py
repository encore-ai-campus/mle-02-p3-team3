"""Aura의 CONTAINS(검수된 제품-성분 연결)를 읽기 전용으로 읽어 CSV 승인 연결과 대조하거나, 둘 다에 있는 연결만 남깁니다.

Aura의 CONTAINS 간선은 검수 당시 원재료 문자열을 저장하지 않습니다(shared/graph/load_contains.py _MERGE). 그 문자열이 있어야
원천이 바뀐 승인을 걸러 내므로(resolve_entity.py approved) Aura 값으로 연결을 교체하지 않습니다. 교체하면 변경 검사가 무력화되고,
일부만 적재된 Aura가 CSV 연결을 조용히 줄입니다.

PRODUCT_LINKS_AURA_CHECK=1은 쌍(제품 ID, 성분 ID) 집합이 같은지 로그에만 남깁니다. PRODUCT_LINKS_AURA=1은 CSV 연결 중 Aura에도
있는 쌍만 검색에 씁니다. 원재료 문자열은 CSV의 것을 그대로 써서 변경 검사가 유지되고, Aura에만 있는 연결은 더하지 않습니다.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from neo4j import READ_ACCESS
from neo4j.exceptions import DriverError, Neo4jError

CHECK_ENV = "PRODUCT_LINKS_AURA_CHECK"
USE_ENV = "PRODUCT_LINKS_AURA"
PRODUCT_ID_PREFIX = "MFDS-PRD-"

_LINKS = """
MATCH (p:Product)-[e:CONTAINS]->(i:Ingredient)
WHERE e.reviewed = true
RETURN p.product_id AS product_id, i.canonical_id AS canonical_id, e.source_record_id AS source_record_id
"""

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class LinkDiff:
    """Aura와 CSV 연결의 차이 건수. 셋 다 0이면 같습니다."""

    aura_only: int
    csv_only: int
    unmatched_rows: int

    @property
    def same(self) -> bool:
        return not (self.aura_only or self.csv_only or self.unmatched_rows)


def _read(tx: Any) -> list[dict[str, Any]]:
    return [record.data() for record in tx.run(_LINKS)]


def fetch_link_rows(driver: Any, database: str | None = None) -> list[dict[str, Any]]:
    """검수된 CONTAINS를 읽기 전용 트랜잭션으로 가져옵니다."""
    with driver.session(database=database, default_access_mode=READ_ACCESS) as session:
        return session.execute_read(_read)


def _aura_pairs(rows: Sequence[Mapping[str, Any]]) -> tuple[set[tuple[str, str]], int]:
    """Aura 행의 (제품 ID, 성분 ID) 집합과, 제품 ID와 원천 기록 번호가 맞지 않아 뺀 행 수를 돌려줍니다."""
    matched = [r for r in rows if r["product_id"] == f"{PRODUCT_ID_PREFIX}{r['source_record_id']}"]
    return {(r["product_id"], r["canonical_id"]) for r in matched}, len(rows) - len(matched)


def compare_links(
    rows: Sequence[Mapping[str, Any]],
    csv_links: Mapping[str, Sequence[tuple[str, str]]],
) -> LinkDiff:
    """Aura의 쌍 집합을 CSV 연결과 견줍니다."""
    aura, unmatched = _aura_pairs(rows)
    csv = {
        (product_id, ingredient_id)
        for product_id, pairs in csv_links.items()
        for ingredient_id, _ in pairs
    }
    return LinkDiff(
        aura_only=len(aura - csv), csv_only=len(csv - aura), unmatched_rows=unmatched
    )


def check_links(
    driver: Any,
    csv_links: Mapping[str, Sequence[tuple[str, str]]],
    database: str | None = None,
) -> LinkDiff | None:
    """Aura를 읽어 CSV 연결과 대조하고 결과를 로그에 남깁니다. 읽지 못하면 None(검색이 쓰는 연결은 어느 경우에도 그대로입니다)."""
    try:
        rows = fetch_link_rows(driver, database)
    except (DriverError, Neo4jError) as error:
        _LOG.warning(
            "Aura의 CONTAINS를 읽지 못해 CSV 연결과 대조하지 못했습니다: %s",
            type(error).__name__,
        )
        return None
    diff = compare_links(rows, csv_links)
    if diff.same:
        _LOG.info(
            "제품-성분 연결 출처 확인: Aura CONTAINS %d건이 CSV 연결과 같습니다",
            len(rows),
        )
    else:
        _LOG.warning(
            "Aura CONTAINS가 CSV 연결과 다릅니다(Aura에만 %d, CSV에만 %d, 제품 ID와 원천 번호가 안 맞는 행 %d). CSV 연결을 씁니다",
            diff.aura_only,
            diff.csv_only,
            diff.unmatched_rows,
        )
    return diff


def links_in_aura(
    driver: Any,
    csv_links: Mapping[str, Sequence[tuple[str, str]]],
    database: str | None = None,
) -> Mapping[str, Sequence[tuple[str, str]]]:
    """CSV 승인 연결 중 Aura에도 있는 것만 돌려줍니다.

    읽지 못했거나 겹치는 연결이 하나도 없으면 CSV 연결을 그대로 돌려줍니다(다른 DB나 적재 전 DB로 제품 질문이 모두 막히지 않게).
    """
    try:
        rows = fetch_link_rows(driver, database)
    except (DriverError, Neo4jError) as error:
        _LOG.warning("Aura의 CONTAINS를 읽지 못해 CSV 연결을 씁니다: %s", type(error).__name__)
        return csv_links
    aura, _ = _aura_pairs(rows)
    kept = {
        product_id: found
        for product_id, pairs in csv_links.items()
        if (found := [pair for pair in pairs if (product_id, pair[0]) in aura])
    }
    total = sum(map(len, csv_links.values()))
    used = sum(map(len, kept.values()))
    if not kept:
        _LOG.warning("Aura에서 CSV 승인 연결을 하나도 찾지 못해 CSV 연결 %d건을 씁니다", total)
        return csv_links
    level = logging.INFO if used == total else logging.WARNING
    _LOG.log(level, "Aura의 CONTAINS에서 확인한 연결 %d건을 씁니다(CSV %d건 중 Aura에 없는 %d건 제외)", used, total, total - used)
    return kept

