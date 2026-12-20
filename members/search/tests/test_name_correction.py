from datetime import date

import pytest

from members.search import agent
from members.search.tools.resolve_entity import EntityResolver

POPPY = "양귀비(「마약류 관리에 관한 법률」제2조제2호 가목에 해당되는 것)"


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    # 원천 별칭입니다. 마약류관리법 제2조제2호 가목은 세 종을 모두 양귀비로 정의합니다.
    aliases = "Papaver somniferum L., Papaver setigerum DC., Papaver bracteatum"
    ingredients = [{"RAW_IRDNT_NM": POPPY, "RAW_IRDNT_ENG_NM": "Papaveris semen", "RAW_IRDNT_ETC_NM": aliases}]
    id_map = {
        agent.normalize_name(POPPY): {
            "canonical_id": "ING-000198",
            "review_status": "APPROVED",
            "name_en_corrected": "Papaver somniferum L.",
            "name_ko_short": "양귀비",
        }
    }
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(ingredients, [], id_map))


def _entities(question):
    return agent.search_node({"question": question, "as_of": date(2026, 12, 20)})["retrieval"].entities


@pytest.mark.parametrize(
    "question",
    [
        "양귀비",
        "양귀비 직구해도 되나요?",
        "Papaver somniferum",
        "Papaver somniferum L.",
        "Papaver somniferum 직구해도 되나요?",
        "Papaver setigerum DC.",
        "Papaver bracteatum",
    ],
)
def test_short_and_corrected_names_confirm(question):
    assert _entities(question) == ["ING-000198"]


@pytest.mark.parametrize(
    "question",
    [
        "Papaveris semen",
        "Eschscholzia californica",
        "Papaver rhoeas",
        "양귀비 관련 법령",
        "양귀비씨 직구해도 되나요?",
        "캘리포니아 양귀비 직구해도 되나요?",
        "개양귀비",
    ],
)
def test_seed_name_and_other_plants_are_not_confirmed(question):
    assert _entities(question) == []
