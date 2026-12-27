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


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize("clause", ["는 먹어봤고", "는 샀는데", "는 봤지만", "는 이미 있으니까", "는 알겠어요.", "는 풀렸다면서요?", "는 됐고요", "는 됐으니", "는 샀어", "는 알아", "는 알겠음", "는 샀구", "는 좋네", "는 확인함", "는 됐죠", "는 주문 완료!", "는 괜찮으면", "는 이미 주문해서", "는 먹고 있으며", "는 이해해", "는 샀거든", "는 됐습니다"])
@pytest.mark.parametrize(
    "rest",
    [
        "이외의 제품은", "이외에 다른 건", "외에 다른 건", "이 외의 제품은", "그 외 제품은", "이거 외에 다른 건", "그거 외에 뭐가", "그 외엔 뭐가", "그 외에는 뭐가", "이외에는 뭐가", "그 외에 추가할 만한 게", "외에 살 만한 게", "이것 이외의 제품은", "그 성분 외에 다른 성분은", "이 물질 외엔 뭐가", "그 원료 말곤",
        "이거 말곤 다른 건", "그거 빼면 나머지는", "그 제품 제하고 나머지는",
    ],
)
def test_pointing_back_to_the_released_ingredient_leaves_it_out(name, clause, rest):
    """말이 끊긴 뒤의 "이외의"·"이거 외에"는 앞에 적은 그 성분을 가리킵니다."""
    assert _answerable(f"{name}{clause} {rest} 직구 되나요?") == set()


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize("tail", [" 사긴 했는데 그 외에는?", " 들어보셨나요? 그 외 제품은 되나요?", " 통관됐어요. 그 외 제품은 되나요?", "는 샀는데 그 외엔?", "는 샀는데이외의 제품은 되나요?", "는 샀고 이외는요?"])
def test_a_short_question_pointing_back_leaves_it_out(name, tail):
    assert _answerable(name + tail) == set()


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize(
    "tail",
    [
        "는 주문했고 다음으로 이외 상품은 직구 되나요?",
        "은 풀린 거 확인 이외의 성분은 반입되나요?",
        " 넣고 만든 거 이외의 제품은 되나요?",
        "는 오케이 이외의 성분은 직구 되나요?",
        "는 오케이 이외에 다른 건 직구 되나요?",
        "는 패스 외에 다른 제품은 되나요?",
        "는 주문했고 다음으로 이외에는 뭐가 되나요?",
        "는 오케이 이외 건강식품은 직구 되나요?",
        "는 오케이 이외의 다른 원료는 직구 되나요?",
        "는 패스 이외에 또 다른 제품은 되나요?",
        "는 친구가 줌 이외에 살 만한 게 있나요?",
        "는 해결 외에 비타민은 직구 되나요?",
        "는 다 먹음 외에는 다 되나요?",
        " 직구 외에 다른 제품은 되나요?",
        "는 이 매장 외에 다른 제품은 되나요?",
        "는 풀린 거 확인 이외의 3종도 직구 되나요?",
        "는 온라인 외에 어디서 다른 제품을 사나요?",
        "는 알겠고 미국 이외의 나라에서 다른 성분은 직구 되나요?",
    ],
)
def test_words_not_known_before_the_exclusion_leave_the_released_ingredient_out(name, tail):
    """이름과 "이외" 사이가 모르는 말이면, 뒤에서 다른 제품을 묻는 한 그 이름으로 답하지 않습니다."""
    assert _answerable(name + tail) == set()


@pytest.mark.parametrize("name", IDS)
@pytest.mark.parametrize("tail", ["를 미국 이외의 나라에서 직구해도 되나요?", " 일본 외 지역에서 직구해도 되나요?", "를 아이허브 이외의 곳에서 사도 되나요?", "를 캡슐 이외의 형태로 직구해도 되나요?", "를 아마존 외 판매자에게 사도 되나요?"])
def test_exclusion_of_a_place_or_form_is_still_answered(name, tail):
    assert _answerable(name + tail) == {name}


_OTHERS_ASKED = ["그 외에 다른 건강식품은 반입할 수 있나요?", "그 외 제품은 직구 되나요?", "그 밖에 다른 성분은 반입돼요?", "이거 외에 뭐가 되나요?", "그 외에 주의할 성분은 직구되나요?", "그 외에 되는 것도 알려 주세요"]
_OTHERS_WANTED = [
    "그 외에 확인할 제품이 있나요?", "그 외에 직구할 만한 것도 알려 주세요", "그 외에 될 만한 것도 알려 주세요", "그 외에 가능한 것도 알려 주세요",
    "그 외에 살 수 있는 것도 알려 주세요", "그 외에 가져올 수 있는 것도 알려 주세요", "그 밖에 뭐가 돼요? 알려 주세요",
]


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize("tail", [*_OTHERS_ASKED, *_OTHERS_WANTED])
@pytest.mark.parametrize(
    "asked",
    [
        " 먹고 속이 울렁거리는데 위험한가요?", " 복용해도 되나요?", " 먹어도 괜찮나요?", "는 안전한가요?", " 먹어도 문제없나요?", "는 괜찮나요?", " 되나요?",
        "는 임산부에게 금지인가요?", "는 직구했는데 먹어도 되나요?", "는 통관됐는데 괜찮을까요?", "는 반입했지만 안전한가요?", "는 해제됐는데 복용해도 되나요?",
        " 직구해 보셨나요?", "는 구매했나요?", " 직구한 적 있나요?", " 구매해 봤나요?", "는 통관되지만 괜찮나요?",
        " 직구하면 위험한가요?", "는 반입 후 안전한가요?", "는 구매 후 부작용이 있나요?", "는 주문 후 섭취해도 되나요?", "는 먹는 게 금지인가요?", "는 복용 금지인가요?",
        "는 섭취 금지인가요?", "는 마시는 게 금지인가요?", "는 지금 임신 중인데 금지인가요?", "는 수유 중에 금지인가요?", "는 아이에게 금지인가요?",
        " 직구 가격 괜찮나요?", " 직구하면 세금 내나요?", " 직구해도 배송비가 드나요?", " 사도 효과 있나요?", " 직구 후기 좋은가요?", "는 수입 제품인가요?",
        "는 어디서 살 수 있나요?", "는 어느 나라에서 직구 되나요?", "는 어떻게 들여올 수 있나요?", "는 얼마까지 직구 되나요?", "는 언제부터 직구 가능한가요?",
        "는 며칠이면 통관되나요?", "는 몇 개까지 직구 되나요?", "는 직구 되는 곳 있나요?",
    ],
)
def test_asking_if_it_is_safe_does_not_answer_what_else_can_be_bought(name, asked, tail):
    assert _answerable(f"{name}{asked} {tail}") == set()


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize("tail", _OTHERS_ASKED)
@pytest.mark.parametrize(
    "asked", [" 직구해도 되나요?", "는 차단 성분인가요?", " 통관이 가능할까요?", "는 금지됐나요?", " 사도 되나요?", "를 먹으려고 직구해도 되나요?", "는 들여와도 괜찮나요?",
              "는 금지 성분입니까?", " 살 수 있나요?", "는 가져와도 되나요?", "는 지금도 막히나요?", "는 지금 막혔나요?", "는 이제 해제됐나요?", "는 이제 허용되나요?",
              " 직구할 수 있나요?", " 직구 돼요?", " 통관됩니까?", "는 직구가 될까요?", "는 통관에 문제없나요?", "를 직구하는 게 가능한가요?", " 들여올 수 있나요?", "는 가져올 수 있나요?"]
)
def test_import_question_is_answered_before_asking_about_others(name, asked, tail):
    assert _answerable(f"{name}{asked} {tail}") == {name}


def test_every_name_before_the_exclusion_is_left_out():
    question = f"{KETONE}이랑 {SEED} 이외의 제품은 직구해도 되나요?"
    assert _answerable(question) == set()


@pytest.mark.parametrize("name", IDS)
@pytest.mark.parametrize(
    "tail",
    [
        " 말곤 다 직구 되나요?",
        " 말구 다른 건 직구 되나요?",
        " 빼곤 다 직구 되나요?",
        " 빼놓고 다른 제품은 직구 되나요?",
        " 제하고 나머지는 직구 되나요?",
        " 제한 나머지는 직구 되나요?",
        " 외제품은 직구 되나요?",
        " 외다른 제품은 직구 되나요?",
        " 든 제품 말곤 다 직구 되나요?",
        " 성분 외 다른 건 직구 되나요?",
        "(?) 이외의 제품은 직구 되나요?",
        "이랑 비타민 이외의 제품은 직구 되나요?",
        "하고 비타민 말곤 직구 되나요?",
    ],
)
def test_other_ways_to_leave_the_name_out_are_not_answered_with_it(name, tail):
    assert _answerable(name + tail) == set()


@pytest.mark.parametrize("name", IDS)
@pytest.mark.parametrize(
    "words",
    [
        " 캡슐", " 건강기능식품", " 500mg", " 0.5g", " 500mg 정도", " 500mg 정도 든 제품", " 함유 제품", " 단일 제품", "(국내 이름)", "라는 성분", " 먹는 거",
        " 성분이 들어간 제품", " 들어가는 제품", " 넣은 제품", "를 넣은 제품", "를 원료로 한 제품", "하고 비타민", " 등 두 가지", " 제품이랑 비타민 제품", " 제품, 비타민 제품",
    ],
)
@pytest.mark.parametrize("tail", [" 이외의 제품은 직구 되나요?", " 외에 다른 건 직구 되나요?", " 말곤 다 직구 되나요?"])
def test_words_between_the_name_and_the_exclusion_do_not_hide_it(name, words, tail):
    """"외"가 그 이름이 든 제품에 붙었으면, 사이에 무슨 말이 끼어도 그 나머지를 묻는 말입니다."""
    assert _answerable(name + words + tail) == set()


@pytest.mark.parametrize("name", RELEASED)
@pytest.mark.parametrize(
    "tail",
    [
        " 외에 다른 나라 제품은 되나요?",
        " 제품 외에 다른 나라 제품은 되나요?",
        " 외에 효과 좋은 제품은 되나요?",
        " 든 차단 해제 성분 이외의 것도 되나요?",
        " 등 금지 성분 이외의 것도 되나요?",
    ],
)
def test_released_ingredient_is_not_answered_for_other_products(name, tail):
    assert _answerable(name + tail) == set()


@pytest.mark.parametrize("joint", [", ", "·", "이랑 ", "/"])
def test_every_listed_name_joined_before_the_exclusion_is_left_out(joint):
    question = f"{YOHIMBINE}{joint}{SEED} 이외의 제품은 직구해도 되나요?"
    assert _answerable(question) == set()


@pytest.mark.parametrize("name", IDS)
@pytest.mark.parametrize(
    "tail",
    [
        " 제품을 미국 이외의 나라에서 직구해도 되나요?",
        " 제품을 미국 외 다른 나라에서 직구해도 되나요?",
        " 제품을 아이허브 외에 다른 사이트에서 사도 되나요?",
        " 제품을 판매 외의 목적으로 직구해도 되나요?",
        " 성분은 차단 대상 이외의 성분인가요?",
        " 직구할 때 관세 외에 드는 비용이 있나요?",
        "이랑 비타민을 미국 이외의 나라에서 사도 되나요?",
        *(
            f"{words} 온라인 외에 어디서 사도 되나요?"
            for words in (
                "을", "를", "는", "은", "도", " 제품은", " 영양제는", " 이거는", " 가루는", " 원료는", " 살 때", " 먹고", " 되는지", " 직구해서", " 먹으면", " 먹으며",
                " 사는데", " 되나요,", " 싸게", " 직구 가능?",
            )
        ),
        " 미국 외 국가 직구 되나요?",
        " 배송 외 다른 비용도 드나요?",
        " 차단 성분 외의 성분인가요?",
        "로 살 빼면 좋다는데 직구 되나요?",
        "로 살빼면 좋다는데 직구 되나요?",
        "로 살을 빼면 좋다는데 직구 되나요?",
        " 걱정하지 말구 직구해도 되나요?",
        "로 체중을 빼면 좋다는데 직구 되나요?",
        " 붓기 빼면 좋다는데 직구 되나요?",
        " 직구 답변 길게 말구 짧게 해 주세요",
        "가 금지인지 외에 무엇을 확인하나요?",
        "는 직구 되나요? 그 외에 궁금한 건 나중에 물을게요",
        "는 금지 성분인가요? 외에 주의할 건 있나요?",
        " 반입이 막혔나요? 외에 주의할 건 있나요?",
        "를 사려는데 이 매장 외에 어디서 사도 되나요?",
        "를 먹는데 그 시간 외에 먹어도 되나요?",
        "가 든 이 해외 제품을 직구해도 되나요?",
        "가 든 그 해외직구 상품을 사도 되나요?",
        "는 통관이 가능할까요? 그 외에 알아 둘 게 있나요?",
        "는 문제없나요? 요 성분 외에 주의할 건 있나요?",
        "는 문제가 없을까요? 그 외에 알아 둘 게 있나요?",
        "는 안전한가요? 이 성분 외에 주의할 건 있나요?",
        "는 위험한가요? 그 외에 알아 둘 게 있나요?",
        "는 부작용이 있나요? 그 외에 주의할 게 있나요?",
        " 되나요? 그 외 다른 것도 물어볼게요",
        "는 안전한가요? 그 외에 조심할 건 뭔가요?",
        "는 안전한가요? 그 외에 궁금한 건 나중에 물을게요",
        "는 안전한가요? 그 외에 직구할 때 주의할 게 있나요?",
        "는 안전한가요? 그 외에 구매 전에 확인할 게 있나요?",
        "는 안전한가요? 그 외에 직구하기 전에 확인할 게 있나요?",
        "는 안전한가요? 그 외에 확인할 게 있나요?",
        "는 안전한가요? 그 외에 참고할 게 있나요?",
        "는 안전한가요? 그 외에 필요한 게 있나요?",
        "는 수유 중에 먹어도 돼요? 이 외에 준비할 게 있나요?",
        "는 직구해도 돼요? 그 외에 궁금한 건 나중에 물을게요",
        " 직구 가능? 그 외에 궁금한 건 나중에 물을게요",
        "를 사려는데 이 사이트 외에 어디서 사도 되나요?",
        " 되는지 외에는 안 궁금해요",
        "는 캐나다 이외의 상품 매장에서 사도 되나요?",
        "는 말레이시아 외에 어디서 사도 되나요?",
        " 제품을 직구 외에 구매대행으로 사도 되나요?",
        "를 사려는데 외국 사이트예요. 직구 되나요?",
        "는 반입되죠? 이거 외에 필요한 서류도 알려 주세요",
        " 제품을 카페인 성분 빼면 직구해도 되나요?",
    ],
)
def test_exclusion_that_is_not_about_the_name_changes_nothing(name, tail):
    """"외"가 이름이 아니라 "미국"이나 "판매"에 붙었으면 그 이름을 묻는 말입니다."""
    assert _answerable(name + tail) == {name}


@pytest.mark.parametrize("tail", ["이랑 다른 성분이 든 제품인데 직구 되나요?", "이 금지인지, 외에 무엇을 확인하나요?"])
def test_blocked_ingredient_that_is_asked_is_still_answered(tail):
    assert _answerable(YOHIMBINE + tail) == {YOHIMBINE}


@pytest.mark.parametrize(
    ("question", "confirmed"),
    [
        ("테스트번을 미국 이외의 나라에서 직구해도 되나요?", True),
        ("테스트번 직구 되나요? 그 외에 궁금한 건 나중에 물을게요", True),
        ("테스트번은 샀는데 그 외엔 뭐가 되나요?", False),
        ("테스트번은 샀는데 이거 외에 되는 게 있나요?", False),
        ("테스트번 말곤 다 되나요?", False),
    ],
)
def test_product_is_confirmed_only_when_it_is_asked(question, confirmed):
    found = agent.search_node(_state(question, products=["테스트번"]))["retrieval"]
    assert bool(found.entities) == confirmed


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
