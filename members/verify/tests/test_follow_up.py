from datetime import date

from members.verify.tools.decide_hold import decide_gate1
from members.verify.tools.follow_up import (
    BSE_COUNTRIES,
    GENERIC_QUESTION,
    follow_up_question,
    follow_up_questions,
)
from members.verify.tools.output_rail import check_output
from shared.contracts.schemas import EvidencePath, PathEdge, ReasonCode, RetrievalResult

BSE_CONDITION = (
    "BSE발생 36개국에 한하며, 「수입식품법 시행규칙」 제27조제1항제10호 가목에 따른 서류를 제출한 경우 제외"
)


def test_bse_countries_are_the_36_in_the_source():
    assert len(BSE_COUNTRIES) == 36 and len(set(BSE_COUNTRIES)) == 36
    assert {"미국", "캐나다", "벨기에", "일본", "브라질", "영국"} <= set(BSE_COUNTRIES)


def test_bse_question_asks_origin_and_documents_and_lists_countries():
    text = follow_up_question(BSE_CONDITION)

    assert "제조국" in text and "서류를 제출했는지" in text
    assert all(country in text for country in BSE_COUNTRIES)


def test_known_conditions_get_their_own_question():
    assert follow_up_question("미니컵젤리에 한함") == "제품이 미니컵젤리인지 알려 주세요."
    assert "식품의 기준 및 규격" in follow_up_question("식품의 기준 및 규격에 적합한 제품은 제외")


def test_unknown_condition_gets_the_generic_question():
    assert follow_up_question("처음 보는 조건") == GENERIC_QUESTION


def test_same_question_is_not_repeated():
    assert follow_up_questions(["미니컵젤리에 한함", "미니컵젤리에 한함"]) == "제품이 미니컵젤리인지 알려 주세요."


def test_the_question_does_not_trip_output_rails():
    for condition in (BSE_CONDITION, "미니컵젤리에 한함", "식품의 기준 및 규격에 적합한 제품은 제외", "기타"):
        message = f"이 성분은 조건부 차단 대상입니다. 조건: {condition} {follow_up_question(condition)}"
        assert check_output(message) is None, condition


def _retrieval(*conditions):
    paths = [
        EvidencePath(
            node_ids=[f"ING-{i}", f"R-{i}", f"L-{i}"],
            edge=PathEdge(
                ingredient_id=f"ING-{i}", rule_id=f"R-{i}", relation="BLOCKED_BY", valid_from=date(2023, 7, 3),
            ),
            condition_text=condition,
        )
        for i, condition in enumerate(conditions)
    ]
    return RetrievalResult(
        entities=[p.edge.ingredient_id for p in paths], match_tier=1, chunks=[], paths=paths
    )


def test_gate1_r3_message_ends_with_the_question():
    result = decide_gate1(_retrieval(BSE_CONDITION), date(2026, 12, 18))

    assert result.reasons == [ReasonCode.R3]
    assert result.message.startswith("이 성분은 조건부 차단 대상입니다. 조건: BSE발생 36개국")
    assert result.message.endswith("서류를 제출했는지도 알려 주세요.")


def test_gate1_shows_every_condition_when_several_ingredients_are_conditional():
    result = decide_gate1(_retrieval(BSE_CONDITION, "미니컵젤리에 한함"), date(2026, 12, 18))

    assert "미니컵젤리에 한함" in result.message and "BSE발생 36개국에 한하며" in result.message
    assert "제품이 미니컵젤리인지 알려 주세요." in result.message
