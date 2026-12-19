"""Map read-only graph rows into the search result contract."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any, NotRequired, TypedDict

from shared.contracts.schemas import Evidence, EvidencePath, RetrievalResult

_INGREDIENT_ID = re.compile(r"ING-[0-9]{6}")
_ROW_FIELDS = ("ingredient_id", "paths", "nodes", "chunks")


class GraphPathRow(TypedDict):
    """Normalized graph query row for one resolved ingredient.

    All four fields are required. Only ``BLOCKED_BY`` paths are passed on:
    release dates live in ``BLOCKED_BY.revoked_at``, and ``RELEASED_BY`` is an
    auxiliary relation that is not delivered as a path.

    ``nodes`` and ``chunks`` contain serialized ``Evidence`` values; ``paths``
    contains serialized ``EvidencePath`` values. The database adapter is kept
    outside this mapper so the contract can be exercised without Neo4j.
    """

    ingredient_id: str
    paths: list[dict[str, Any]]
    nodes: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    has_unversioned_basis: NotRequired[bool]


def _merge_evidence(
    existing: list[Evidence],
    incoming: Iterable[Mapping[str, Any]],
) -> list[Evidence]:
    by_id: dict[str, Evidence] = {}
    for item in existing:
        previous = by_id.get(item.evidence_id)
        if previous is not None and previous != item:
            raise ValueError(
                f"같은 근거 ID에 서로 다른 내용이 있습니다: {item.evidence_id}"
            )
        by_id[item.evidence_id] = item
    for raw in incoming:
        item = Evidence.model_validate(raw)
        previous = by_id.get(item.evidence_id)
        if previous is not None and previous != item:
            raise ValueError(
                f"같은 근거 ID에 서로 다른 내용이 있습니다: {item.evidence_id}"
            )
        by_id[item.evidence_id] = item
    return list(by_id.values())


def multi_hop_paths(
    retrieval: RetrievalResult,
    rows: Iterable[GraphPathRow | Mapping[str, Any]],
) -> RetrievalResult:
    """Merge normalized graph rows for already-resolved ingredient IDs.

    Only ingredient IDs already present in ``retrieval.entities`` are allowed
    to contribute paths or evidence. The resolver places only reviewed
    ingredient IDs there; unexpected graph rows (including pending IDs) are
    excluded; malformed rows (missing fields, bad ID format) raise ``ValueError``.
    Query failures must propagate from the adapter, never become empty rows. This function maps query results; it does not connect to Neo4j or
    decide whether a path has enough evidence for an answer.
    """
    allowed_ingredients = {
        entity_id
        for entity_id in retrieval.entities
        if _INGREDIENT_ID.fullmatch(entity_id)
    }
    nodes = list(retrieval.nodes)
    chunks = list(retrieval.chunks)
    paths = list(retrieval.paths)
    seen_paths = {
        json.dumps(path.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        for path in paths
    }

    for row in rows:
        missing = [name for name in _ROW_FIELDS if name not in row]
        if missing:
            raise ValueError(f"그래프 행에 필수 필드가 없습니다: {', '.join(missing)}")
        for name in ("paths", "nodes", "chunks"):
            if not isinstance(row[name], list):
                raise ValueError(  # noqa: TRY004 - 계약 위반은 모두 ValueError로 통일
                    f"그래프 행의 {name}는 리스트여야 합니다: {type(row[name]).__name__}"
                )
        ingredient_id = row["ingredient_id"]
        if not isinstance(ingredient_id, str) or not _INGREDIENT_ID.fullmatch(
            ingredient_id
        ):
            raise ValueError(
                f"ingredient_id 형식이 올바르지 않습니다: {ingredient_id!r}"
            )
        if ingredient_id not in allowed_ingredients:
            continue  # 형식은 유효하지만 요청되지 않은 성분(예: 미검수)은 제외

        mapped_paths = [EvidencePath.model_validate(item) for item in row["paths"]]
        for path in mapped_paths:
            if path.edge is None or path.edge.ingredient_id != ingredient_id:
                raise ValueError("path edge ingredient_id must match row ingredient_id")
            if path.edge.relation != "BLOCKED_BY":
                raise ValueError("confirmed paths require a BLOCKED_BY edge")
            key = json.dumps(
                path.model_dump(mode="json"), sort_keys=True, ensure_ascii=False
            )
            if key not in seen_paths:
                paths.append(path)
                seen_paths.add(key)

        nodes = _merge_evidence(nodes, row["nodes"])
        chunks = _merge_evidence(chunks, row["chunks"])

    return retrieval.model_copy(
        update={"nodes": nodes, "chunks": chunks, "paths": paths}
    )
