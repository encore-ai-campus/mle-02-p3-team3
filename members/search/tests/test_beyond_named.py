"""이름을 대고 그 밖의 것을 묻는 질문("석류씨 이외의 제품은")에 그 이름으로 답하지 않는지 봅니다(DB·LLM 없음)."""

from datetime import date

import pytest

from integration.supervisor import build_graph, initial_state
from members.search import agent
from members.search.confirm import confirmation_candidates
from members.search.tools.resolve_entity import EntityResolver
from members.verify.agent import gate1_node
from shared.contracts.schemas import EvidencePath, Interpretation, PathEdge, Verdict

AS_OF = date(2026, 12, 26)
KETONE, SEED, YOHIMBINE = (
    "라즈베리 케톤",
    "석류씨",
    "요힘빈",
)  # 앞의 둘은 해제 성분입니다.
IDS = {KETONE: "ING-000092", SEED: "ING-000163", YOHIMBINE: "ING-000213"}
RELEASED = (KETONE, SEED)


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    rows = [
        {
            "RAW_IRDNT_NM": name,
            "APPN_RELS_DVS": "N" if name in RELEASED else "Y",
            "APPN_DT": "2023-07-03",
        }
        for name in IDS
    ]
    id_map = {
        name.replace(" ", ""): {"canonical_id": i, "review_status": "APPROVED"}
        for name, i in IDS.items()
    }
    products = [{"SELF_IMPORT_SEQ": "1", "PRDT_NM": "테스트번"}]
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(rows, products, id_map))


def _state(question, **read):
    return {
        "question": question,
        "as_of": AS_OF,
        "interpretation": Interpretation(question_type="status", **read),
    }


def _answerable(question):
    """첫 검색이 확정했거나 Supervisor가 고를 수 있는 성분 이름입니다. 해석은 적힌 이름을 모두 "포함"으로 읽었다고 봅니다."""
    state = _state(question, included=[name for name in IDS if name in question])
    ids = set(agent.search_node(state)["retrieval"].entities) | {
        c.id for c in confirmation_candidates(state) if c.spellings and not c.barred
    }
    return {name for name, entity_id in IDS.items() if entity_id in ids}


@pytest.mark.parametrize("name", IDS)
@pytest.mark.parametrize(
    "tail",
    [
        " 이외의 제품은 직구해도 되나요?",
        " 이외 제품은 직구해도 되나요?",
        " 외의 성분은 차단 성분인가요?",
        " 외 제품은 직구 되나요?",
        " 외에 다른 제품은 직구해도 되나요?",
        " 외에 혹시 다른 건 직구해도 되나요?",
        " 외에는 다 직구해도 되나요?",
        " 외엔 다 되나요?",
        " 이외라면 직구해도 되나요?",
        " 외에 직구해도 되는 게 뭐예요?",
        " 외에 나머지는 반입되나요?",
        " 든 제품 이외의 제품은 직구 되나요?",
        " 성분 외의 것은 차단 대상인가요?",
        " 성분이외의 것은 차단 대상인가요?",
        " 이외로는 뭐가 되나요?",
        " 빼면 다 직구 되나요?",
        " 든 제품만 빼면 다 직구 되나요?",
    ],
)
def test_question_about_anything_but_the_name_is_not_answered_with_it(name, tail):
    assert _answerable(name + tail) == set()


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize(
    "tail",
    [
        " 해제된 건 알아요. 그 외 제품은 직구해도 되나요?",
        " 그 밖의 성분은 반입되나요?",
    ],
)
def test_released_ingredient_does_not_answer_for_the_rest(name, tail):
    assert _answerable(name + tail) == set()


def test_every_name_before_the_exclusion_is_left_out():
    question = f"{KETONE}이랑 {SEED} 이외의 제품은 직구해도 되나요?"
    assert _answerable(question) == set()


@pytest.mark.parametrize("tail", [" 이외의 제품은", " 그 외 제품은"])
def test_product_name_before_the_exclusion_is_not_confirmed(tail):
    state = _state(f"테스트번{tail} 직구 되나요?", products=["테스트번"])
    assert agent.search_node(state)["retrieval"].entities == []


ADDED = [
    " 외에 비타민도 들어 있는데 직구 되나요?",
    " 외에 다른 성분도 많은데 되나요?",
    " 외에도 여러 성분이 들었는데 반입되나요?",
    " 외의 성분도 들어 있는데 되나요?",
    " 외에 다른 성분이 들었는데 되나요?",
    " 외에 혹시 다른 성분도 들었는데 되나요?",
    " 외 3종 들어 있는데 직구 되나요?",
    "이랑 그 외 성분이 든 제품 직구 되나요?",
    " 들었고 그 밖의 성분은 비타민이에요. 직구 되나요?",
]


@pytest.mark.parametrize("tail", ADDED)
def test_blocked_ingredient_with_more_in_the_product_is_still_answered(tail):
    assert _answerable(YOHIMBINE + tail) == {YOHIMBINE}


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize("tail", ADDED)
def test_released_ingredient_with_unknown_others_is_not_answered(name, tail):
    """무엇이 더 들었는지 모르므로 해제 성분만 보고 "차단 대상 아님"이라고 하지 않습니다."""
    assert _answerable(name + tail) == set()


@pytest.mark.parametrize(
    "question",
    [
        f"{KETONE} 외에 {SEED}도 차단 성분인가요?",
        f"{KETONE} 외에도 {SEED}가 차단 성분인가요?",
        f"{SEED} 이외에 {KETONE}도 직구해도 되나요?",
        f"{KETONE} 외에 {SEED}는 차단 성분인가요?",
        f"{YOHIMBINE} 외에 {SEED}도 차단 성분인가요?",
    ],
)
def test_two_listed_names_asked_together_can_both_be_answered(question):
    assert _answerable(question) == {name for name in IDS if name in question}


@pytest.mark.parametrize("name", IDS)
@pytest.mark.parametrize(
    "tail",
    [
        " 해외의 쇼핑몰에서 사도 되나요?",
        " 국내외에서 차단 성분인가요?",
        " 외국에서 사도 되나요?",
        " 먹고 살 빼면 좋다던데 되나요?",
        " 먹고 살을 빼면 좋다던데 되나요?",
        " 먹고 체중을 조금 빼면 좋다던데 되나요?",
        " 차단 성분인가요? 예외의 경우가 있나요?",
        " 차단 성분인가요? 그 외에 주의할 점도 알려 주세요.",
    ],
)
def test_other_words_with_the_same_letter_change_nothing(name, tail):
    assert _answerable(name + tail) == {name}


def _released_path(monkeypatch):
    path = EvidencePath(
        node_ids=[IDS[SEED], "44조의3①-2"],
        edge=PathEdge(
            relation="BLOCKED_BY",
            ingredient_id=IDS[SEED],
            rule_id="44조의3①-2",
            valid_from=date(2020, 1, 1),
            valid_to=date(2024, 1, 1),
        ),
    )
    monkeypatch.setattr(
        agent,
        "_with_graph_paths",
        lambda found, *args: (
            found.model_copy(update={"paths": [path]}) if found.entities else found
        ),
    )


@pytest.mark.parametrize(
    ("question", "status"),
    [
        (f"{SEED} 이외의 제품은 직구해도 되나요?", "HOLD"),
        (f"{SEED} 이거 별일 없겠죠?", "NOT_LISTED"),
    ],
)
def test_choice_of_the_named_ingredient_does_not_lift_the_hold(
    monkeypatch, question, status
):
    """Supervisor가 적힌 이름을 골라도, 그 밖의 것을 묻는 질문이면 Gate 1의 보류가 풀리지 않습니다."""
    _released_path(monkeypatch)
    read = _state(question, included=[SEED])["interpretation"]
    graph = build_graph(
        {
            "interpret": lambda s: {"interpretation": read, "as_of": AS_OF},
            "search": agent.search_node,
            "gate1": gate1_node,
            "reasoning": lambda s: {},
            "gate2": lambda s: {"verdict": Verdict(status="NOT_LISTED")},
        },
        supervise=True,
        ask_names=lambda system, summary: {
            "action": "confirm",
            "ids": [IDS[SEED]],
            "unresolved": [],
            "reason": "이유",
        },
    )
    state = initial_state(question, AS_OF, read_question=False)
    assert graph.invoke(state)["verdict"].status == status
