import pytest

from members.search.tools.resolve_entity import (
    EntityResolver,
    _split_names,
    normalize_name,
)


def resolver():
    ingredients = [
        {
            "APPN_RELS_DVS": "Y",
            "RAW_IRDNT_NM": "에보디아민",
            "RAW_IRDNT_ENG_NM": "Evodiamine",
            "RAW_IRDNT_ETC_NM": "Evodiamine compound",
            "APPN_DT": "2026-02-05",
            "RELS_DT": None,
        },
        {
            "APPN_RELS_DVS": "N",
            "RAW_IRDNT_NM": "실버",
            "RAW_IRDNT_ENG_NM": "Silver",
            "RAW_IRDNT_ETC_NM": None,
            "APPN_DT": "2020-01-01",
            "RELS_DT": "2021-01-01",
        },
    ]
    products = [
        {
            "SELF_IMPORT_SEQ": "20269931",
            "PRDT_NM": "BLACKMARKET CUTS Pre Workout",
            "INGR_NM_LST": "Evodiamine, Unmatched Compound",
            "BARCD_CTN": "840191606595",
            "CRET_DTM": "20261123",
            "STT_YMD": "20261112",
            "LAST_UPDT_DTM": "20261112",
        }
    ]
    id_map = {
        "에보디아민": {
            "canonical_id": "ING-000001",
            "other_names_raw": "Evodiamine alias",
            "review_status": "PENDING",
        },
        "실버": {
            "canonical_id": "ING-000002",
            "other_names_raw": "",
            "review_status": "APPROVED",
        },
    }
    return EntityResolver(ingredients, products, id_map)


def test_product_registration_and_application_dates_keep_distinct_meanings():
    product = resolver().products["MFDS-PRD-20269931"]

    assert product["registered_at"] == "20261123"
    assert product["effective_from"] == "20261112"


def test_product_without_application_start_still_has_registration_date():
    product = EntityResolver(
        [],
        [{"SELF_IMPORT_SEQ": "1", "PRDT_NM": "제품", "CRET_DTM": "20261123", "STT_YMD": ""}],
        {},
    ).products["MFDS-PRD-1"]

    assert product["registered_at"] == "20261123"
    assert product["effective_from"] is None


def test_exact_ingredient_match_uses_canonical_id_but_pending_id_is_unconfirmed():
    result = resolver().resolve("에보디아민")

    assert result[0]["id"] == "ING-000001"
    assert result[0]["tier"] == 1
    assert result[0]["review_status"] == "PENDING"
    assert result[0]["confirmed"] is False


def test_duplicate_canonical_ids_are_rejected():
    ingredients = [
        {"RAW_IRDNT_NM": "성분 가", "RAW_IRDNT_ENG_NM": "Ingredient A"},
        {"RAW_IRDNT_NM": "성분 나", "RAW_IRDNT_ENG_NM": "Ingredient B"},
    ]
    id_map = {
        "성분 가": {"canonical_id": "ING-000001", "review_status": "APPROVED"},
        "성분 나": {"canonical_id": "ING-000001", "review_status": "APPROVED"},
    }

    with pytest.raises(ValueError, match="Duplicate canonical ID"):
        EntityResolver(ingredients, [], id_map)


def test_duplicate_english_name_keeps_both_candidates_unconfirmed():
    ingredients = [
        {"APPN_RELS_DVS": "Y", "RAW_IRDNT_NM": "성분 가", "RAW_IRDNT_ENG_NM": "Shared Name"},
        {"APPN_RELS_DVS": "Y", "RAW_IRDNT_NM": "성분 나", "RAW_IRDNT_ENG_NM": "Shared Name"},
    ]
    id_map = {
        "성분가": {"canonical_id": "ING-000001", "review_status": "APPROVED"},
        "성분나": {"canonical_id": "ING-000002", "review_status": "APPROVED"},
    }

    result = EntityResolver(ingredients, [], id_map).resolve("Shared Name")

    assert [item["id"] for item in result] == ["ING-000001", "ING-000002"]
    assert all(item["confirmed"] is False for item in result)


def test_name_splitting_handles_unspaced_delimiters_and_numeric_commas():
    assert _split_names("Guggul(resin),Shilajit") == ["Guggul(resin)", "Shilajit"]
    assert _split_names("1,3-DMAA, Yohimbine") == ["1,3-DMAA", "Yohimbine"]


def test_question_particle_after_ingredient_name_is_recognized():
    result = resolver().resolve("에보디아민만으로도 차단되나요?")

    assert [item["id"] for item in result] == ["ING-000001"]
    assert result[0]["tier"] == 3


def test_ingredient_prefix_inside_a_different_name_is_not_a_match():
    exact = resolver().resolve("에보디아민")
    result = resolver().resolve("에보디아민산이 든 제품은요?")

    assert exact[0]["id"] == "ING-000001"
    assert result == []


def test_unreviewed_product_ingredient_link_is_exposed_only_as_candidate():
    match = resolver().resolve("BLACKMARKET CUTS Pre Workout")[0]

    assert match["id"] == "MFDS-PRD-20269931"
    assert match["linked"] == ["ING-000001"]
    assert match["unlinked"] == ["Unmatched Compound"]
    assert match["links_reviewed"] is False


def test_barcode_resolves_product_id():
    result = resolver().resolve("840191606595")

    assert result[0]["id"] == "MFDS-PRD-20269931"
    assert result[0]["tier"] == 1


def test_invisible_format_character_is_not_silently_removed():
    exact = resolver().resolve("Evodiamine")
    hidden = resolver().resolve("Evo\u200bdiamine")
    underscored = resolver().resolve("Evodiamine_sulfate")

    assert exact[0]["id"] == "ING-000001"
    assert hidden == []
    assert underscored == []


def test_approved_released_ingredient_stays_a_candidate_not_a_block_decision():
    result = resolver().resolve("Silver")

    assert result[0]["id"] == "ING-000002"
    assert result[0]["source_listing_status"] == "N"
    assert "active" not in result[0]
    assert result[0]["confirmed"] is True


def test_condition_text_and_trailing_etc_do_not_hide_an_ingredient_name():
    name = "곤약/글루코만난  * 미니컵젤리에 한함"
    row = {"RAW_IRDNT_NM": name, "RAW_IRDNT_ETC_NM": "콜라겐, 젤라틴 등"}
    mapped = {"canonical_id": "ING-000001", "review_status": "APPROVED"}
    built = EntityResolver([row], [], {normalize_name(name): mapped})

    for key in ("곤약", "글루코만난"):
        assert built.ingredient_names[key] == {"ING-000001"}
    assert built.ingredient_aliases["젤라틴"] == {"ING-000001"}
    assert built.ingredients["ING-000001"]["name"] == name
