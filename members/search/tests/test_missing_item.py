"""조문에 없는 호를 물으면 없다고 답하는지 봅니다. 가짜 조문만 쓰고 LLM·DB는 쓰지 않습니다."""

import json
from datetime import date

import pytest

from integration.supervisor import build_graph, initial_state
from members.reasoning.agent import law_writer_node
from members.search import agent
from members.search.tools import law_search
from members.search.tools.chunk_law import build_chunks
from members.search.tools.law_search import find_missing_item, missing_item
from members.search.tools.resolve_entity import EntityResolver
from members.verify.agent import gate1_node, gate2_node
from members.verify.tools import check_law as check_law_module
from shared.contracts.schemas import Interpretation

AS_OF = date(2026, 12, 26)
RULE, ACT, PHARM = "시험 특별법 시행규칙", "시험 특별법", "시험약사법"
ARTICLES = [
    (
        RULE,
        "제3조의2",
        "제3조의2(지정) ① 다음과 같다.\n1. 첫째로 정한 원료\n2. 둘째로 정한 원료\n② 해제한다.\n1. 셋째로 정한 원료",
    ),
    (
        RULE,
        "제5조",
        "제5조(서류) ① 다음과 같다.\n1. 증명서를 내야 한다\n1의2. 다른 증명서를 내야 한다",
    ),
    (
        ACT,
        "제2조",
        "제2조(정의) 뜻은 다음과 같다.\n1. 식품이란 음식을 말한다\n2. 원료란 재료를 말한다",
    ),
    (
        PHARM,
        "제2조",
        "제2조(정의) 뜻은 다음과 같다.\n1. 약사란 사람을 말한다\n2. 약국이란 장소를 말한다\n3. 의약품이란 물품을 말한다",
    ),
]
ASKED = "시행규칙 제3조의2 제1항 제9호에 카페인이 나오던데 정확히 뭐라고 써 있어요?"
SENTENCE = (
    "시험 특별법 시행규칙 제3조의2 제1항에는 제9호가 없고, 마지막 호는 제2호입니다"
)


@pytest.fixture(autouse=True)
def articles(tmp_path, monkeypatch):
    rows = [
        {
            "law_key": f"T{n}",
            "law": law,
            "article": article,
            "effective_from": "20261008",
            "text": text,
            "url": "https://example.test",
            "observed_at": "2026-12-13",
        }
        for n, (law, article, text) in enumerate(ARTICLES)
    ]
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    resolver = EntityResolver(
        [{"RAW_IRDNT_NM": "에보디아민"}],
        [],
        {"에보디아민": {"canonical_id": "ING-000001", "review_status": "APPROVED"}},
    )
    monkeypatch.delenv("NEO4J_URI", raising=False)
    monkeypatch.setattr(agent, "_resolver", lambda: resolver)
    monkeypatch.setattr(agent, "ARTICLES", path)
    monkeypatch.setattr(law_search, "ARTICLES", path)
    monkeypatch.setattr(
        check_law_module, "approved_names", lambda: frozenset({"에보디아민"})
    )
    return path


def _missing(question, path):
    return find_missing_item(question, build_chunks(path))


def _run(question, *, write=None, as_of=AS_OF, **read):
    graph = build_graph(
        {
            "interpret": lambda s: {
                "interpretation": Interpretation(**read),
                "as_of": as_of,
            },
            "search": agent.search_node,
            "gate1": gate1_node,
            "reasoning": lambda s: {},
            "gate2": gate2_node,
            "law_writer": lambda s: law_writer_node(s, write),
        }
    )
    return graph.invoke(initial_state(question, None, read_question=False))


@pytest.mark.parametrize(
    ("question", "sentence"),
    [
        (ASKED, SENTENCE),
        (
            "시험 특별법 시행규칙 제3조의2 제2항 제9호 내용이 뭐예요?",
            "시험 특별법 시행규칙 제3조의2 제2항에는 제9호가 없고, 마지막 호는 제1호입니다",
        ),
        ("3조의2 1항 9호는 뭐라고 돼 있나요?", SENTENCE),
        (
            "제5조 제1항 제1호의3은 무엇을 말하나요?",
            "시험 특별법 시행규칙 제5조 제1항에는 제1호의3이 없고, 마지막 호는 제1호의2입니다",
        ),
        (
            "「시험약사법」 제2조 제9호는 무슨 내용이에요?",
            "시험약사법 제2조에는 제9호가 없고, 마지막 호는 제3호입니다",
        ),
    ],
)
def test_item_that_is_not_in_the_article_is_reported(articles, question, sentence):
    assert _missing(question, articles).sentence == sentence


@pytest.mark.parametrize(
    "question",
    [
        "시행규칙 제3조의2 제1항 제2호에 뭐라고 써 있어요?",  # 있는 호
        "시행규칙 제3조의2 제9호에 뭐라고 써 있어요?",  # 항이 여럿인데 항을 적지 않음
        "시행규칙 제3조의2 제3항 제9호에 뭐라고 써 있어요?",  # 항부터 없음
        "제2조 제9호에 뭐라고 써 있어요?",  # 같은 번호의 조가 두 법령에 있음
        "약사법 시행규칙 제3조의2 제1항 제9호에 뭐라고 써 있어요?",  # 저장하지 않은 다른 법령
        "도로교통법 제3조의2 제1항 제9호에 뭐라고 써 있어요?",
        "시행령 제3조의2 제1항 제9호에 뭐라고 써 있어요?",
        "제99조 제1항 제9호에 뭐라고 써 있어요?",  # 저장하지 않은 조
        "시행규칙 제3조의2 제1항 제1호랑 제9호에 뭐라고 써 있어요?",  # 호를 둘 이상 물음
        "도로교통법을 보면 제3조의2 제1항 제9호에 뭐라고 써 있어요?",
        "2023년 시행규칙 제3조의2 제1항 제9호에 뭐라고 써 있었어요?",  # 지난 조문
        "시행규칙 별표 제3조의2 제1항 제9호에 뭐라고 써 있어요?",
        "카페인은 뭐라고 써 있어요?",
    ],
)
def test_item_is_not_called_missing_unless_the_article_is_certain(articles, question):
    assert _missing(question, articles) is None


@pytest.mark.parametrize("question_type", ["status", "basis", "law"])
def test_question_about_a_missing_item_is_answered(question_type):
    """해석이 카페인을 성분으로 읽고 유형을 차단 여부·이유로 붙여도, 없는 호라고 답합니다."""
    result = _run(ASKED, question_type=question_type, included=["카페인"])

    assert result["verdict"].status == "ANSWERED", result["verdict"]
    lines = result["draft"].answer.splitlines()
    assert lines[0] == f"{SENTENCE} [c1]."
    assert lines[1] == '  원문: "2. 둘째로 정한 원료"'


def test_llm_writer_is_not_asked_about_a_missing_item():
    def write(state, retrieval, as_of):
        raise AssertionError("없는 호는 코드가 답해야 합니다")

    assert _run(ASKED, write=write, question_type="law")["verdict"].status == "ANSWERED"


BUYING = [
    "시행규칙 제3조의2 제1항 제9호 때문에 카페인 제품은 못 사는 거죠?",
    "시행규칙 제3조의2 제1항 제9호에 카페인이 써 있다던데 직구해도 되나요?",
    "시행규칙 제3조의2 제1항 제9호에 카페인이 적혀 있으니 차단인가요?",
    "시행규칙 제3조의2 제1항 제9호에 카페인이 써 있다는데 수입 가능한가요?",
    "시행규칙 제3조의2 제1항 제9호에 뭐라고 써 있길래 카페인 음료가 세관에 걸리나요?",
    "시행규칙 제3조의2 제1항 제9호에 뭐라고 써 있어요? 카페인 음료 배송 받으려고요",
    "카페인 음료 샀는데 시행규칙 제3조의2 제1항 제9호에 뭐라고 써 있어요?",
    "시행규칙 제3조의2 제1항 제9호에 카페인 써 있으니까 안 되는 거죠?",
]


@pytest.mark.parametrize("question", BUYING)
@pytest.mark.parametrize(
    "read",
    [{"question_type": "status", "included": ["카페인"]}, {"question_type": "law"}],
)
def test_question_about_buying_is_still_held(question, read):
    """반입 여부를 물었는데 조문 이야기만 하고 끝내지 않습니다. 해석이 이름을 놓치고 law로 붙여도 같습니다."""
    assert missing_item(question) is None
    assert _run(question, **read)["verdict"].status == "HOLD"


@pytest.mark.parametrize(
    "tail",
    [
        "에 뭐라고 써 있어요?",
        "에는 뭐라고 쓰여 있나요?",
        " 내용이 뭐예요?",
        "는 무엇을 가리키나요?",
        "에 카페인이 있다던데 무슨 내용이에요?",
        " 내용 알려줘",
    ],
)
def test_usual_ways_to_ask_for_the_text_are_answered(tail):
    assert (
        _run(f"시행규칙 제3조의2 제1항 제9호{tail}", question_type="basis")[
            "verdict"
        ].status
        == "ANSWERED"
    )


def test_listed_ingredient_beside_a_missing_item_is_not_answered_as_law():
    question = "시행규칙 제3조의2 제1항 제9호에 에보디아민이 나오던데 뭐라고 써 있어요?"
    assert (
        _run(question, question_type="basis", included=["에보디아민"])["verdict"].status
        != "ANSWERED"
    )


def test_article_not_yet_in_force_on_the_asked_date_is_held():
    verdict = _run(ASKED, as_of=date(2026, 1, 1), question_type="law")["verdict"]
    assert (verdict.status, verdict.hold_reasons) == ("HOLD", ["R4"])


def test_failed_interpretation_is_still_held():
    assert _run(ASKED, question_type="law", failed=True)["verdict"].status == "HOLD"


def test_gate_rejects_the_sentence_when_the_item_exists(articles):
    """초안이 있는 호를 없다고 말하면 관문이 막습니다."""
    result = _run(ASKED, question_type="law")
    state = {
        **result,
        "question": "시행규칙 제3조의2 제1항 제2호에 뭐라고 써 있어요?",
        "verdict": None,
    }
    assert gate2_node(state)["verdict"].status != "ANSWERED"


def test_without_the_article_file_the_question_is_handled_as_before(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(law_search, "ARTICLES", tmp_path / "none.json")
    assert missing_item(ASKED) is None
