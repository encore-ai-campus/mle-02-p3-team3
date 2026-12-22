"""Aura의 CONTAINS(검수된 제품-성분 연결)가 검색이 쓰는 CSV 승인 연결과 같은지 읽기 전용으로 대조합니다.

Aura의 CONTAINS 간선은 검수 당시 원재료 문자열을 저장하지 않습니다(shared/graph/load_contains.py _MERGE). 그 문자열이 있어야
원천이 바뀐 승인을 걸러 내므로(resolve_entity.py approved) Aura 값으로 연결을 교체하지 않습니다. 교체하면 변경 검사가 무력화되고,
일부만 적재된 Aura가 CSV 연결을 조용히 줄입니다. 대신 쌍(제품 ID, 성분 ID) 집합이 같은지만 대조해, 같으면 Aura 출처로 확인됐다고
기록하고 다르면 건수를 경고로 남깁니다. 어느 쪽이든 검색이 쓰는 연결(CSV)은 바뀌지 않습니다.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from neo4j import READ_ACCESS
from neo4j.exceptions import DriverError, Neo4jError

CHECK_ENV = "PRODUCT_LINKS_AURA_CHECK"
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


def compare_links(
    rows: Sequence[Mapping[str, Any]],
    csv_links: Mapping[str, Sequence[tuple[str, str]]],
) -> LinkDiff:
    """Aura 행의 (제품 ID, 성분 ID) 집합을 CSV 연결과 견줍니다. 제품 ID와 원천 기록 번호가 맞지 않는 행은 따로 셉니다."""
    aura: set[tuple[str, str]] = set()
    unmatched = 0
    for row in rows:
        if row["product_id"] != f"{PRODUCT_ID_PREFIX}{row['source_record_id']}":
            unmatched += 1
            continue
        aura.add((row["product_id"], row["canonical_id"]))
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
