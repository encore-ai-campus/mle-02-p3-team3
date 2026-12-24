"""질문에서 기준일을 읽는 규칙을 확인합니다."""

from datetime import date

import pytest

from eval.golden import load_golden
from integration.supervisor import build_graph, initial_state
from members.reasoning.agent import reasoning_node
from members.reasoning.tools.resolve_as_of import (
    date_in_question,
    describe_changes,
    has_unresolved_date,
    period_in_question,
    resolve_as_of,
)
from members.verify.agent import gate1_node, gate2_node
from shared.contracts.schemas import (
    Evidence,
    EvidencePath,
    PathEdge,
    ReasonCode,
    RetrievalResult,
    Verdict,
)

TODAY = date(2026, 12, 17)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("2024년 4월 14일 기준 반입차단 대상인가요?", date(2024, 4, 14)),
        ("2024년4월14일에는요?", date(2024, 4, 14)),
        ("2024-04-14 기준", date(2024, 4, 14)),
        ("2024.4.14. 당시에는?", date(2024, 4, 14)),
        ("2024/04/14에는요?", date(2024, 4, 14)),
    ],
)
def test_reads_date_formats(question, expected):
    assert date_in_question(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "에보디아민 직구해도 되나요?",
        "4월 14일에는요?",
        "작년에는 어땠나요?",
        "2024년에는요?",
        "2024년 2월 30일 기준",
        "2024-04.14 기준",
        "제품번호 120240414 반입되나요?",
    ],
)
def test_unreadable_date_is_none(question):
    assert date_in_question(question) is None


@pytest.mark.parametrize(
    "question",
    [
        "2026년 1월에 들여올 수 있었나요?",
        "2024년에는요?",
        "작년에는 어땠나요?",
        "4월 14일에는요?",
        "3개월 전에 산 건데요",
        "그때는 차단이었나요?",
        "2024-04 기준",
        "2024년 2월 30일 기준",
        "2024-04-14랑 2024-04-16 중에 언제 차단이었나요?",
    ],
)
def test_unresolved_date_is_not_replaced_by_today(question):
    assert has_unresolved_date(question)
    assert resolve_as_of(question, today=TODAY) is None
    assert resolve_as_of(question, date(2025, 1, 1), TODAY) == date(2025, 1, 1)


@pytest.mark.parametrize(
    "question",
    [
        "에보디아민 직구해도 되나요?",
        "올해 들여올 수 있나요?",
        "6개월치를 사도 되나요?",
        "유통기한 2027-03-01인 제품 반입되나요?",
        "제품번호 120240414 반입되나요?",
    ],
)
def test_question_without_a_time_uses_today(question):
    assert resolve_as_of(question, today=TODAY) == TODAY


def test_graph_holds_without_calling_workers_when_date_is_unknown():
    calls = []
    nodes = {name: lambda s, n=name: calls.append(n) or {} for name in ("search", "gate1", "reasoning", "gate2")}

    verdict = build_graph(nodes).invoke(initial_state("작년에는 에보디아민 반입이 됐나요?"))["verdict"]

    assert calls == []
    assert (verdict.status, verdict.hold_reasons) == ("HOLD", ["R4"])


def test_basis_date_wins_over_other_dates():
    question = "2023년 7월 3일에 지정됐다는데 2024년 5월 1일 기준으로도 차단인가요?"
    assert date_in_question(question) == date(2024, 5, 1)


def test_several_dates_without_basis_are_not_guessed():
    assert date_in_question("2024-04-14랑 2024-04-16 중에 언제 차단이었나요?") is None


def test_priority_is_explicit_then_question_then_today():
    question = "2024년 4월 14일 기준인가요?"
    assert resolve_as_of(question, date(2025, 1, 1), TODAY) == date(2025, 1, 1)
    assert resolve_as_of(question, today=TODAY) == date(2024, 4, 14)
    assert resolve_as_of("에보디아민은요?", today=TODAY) == TODAY


def test_initial_state_fills_as_of_from_question():
    assert initial_state("2024년 4월 14일 기준인가요?")["as_of"] == date(2024, 4, 14)
    assert initial_state("2024년 4월 14일 기준인가요?", TODAY)["as_of"] == TODAY
    assert isinstance(initial_state("에보디아민은요?")["as_of"], date)


def test_golden_temporal_questions_resolve_to_their_as_of():
    temporal = [item for item in load_golden() if item.qtype == "temporal"]

    assert temporal
    for item in temporal:
        assert date_in_question(item.question) == item.as_of, item.id


@pytest.mark.parametrize(
    ("question", "period"),
    [
        ("2026년 1월에 들여올 수 있었나요?", (date(2026, 1, 1), date(2026, 1, 31))),
        ("2024년에는요?", (date(2024, 1, 1), date(2024, 12, 31))),
        ("2025년 12월은요?", (date(2025, 12, 1), date(2025, 12, 31))),
        ("2026년 12월은요?", (date(2026, 12, 1), TODAY)),
        ("2024년 4월 14일 기준", None),
        ("2024년 2월 30일 기준", None),
        ("2024년 4월이랑 6월 중에요?", None),
        ("2024년 4월부터는요?", None),
        ("2024년산 제품인데요", None),
        ("작년에는요?", None),
    ],
)
def test_period_in_question(question, period):
    assert period_in_question(question, TODAY) == period


def _raspberry(state):
    """라즈베리 케톤: 2023-07-03 지정, 2024-04-15 해제."""
    ingredient, rule, law = "ING-000092", "44조의3①-3", "LAW-TEST-20230611"
    nodes = [
        Evidence(evidence_id=ingredient, source="block_ingredient", text="성분", node_id=ingredient),
        Evidence(evidence_id=rule, source="law_article", text="규칙", node_id=rule),
        Evidence(evidence_id=law, source="law_article", text="조문", node_id=law, effective_date=date(2023, 6, 11)),
    ]
    edge = PathEdge(
        ingredient_id=ingredient, rule_id=rule, relation="BLOCKED_BY",
        valid_from=date(2023, 7, 3), valid_to=date(2024, 4, 15),
    )
    paths = [EvidencePath(node_ids=[ingredient, rule, law], edge=edge)]
    return {"retrieval": RetrievalResult(entities=[ingredient], match_tier=1, nodes=nodes, chunks=[], paths=paths)}


def _ask(question):
    graph = build_graph({"search": _raspberry, "gate1": gate1_node, "reasoning": reasoning_node, "gate2": gate2_node})
    return graph.invoke(initial_state(question))


@pytest.mark.parametrize(
    ("question", "status", "as_of"),
    [
        ("2024년 3월에 라즈베리 케톤은요?", "BLOCKED", date(2024, 3, 31)),
        ("2024년 6월에 라즈베리 케톤은요?", "NOT_LISTED", date(2024, 6, 30)),
        ("2025년에 라즈베리 케톤은요?", "NOT_LISTED", date(2025, 12, 31)),
    ],
)
def test_period_without_change_is_answered(question, status, as_of):
    result = _ask(question)
    assert (result["verdict"].status, result["as_of"]) == (status, as_of)
    # 답변에는 사용자가 말하지 않은 하루가 아니라 기간 전체를 표시합니다.
    assert f"{result['as_of_start']}~{as_of}" in result["draft"].answer


@pytest.mark.parametrize(
    ("question", "changed"),
    [
        ("2024년 4월에 라즈베리 케톤은요?", "2024-04-16부터 성분 ING-000092은 반입차단 성분 지정이 해제"),
        ("2023년 7월에 라즈베리 케톤은요?", "2023-07-03"),
        ("2023년 6월에 라즈베리 케톤은요?", "2023-06-11"),
        ("2024년에 라즈베리 케톤은요?", "2024-04-16"),
    ],
)
def test_period_with_change_asks_for_the_day(question, changed):
    result = _ask(question)
    assert (result["verdict"].status, result["verdict"].hold_reasons) == ("HOLD", ["R4"])
    assert changed in result["verdict"].message
    assert result["as_of"] is None


@pytest.mark.parametrize(
    "question",
    [
        "2026년 1월 15일에 에보디아민 제품을 샀는데 지금 또 사도 되나요?",
        "2026년 1월에 에보디아민 제품을 샀는데 지금 또 사도 되나요?",
        "2024년에 샀는데 또 주문해도 돼요?",
        "작년에 산 제품인데 지금 괜찮나요?",
    ],
)
def test_question_about_now_uses_today_even_with_a_past_date(question):
    assert resolve_as_of(question, today=TODAY) == TODAY
    assert period_in_question(question, TODAY) is None
    assert not has_unresolved_date(question)


@pytest.mark.parametrize(
    "question",
    [
        "2026년 1월에 사 둔 에보디아민 제품 가지고 들어와도 되나요?",
        "2026년 1월 15일에 사이트에서 봤는데 에보디아민 제품 사도 되나요?",
        "2026년 1월에 친구가 쓰던 에보디아민 제품 저도 사도 되나요?",
        "2026년 1월에 본 제품인데 지금 사요?",
    ],
)
def test_asking_to_buy_without_purchase_words_uses_today(question):
    assert resolve_as_of(question, today=TODAY) == TODAY
    assert period_in_question(question, TODAY) is None


@pytest.mark.parametrize(
    "question",
    [
        "다시 사실 확인해 줘. 2024년 4월 14일에 이 성분 차단이었어?",
        "2024년 4월 14일에는 반입해도 되는 거였나요?",
        "2024년 4월 14일에 사도 괜찮았나요?",
        "2024년 4월 14일에 주문해도 되었나요?",
    ],
)
def test_question_about_the_past_keeps_the_asked_date(question):
    assert resolve_as_of(question, today=TODAY) == date(2024, 4, 14)


@pytest.mark.parametrize("question", ["2026년 1월에 산 에보디아민 제품 괜찮나요?", "2024/04/14에 들여왔어요"])
def test_purchase_date_alone_is_asked_again(question):
    assert resolve_as_of(question, today=TODAY) is None
    assert period_in_question(question, TODAY) is None


def test_word_now_alone_does_not_override_the_asked_date():
    assert resolve_as_of("지금 확인해 줘, 2024년 4월 14일에 차단이었어?", today=TODAY) == date(2024, 4, 14)


def test_date_marked_as_basis_is_used_even_with_purchase_words():
    assert date_in_question("작년에 샀는데 2026년 5월 1일 기준으로는요?") == date(2026, 5, 1)


def test_period_is_checked_again_after_a_new_search():
    """첫 검색에는 4월 내내 해제된 성분만, 재검색에는 4/15까지 지정된 성분이 함께 오는 경우."""
    both = _raspberry({})["retrieval"]
    other, rule = "ING-000999", "44조의3①-2"
    early = EvidencePath(
        node_ids=[other, rule],
        edge=PathEdge(ingredient_id=other, rule_id=rule, relation="BLOCKED_BY",
                      valid_from=date(2023, 7, 3), valid_to=date(2024, 1, 1)),
    )
    first = both.model_copy(update={"paths": [early]})
    second = both.model_copy(update={"paths": [early, *both.paths]})
    results = [first, second]
    retried = [Verdict(status="RETRY", hold_reasons=[ReasonCode.R2])]
    graph = build_graph(
        {
            "search": lambda s: {"retrieval": results.pop(0)},
            "gate1": lambda s: {"verdict": retried.pop()},
            "reasoning": reasoning_node,
            "gate2": gate2_node,
        }
    )

    result = graph.invoke(initial_state("2024년 4월에 이 제품 들여올 수 있었나요?"))

    assert (result["verdict"].status, result["verdict"].hold_reasons) == ("HOLD", ["R4"])
    assert result["as_of"] is None


def test_answering_with_the_last_day_of_the_period_is_not_asked_again():
    graph = build_graph({"search": _raspberry, "gate1": gate1_node, "reasoning": reasoning_node, "gate2": gate2_node})

    result = graph.invoke(initial_state("2024년 4월에 라즈베리 케톤은요?", date(2024, 4, 30)))

    assert result["verdict"].status == "NOT_LISTED"


def _path_with_law(rule_effective):
    edge = PathEdge(ingredient_id="ING-000001", rule_id="44조의3①-2", relation="BLOCKED_BY", valid_from=date(2023, 7, 3))
    path = EvidencePath(node_ids=["ING-000001", "44조의3①-2", "LAW-PHARM-제2조-ALL-20230101"], edge=edge)
    law = Evidence(evidence_id="LAW-PHARM-제2조-ALL-20230101", source="law_article", text="약사법", node_id="LAW-PHARM-제2조-ALL-20230101", effective_date=date(2023, 1, 1))
    on_path = Evidence(evidence_id="D-1", source="law_article", text="약사법 청크", node_id=law.evidence_id, effective_date=date(2023, 1, 1))
    context = Evidence(evidence_id="D-2", source="law_article", text="규칙 원문", node_id="LAW-IMPORT_RULE-제44조의3-ALL-20260930", effective_date=rule_effective)
    return RetrievalResult(entities=["ING-000001"], match_tier=1, chunks=[on_path, context], nodes=[law], paths=[path])


def test_context_chunks_off_the_path_do_not_make_an_applied_article_change():
    retrieval = _path_with_law(date(2026, 9, 30))

    sentences = describe_changes(retrieval, date(2026, 9, 25), date(2026, 10, 5))

    assert not any("조문이 다릅니다" in sentence for sentence in sentences)


def test_a_path_law_that_changes_in_the_period_is_still_reported():
    retrieval = _path_with_law(date(2026, 9, 30))
    later = Evidence(evidence_id="D-3", source="law_article", text="개정", node_id="LAW-PHARM-제2조-ALL-20230101", effective_date=date(2026, 9, 30))
    retrieval = retrieval.model_copy(update={"chunks": [*retrieval.chunks, later]})

    sentences = describe_changes(retrieval, date(2026, 9, 25), date(2026, 10, 5))

    assert "2026-09-30부터 적용되는 조문이 다릅니다." in sentences


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일 당시 요힘빈을 반입해도 되나요?",
        "2023-05-10 당시에는 요힘빈 사도 되나요?",
    ],
)
def test_date_marked_as_that_time_is_not_replaced_by_today(question):
    assert resolve_as_of(question, today=date(2026, 12, 24)) == date(2023, 5, 10)


def test_buying_now_after_a_past_date_still_means_today():
    question = "2023년 5월 10일 당시에 문제없던 요힘빈, 지금 다시 사도 되나요?"
    assert resolve_as_of(question, today=date(2026, 12, 24)) == date(2026, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 5월 10일 당시 차단됐던 요힘빈, 사도 되나요?",
        "2023년 5월 10일 당시 막혔던 요힘빈 아직도 반입해도 되나요?",
    ],
)
def test_that_time_describing_the_ingredient_still_asks_about_today(question):
    assert resolve_as_of(question, today=date(2026, 12, 24)) == date(2026, 12, 24)


# "당시"가 배경 설명이고 지금 해도 되는지를 물으면 오늘이 기준입니다(#247의 남은 한계).
_BACKGROUND_THEN_PERMISSION = [
    "2023년 7월 3일 당시에는 막혔는데 석류씨 사도 되나요?",
    "2023년 7월 3일 당시에도 먹었는데 석류씨 사도 되나요?",
    "2023년 7월 3일 당시 금지였대요. 석류씨 사도 되나요?",
    "2023년 7월 3일 당시 차단됐지만 석류씨 반입해도 되나요?",
    "2023년 7월 3일 당시 통관이 보류됐다고 들었어요, 석류씨 반입해도 돼요?",
    "2023년 7월 3일 당시 막혔다는 석류씨 먹어도 되나요?",
    "2023년 7월 3일 당시에는 막혔던데 석류씨 사도 되나요?",
    "2023년 7월 3일 당시 금지라던데 석류씨 사도 되나요?",
    "2023년 7월 3일 당시 금지였음. 석류씨 사도 되나요?",
    "2023년 7월 3일 당시에는 막혔죠. 석류씨 사도 되나요?",
]


@pytest.mark.parametrize("question", _BACKGROUND_THEN_PERMISSION)
def test_that_time_as_background_asks_about_today(question):
    assert resolve_as_of(question, today=date(2026, 12, 24)) == date(2026, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "2023년 8월 10일 당시 석류씨 반입해도 되나요?",
        "2023년 8월 10일 당시에 석류씨를 사도 되는지 궁금했는데 알려 주세요",
        "2023년 8월 10일 당시 석류씨는 차단 대상이었는데 맞나요?",
        "2023년 8월 10일 당시 기준으로 막혔는데 석류씨 사도 되나요?",
        "2023년 8월 10일 당시 석류씨 사도 되나요? 차단됐다고 들었어요.",
        "2023년 8월 10일 당시 여행 중이었는데 석류씨 반입해도 됐나요?",
    ],
)
def test_that_time_as_the_asked_day_keeps_the_written_date(question):
    assert resolve_as_of(question, today=date(2026, 12, 24)) == date(2023, 8, 10)
