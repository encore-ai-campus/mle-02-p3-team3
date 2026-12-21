import pytest

from members.search import agent
from members.search.tools.resolve_entity import EntityResolver
from members.search.tools.suggest_names import (
    display_name,
    suggest_for_question,
    suggest_ingredient_names,
)

EPHEDRINE = "에페드린(「마약류 관리에 관한 법률」제2조제3호에 해당되는 것)"


def _resolver(approved: bool = True):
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
        ("sildenafill 반입돼요?", ["실데나필"]),  # 영문 오타는 한글 대표 이름으로 보여 줍니다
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
