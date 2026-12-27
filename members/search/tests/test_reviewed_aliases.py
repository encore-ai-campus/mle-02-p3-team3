"""사람이 확인한 별칭(ingredient_aliases_reviewed.csv)이 성분을 찾게 하고, 다른 이름까지 넓히지 않는지 봅니다."""

import csv

import pytest

from members.search import agent, confirm
from members.search.tools import resolve_entity as module
from members.search.tools.resolve_entity import EntityResolver, normalize_name

ECHINACEA, SENNOSIDE, BOVINE = "ING-000201", "ING-000167", "ING-000215"
INGREDIENTS = [
    {
        "RAW_IRDNT_NM": "에키네시아속",
        "RAW_IRDNT_ENG_NM": "Echinacea spp.",
        "APPN_RELS_DVS": "Y",
    },
    {
        "RAW_IRDNT_NM": "센노사이드",
        "RAW_IRDNT_ENG_NM": "Sennoside",
        "RAW_IRDNT_ETC_NM": "센나, Senna",
        "APPN_RELS_DVS": "Y",
    },
    {
        "RAW_IRDNT_NM": "우피유래 성분 * BSE발생 36개국에 한함",
        "RAW_IRDNT_ENG_NM": "-",
        "RAW_IRDNT_ETC_NM": "콜라겐, 젤라틴 등",
        "APPN_RELS_DVS": "Y",
    },
]
ID_MAP = {
    normalize_name(row["RAW_IRDNT_NM"]): {
        "canonical_id": entity_id,
        "review_status": "APPROVED",
    }
    for row, entity_id in zip(INGREDIENTS, (ECHINACEA, SENNOSIDE, BOVINE), strict=True)
}


@pytest.fixture
def resolver() -> EntityResolver:
    aliases = module._read_reviewed_aliases(module.REVIEWED_ALIASES_PATH)
    return EntityResolver(INGREDIENTS, [], ID_MAP, reviewed_aliases=aliases)


def _confirmed(
    question: str, included: list[str], resolver: EntityResolver
) -> set[str]:
    return agent._identify(
        question, {"interpretation": {"included": included}}, resolver
    ).positive_ids


@pytest.mark.parametrize(
    ("question", "name", "expected"),
    [
        ("에키네시아가 마약류라서 차단됐다는데 맞나요?", "에키네시아", ECHINACEA),
        ("변비땜에 그런데 센나차 직구 ㄱㄴ?", "센나차", SENNOSIDE),
        ("우피 유래 원료 사용이라고 적힌 영양제 직구해도 되나요?", "우피 유래 원료", BOVINE),
        ("성분표에 Gelatin (Bovine)이라고 있는데 직구 되나요?", "Gelatin (Bovine)", BOVINE),
        ("Bovine Collagen 직구 되나요?", "Bovine Collagen", BOVINE),
        ("beef gelatine 캡슐 직구 되나요?", "beef gelatine", BOVINE),
    ],
)
def test_reviewed_alias_confirms_the_ingredient(question, name, expected, resolver):
    assert _confirmed(question, [name], resolver) == {expected}


@pytest.mark.parametrize(
    ("question", "name"),
    [
        ("에키네시아산 직구 되나요?", "에키네시아산"),
        ("에키네시아 추출물 직구 되나요?", "에키네시아"),
        ("에키네시아 무첨가 차 직구 되나요?", "에키네시아"),
        ("센나차나무 직구 되나요?", "센나차나무"),
        ("센나차 말고 다른 차 직구 되나요?", "센나차"),
        ("Gelatin 캡슐 직구 되나요?", "Gelatin"),
        ("fish collagen 직구 되나요?", "fish collagen"),
        ("Gelatin(Porcine) 캡슐 직구 되나요?", "Gelatin(Porcine)"),
        ("bovine colostrum 직구 되나요?", "bovine colostrum"),
        ("Gelatin(Bovine)은 안 들었어요. 직구 되나요?", "Gelatin(Bovine)"),
    ],
)
def test_reviewed_alias_does_not_reach_other_names(question, name, resolver):
    assert _confirmed(question, [name], resolver) == set()


def test_alias_is_a_spelling_the_name_step_can_confirm(resolver):
    assert confirm._spellings(
        ECHINACEA, "에키네시아가 차단됐다는데 왜죠?", resolver
    ) == ["에키네시아"]


def test_unapproved_alias_is_not_read(tmp_path):
    path = tmp_path / "aliases.csv"
    path.write_text(
        "alias,canonical_id,basis,review_status\n가,ING-1,이유,PENDING\n나,ING-1,이유,APPROVED\n",
        encoding="utf-8",
    )
    assert module._read_reviewed_aliases(path) == {"ING-1": ["나"]}


def test_missing_column_is_rejected(tmp_path):
    path = tmp_path / "aliases.csv"
    path.write_text("alias,canonical_id\n가,ING-1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        module._read_reviewed_aliases(path)


def test_registry_points_only_to_approved_blocked_ingredients_without_clashes():
    """해제 성분에 별칭을 달면 잘못 확정할 때 "차단 대상 아님"이 됩니다. 지정 중인 성분만 받습니다."""
    id_map = module._read_id_map(module.ID_MAP_PATH)
    rows = {row["canonical_id"]: row for row in id_map.values()}
    owners = {}
    for row in rows.values():
        for name in (
            row["name_ko_raw"],
            row["name_en_raw"],
            *module._split_names(row["other_names_raw"]),
        ):
            owners.setdefault(normalize_name(name), set()).add(row["canonical_id"])
    with module.REVIEWED_ALIASES_PATH.open(encoding="utf-8", newline="") as source:
        aliases = list(csv.DictReader(source))
    names = [normalize_name(item["alias"]) for item in aliases]
    assert aliases and len(names) == len(set(names))
    for item, name in zip(aliases, names, strict=True):
        assert item["basis"].strip()
        assert rows[item["canonical_id"]]["review_status"] == "APPROVED"
        assert rows[item["canonical_id"]]["source_listing_status"] == "Y"
        assert name not in owners
