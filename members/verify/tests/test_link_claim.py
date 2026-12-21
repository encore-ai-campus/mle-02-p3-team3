"""Gate 2의 link 주장(제품-성분 연결) 대조. 검색 노드가 만든 실제 결과로 검증합니다."""

from datetime import date

import pytest

from members.search import agent
from members.search.tools.resolve_entity import EntityResolver
from members.verify.tools.check_claims import (
    APPROVED_LINKS_LABEL,
    approved_ingredients,
    check_claims,
)
from shared.answer import compose_answer, product_link_sentence, status_sentence
from shared.contracts.schemas import Claim, Draft, Evidence, EvidencePath, PathEdge

AS_OF = date(2026, 12, 15)
APPROVED_RAW = "Pomegranate bark(pomegranate(fruit peel)extract)"
PRODUCT, UNAPPROVED_PRODUCT = "MFDS-PRD-1", "MFDS-PRD-2"
LINKED, OTHER = "ING-000005", "ING-000006"


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    ingredients = [
        {"RAW_IRDNT_NM": "석류피", "RAW_IRDNT_ENG_NM": "Pomegranate bark"},
        {"RAW_IRDNT_NM": "요힘빈", "RAW_IRDNT_ENG_NM": "Yohimbine"},
    ]
    id_map = {
        "석류피": {"canonical_id": LINKED, "review_status": "APPROVED"},
        "요힘빈": {"canonical_id": OTHER, "review_status": "APPROVED"},
    }
    products = [
        {
            "SELF_IMPORT_SEQ": "1",
            "PRDT_NM": "Single Extract",
            "INGR_NM_LST": APPROVED_RAW,
            "CRET_DTM": "20251216",
        },
        {
            "SELF_IMPORT_SEQ": "2",
            "PRDT_NM": "Plain Tablet",
            "INGR_NM_LST": "Yohimbine",
            "CRET_DTM": "20251216",
        },
    ]
    built = EntityResolver(
        ingredients,
        products,
        id_map,
        approved_links={PRODUCT: [(LINKED, APPROVED_RAW)]},
    )
    monkeypatch.setattr(agent, "_RESOLVER", built)


def _retrieval(question):
    retrieval = agent.search_node({"question": question, "as_of": AS_OF})["retrieval"]
    path = EvidencePath(
        node_ids=[LINKED, "R1"],
        edge=PathEdge(
            ingredient_id=LINKED,
            rule_id="R1",
            relation="BLOCKED_BY",
            valid_from=date(2023, 7, 3),
        ),
    )
    return retrieval.model_copy(update={"paths": [path]})


def _check_link(retrieval, evidence_ids, text):
    claims = [
        Claim(claim_id="c1", text=text, kind="link", evidence_ids=evidence_ids),
        Claim(
            claim_id="c2",
            text=status_sentence(AS_OF, LINKED, "DESIGNATED"),
            kind="status",
            evidence_ids=[LINKED],
        ),
    ]
    draft = Draft(
        answer=compose_answer(claims), claims=claims, evidence_path=[], as_of_used=AS_OF
    )
    return check_claims(draft, retrieval, AS_OF)


def test_approved_link_sentence_is_supported():
    report = _check_link(
        _retrieval("Single Extract"),
        [PRODUCT, LINKED],
        product_link_sentence(PRODUCT, LINKED),
    )

    assert report.passed, [c.note for c in report.checks]


def test_ingredient_outside_the_approved_link_is_rejected():
    retrieval = _retrieval("Single Extract")
    other = Evidence(evidence_id=OTHER, source="block_ingredient", text="요힘빈")
    retrieval = retrieval.model_copy(
        update={"nodes": [*retrieval.nodes, other]}
    )  # 인용은 가능하지만 연결은 아닙니다

    report = _check_link(
        retrieval, [PRODUCT, OTHER], product_link_sentence(PRODUCT, OTHER)
    )

    assert "c1" in report.unsupported_claims
    assert "승인 연결" in report.checks[0].note


def test_product_without_approved_link_is_rejected():
    retrieval = _retrieval("Plain Tablet Pomegranate bark")

    report = _check_link(
        retrieval,
        [UNAPPROVED_PRODUCT, LINKED],
        product_link_sentence(UNAPPROVED_PRODUCT, LINKED),
    )

    assert "c1" in report.unsupported_claims
    assert "승인 연결" in report.checks[0].note


@pytest.mark.parametrize("evidence_ids", [[PRODUCT], [LINKED]])
def test_link_claim_must_cite_both_product_and_ingredient(evidence_ids):
    report = _check_link(
        _retrieval("Single Extract"),
        evidence_ids,
        product_link_sentence(PRODUCT, LINKED),
    )

    assert "c1" in report.unsupported_claims


def test_reworded_link_sentence_is_rejected():
    text = f"제품 {PRODUCT}은 성분 {LINKED}을 다량 함유합니다."

    report = _check_link(_retrieval("Single Extract"), [PRODUCT, LINKED], text)

    assert report.unsupported_claims == ["c1"]
    assert "문장이 틀과 다름" in report.checks[0].note


def _product(text):
    return Evidence(evidence_id=PRODUCT, source="block_product", text=text)


def test_approved_ingredients_reads_ids_in_written_order_without_duplicates():
    text = f"제품{APPROVED_LINKS_LABEL}석류피(ING-000005), 요힘빈(ING-000006), 석류피(ING-000005)"

    assert approved_ingredients(_product(text)) == ["ING-000005", "ING-000006"]


@pytest.mark.parametrize(
    "text",
    ["제품 (ING-000009)", f"제품{APPROVED_LINKS_LABEL}", f"제품{APPROVED_LINKS_LABEL}성분 이름만, ID 없음"],
)
def test_approved_ingredients_is_empty_without_a_label_or_ids(text):
    assert approved_ingredients(_product(text)) == []


def test_ids_before_the_label_are_not_read():
    text = f"제품 (ING-000009){APPROVED_LINKS_LABEL}석류피(ING-000005)"

    assert approved_ingredients(_product(text)) == ["ING-000005"]
