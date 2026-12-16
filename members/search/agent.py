"""검색 에이전트: 질문에서 엔티티 후보와 로컬 원천 근거를 분리해 반환합니다."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from shared.contracts.schemas import Evidence, RetrievalResult

from .tools.resolve_entity import EntityResolver, resolve_entity

_SNAPSHOT_DATE = date(2026, 12, 13)
_RESOLVER: EntityResolver | None = None


def _as_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _evidence(candidate: dict[str, Any], resolver: EntityResolver) -> Evidence | None:
    """Return evidence from the resolver's source row, without asserting a graph node."""
    entity_id = candidate["id"]
    if candidate["kind"] == "성분":
        row = resolver.ingredients.get(entity_id)
        if row is None:
            return None
        facts = [row["name"]]
        if row.get("name_en"):
            facts.append(row["name_en"])
        facts.append(f"목록 상태 {row.get('source_listing_status') or '미상'}")
        if row.get("designated_at"):
            facts.append(f"지정일 {row['designated_at']}")
        if row.get("released_at"):
            facts.append(f"해제일 {row['released_at']}")
        return Evidence(
            evidence_id=entity_id,
            source="block_ingredient",
            text="; ".join(facts),
            retrieved_at=_SNAPSHOT_DATE,
        )

    row = resolver.products.get(entity_id)
    if row is None:
        return None
    # CONTAINS links are unreviewed, so product evidence must not imply its
    # source ingredient string as a verified product-to-ingredient relation.
    facts = [row["name"]]
    if row.get("registered_at"):
        facts.append(f"목록 등록일 {row['registered_at']}")
    return Evidence(
        evidence_id=entity_id,
        source="block_product",
        text="; ".join(facts),
        retrieved_at=_SNAPSHOT_DATE,
        source_updated_at=_as_date(row.get("source_updated_at")),
    )


def _resolver() -> EntityResolver:
    global _RESOLVER
    if _RESOLVER is None:
        _RESOLVER = EntityResolver.from_files()
    return _RESOLVER


def search_node(state) -> dict[str, RetrievalResult]:
    """Resolve local source candidates into a contract-shaped retrieval result.

    This local resolver does not retrieve date-effective law versions or graph
    paths. Unconfirmed candidates and unreviewed product-ingredient links stay
    out of entities and evidence nodes; the verifier receives them as unmatched.
    """
    question = state.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Search Node requires a non-empty question")

    resolver = _resolver()
    candidates = resolve_entity(question, resolver)
    entities: list[str] = []
    unmatched: list[str] = []
    nodes: dict[str, Evidence] = {}
    match_tiers = [item["tier"] for item in candidates if isinstance(item.get("tier"), int)]

    for candidate in candidates:
        entity_id = str(candidate.get("id") or "")
        is_contract_id = (
            candidate.get("kind") == "제품" and entity_id.startswith("MFDS-PRD-")
        ) or (
            candidate.get("kind") == "성분"
            and entity_id.startswith("ING-")
            and len(entity_id) == len("ING-") + 6
            and entity_id[4:].isdigit()
        )
        if candidate.get("confirmed") and is_contract_id:
            evidence = _evidence(candidate, resolver)
            if evidence is not None:
                entities.append(entity_id)
                nodes[evidence.evidence_id] = evidence
            else:
                unmatched.append(question.strip())
        else:
            unmatched.append(question.strip())

        if candidate.get("kind") == "제품":
            linked = candidate.get("linked", [])
            product = resolver.products.get(entity_id, {})
            raw_ingredients = str(product.get("ingredients_raw") or "").strip()
            if raw_ingredients:
                unmatched.append(raw_ingredients)
            unmatched.extend(candidate.get("unlinked", []))
            if candidate.get("links_reviewed") is not True and not linked and not candidate.get("unlinked"):
                unmatched.append(question.strip())

    if not candidates:
        unmatched.append(question.strip())

    retrieval = RetrievalResult(
        entities=list(dict.fromkeys(entities)),
        match_tier=min(match_tiers) if match_tiers else None,
        unmatched_mentions=list(dict.fromkeys(item for item in unmatched if item)),
        chunks=[],
        nodes=list(nodes.values()),
        paths=[],
    )
    return {"retrieval": retrieval}
