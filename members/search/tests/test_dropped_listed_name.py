"""해제 성분 옆에 적은 다른 목록 이름이 사라져 "차단 대상 아님"이 되지 않는지 봅니다(DB·LLM 없음)."""

from datetime import date

import pytest

from members.search import agent
from members.search.confirm import confirmed_search
from members.search.tools.resolve_entity import EntityResolver, normalize_name
from members.search.tools.suggest_names import names_beside_released
from members.verify.agent import verify_node
from shared.contracts.schemas import Interpretation

AS_OF = date(2026, 12, 25)
KETONE, SEED, SIBUTRAMINE = "ING-000092", "ING-000163", "ING-000002"
# (이름, 목록 상태, ID). 괄호 앞 이름(대마·후박)은 대조표에 따로 등록되지 않습니다.
LISTED = [
    ("대마(「마약류 관리에 관한 법률」제2조제4호에 해당되는 것)", "Y", "ING-000063"),
    ("후박(껍질)", "Y", "ING-000315"),
    ("시부트라민", "Y", SIBUTRAMINE),
    ("요힘빈", "Y", "ING-000213"),
    ("은", "Y", "ING-000218"),
    ("숯", "Y", "ING-000902"),
    ("디(시험용 한 글자 이름)", "Y", "ING-000901"),
    ("라즈베리", "Y", "ING-000900"),
    ("라즈베리 케톤", "N", KETONE),
    ("석류씨", "N", SEED),
]
ENGLISH = {"요힘빈": "Yohimbine", LISTED[0][0]: "CBD"}
SHARED_ALIAS, SHARED_BY = "공유명", {"ING-000213", SEED}
DROPPED = [
    ("대마, 라즈베리 케톤 반입되나요?", KETONE, "대마"),
    ("후박, 석류씨 반입되나요?", SEED, "후박"),
    ("성분은 시부트라민+카페인, 라즈베리 케톤 반입되나요?", KETONE, "시부트라민"),
    ("요힘빈하고 카페인 들어 있어요. 석류씨 반입되나요?", SEED, "요힘빈"),
    ("요힘빈인데, 라즈베리 케톤 직구해도 되나요?", KETONE, "요힘빈"),
    ("요힘빈·카페인 든 제품이에요. 석류씨 반입되나요?", SEED, "요힘빈"),
    ("성분은 은+카페인, 라즈베리 케톤 반입되나요?", KETONE, "은"),
    ("디, 석류씨 반입되나요?", SEED, "디"),
    ("요힘빈이고 카페인도 들었대요. 석류씨 반입되나요?", SEED, "요힘빈"),
    ("요힘빈100mg 든 제품이에요. 석류씨 반입되나요?", SEED, "요힘빈"),
    ("요힘빈추출물 들었대요. 라즈베리 케톤 반입되나요?", KETONE, "요힘빈"),
    ("CBD500 먹고 있어요. 석류씨 반입되나요?", SEED, "cbd"),
    ("CBDoil 먹고 있어요. 석류씨 반입되나요?", SEED, "cbd"),
    ("후박추출물이랑 석류씨 든 차예요. 석류씨 반입되나요?", SEED, "후박"),
    ("유기농요힘빈 든 제품이에요. 석류씨 반입되나요?", SEED, "요힘빈"),
    ("숯가루 든 환이에요. 라즈베리 케톤 반입되나요?", KETONE, "숯"),
    # 글자만 겹친 말도 보류하고 화면에서 되묻습니다. "대마도"를 풀어 주는 규칙은 "대마추출물"도 풀어 줍니다.
    ("갈대마을 다녀왔어요. 석류씨 반입되나요?", SEED, "대마"),
    ("대마도에서 샀어요. 석류씨 반입되나요?", SEED, "대마"),
]


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    rows = [
        {
            "RAW_IRDNT_NM": name,
            "RAW_IRDNT_ENG_NM": ENGLISH.get(name),
            "RAW_IRDNT_ETC_NM": SHARED_ALIAS if entity_id in SHARED_BY else None,
            "APPN_RELS_DVS": status,
            "APPN_DT": "2023-07-03",
        }
        for name, status, entity_id in LISTED
    ]
    id_map = {
        normalize_name(name): {"canonical_id": i, "review_status": "APPROVED"}
        for name, _, i in LISTED
    }
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(rows, [], id_map))


def _state(question, **read):
    return {
        "question": question,
        "as_of": AS_OF,
        "interpretation": Interpretation(question_type="status", **read),
    }


@pytest.mark.parametrize(("question", "released", "dropped"), DROPPED)
def test_listed_name_beside_a_released_one_holds(question, released, dropped):
    state = {"question": question, "as_of": AS_OF}
    state.update(agent.search_node(state))
    assert dropped in state["retrieval"].unmatched_mentions
    verdict = verify_node({**state, "retries": 2}, today=AS_OF)["verdict"]
    assert (verdict.status, verdict.hold_reasons) == ("HOLD", ["R1"])


def test_two_recognized_names_still_hold():
    state = {"question": "요힘빈, 라즈베리 케톤 반입되나요?", "as_of": AS_OF}
    state.update(agent.search_node(state))
    assert state["retrieval"].entities == []
    assert "요힘빈" in state["retrieval"].unmatched_mentions
    verdict = verify_node({**state, "retries": 2}, today=AS_OF)["verdict"]
    assert (verdict.status, verdict.hold_reasons) == ("HOLD", ["R1"])


@pytest.mark.parametrize(
    ("question", "entity_id"),
    [
        ("라즈베리 케톤 반입되나요?", KETONE),
        ("라즈베리 케톤은 직구해도 되나요?", KETONE),
        ("해외에서 샀어요. 석류씨 직구 되나요?", SEED),
        ("석류씨 오일 샀어요. 석류씨 반입되나요?", SEED),
        ("시부트라민 직구해도 되나요?", SIBUTRAMINE),
        ("비타민 디 먹고 있어요. 석류씨 반입되나요?", SEED),
        ("오늘은 쉬어요. 석류씨 반입되나요?", SEED),
    ],
)
def test_question_about_one_ingredient_is_still_confirmed(question, entity_id):
    """더 긴 이름의 일부("라즈베리 케톤"의 "라즈베리")나 문장 중간의 흔한 한 글자("비타민 디"·"오늘은")는 남은 이름으로 세지 않습니다."""
    retrieval = agent.search_node({"question": question, "as_of": AS_OF})["retrieval"]
    assert (retrieval.entities, retrieval.unmatched_mentions) == ([entity_id], [])


@pytest.mark.parametrize(("question", "released", "dropped"), DROPPED)
def test_name_confirmation_does_not_drop_the_listed_name_again(
    question, released, dropped
):
    """해석이 해제 성분만 읽고 Supervisor가 그것을 골라도, 남은 목록 이름은 미확인으로 남아야 합니다."""
    name = "라즈베리 케톤" if released == KETONE else "석류씨"
    retrieval = confirmed_search(_state(question, included=[name]), [released], [])[
        "retrieval"
    ]
    assert dropped in retrieval.unmatched_mentions


def test_name_confirmation_keeps_a_one_letter_name():
    retrieval = confirmed_search(
        _state("콜로이드 은, 석류씨 반입되나요?", included=["석류씨"]), [SEED], []
    )["retrieval"]
    assert "은" in retrieval.unmatched_mentions


def test_name_confirmation_ignores_a_name_read_as_excluded():
    state = _state(
        "대마는 빠졌대요. 석류씨 이거 별일 없겠죠?",
        included=["석류씨"],
        excluded=["대마"],
    )
    assert confirmed_search(state, [SEED], [])["retrieval"].unmatched_mentions == []


def test_name_confirmation_of_a_released_ingredient_alone_is_unchanged():
    retrieval = confirmed_search(
        _state("라즈베리 케톤 이거 별일 없겠죠?", included=["라즈베리 케톤"]),
        [KETONE],
        [],
    )["retrieval"]
    assert (retrieval.entities, retrieval.unmatched_mentions) == ([KETONE], [])


@pytest.mark.parametrize("name", ["요힘빈", "대마"])
@pytest.mark.parametrize(
    "joined",
    [
        "·카페인 든",
        "-카페인 든",
        "/카페인 든",
        "&카페인 든",
        "처럼 규제되는",
        "같은 게 든",
        "보다 순한",
    ],
)
def test_name_joined_to_other_words_is_not_dropped(name, joined):
    question = f"{name}{joined} 제품이에요. 석류씨 반입되나요?"
    retrieval = agent.search_node({"question": question, "as_of": AS_OF})["retrieval"]
    assert name in retrieval.unmatched_mentions


def test_alias_shared_with_a_released_ingredient_is_not_dropped():
    """해제 성분과 차단 성분이 함께 쓰는 이름은 어느 쪽인지 모르므로, 해제 성분을 확정했어도 남깁니다."""
    question = f"{SHARED_ALIAS}·카페인 든 제품이에요. 석류씨 반입되나요?"
    first = agent.search_node({"question": question, "as_of": AS_OF})["retrieval"]
    state = _state(question, included=["석류씨"])
    second = confirmed_search(state, [SEED], [])["retrieval"]
    assert SHARED_ALIAS in first.unmatched_mentions
    assert SHARED_ALIAS in second.unmatched_mentions


def test_name_confirmation_ignores_another_spelling_of_an_excluded_name():
    question = "요힘빈·카페인은 빠졌대요. 석류씨 이거 별일 없겠죠?"
    state = _state(question, included=["석류씨"], excluded=["Yohimbine"])
    assert confirmed_search(state, [SEED], [])["retrieval"].unmatched_mentions == []


@pytest.mark.parametrize(
    ("question", "asked", "shown"),
    [
        (
            "후박추출물이랑 석류씨 든 차예요. 석류씨 반입되나요?",
            "석류씨",
            ["후박(껍질)"],
        ),
        ("대마도에서 샀어요. 석류씨 반입되나요?", "석류씨", ["대마"]),
        (
            "숯가루에 요힘빈도 든 환이에요. 라즈베리 케톤 되나요?",
            "라즈베리 케톤",
            ["요힘빈", "숯"],
        ),
        ("석류씨랑 라즈베리 케톤에 요힘빈도 들었어요.", None, ["요힘빈"]),
        ("오늘은 라즈베리 케톤 샀어요. 반입되나요?", "라즈베리 케톤", []),
        ("요힘빈 반입되나요?", None, []),
    ],
)
def test_names_to_ask_back_are_found_beside_a_released_one(question, asked, shown):
    released, beside = names_beside_released(question)
    assert (released, [name for name, _ in beside]) == (asked, shown)


def test_asked_back_name_is_confirmed_by_its_registered_name():
    """화면에는 짧게 "대마"로 보여도, 대조표에 등록된 이름으로 다시 검사해야 확정됩니다."""
    [(_, registered)] = names_beside_released("대마도에서 샀어요. 석류씨 반입되나요?")[
        1
    ]
    question = f"{registered} 반입되나요?"
    retrieval = agent.search_node(_state(question, included=[registered]))["retrieval"]
    assert (retrieval.entities, retrieval.unmatched_mentions) == (["ING-000063"], [])
