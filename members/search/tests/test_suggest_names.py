import pytest

from members.search import agent
from members.search.tools.resolve_entity import EntityResolver
from members.search.tools.suggest_names import (
    display_name,
    follow_up,
    is_released,
    named_ingredient,
    released_dates,
    suggest_for_question,
    suggest_ingredient_names,
    suggest_product_names,
)
from shared.contracts.schemas import Interpretation

EPHEDRINE = "에페드린(「마약류 관리에 관한 법률」제2조제3호에 해당되는 것)"


def _resolver(approved: bool = True, pending_extra: bool = False):
    rows = [
        {"RAW_IRDNT_NM": EPHEDRINE, "RAW_IRDNT_ENG_NM": "Ephedrine", "RAW_IRDNT_ETC_NM": "마황 알칼로이드"},
        {"RAW_IRDNT_NM": "요힘빈", "RAW_IRDNT_ENG_NM": "Yohimbine", "RAW_IRDNT_ETC_NM": ""},
        {"RAW_IRDNT_NM": "실데나필", "RAW_IRDNT_ENG_NM": "Sildenafil", "RAW_IRDNT_ETC_NM": ""},
    ]
    status = "APPROVED" if approved else "PENDING"
    id_map = {
        agent.normalize_name(row["RAW_IRDNT_NM"]): {"canonical_id": f"ING-00000{i}", "review_status": status}
        for i, row in enumerate(rows, start=1)
    }
    if pending_extra:  # 검수 대기 성분(요힘비닌·바데나필)이 대조표에 있는 경우
        for i, (ko, en) in enumerate([("요힘비닌", "Yohimbinine"), ("바데나필", "Vardenafil")], start=10):
            rows.append({"RAW_IRDNT_NM": ko, "RAW_IRDNT_ENG_NM": en, "RAW_IRDNT_ETC_NM": ""})
            id_map[agent.normalize_name(ko)] = {"canonical_id": f"ING-0000{i}", "review_status": "PENDING"}
    return EntityResolver(rows, [], id_map)


def test_display_name_drops_the_legal_description():
    assert display_name(EPHEDRINE) == "에페드린"
    assert display_name("요힘빈") == "요힘빈"


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("에페드란 직구해도 되나요?", ["에페드린"]),
        ("에페드란을 사도 되나요", ["에페드린"]),  # 조사가 붙은 말
        ("요힘비 직구", ["요힘빈"]),  # 세 글자 이름의 한 글자 오타
        ("sildenafill 반입돼요?", ["실데나필"]),
        ("에페 드란 직구해도 되나요?", ["에페드린"]),  # 이름 중간 띄어쓰기  # 영문 오타는 한글 대표 이름으로 보여 줍니다
    ],
)
def test_typos_get_the_approved_name(question, expected):
    assert suggest_ingredient_names(question, _resolver()) == expected


@pytest.mark.parametrize(
    "question",
    ["오늘 날씨 어때요?", "비타민C 직구 가능?", "BLACKMARKET CUTS Pre Workout 반입되나요?", "에페드린 직구해도 되나요?"],
)
def test_unrelated_or_already_exact_questions_get_no_suggestion(question):
    assert suggest_ingredient_names(question, _resolver()) == []


def test_unapproved_ingredients_are_never_suggested():
    assert suggest_ingredient_names("에페드란 직구해도 되나요?", _resolver(approved=False)) == []


def test_limit_and_unique_names():
    names = suggest_ingredient_names("에페드란 에페드란 직구", _resolver(), limit=1)
    assert names == ["에페드린"]


def test_suggest_for_question_uses_the_search_resolver(monkeypatch):
    monkeypatch.setattr(agent, "_RESOLVER", _resolver())
    assert suggest_for_question("에페드란 직구해도 되나요?") == ["에페드린"]


def test_suggest_for_question_gives_nothing_when_source_files_are_missing(monkeypatch):
    def missing():
        raise FileNotFoundError("원천 파일 없음")

    monkeypatch.setattr(agent, "_resolver", missing)
    assert suggest_for_question("에페드란") == []


@pytest.mark.parametrize("question", ["요힘비닌 직구해도 되나요?", "바데나필 든 제품 반입돼요?", "Yohimbinine 반입?", "vardenafil 직구"])
def test_exact_name_of_a_pending_ingredient_is_not_a_typo(question):
    # 검수 대기 성분의 정확한 이름이면 비슷한 승인 성분(요힘빈·실데나필)을 후보로 내지 않습니다.
    assert suggest_ingredient_names(question, _resolver(pending_extra=True)) == []


def test_exact_name_written_with_a_space_is_not_suggested_against():
    rows = [{"RAW_IRDNT_NM": "라즈베리 케톤", "RAW_IRDNT_ENG_NM": "Raspberry ketone", "RAW_IRDNT_ETC_NM": ""}]
    resolver = EntityResolver(rows, [], {"라즈베리케톤": {"canonical_id": "ING-000001", "review_status": "APPROVED"}})
    assert suggest_ingredient_names("라즈베리 케톤 직구해도 되나요?", resolver) == []


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("에페드린 됨?", EPHEDRINE),  # 짧은 이름이 대조표에 없으면 등록된 이름
        ("네/아니오로만, 에페드린ㅋㅋ ㄱㄴ?", EPHEDRINE),
        ("에페드란 직구", None),
        ("아무 말", None),
    ],
)
def test_named_ingredient_returns_the_one_exact_name(question, expected):
    assert named_ingredient(question, _resolver()) == expected


@pytest.mark.parametrize(("status", "expected"), [("N", True), ("Y", False)])
def test_is_released_reads_the_source_listing_status(status, expected):
    resolver = _resolver()
    entity_id = next(i for i, v in resolver.ingredients.items() if v["name"] == "요힘빈")
    resolver.ingredients[entity_id]["source_listing_status"] = status

    assert is_released("요힘빈", resolver) is expected


@pytest.mark.parametrize(
    ("status", "released_at", "expected"),
    [("N", "2024-04-15", ("2023-07-03", "2024-04-15")), ("N", None, None), ("Y", "2024-04-15", None)],
)
def test_released_dates_only_for_released_ingredients_with_both_dates(monkeypatch, status, released_at, expected):
    from members.search import agent

    resolver = _resolver()
    row = next(v for v in resolver.ingredients.values() if v["name"] == "요힘빈")
    row.update(source_listing_status=status, designated_at="2023-07-03", released_at=released_at)
    monkeypatch.setattr(agent, "_RESOLVER", resolver)

    assert released_dates("요힘빈") == expected


def _product_resolver(released: bool = False):
    products = [
        {"SELF_IMPORT_SEQ": str(i), "PRDT_NM": name, "INGR_NM_LST": ingredient, "CRET_DTM": "20250101"}
        for i, (name, ingredient) in enumerate(
            [
                ("Virnoux Sperm Health Support", "Yohimbine"),
                ("NeuroQ SLEEP NOW", "Sildenafil"),
                ("NeuroQ Brain Health", "Sildenafil"),
                ("Spermidine Complex", "Sildenafil"),
            ],
            start=1,
        )
    ]
    base = _resolver()
    rows = [{"RAW_IRDNT_NM": v["name"], "RAW_IRDNT_ENG_NM": v["name_en"]} for v in base.ingredients.values()]
    id_map = {
        agent.normalize_name(row["RAW_IRDNT_NM"]): {"canonical_id": f"ING-00000{i}", "review_status": "APPROVED"}
        for i, row in enumerate(rows, start=1)
    }
    resolver = EntityResolver(rows, products, id_map)
    if released:
        next(v for v in resolver.ingredients.values() if v["name"] == "요힘빈")["source_listing_status"] = "N"
    return resolver


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Virnoux Sperm 반입되나요?", ["Virnoux Sperm Health Support"]),
        ("neuroq 직구해도 돼?", ["NeuroQ Brain Health", "NeuroQ SLEEP NOW"]),
        ("Virnoux Sperm Health Support 반입되나요?", []),  # 전체 이름을 적었으면 되묻지 않습니다
        ("Sperm 반입되나요?", []),  # 짧은 말 하나는 상품명의 일부로 보지 않습니다
        ("rnoux Sper 반입되나요?", []),  # 단어 중간은 맞추지 않습니다
        ("수면 영양제 직구해도 되나요?", []),
        ("Health Support 반입되나요?", []),  # 흔한 단어만 겹치면 권하지 않습니다
    ],
)
def test_suggest_product_names_matches_whole_words_of_a_product_name(question, expected):
    assert suggest_product_names(question, _product_resolver()) == expected


def test_product_with_a_released_ingredient_is_not_suggested():
    assert suggest_product_names("Virnoux Sperm 반입되나요?", _product_resolver(released=True)) == []


def test_products_that_cannot_be_told_apart_or_asked_as_ingredient_are_not_suggested():
    rows = [
        {"SELF_IMPORT_SEQ": str(i), "PRDT_NM": name, "INGR_NM_LST": "x", "CRET_DTM": "20250101"}
        for i, name in enumerate(["Ginger-Co Plus Blend", "Ginger Co Plus Blend", "Café Lumière Shake"], start=1)
    ]
    ingredient = {"RAW_IRDNT_NM": "디엠티", "RAW_IRDNT_ENG_NM": "DMT"}
    id_map = {agent.normalize_name("디엠티"): {"canonical_id": "ING-000001", "review_status": "APPROVED"}}
    resolver = EntityResolver([ingredient], rows, id_map)

    assert suggest_product_names("Ginger Co Plus 반입되나요?", resolver) == []
    assert suggest_product_names("Café Lumière 반입되나요?", resolver) == ["Café Lumière Shake"]
    assert suggest_product_names("DMT Café Lumière 반입되나요?", resolver) == []


def _follow_up_resolver():
    rows = [
        {
            "RAW_IRDNT_NM": name, "RAW_IRDNT_ENG_NM": name_en, "RAW_IRDNT_ETC_NM": other,
            "APPN_RELS_DVS": status, "APPN_DT": "2023-07-03",
        }
        for name, name_en, other, status in [
            ("테르미날리아 아르주나", "Terminalia arjuna", "", "Y"),
            ("구연산실데나필", "Sildenafil citrate", "", "Y"),
            ("플루티카손 프로피오네이트", "Fluticasone propionate", "", "Y"),
            ("플루티카손 프로에이트", "Fluticasone furoate", "", "Y"),
            ("라즈베리 케톤", "Raspberry ketone", "", "N"),
            ("파극천", "Morinda officinalis", "꼭두서니과", "Y"),
        ]
    ]
    id_map = {
        agent.normalize_name(row["RAW_IRDNT_NM"]): {"canonical_id": f"ING-00000{i}", "review_status": "APPROVED"}
        for i, row in enumerate(rows, start=1)
    }
    return EntityResolver(rows, [], id_map)


@pytest.mark.parametrize("written", ["테르미날리아", "Terminalia"])
def test_follow_up_finds_the_listed_name_that_starts_with_the_written_word(written):
    found = follow_up(f"{written}를 직구해도 되나요?", None, "2026-12-25", _follow_up_resolver())

    assert (found.written, found.name, found.name_en) == (written, "테르미날리아 아르주나", "Terminalia arjuna")
    assert found.question == "테르미날리아 아르주나를 직구해도 되나요?"
    assert found.interpretation.included == ["테르미날리아 아르주나"]


@pytest.mark.parametrize(
    "question",
    [
        "테르미날리아 말고 다른 허브차는 직구되나요?",
        "테르미날리아 없는 차는 직구 되나요?",
        "테르미날리아 추출물 직구 되나요?",
        "구연산 직구 되나요?",  # 흔한 첨가물이고 목록 이름의 앞 세 글자일 뿐입니다
        "꼭두서니 직구 되나요?",  # 화면에 보이지 않는 별칭(꼭두서니과)의 앞부분이고 다른 원료입니다
        "플루티카손 직구 되나요?",  # 두 성분의 앞부분입니다
        "라즈베리 직구 되나요?",  # 해제 성분은 "차단 대상 아님"으로 이어집니다
        "테르미날리아 아르주나 직구 되나요?",  # 이름을 다 적었으면 기존 확인 버튼이 맡습니다
    ],
)
def test_follow_up_is_not_asked_when_yes_would_not_settle_it(question):
    assert follow_up(question, None, "2026-12-25", _follow_up_resolver()) is None


def test_follow_up_is_not_asked_before_the_designation_date():
    question = "테르미날리아 직구 되나요?"
    assert follow_up(question, None, "2023-07-03", _follow_up_resolver()) is not None
    assert follow_up(question, None, "2023-07-02", _follow_up_resolver()) is None


@pytest.mark.parametrize(
    "read",
    [
        Interpretation(included=["테르미날리아", "엘더베리"]),
        Interpretation(included=["테르미날리아"], unclear=["엘더베리"]),
        Interpretation(excluded=["테르미날리아"]),
        Interpretation(included=["테르미날리아"], failed=True),
    ],
)
def test_follow_up_keeps_what_the_interpretation_left_unsettled(read):
    question = "테르미날리아랑 엘더베리 같이 든 차 되나요?"
    assert follow_up(question, read, "2026-12-25", _follow_up_resolver()) is None


@pytest.mark.parametrize(("asked", "kept"), [("basis", "basis"), ("status", "status"), ("law", "status"), ("unclear", "status")])
def test_follow_up_keeps_a_question_about_the_reason(asked, kept):
    read = Interpretation(included=["테르미날리아"], question_type=asked)
    found = follow_up("테르미날리아는 왜 차단됐나요?", read, "2026-12-25", _follow_up_resolver())

    assert found.interpretation.question_type == kept
