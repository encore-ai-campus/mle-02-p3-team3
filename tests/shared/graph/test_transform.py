"""Regression checks for the 2026-12-13 structural import, without local data files."""

import copy
import json
from datetime import date

import pytest

from shared.graph import transform


@pytest.fixture
def rows():
    product = {
        "SELF_IMPORT_SEQ": "20269931",
        "PRDT_NM": "BLACKMARKET CUTS Pre Workout",
        "MUFC_NM": "Maker",
        "MUFC_CNTRY_NM": "미국",
        "CRET_DTM": "20261123",
        "STT_YMD": "20261124",
        "LAST_UPDT_DTM": "20261125",
        "INGR_NM_LST": "Evodiamine, Agmatine",
    }
    ingredient = {
        "RAW_IRDNT_NM": "에보디아민",
        "RAW_IRDNT_ENG_NM": "Evodiamine",
        "RAW_IRDNT_ETC_NM": None,
        "APPN_RELS_DVS": "Y",
        "APPN_DT": "2026-02-05",
        "APPN_RSN": "같은 법 시행규칙 제44조의3제1항제2호",
        "RELS_DT": None,
        "RELS_RSN": None,
    }
    mapping = {
        "canonical_id": "ING-000200",
        "source_system": "block_ingredient_2026-12-13",
        "first_snapshot": "2026-12-13",
        "source_id": "",
        "source_id_status": "NO_ID_FIELD",
        "source_listing_status": "Y",
        "name_ko_raw": "에보디아민",
        "name_en_raw": "Evodiamine",
        "other_names_raw": "",
        "review_status": "APPROVED",
    }
    return [product], [ingredient], [mapping]


def test_keeps_products_without_start_date_or_mentions_and_never_confirms_links(rows):
    rows[0].append(
        dict(rows[0][0], SELF_IMPORT_SEQ="20260140", STT_YMD="", INGR_NM_LST="")
    )
    bundle = transform.transform_bundle(*rows)
    assert {p.product_id: p.listed_at for p in bundle.products} == {
        "MFDS-PRD-20260140": date(2026, 11, 23),
        "MFDS-PRD-20269931": date(2026, 11, 23),
    }
    assert [(e.product_id, e.field) for e in bundle.exceptions] == [
        ("MFDS-PRD-20260140", "STT_YMD"),
        ("MFDS-PRD-20260140", "INGR_NM_LST"),
    ]
    assert not bundle.contains
    (mention,) = bundle.review_queue
    assert mention.product_id == "MFDS-PRD-20269931"
    assert mention.raw_text == "Evodiamine, Agmatine"
    assert mention.candidate_ids == ("ING-000200",)
    assert mention.reviewed is False


def test_pending_rows_excluded_even_when_english_names_are_identical(rows):
    rows[1].insert(0, dict(rows[1][0], RAW_IRDNT_NM="다른 성분"))
    rows[2].append(
        dict(
            rows[2][0],
            canonical_id="ING-000001",
            name_ko_raw="다른 성분",
            review_status="PENDING",
        )
    )
    bundle = transform.transform_bundle(*rows)
    (ingredient,) = bundle.ingredients
    assert ingredient.canonical_id == "ING-000200"
    assert ingredient.name_ko == "에보디아민"
    assert ingredient.source_id is ingredient.condition_text is None
    assert bundle.exclusions == ("ING-000001",)
    assert bundle.review_queue[0].candidate_ids == ("ING-000200",)
    assert [e.canonical_id for e in bundle.blocked_by] == ["ING-000200"]
    assert not bundle.released_by
    assert bundle.manifest.excluded_count == 1


def test_released_ingredient_keeps_paired_designation_and_release(rows):
    rows[1][0].update(
        APPN_RELS_DVS="N",
        RELS_DT="2026-05-04",
        RELS_RSN="같은 법 시행규칙 제44조의3 제2항 제1호",
    )
    rows[2][0]["source_listing_status"] = "N"
    bundle = transform.transform_bundle(*rows)
    assert bundle.ingredients[0].in_block_list
    (blocked,) = bundle.blocked_by
    (released,) = bundle.released_by
    assert blocked.designation_id == released.designation_id == "ING-000200@2026-02-05"
    assert blocked.designated_at == date(2026, 2, 5)
    assert blocked.revoked_at == date(2026, 5, 4)
    assert blocked.notice_no is blocked.notice_doc_id is blocked.legal_rule_id is None
    assert blocked.rule_id == "44조의3①-2"
    assert released.rule_id == "44조의3②-1"
    assert [(r.rule_id, r.paragraph, r.item, r.kind) for r in bundle.rules] == [
        ("44조의3①-2", 1, 2, "지정"),
        ("44조의3②-1", 2, 1, "해제"),
    ]


def test_repeated_designation_preserves_each_interval(rows):
    rows[1].append(
        dict(
            rows[1][0],
            APPN_RELS_DVS="N",
            APPN_DT="2023-07-03",
            RELS_DT="2024-04-15",
            RELS_RSN="제44조의3제2항제1호",
        )
    )
    bundle = transform.transform_bundle(*rows)
    assert [b.revoked_at for b in bundle.blocked_by] == [date(2024, 4, 15), None]
    assert len(bundle.rules) == 2


def test_condition_must_come_from_raw_name(rows):
    def rename(raw):
        rows[1][0]["RAW_IRDNT_NM"] = rows[2][0]["name_ko_raw"] = raw

    rename("조건부 성분 * 미니컵젤리에 한함")
    assert (
        transform.transform_bundle(*rows).ingredients[0].condition_text
        == "미니컵젤리에 한함"
    )
    rename("조건부 성분 * ")
    with pytest.raises(ValueError, match="condition_text"):
        transform.transform_bundle(*rows)


@pytest.mark.parametrize(
    "table, field, value",
    [
        (0, "SELF_IMPORT_SEQ", "0123x"),
        (0, "PRDT_NM", " "),
        (0, "CRET_DTM", ""),
        (0, "CRET_DTM", "20260229"),
        (0, "STT_YMD", "20261301"),
        (1, "RAW_IRDNT_NM", "unmapped"),
        (1, "APPN_DT", "2026-02-30"),
        (1, "APPN_RSN", "제44조의3제1항제8호"),
        (1, "APPN_RSN", "제44조의3제2항제1호"),
        (1, "APPN_RSN", "제25조의3제1항제2호"),
        (1, "RELS_DT", "2026-03-01"),
        (2, "review_status", "UNKNOWN"),
        (2, "canonical_id", "ING-23"),
        (2, "source_id", "guessed"),
        (2, "source_system", "old"),
        (2, "source_listing_status", "N"),
        (2, "other_names_raw", "wrong"),
        (2, "name_en_raw", "wrong"),
    ],
)
def test_rejects_invalid_dates_ids_rules_or_inconsistent_mapping(
    rows, table, field, value
):
    rows[table][0][field] = value
    with pytest.raises(ValueError):
        transform.transform_bundle(*rows)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_duplicate_keys_are_fatal(rows, index):
    rows[index].append(rows[index][0].copy())
    with pytest.raises(ValueError):
        transform.transform_bundle(*rows)


def test_reproducible_separate_jsonl_exports_and_input_fingerprints(rows):
    before = copy.deepcopy(rows)
    bundle = transform.transform_bundle(*rows)
    files = bundle.jsonl()
    assert rows == before
    assert files == transform.transform_bundle(*rows).jsonl()
    assert set(files) == {
        "Product.jsonl",
        "Ingredient.jsonl",
        "Rule.jsonl",
        "BLOCKED_BY.jsonl",
        "RELEASED_BY.jsonl",
        "CONTAINS.jsonl",
        "review_queue.jsonl",
        "exclusions.jsonl",
        "exceptions.jsonl",
        "manifest.jsonl",
    }
    assert files["CONTAINS.jsonl"] == b""
    assert json.loads(files["Product.jsonl"])["listed_at"] == "2026-11-23"
    manifest = json.loads(files["manifest.jsonl"])
    assert manifest["transformer_version"]
    assert manifest["error_count"] == 0
    assert manifest["row_counts"]["CONTAINS"] == 0
    assert manifest["row_counts"]["review_queue"] == 1
    assert manifest["hash_basis"] == "canonical_jsonl"
    assert len(manifest["source_hashes"]) == 3
    rows[0][0]["PRDT_NM"] = "changed"
    assert (
        transform.transform_bundle(*rows).manifest.source_hashes
        != bundle.manifest.source_hashes
    )


def test_snapshot_checks_raw_file_hashes_before_parsing():
    with pytest.raises(ValueError, match="SHA-256"):
        transform.transform_snapshot(b"[]", b"[]", b"old map")


@pytest.mark.parametrize(
    "release_date, reason",
    [
        ("", "제44조의3제2항제1호"),
        ("2026-02-04", "제44조의3제2항제1호"),
        ("2026-02-06", "제44조의3제2항제5호"),
        ("2026-02-06", "제44조의3제1항제1호"),
    ],
)
def test_rejects_inconsistent_or_invalid_release(rows, release_date, reason):
    rows[1][0].update(APPN_RELS_DVS="N", RELS_DT=release_date, RELS_RSN=reason)
    rows[2][0]["source_listing_status"] = "N"
    with pytest.raises(ValueError):
        transform.transform_bundle(*rows)


def test_rejects_source_without_corresponding_map_entry(rows):
    with pytest.raises(ValueError, match="unmapped"):
        transform.transform_bundle(rows[0], rows[1], [])


def test_duplicate_source_rows_fail_even_if_pending(rows):
    rows[2][0]["review_status"] = "PENDING"
    rows[1].append(rows[1][0].copy())
    with pytest.raises(ValueError, match="duplicate"):
        transform.transform_bundle(*rows)


def test_invalid_listing_status_fails_even_if_pending(rows):
    rows[2][0].update(review_status="PENDING", source_listing_status="unknown")
    rows[1][0]["APPN_RELS_DVS"] = "unknown"
    with pytest.raises(ValueError, match="listing status"):
        transform.transform_bundle(*rows)


def test_product_name_strips_trailing_nonbreaking_space(rows):
    rows[0][0].update(
        SELF_IMPORT_SEQ="20230133", PRDT_NM="Mega Premium Multi-vitamin\u00a0"
    )
    (product,) = transform.transform_bundle(*rows).products
    assert product.name == "Mega Premium Multi-vitamin"
