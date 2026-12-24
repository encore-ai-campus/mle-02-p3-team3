"""Resolve product and ingredient names into review-aware ID candidates."""

from __future__ import annotations

import csv
import difflib
import json
import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from shared.graph.load_contains import LINKS as BULK_LINKS_PATHS

ROOT = Path(__file__).resolve().parents[3]
INGREDIENTS_PATH = ROOT / "shared/data/raw/block/block_ingredient_2026-12-13.json"
PRODUCTS_PATH = ROOT / "shared/data/raw/block/block_product_2026-12-13.json"
ID_MAP_PATH = ROOT / "shared/data/processed/ingredient_id_map.csv"
# 원천에 없지만 사람이 같은 성분으로 확인한 이름입니다. 원천 값을 담은 ID 대조표와 섞지 않습니다.
REVIEWED_ALIASES_PATH = ROOT / "shared/data/processed/ingredient_aliases_reviewed.csv"
# 사람이 검수한 제품-성분 연결입니다. 그래프에 CONTAINS를 적재하기 전까지 여기서 읽습니다.
APPROVED_LINKS_PATH = ROOT / "docs/review/2026-12-18_golden4_product_ingredient_link_review.csv"
_APPROVED_STATUSES = {"APPROVED"}
# 켜면 CONTAINS 적재기의 입력 목록(load_contains.LINKS)을 그대로 읽습니다. 행별 사람 확인이 아닌 승인도 섞여 있어
# 환경변수를 "1"로 켰을 때만 읽습니다.
BULK_LINKS_ENV = "PRODUCT_LINKS_BULK"
# 제품명 뒤에 붙어도 같은 제품을 가리키는 것이 분명한 질문 꼬리만 허용합니다.
_PRODUCT_QUESTION_TAIL = re.compile(
    r"\s*(?:은|는|을|를)?\s*(?:(?:직구|반입|수입|구매)(?:해도\s*(?:되나요|될까요|괜찮나요)|"
    r"(?:이|가)?\s*(?:되나요|가능한가요))|먹어도\s*(?:되나요|될까요|괜찮나요))[?.!\s]*$"
)

_SEPARATORS = re.compile(r"[\s\-‐‑‒–—―−·ㆍ]+")
_BOUNDARIES = set(" \t\r\n,.;:!?()[]{}<>\"'“”‘’|/\\")
_PARTICLES = tuple(
    sorted(
        {
            "으로부터", "으로는", "으로도", "으로", "에게서", "까지는",
            "부터는", "이라고", "이라도", "에서는", "에게", "에서", "이랑",
            "랑", "은", "는", "이", "가", "을", "를", "의", "도", "만",
            "과", "와", "로", "에", "까지", "부터",
        },
        key=len,
        reverse=True,
    )
)


def normalize_name(value: Any) -> str:
    """Normalize width, case, and common separators; retain hidden chars and '_'."""

    text = unicodedata.normalize("NFKC", value if isinstance(value, str) else "")
    return _SEPARATORS.sub("", text.casefold()).strip()


def _safe_for_fuzzy(value: str) -> bool:
    """Reject fuzzy suggestions for hidden/control characters and underscores."""

    return "_" not in value and not any(
        unicodedata.category(char).startswith("C") for char in value
    )


def _compact_query(value: str) -> tuple[str, set[int]]:
    """Compact spaces but retain their positions for safe mention boundaries."""

    compact: list[str] = []
    boundaries = {0}
    for char in unicodedata.normalize("NFKC", value).casefold():
        if char.isspace():
            boundaries.add(len(compact))
        elif char in "-‐‑‒–—―−·ㆍ":
            continue
        elif char in _BOUNDARIES:
            boundaries.add(len(compact))
            compact.append(char)
            boundaries.add(len(compact))
        else:
            compact.append(char)
    boundaries.add(len(compact))
    return "".join(compact), boundaries


def _split_names(value: Any) -> list[str]:
    """Split source lists on separators outside parentheses."""

    if not isinstance(value, str):
        return []
    output: list[str] = []
    current: list[str] = []
    depth = 0
    for index, char in enumerate(value):
        depth += (char == "(") - (char == ")")
        numeric_comma = (
            char == ","
            and index > 0
            and index + 1 < len(value)
            and value[index - 1].isdigit()
            and value[index + 1].isdigit()
        )
        delimiter = depth <= 0 and (
            char in ";\n" or (char == "," and not numeric_comma)
        )
        if delimiter:
            name = "".join(current).strip(" ,\t\r\n")
            if name:
                output.append(name)
            current = []
        else:
            current.append(char)
    name = "".join(current).strip(" ,\t\r\n")
    if name:
        output.append(name)
    return output


def _variants(name: str) -> set[str]:
    variants = {normalize_name(name)}
    variants.add(normalize_name(re.sub(r"\([^()]*\)", "", name)))
    variants.update(
        normalized
        for inner in re.findall(r"\(([^()]*)\)", name)
        if len(normalized := normalize_name(inner)) >= 3
    )
    return variants - {""}


def _read_rows(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as source:
        rows = json.load(source)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"Expected a JSON list of objects: {path}")
    return rows


def _read_id_map(path: Path) -> dict[str, dict[str, str]]:
    required = {"canonical_id", "name_ko_raw", "name_en_raw", "other_names_raw", "review_status"}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"ID map is missing columns: {', '.join(sorted(missing))}")
        result: dict[str, dict[str, str]] = {}
        for row in reader:
            name = normalize_name(row.get("name_ko_raw"))
            if not name:
                continue
            if name in result:
                raise ValueError(f"Duplicate canonical Korean name in ID map: {name}")
            result[name] = row
    return result


def _read_approved_links(path: Path) -> dict[str, list[tuple[str, str]]]:
    """승인된 MATCH 행만 제품 ID별 (성분 ID, 검수 당시 원문) 목록으로 읽습니다."""
    required = {"product_id", "candidate_canonical_id", "product_source_ingredients", "review_status", "decision"}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"Approved link file is missing columns: {', '.join(sorted(missing))}")
        links: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for row in reader:
            if row["review_status"] == "APPROVED" and row["decision"] == "MATCH":
                links[row["product_id"]].append(
                    (row["candidate_canonical_id"], row["product_source_ingredients"])
                )
    return dict(links)


def _read_reviewed_aliases(path: Path) -> dict[str, list[str]]:
    """승인된 행만 성분 ID별 별칭 목록으로 읽습니다."""
    required = {"alias", "canonical_id", "basis", "review_status"}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"Reviewed alias file is missing columns: {', '.join(sorted(missing))}")
        aliases: dict[str, list[str]] = defaultdict(list)
        for row in reader:
            if row["review_status"] in _APPROVED_STATUSES:
                aliases[row["canonical_id"]].append(row["alias"])
    return dict(aliases)


def _default_links_paths() -> tuple[Path, ...]:
    return BULK_LINKS_PATHS if os.environ.get(BULK_LINKS_ENV) == "1" else (APPROVED_LINKS_PATH,)


def _merge_approved_links(paths: Sequence[Path]) -> dict[str, list[tuple[str, str]]]:
    """여러 검수 파일의 승인 연결을 합칩니다. 같은 제품-성분이 두 번 나오면 거부합니다."""
    merged: dict[str, list[tuple[str, str]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    for path in paths:
        for product_id, pairs in _read_approved_links(path).items():
            for ingredient_id, reviewed_text in pairs:
                if (product_id, ingredient_id) in seen:
                    raise ValueError(f"Duplicate approved link: {product_id} -> {ingredient_id}")
                seen.add((product_id, ingredient_id))
                merged[product_id].append((ingredient_id, reviewed_text))
    return dict(merged)


class EntityResolver:
    """Resolve names and IDs. Candidate matching does not decide legal status."""

    def __init__(
        self,
        ingredients: list[dict[str, Any]],
        products: list[dict[str, Any]],
        id_map: dict[str, dict[str, str]],
        approved_links: dict[str, list[tuple[str, str]]] | None = None,
        reviewed_aliases: dict[str, list[str]] | None = None,
    ) -> None:
        canonical_id_names: dict[str, str] = {}
        for korean_name, mapped in id_map.items():
            canonical_id = str(mapped.get("canonical_id") or "").strip()
            if not canonical_id:
                continue
            if canonical_id in canonical_id_names:
                raise ValueError(f"Duplicate canonical ID in ID map: {canonical_id}")
            canonical_id_names[canonical_id] = korean_name

        self.approved_links = approved_links or {}
        self.ingredients: dict[str, dict[str, Any]] = {}
        self.products: dict[str, dict[str, Any]] = {}
        self.ingredient_names: dict[str, set[str]] = defaultdict(set)
        self.ingredient_aliases: dict[str, set[str]] = defaultdict(set)
        self.product_names: dict[str, set[str]] = defaultdict(set)
        self.product_barcodes: dict[str, set[str]] = defaultdict(set)
        # 짧은 국문명은 다른 식물 이름의 일부일 수 있어, 질문 맨 앞에 적힌 경우에만 확정합니다.
        self.leading_only_names: set[str] = set()

        for row in ingredients:
            name = str(row.get("RAW_IRDNT_NM") or "").strip()
            mapped = id_map.get(normalize_name(name))
            if not mapped or not mapped.get("canonical_id", "").strip():
                continue
            entity_id = mapped["canonical_id"].strip()
            ingredient = {
                "id": entity_id,
                "name": name,
                "name_en": str(
                    mapped.get("name_en_corrected") or row.get("RAW_IRDNT_ENG_NM") or ""
                ).strip(),
                "source_listing_status": str(row.get("APPN_RELS_DVS") or "").strip().upper(),
                "designated_at": row.get("APPN_DT"),
                "released_at": row.get("RELS_DT"),
                "review_status": mapped.get("review_status", "PENDING").strip().upper(),
            }
            self.ingredients[entity_id] = ingredient
            for primary_name in (ingredient["name"], ingredient["name_en"]):
                if primary_name:
                    self.ingredient_names[normalize_name(primary_name)].add(entity_id)
            # 원천 이름 뒤 "* 조건" 문구는 질문에 적지 않습니다. 조건은 그래프의 condition_text가 따로 판정합니다.
            if "*" in name:
                base = name.split("*")[0].strip()
                for part in (base, *base.split("/")):
                    if key := normalize_name(part):
                        self.ingredient_names[key].add(entity_id)
            if short := normalize_name(mapped.get("name_ko_short")):
                self.ingredient_names[short].add(entity_id)
                self.leading_only_names.add(short)
            # 학명 끝의 명명자 약자(L.) 없이 적어도 같은 종입니다.
            if corrected := str(mapped.get("name_en_corrected") or "").strip():
                self.ingredient_names[normalize_name(corrected.removesuffix(" L."))].add(entity_id)
            aliases = _split_names(row.get("RAW_IRDNT_ETC_NM"))
            aliases += _split_names(mapped.get("other_names_raw"))
            for alias in aliases:
                # 원천의 나열 끝 "젤라틴 등"은 "젤라틴"으로도 찾습니다.
                for variant in _variants(alias) | _variants(alias.removesuffix(" 등")):
                    self.ingredient_aliases[variant].add(entity_id)
            for alias in (reviewed_aliases or {}).get(entity_id, []):
                self.ingredient_aliases[normalize_name(alias)].add(entity_id)

        for row in products:
            source_id = str(row.get("SELF_IMPORT_SEQ") or "").strip()
            name = str(row.get("PRDT_NM") or "").strip()
            if not source_id or not name:
                continue
            entity_id = f"MFDS-PRD-{source_id}"
            product = {
                "id": entity_id,
                "name": name,
                "ingredients_raw": str(row.get("INGR_NM_LST") or ""),
                "barcode": str(row.get("BARCD_CTN") or "").strip(),
                # I2715 CRET_DTM is the block-list registration date. Keep the
                # legacy key because the search agent renders it as such.
                "registered_at": row.get("CRET_DTM"),
                # STT_YMD is the separate application start date and may be blank.
                "effective_from": row.get("STT_YMD") or None,
                "source_updated_at": row.get("LAST_UPDT_DTM"),
            }
            self.products[entity_id] = product
            self.product_names[normalize_name(name)].add(entity_id)
            if product["barcode"]:
                self.product_barcodes[product["barcode"]].add(entity_id)

    @classmethod
    def from_files(
        cls,
        ingredients_path: str | Path = INGREDIENTS_PATH,
        products_path: str | Path = PRODUCTS_PATH,
        id_map_path: str | Path = ID_MAP_PATH,
        approved_links_path: str | Path | None = None,
    ) -> EntityResolver:
        return cls(
            _read_rows(Path(ingredients_path)),
            _read_rows(Path(products_path)),
            _read_id_map(Path(id_map_path)),
            _merge_approved_links(
                _default_links_paths() if approved_links_path is None else (Path(approved_links_path),)
            ),
            _read_reviewed_aliases(REVIEWED_ALIASES_PATH),
        )

    @staticmethod
    def _has_suffix_boundary(text: str, end: int, boundaries: set[int]) -> bool:
        while end < len(text):
            if end in boundaries or text[end] in _BOUNDARIES:
                return True
            particle = next((item for item in _PARTICLES if text.startswith(item, end)), None)
            if particle is None:
                return False
            end += len(particle)
        return True

    def _mentions(self, query: str, names: dict[str, set[str]]) -> dict[str, int]:
        text, boundaries = _compact_query(query)
        matches: dict[str, int] = {}
        for name, ids in names.items():
            if not name:
                continue
            start = 0
            while (position := text.find(name, start)) >= 0:
                end = position + len(name)
                before_ok = (
                    position == 0
                    or position in boundaries
                    or text[position - 1] in _BOUNDARIES
                )
                if before_ok and self._has_suffix_boundary(text, end, boundaries):
                    tier = 1 if position == 0 and end == len(text) else 3
                    for entity_id in ids:
                        matches[entity_id] = min(matches.get(entity_id, tier), tier)
                start = position + 1
        return matches

    def _ingredient_matches(self, query: str) -> list[tuple[int, str]]:
        matches = self._mentions(query, self.ingredient_names)
        for entity_id, tier in self._mentions(query, self.ingredient_aliases).items():
            tier = 2 if tier == 1 else tier
            matches[entity_id] = min(matches.get(entity_id, tier), tier)
        if not matches and _safe_for_fuzzy(query):
            normalized = normalize_name(query)
            nearby = difflib.get_close_matches(
                normalized, list(self.ingredient_names), n=3, cutoff=0.85
            )
            for name in nearby:
                for entity_id in self.ingredient_names[name]:
                    matches[entity_id] = 4
        return sorted((tier, entity_id) for entity_id, tier in matches.items())

    def _product_matches(self, query: str) -> list[tuple[int, str]]:
        barcode = query.strip()
        if hits := self.product_barcodes.get(barcode):
            return [(1, entity_id) for entity_id in sorted(hits)]
        normalized = normalize_name(query)
        if hits := self.product_names.get(normalized):
            return [(1, entity_id) for entity_id in sorted(hits)]
        name_only = _PRODUCT_QUESTION_TAIL.sub("", query)
        if name_only != query and (hits := self.product_names.get(normalize_name(name_only))):
            return [(1, entity_id) for entity_id in sorted(hits)]
        mentions = self._mentions(query, self.product_names)
        if mentions:
            return sorted((tier, entity_id) for entity_id, tier in mentions.items())
        nearby = (
            difflib.get_close_matches(
                normalized, list(self.product_names), n=3, cutoff=0.85
            )
            if _safe_for_fuzzy(query)
            else []
        )
        return sorted(
            (4, entity_id)
            for name in nearby
            for entity_id in self.product_names[name]
        )

    def links(self, product_id: str) -> tuple[list[str], list[str]]:
        """Return candidate ingredient IDs and unmatched source ingredient strings.

        Product-to-ingredient links remain unreviewed candidates; callers must
        not put them in confirmed paths or ``RetrievalResult.entities``.
        """

        product = self.products[product_id]
        linked: set[str] = set()
        unlinked: list[str] = []
        for raw_name in _split_names(product["ingredients_raw"]):
            hits: set[str] = set()
            for variant in _variants(raw_name):
                hits.update(self.ingredient_names.get(variant, set()))
                hits.update(self.ingredient_aliases.get(variant, set()))
            if hits:
                linked.update(hits)
            else:
                unlinked.append(raw_name)
        return sorted(linked), unlinked

    def _listed(self, keys: set[str]) -> set[str]:
        return set().union(*(self.ingredient_names.get(k, set()) | self.ingredient_aliases.get(k, set()) for k in keys))

    def approved(self, product_id: str) -> tuple[list[str], list[str]]:
        """승인 연결의 성분 ID와, 승인 연결이 덮지 못한 원재료 표기를 돌려줍니다.

        검수 당시 원재료 문자열이 지금 원천과 다르면 그 승인은 쓰지 않습니다.
        """
        raw = self.products[product_id]["ingredients_raw"]
        ids = sorted(
            {
                ingredient_id
                for ingredient_id, reviewed_text in self.approved_links.get(product_id, [])
                if reviewed_text == raw
                and self.ingredients.get(ingredient_id, {}).get("review_status") in _APPROVED_STATUSES
            }
        )
        remaining = []
        for token in _split_names(raw):
            # 표기 전체가 사전에 있으면 그 성분만 봅니다(정식 이름이 별칭보다 먼저). 괄호 앞 이름이 다른 성분일 수 있습니다(Nandrolone(M1)).
            keys = _variants(token) | {normalize_name(token.split("(", 1)[0])}
            full = normalize_name(token)
            hits = self.ingredient_names.get(full) or self.ingredient_aliases.get(full) or self._listed(keys)
            if not hits & set(ids):
                remaining.append(token)
        return ids, remaining

    def resolve(self, query: str) -> list[dict[str, Any]]:
        """Return ordered candidates with tier and review state."""

        results: list[dict[str, Any]] = []
        ingredient_matches = self._ingredient_matches(query)
        unique_ingredient = len(ingredient_matches) == 1
        for tier, entity_id in ingredient_matches:
            ingredient = self.ingredients[entity_id]
            approved = ingredient["review_status"] in _APPROVED_STATUSES
            results.append(
                {
                    "kind": "성분",
                    "tier": tier,
                    "id": entity_id,
                    "name": ingredient["name"],
                    "name_en": ingredient["name_en"],
                    "source_listing_status": ingredient["source_listing_status"],
                    "review_status": ingredient["review_status"],
                    "confirmed": unique_ingredient and tier <= 2 and approved,
                }
            )

        product_matches = self._product_matches(query)
        unique_product = len(product_matches) == 1 and product_matches[0][0] == 1
        for tier, entity_id in product_matches:
            product = self.products[entity_id]
            linked, unlinked = self.links(entity_id)
            approved_ids, unapproved = self.approved(entity_id)
            results.append(
                {
                    "kind": "제품",
                    "tier": tier,
                    "id": entity_id,
                    "name": product["name"],
                    "linked": linked,
                    "unlinked": unlinked,
                    "approved": approved_ids,
                    "unapproved": unapproved,
                    "links_reviewed": bool(approved_ids) and not unapproved,
                    "confirmed": unique_product,
                }
            )
        return results


_DEFAULT_RESOLVER: EntityResolver | None = None


def resolve_entity(
    query: str, resolver: EntityResolver | None = None
) -> list[dict[str, Any]]:
    """Convenience function using the repository snapshot unless injected."""

    global _DEFAULT_RESOLVER
    if resolver is None:
        if _DEFAULT_RESOLVER is None:
            _DEFAULT_RESOLVER = EntityResolver.from_files()
        resolver = _DEFAULT_RESOLVER
    return resolver.resolve(query)
