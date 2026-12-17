"""Validate and merge a Task 3 snapshot using a caller-supplied synchronous driver.

Only the caller opens a driver and chooses the authorized destination. Each data
batch commits separately. After a failure, retry with the same validated bundle.
"""

import re
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import date
from typing import Protocol

from shared.graph.load_report import LoadReport
from shared.graph.manifest import OBSERVED_AT, load_snapshot_manifest
from shared.graph.transform import (
    BlockedBy,
    Ingredient,
    LoadBundle,
    Product,
    ReleasedBy,
    Rule,
)


class _Result(Protocol):
    def consume(self): ...
    def single(self, *, strict: bool): ...


class _Transaction(Protocol):
    def run(self, query: str, **parameters) -> _Result: ...


class _Session(_Transaction, Protocol):
    def execute_write(self, callback: Callable, *args): ...


class Driver(Protocol):
    def session(self) -> AbstractContextManager[_Session]: ...


# 노드 키 중복 방지용 UNIQUE 제약. MERGE의 키와 같은 속성이며, 재실행해도 노드가 늘지 않게 한다.
_CONSTRAINTS = {
    "Product": "CREATE CONSTRAINT product_id IF NOT EXISTS FOR (n:Product) REQUIRE n.product_id IS UNIQUE",
    "Ingredient": "CREATE CONSTRAINT ingredient_id IF NOT EXISTS FOR (n:Ingredient) REQUIRE n.canonical_id IS UNIQUE",
    "Rule": "CREATE CONSTRAINT rule_id IF NOT EXISTS FOR (n:Rule) REQUIRE n.rule_id IS UNIQUE",
}

# Source-owned nulls clear stale properties, including source_id for NO_ID_FIELD.
# Preserve derived evidence status, annotations and fields outside this snapshot
# (category, notice and legal references).
# 아래 쿼리는 모두 UNWIND $rows + MERGE 형태라 여러 번 실행해도 건수가 같다(멱등).
_MERGES = {
    # 제품: 식약처 반입차단 제품 목록. 키는 product_id(MFDS-PRD-...).
    # evidence_status는 이미 값이 있으면 보존하고, 없을 때만 UNKNOWN으로 둔다.
    "Product": """
        UNWIND $rows AS row
        MERGE (n:Product {product_id: row.product_id})
        SET n.name = row.name, n.maker = row.maker, n.country = row.country,
            n.listed_at = row.listed_at, n.observed_at = row.observed_at,
            n.evidence_status = coalesce(n.evidence_status, 'UNKNOWN')
        RETURN count(*) AS processed
    """,
    # 성분: 기본은 검수 승인(APPROVED)된 성분만 적재한다. --include-pending이면 PENDING도 함께 적재하며,
    # 이 경우 DB에서 두 상태를 구분할 수 없다(검수 상태 속성 없음). 키는 canonical_id(ING-######).
    "Ingredient": """
        UNWIND $rows AS row
        MERGE (n:Ingredient {canonical_id: row.canonical_id})
        SET n.name_ko = row.name_ko, n.name_en = row.name_en,
            n.source_system = row.source_system, n.source_id_status = row.source_id_status,
            n.source_id = row.source_id, n.condition_text = row.condition_text,
            n.in_block_list = row.in_block_list, n.observed_at = row.observed_at
        RETURN count(*) AS processed
    """,
    # 규칙: 법령상 차단 근거 항목(항·호). 키는 rule_id.
    "Rule": """
        UNWIND $rows AS row
        MERGE (n:Rule {rule_id: row.rule_id})
        SET n.paragraph = row.paragraph, n.item = row.item, n.kind = row.kind
        RETURN count(*) AS processed
    """,
    # 성분 -> 규칙 차단 관계. 지정(designation) 1건이 간선 1개이며 재지정 이력도 모두 남긴다.
    # 양 끝 노드를 MATCH로 찾으므로 Ingredient와 Rule을 먼저 적재해야 한다.
    "BLOCKED_BY": """
        UNWIND $rows AS row
        MATCH (i:Ingredient {canonical_id: row.canonical_id})
        MATCH (r:Rule {rule_id: row.rule_id})
        MERGE (i)-[e:BLOCKED_BY {designation_id: row.designation_id}]->(r)
        SET e.designated_at = row.designated_at, e.revoked_at = row.revoked_at
        RETURN count(*) AS processed
    """,
    # 성분 -> 규칙 해제 관계. 키는 designation_id.
    "RELEASED_BY": """
        UNWIND $rows AS row
        MATCH (i:Ingredient {canonical_id: row.canonical_id})
        MATCH (r:Rule {rule_id: row.rule_id})
        MERGE (i)-[e:RELEASED_BY {designation_id: row.designation_id}]->(r)
        RETURN count(*) AS processed
    """,
}


def _unique(keys: Iterable[str], label: str) -> set[str]:
    seen = set()
    for key in keys:
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError(f"invalid or duplicate {label}")
        seen.add(key)
    return seen


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_nodes(bundle: LoadBundle) -> tuple[set[str], dict[str, int]]:
    product_ids = _unique((p.product_id for p in bundle.products), "product_id")
    if any(not re.fullmatch(r"MFDS-PRD-[0-9]+", pid) for pid in product_ids):
        raise ValueError("invalid product_id")
    for p in bundle.products:
        if (
            not _text(p.name)
            or any(v is not None and not _text(v) for v in (p.maker, p.country))
            or type(p.listed_at) is not date
            or p.observed_at != OBSERVED_AT
            or p.evidence_status != "UNKNOWN"
        ):
            raise ValueError("invalid Product name or date")

    ids = _unique((i.canonical_id for i in bundle.ingredients), "canonical_id")
    approved = _unique(bundle.manifest.approved_ids, "approved_ids")
    excluded = _unique(bundle.exclusions, "exclusions")
    if ids != approved or ids & excluded:
        raise ValueError("unapproved or excluded Ingredient")
    for i in bundle.ingredients:
        if (
            not _text(i.name_ko)
            or not _text(i.name_en)
            or i.observed_at != OBSERVED_AT
            or i.source_system != f"block_ingredient_{OBSERVED_AT}"
            or i.source_id_status != "NO_ID_FIELD"
            or i.source_id is not None
            or i.category is not None
            or i.in_block_list is not True
            or (i.condition_text is not None and not _text(i.condition_text))
        ):
            raise ValueError("invalid Ingredient source fields")

    _unique((r.rule_id for r in bundle.rules), "rule_id")
    rules = {}
    for r in bundle.rules:
        if (
            (r.paragraph, r.kind) not in ((1, "지정"), (2, "해제"))
            or type(r.paragraph) is not int
            or type(r.item) is not int
            or not 1 <= r.item <= (7 if r.paragraph == 1 else 4)
            or r.rule_id != f"44조의3{'①②'[r.paragraph - 1]}-{r.item}"
        ):
            raise ValueError("invalid Rule")
        rules[r.rule_id] = r.paragraph
    return ids, rules


def _validate_edges(bundle: LoadBundle, ids: set[str], rules: dict[str, int]) -> None:
    _unique((e.designation_id for e in bundle.blocked_by), "BLOCKED_BY")
    _unique((e.designation_id for e in bundle.released_by), "RELEASED_BY")
    revoked = {}
    for edge in bundle.blocked_by:
        if (
            edge.canonical_id not in ids
            or rules.get(edge.rule_id) != 1
            or type(edge.designated_at) is not date
            or edge.designation_id != f"{edge.canonical_id}@{edge.designated_at}"
        ):
            raise ValueError("invalid BLOCKED_BY reference or designation")
        if any(
            value is not None
            for value in (edge.notice_no, edge.notice_doc_id, edge.legal_rule_id)
        ):
            raise ValueError("unsupported notice or citation")
        if edge.revoked_at is not None:
            if (
                type(edge.revoked_at) is not date
                or edge.revoked_at < edge.designated_at
            ):
                raise ValueError("invalid revoked_at")
            revoked[edge.designation_id] = edge.canonical_id
    for release in bundle.released_by:
        if (
            release.canonical_id not in ids
            or rules.get(release.rule_id) != 2
            or revoked.pop(release.designation_id, None) != release.canonical_id
        ):
            raise ValueError("unpaired RELEASED_BY or invalid release Rule")
    if revoked:
        raise ValueError("missing RELEASED_BY")


def _checked_rows[T](rows: tuple[T, ...], model: type[T]) -> tuple[T, ...]:
    if not isinstance(rows, tuple) or any(type(row) is not model for row in rows):
        raise ValueError("unexpected graph payload")
    return rows


def _preflight(bundle: LoadBundle, dry_run: bool) -> tuple[dict, LoadReport]:
    if type(bundle) is not LoadBundle or vars(bundle).keys() != {
        "products",
        "ingredients",
        "rules",
        "blocked_by",
        "released_by",
        "contains",
        "exclusions",
        "review_queue",
        "exceptions",
        "manifest",
    }:
        raise ValueError("unsupported bundle extension")
    if bundle.contains != ():
        raise ValueError("no CONTAINS approved for this snapshot")
    graph = {
        "Product": _checked_rows(bundle.products, Product),
        "Ingredient": _checked_rows(bundle.ingredients, Ingredient),
        "Rule": _checked_rows(bundle.rules, Rule),
        "BLOCKED_BY": _checked_rows(bundle.blocked_by, BlockedBy),
        "RELEASED_BY": _checked_rows(bundle.released_by, ReleasedBy),
    }
    counts = {label: len(rows) for label, rows in graph.items()}
    counts["CONTAINS"] = 0
    audit = {
        "exclusions": len(bundle.exclusions),
        "review_queue": len(bundle.review_queue),
        "exceptions": len(bundle.exceptions),
    }
    manifest = bundle.manifest
    if (
        manifest.error_count != 0
        or manifest.excluded_count != len(bundle.exclusions)
        or manifest.row_counts != counts | audit
        or manifest.observed_at != OBSERVED_AT
    ):
        raise ValueError("inconsistent manifest or unsupported rows")
    if manifest.hash_basis == "snapshot_bytes":
        if not manifest.snapshot_manifest_id:
            raise ValueError("missing reviewed snapshot manifest id")
        snapshot = load_snapshot_manifest(manifest.snapshot_manifest_id)
        if (
            manifest.source_hashes != snapshot.source_hashes
            or manifest.approved_ids != snapshot.approved_ids
            or manifest.source_commit != snapshot.source_commit
            or manifest.source_counts != snapshot.source_counts
        ):
            raise ValueError("snapshot hash mismatch")
    elif not dry_run or manifest.hash_basis != "canonical_jsonl":
        raise ValueError("writes require snapshot_bytes from transform_snapshot")
    ids, rules = _validate_nodes(bundle)
    _validate_edges(bundle, ids, rules)
    return graph, LoadReport(dry_run, counts, audit, committed_batches=0)


def _merge_batch(tx: _Transaction, query: str, rows: list[dict]) -> None:
    record = tx.run(query, rows=rows).single(strict=True)
    if record["processed"] != len(rows):
        raise RuntimeError("unexpected MERGE count, check database keys and endpoints")


def load_bundle(
    driver: Driver | None,
    bundle: LoadBundle,
    *,
    dry_run: bool = True,
    batch_size: int = 500,
) -> LoadReport:
    """Validate offline by default. Only explicit False permits schema/data writes."""
    if (
        type(dry_run) is not bool
        or type(batch_size) is not int
        or not 1 <= batch_size <= 1000
    ):
        raise ValueError("dry_run must be bool and batch_size an integer in [1, 1000]")
    graph, report = _preflight(bundle, dry_run)
    if dry_run:
        return report
    if driver is None:
        raise ValueError("driver required in write mode")
    committed = 0
    with driver.session() as session:
        for label, constraint in _CONSTRAINTS.items():
            if graph[label]:
                session.run(constraint).consume()
        for label, rows in graph.items():
            for start in range(0, len(rows), batch_size):
                batch = [asdict(row) for row in rows[start : start + batch_size]]
                session.execute_write(_merge_batch, _MERGES[label], batch)
                committed += 1
    return LoadReport(False, report.planned_merges, report.audit_counts, committed)
