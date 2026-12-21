"""Pure structural conversion for the 2026-12-13 snapshot.

Use transform_snapshot with original file bytes for a pinned load. transform_bundle
accepts explicitly supplied rows for local checks and does not certify file identity.
No legal texts, Article/ArticleVersion/Chunk, citations (CITES, BASED_ON), or
confirmed product links are supported pending review.
"""

import csv
import io
import json
import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
from typing import Literal

from shared.graph.manifest import (
    DEFAULT_SNAPSHOT_MANIFEST_ID,
    OBSERVED_AT,
    Manifest,
    jsonl,
    load_snapshot_manifest,
    verified_hashes,
)

type Row = Mapping[str, str | None]


@dataclass(frozen=True)
class Product:
    product_id: str
    name: str
    maker: str | None
    country: str | None
    listed_at: date
    observed_at: date = OBSERVED_AT
    evidence_status: Literal["UNKNOWN"] = "UNKNOWN"


@dataclass(frozen=True)
class Ingredient:
    canonical_id: str
    source_system: str
    name_ko: str
    name_en: str
    condition_text: str | None
    source_id: None = None
    source_id_status: Literal["NO_ID_FIELD"] = "NO_ID_FIELD"
    category: None = None
    in_block_list: bool = True
    observed_at: date = OBSERVED_AT


@dataclass(frozen=True)
class Rule:
    rule_id: str
    paragraph: int
    item: int
    kind: Literal["지정", "해제"]


@dataclass(frozen=True)
class ReleasedBy:
    canonical_id: str
    rule_id: str
    designation_id: str


@dataclass(frozen=True)
class BlockedBy:
    canonical_id: str
    rule_id: str
    designation_id: str
    designated_at: date
    revoked_at: date | None
    notice_no: None = None
    notice_doc_id: None = None
    legal_rule_id: None = None


@dataclass(frozen=True)
class ReviewItem:
    product_id: str
    raw_text: str
    candidate_ids: tuple[str, ...]
    reviewed: Literal[False] = False


@dataclass(frozen=True)
class MissingField:
    product_id: str
    field: str


@dataclass(frozen=True)
class LoadBundle:
    products: tuple[Product, ...]
    ingredients: tuple[Ingredient, ...]
    rules: tuple[Rule, ...]
    blocked_by: tuple[BlockedBy, ...]
    released_by: tuple[ReleasedBy, ...]
    contains: tuple[()]
    review_queue: tuple[ReviewItem, ...]
    exclusions: tuple[str, ...]
    exceptions: tuple[MissingField, ...]
    manifest: Manifest

    def jsonl(self) -> dict[str, bytes]:
        """Return separate graph and audit files in memory. Never ingest audit files."""
        return {
            "Product.jsonl": jsonl(self.products),
            "Ingredient.jsonl": jsonl(self.ingredients),
            "Rule.jsonl": jsonl(self.rules),
            "BLOCKED_BY.jsonl": jsonl(self.blocked_by),
            "RELEASED_BY.jsonl": jsonl(self.released_by),
            "CONTAINS.jsonl": jsonl(self.contains),
            "review_queue.jsonl": jsonl(self.review_queue),
            "exclusions.jsonl": jsonl(
                {"canonical_id": cid, "reason": "PENDING"} for cid in self.exclusions
            ),
            "exceptions.jsonl": jsonl(self.exceptions),
            "manifest.jsonl": jsonl([self.manifest]),
        }


def _text(row: Row, field: str, *, optional: bool = False) -> str:
    value = row.get(field)
    if optional and (value is None or isinstance(value, str) and not value.strip()):
        return ""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing or invalid {field}")
    return value


def _date(row: Row, field: str, *, compact: bool = False) -> date:
    raw = _text(row, field)
    pattern = r"[0-9]{8}" if compact else r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    if not re.fullmatch(pattern, raw):
        raise ValueError(f"invalid {field}: {raw}")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"invalid {field}: {raw}") from exc


def _rule(row: Row, paragraph: int) -> Rule:
    field = "APPN_RSN" if paragraph == 1 else "RELS_RSN"
    refs = re.findall(r"제44조의3\s*제([0-9]+)항\s*제([0-9]+)호", _text(row, field))
    if len(refs) != 1 or refs[0][0] != str(paragraph):
        raise ValueError(f"missing or ambiguous Rule in {field}")
    item = refs[0][1]
    if not re.fullmatch("[1-7]" if paragraph == 1 else "[1-4]", item):
        raise ValueError(f"invalid Rule item in {field}")
    return Rule(
        f"44조의3{'①②'[paragraph - 1]}-{item}",
        paragraph,
        int(item),
        "지정" if paragraph == 1 else "해제",
    )


def _ingredient_rows(
    ingredients: Sequence[Row], ingredient_map: Sequence[Row]
) -> Iterator[tuple[str, Row, list[Row]]]:
    """Join by exact Korean source name. Verify the other raw fields independently."""
    events: dict[str, list[Row]] = defaultdict(list)
    for row in ingredients:
        events[_text(row, "RAW_IRDNT_NM")].append(row)
    seen = set()
    for mapping in ingredient_map:
        cid = _text(mapping, "canonical_id")
        if not re.fullmatch(r"ING-[0-9]{6}", cid) or cid in seen:
            raise ValueError(f"invalid or duplicate canonical_id: {cid}")
        seen.add(cid)
        if (
            _text(mapping, "source_system") != f"block_ingredient_{OBSERVED_AT}"
            or _date(mapping, "first_snapshot") != OBSERVED_AT
            or _text(mapping, "source_id_status") != "NO_ID_FIELD"
            or mapping.get("source_id") != ""
            or _text(mapping, "review_status") not in ("APPROVED", "PENDING")
        ):
            raise ValueError(f"inconsistent source or approval metadata for {cid}")
        history = events.pop(_text(mapping, "name_ko_raw"), [])
        if not history:
            raise ValueError(f"missing source or ambiguous mapping for {cid}")
        history.sort(key=lambda row: _date(row, "APPN_DT"))
        name_en = _text(mapping, "name_en_raw")
        aliases = _text(mapping, "other_names_raw", optional=True)
        previous_date = None
        for event in history:
            if event["APPN_DT"] == previous_date:
                raise ValueError(f"duplicate designation for {cid}@{previous_date}")
            previous_date = event["APPN_DT"]
            if _text(event, "APPN_RELS_DVS") not in ("Y", "N"):
                raise ValueError(f"invalid listing status for {cid}")
            if (
                _text(event, "RAW_IRDNT_ENG_NM") != name_en
                or _text(event, "RAW_IRDNT_ETC_NM", optional=True) != aliases
            ):
                raise ValueError(f"inconsistent source names for {cid}")
        if history[-1]["APPN_RELS_DVS"] != _text(mapping, "source_listing_status"):
            raise ValueError(f"inconsistent listing status for {cid}")
        yield cid, mapping, history
    if events:
        raise ValueError("unmapped ingredient source rows")


def _designation(
    cid: str, event: Row, rules: dict[str, Rule]
) -> tuple[BlockedBy, ReleasedBy | None]:
    start = _date(event, "APPN_DT")
    # Derived event key, following 04_load_neo4j. Same-day collisions are fatal.
    key = f"{cid}@{start}"
    rule = _rule(event, 1)
    rules[rule.rule_id] = rule
    status = _text(event, "APPN_RELS_DVS")
    if status == "N":
        end = _date(event, "RELS_DT")
        if end < start:
            raise ValueError(f"release before designation: {key}")
        release = _rule(event, 2)
        rules[release.rule_id] = release
        return BlockedBy(cid, rule.rule_id, key, start, end), ReleasedBy(
            cid, release.rule_id, key
        )
    if event.get("RELS_DT") or event.get("RELS_RSN"):
        raise ValueError(f"inconsistent release details: {key}")
    return BlockedBy(cid, rule.rule_id, key, start, None), None


def _products(
    products: Sequence[Row], candidates: Mapping[str, set[str]]
) -> tuple[tuple[Product, ...], tuple[ReviewItem, ...], tuple[MissingField, ...]]:
    catalog, queue, exceptions = {}, [], []
    for row in products:
        seq = _text(row, "SELF_IMPORT_SEQ")
        pid = f"MFDS-PRD-{seq}"
        if not re.fullmatch("[0-9]+", seq) or pid in catalog:
            raise ValueError(f"invalid or duplicate product_id: {pid}")
        for field in ("STT_YMD", "INGR_NM_LST", "MUFC_NM", "MUFC_CNTRY_NM"):
            if not _text(row, field, optional=True):
                exceptions.append(MissingField(pid, field))
        for field in ("STT_YMD", "LAST_UPDT_DTM"):
            if _text(row, field, optional=True):
                _date(row, field, compact=True)
        catalog[pid] = Product(
            pid,
            _text(row, "PRDT_NM").strip(),
            _text(row, "MUFC_NM", optional=True) or None,
            _text(row, "MUFC_CNTRY_NM", optional=True) or None,
            _date(row, "CRET_DTM", compact=True),
        )
        if raw := _text(row, "INGR_NM_LST", optional=True):
            # Only suggest exact tokens. Preserve the full text for manual review.
            ids = {
                cid
                for token in raw.split(",")
                for cid in candidates.get(token.strip(), ())
            }
            queue.append(ReviewItem(pid, raw, tuple(sorted(ids))))
    return tuple(catalog.values()), tuple(queue), tuple(exceptions)


def transform_bundle(
    products: Sequence[Row],
    ingredients: Sequence[Row],
    ingredient_map: Sequence[Row],
    *,
    include_pending: bool = False,
) -> LoadBundle:
    """Validate explicit input rows, aborting on any unsafe mapping or graph key.

    include_pending=True loads PENDING ingredients like approved ones (owner decision:
    load everything first, correct and reload later). Default keeps the reviewed scope.
    """
    approved, excluded, blocked, released = [], [], [], []
    rules: dict[str, Rule] = {}
    candidates: dict[str, set[str]] = defaultdict(set)
    for cid, mapping, history in sorted(_ingredient_rows(ingredients, ingredient_map)):
        if mapping["review_status"] == "PENDING" and not include_pending:
            excluded.append(cid)
            continue
        name, mark, condition = _text(mapping, "name_ko_raw").partition("*")
        if not name.strip() or (mark and not condition.strip()):
            raise ValueError(f"invalid name or missing condition_text for {cid}")
        ingredient = Ingredient(
            cid,
            _text(mapping, "source_system"),
            name.strip(),
            # 원천 영문명이 틀린 행은 검수자가 적은 정정값을 씁니다. 원천 대조는 name_en_raw로 합니다.
            _text(mapping, "name_en_corrected", optional=True) or _text(mapping, "name_en_raw"),
            condition.strip() or None,
        )
        approved.append(ingredient)
        for label in (ingredient.name_ko, ingredient.name_en):
            candidates[label].add(cid)
        previous = None
        for event in history:
            edge, release = _designation(cid, event, rules)
            if previous and (
                previous.revoked_at is None or previous.revoked_at >= edge.designated_at
            ):
                raise ValueError(
                    f"duplicate or overlapping designation: {edge.designation_id}"
                )
            blocked.append(edge)
            if release:
                released.append(release)
            previous = edge

    catalog, queue, exceptions = _products(products, candidates)
    sources = {
        "products": products,
        "ingredients": ingredients,
        "ingredient_map": ingredient_map,
    }
    manifest = Manifest(
        source_hashes={
            key: sha256(jsonl(rows)).hexdigest() for key, rows in sources.items()
        },
        hash_basis="canonical_jsonl",
        source_counts={key: len(rows) for key, rows in sources.items()},
        row_counts={
            "Product": len(catalog),
            "Ingredient": len(approved),
            "Rule": len(rules),
            "BLOCKED_BY": len(blocked),
            "RELEASED_BY": len(released),
            "CONTAINS": 0,
            "review_queue": len(queue),
            "exclusions": len(excluded),
            "exceptions": len(exceptions),
        },
        approved_ids=tuple(i.canonical_id for i in approved),
        excluded_count=len(excluded),
    )
    return LoadBundle(
        products=catalog,
        ingredients=tuple(approved),
        rules=tuple(rules[k] for k in sorted(rules)),
        blocked_by=tuple(blocked),
        released_by=tuple(released),
        contains=(),
        review_queue=queue,
        exclusions=tuple(excluded),
        exceptions=exceptions,
        manifest=manifest,
    )


def transform_snapshot(
    products: bytes,
    ingredients: bytes,
    ingredient_map: bytes,
    *,
    manifest_id: str = DEFAULT_SNAPSHOT_MANIFEST_ID,
    include_pending: bool = False,
) -> LoadBundle:
    """Check source bytes against a committed, versioned approval manifest."""
    snapshot = load_snapshot_manifest(manifest_id)
    sources = {"products": products, "ingredients": ingredients, "ingredient_map": ingredient_map}
    hashes = verified_hashes(sources, expected=snapshot.source_hashes)
    if {name: len(json.loads(data)) for name, data in sources.items() if name != "ingredient_map"} != {
        name: snapshot.source_counts[name] for name in ("products", "ingredients")
    }:
        raise ValueError("source row count mismatch")
    if len(list(csv.DictReader(io.StringIO(ingredient_map.decode("utf-8-sig"), newline="")))) != snapshot.source_counts["ingredient_map"]:
        raise ValueError("ingredient_map row count mismatch")
    mapping = csv.DictReader(
        io.StringIO(ingredient_map.decode("utf-8-sig"), newline="")
    )
    bundle = transform_bundle(
        json.loads(products), json.loads(ingredients), list(mapping), include_pending=include_pending
    )
    if bundle.manifest.approved_ids != snapshot.approved_ids:
        raise ValueError("approved IDs do not match reviewed snapshot manifest")
    return replace(
        bundle,
        manifest=replace(
            bundle.manifest,
            source_hashes=hashes,
            hash_basis="snapshot_bytes",
            snapshot_manifest_id=snapshot.manifest_id,
            source_commit=snapshot.source_commit,
        ),
    )
