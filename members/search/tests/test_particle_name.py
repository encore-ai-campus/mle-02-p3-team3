"""조사 "은"과 글자가 같은 성분 이름 은(Silver)을 구별하는지 합성 대조표로 확인합니다(DB·LLM 없음)."""

from datetime import date

import pytest

from members.search import agent
from members.search.tools.resolve_entity import EntityResolver
from members.verify.agent import verify_node
from shared.contracts.schemas import Interpretation

AS_OF = date(2026, 12, 25)
SILVER, CHARCOAL, EVODIAMINE = "ING-000001", "ING-000002", "ING-000003"


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    names = {
        "은": "Silver",
        "숯": "Charcoal",
        "에보디아민": "Evodiamine",
        "라즈베리 케톤": "Raspberry Ketone",
    }
    rows = [
        {
            "RAW_IRDNT_NM": name,
            "RAW_IRDNT_ENG_NM": english,
            "APPN_RELS_DVS": "Y",
            "APPN_DT": "2020-01-01",
        }
        for name, english in names.items()
    ]
    rows[-1] |= {
        "APPN_RELS_DVS": "N",
        "RELS_DT": "2024-04-15",
    }  # 라즈베리 케톤만 해제된 성분입니다
    id_map = {
        name.replace(" ", ""): {
            "canonical_id": f"ING-{i:06d}",
            "review_status": "APPROVED",
        }
        for i, name in enumerate(names, 1)
    }
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(rows, [], id_map))


def _search(question, **read):
    state = {"question": question, "as_of": AS_OF}
    if read:
        state["interpretation"] = Interpretation(**{"question_type": "status", **read})
    return agent.search_node(state)["retrieval"]


def _verdict(question, retrieval):
    state = {"question": question, "as_of": AS_OF, "retrieval": retrieval, "retries": 0}
    return verify_node(state, today=AS_OF)["verdict"]


@pytest.mark.parametrize(
    ("question", "product"),
    [
        ("슬림컷(Slim Cut)은 직구해도 되나요?", "슬림컷(Slim Cut)"),
        ("홍삼[6년근]은 통관되나요?", "홍삼[6년근]"),
        ('"키성장 영양캡"은 직구 가능한가요?', "키성장 영양캡"),
        ("“키성장 영양캡”은 직구 가능한가요?", "키성장 영양캡"),
        ("홍삼 은 직구해도 되나요?", "홍삼"),
    ],
)
@pytest.mark.parametrize("read_by_llm", [False, True])
def test_particle_after_an_unknown_name_is_not_confirmed_as_silver(
    question, product, read_by_llm
):
    retrieval = _search(question, **({"products": [product]} if read_by_llm else {}))

    assert retrieval.entities == []
    verdict = _verdict(question, retrieval)
    assert (verdict.status, verdict.hold_reasons) == ("HOLD", ["R1"])


@pytest.mark.parametrize(
    ("question", "entity_id"),
    [
        ("은 직구해도 되나요?", SILVER),
        ('"은" 직구해도 되나요?', SILVER),
        ("은이 든 제품 직구해도 되나요?", SILVER),
        ("Silver 직구해도 되나요?", SILVER),
        ("활성 숯 직구해도 되나요?", CHARCOAL),
    ],
)
def test_question_that_really_names_the_ingredient_is_still_confirmed(
    question, entity_id
):
    retrieval = _search(question)

    assert retrieval.entities == [entity_id]
    assert retrieval.unmatched_mentions == []


@pytest.mark.parametrize(
    "question",
    [
        "콜로이드 은이 든 제품 직구해도 되나요?",
        "이 영양제에 은도 있나요?",
        "제품(A)에 은이 있나요?",
    ],
)
def test_silver_with_its_own_particle_is_confirmed_by_the_rules_alone(question):
    """조사 "은" 뒤에는 "이"·"도"가 또 붙지 않으므로, 해석이 없어도 성분 이름으로 봅니다."""
    retrieval = _search(question)

    assert retrieval.entities == [SILVER]
    assert retrieval.unmatched_mentions == []


@pytest.mark.parametrize(
    "question",
    ["콜로이드 은 직구해도 되나요?", "성분표에 은이 있는데 직구해도 되나요?"],
)
def test_silver_read_by_the_interpretation_is_confirmed_anywhere(question):
    retrieval = _search(question, included=["은"])

    assert retrieval.entities == [SILVER]
    assert retrieval.unmatched_mentions == []


@pytest.mark.parametrize(
    "question",
    [
        "이 제품에 은, 라즈베리 케톤 직구해도 되나요?",
        "콜로이드 은. 라즈베리 케톤 직구해도 되나요?",
        '성분:"은", 라즈베리 케톤 직구해도 되나요?',
        "제품(은, 라즈베리 케톤) 직구해도 되나요?",
        "제품(A) 은, 라즈베리 케톤 직구해도 되나요?",
        "슬림컷(Slim Cut)은 은, 라즈베리 케톤 직구해도 되나요?",
    ],
)
@pytest.mark.parametrize("read", [{}, {"included": ["라즈베리 케톤"]}])
def test_silver_beside_a_released_ingredient_is_never_dropped(question, read):
    """은을 조사로 보고 버리면 해제된 성분만 남아 "차단 대상 아님"이 나갑니다."""
    verdict = _verdict(question, _search(question, **read))

    assert (verdict.status, verdict.hold_reasons) == ("HOLD", ["R1"])
