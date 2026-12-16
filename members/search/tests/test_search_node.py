from datetime import date

import pytest

from members.search import agent
from members.search.tools.resolve_entity import EntityResolver
from members.verify.agent import verify_node

AS_OF = date(2026, 12, 15)


@pytest.fixture(autouse=True)
def synthetic_resolver(monkeypatch):
    ingredients = [
        {
            "RAW_IRDNT_NM": "에보디아민",
            "RAW_IRDNT_ENG_NM": "Evodiamine",
            "RAW_IRDNT_ETC_NM": "Evo Test",
            "APPN_RELS_DVS": "Y",
            "APPN_DT": "2026-02-05",
        },
        {
            "RAW_IRDNT_NM": "라즈베리 케톤",
            "RAW_IRDNT_ENG_NM": "Raspberry Ketone",
            "APPN_RELS_DVS": "N",
            "APPN_DT": "2023-07-03",
            "RELS_DT": "2024-04-15",
        },
        {"RAW_IRDNT_NM": "미검수성분", "RAW_IRDNT_ETC_NM": "공유별칭"},
        {
            "RAW_IRDNT_NM": "에보디아민 초산염",
            "RAW_IRDNT_ENG_NM": "Evodiamine 19-acetate",
            "APPN_RELS_DVS": "Y",
            "APPN_DT": "2026-02-05",
        },
    ]
    id_map = {
        "에보디아민": {
            "canonical_id": "ING-000001",
            "review_status": "APPROVED",
            "other_names_raw": "공유별칭",
        },
        "라즈베리케톤": {"canonical_id": "ING-000002", "review_status": "APPROVED"},
        "미검수성분": {"canonical_id": "ING-000003", "review_status": "PENDING"},
        "에보디아민초산염": {"canonical_id": "ING-000004", "review_status": "APPROVED"},
    }
    products = [
        {
            "SELF_IMPORT_SEQ": "123",
            "PRDT_NM": "테스트 캡슐",
            "INGR_NM_LST": "Evodiamine, Unmatched Compound",
        }
    ]
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(ingredients, products, id_map))


@pytest.mark.parametrize(
    ("question", "entity_id", "tier"),
    [
        ("에보디아민", "ING-000001", 1),
        ("Evo Test", "ING-000001", 2),
        ("Evodiamine 19-acetate", "ING-000004", 1),
        ("에보디아민 초산염이 든 제품은요?", "ING-000004", 3),
        ("Evodiamine 19-acetate 함유 캡슐 반입되나요?", "ING-000004", 3),
        ("에보디아민이 든 제품을 직구해도 되나요?", "ING-000001", 3),
        ("에보디아민이 들어간 제품은요?", "ING-000001", 3),
        ("Evodiamine 함유 캡슐 반입되나요?", "ING-000001", 3),
        ("에보디아민만으로도 차단되나요?", "ING-000001", 3),
        ("에보디아민인 제품 반입되나요?", "ING-000001", 3),
        ("성분표에 Evo Test가 있나요?", "ING-000001", 3),
        ("라즈베리 케톤은 2024년 4월 16일 기준 반입차단 대상인가요?", "ING-000002", 3),
    ],
)
def test_approved_mention_without_path_retries_then_holds_r2(question, entity_id, tier):
    state = {"question": question, "as_of": AS_OF}
    state.update(agent.search_node(state))
    retrieval = state["retrieval"]

    assert retrieval.entities == [entity_id]
    assert [node.evidence_id for node in retrieval.nodes] == [entity_id]
    assert retrieval.match_tier == tier
    assert retrieval.unmatched_mentions == []
    assert retrieval.paths == []

    for retries, status in [(0, "RETRY"), (2, "HOLD")]:
        verdict = verify_node({**state, "retries": retries}, today=AS_OF)["verdict"]
        assert verdict.status == status
        assert verdict.hold_reasons == ["R2"]


@pytest.mark.parametrize(
    "question",
    [
        "미검수성분",
        "미검수성분이 든 제품은요?",
        "공유별칭이 든 제품은요?",
        "에보디아민산이 든 제품은요?",
        "Dehydro evodiamine 제품은요?",
        "에보디아민은 없고 다른 성분이 든 제품은요?",
        "에보디아민을 함유하지 않은 제품은요?",
        "에보디아민은 포함되지 않았다",
        "에보디아민이 함유되지 않은 제품은요?",
        "Evodiamine sulfate 제품은요?",
        "에보디아민이 아닌 다른 성분은요?",
        "에보디아민이 안 들어간 제품은요?",
        "에보디아민이 들어가지 않은 제품은요?",
        "에보디아민 염산염이 든 제품은요?",
        "Evodiamine 21-acetate 제품은요?",
        "에보디아민 초산염이 든 제품은요? 에보디아민",
        "에보디아민 초산염이 든 제품은요? 에보디아민이 안 들어간 제품은요?",
    ],
)
def test_unconfirmed_mention_stays_unmatched_and_holds_r1(question):
    state = {"question": question, "as_of": AS_OF}
    state.update(agent.search_node(state))
    retrieval = state["retrieval"]

    assert retrieval.entities == retrieval.nodes == retrieval.paths == []
    assert retrieval.unmatched_mentions == [question]

    verdict = verify_node(state, today=AS_OF)["verdict"]
    assert verdict.status == "HOLD"
    assert verdict.hold_reasons == ["R1"]


def test_exact_product_does_not_confirm_unreviewed_ingredient_links():
    state = {"question": "테스트 캡슐", "as_of": AS_OF}
    state.update(agent.search_node(state))
    retrieval = state["retrieval"]

    assert retrieval.entities == ["MFDS-PRD-123"]
    assert [node.evidence_id for node in retrieval.nodes] == ["MFDS-PRD-123"]
    assert retrieval.nodes[0].text == "테스트 캡슐"
    assert retrieval.paths == []
    assert retrieval.unmatched_mentions == ["Evodiamine, Unmatched Compound", "Unmatched Compound"]

    verdict = verify_node(state, today=AS_OF)["verdict"]
    assert verdict.status == "HOLD"
    assert verdict.hold_reasons == ["R1"]
