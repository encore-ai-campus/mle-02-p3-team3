import json
from datetime import date
from pathlib import Path

import pytest

from members.search import agent
from members.search.tools.resolve_entity import EntityResolver
from members.verify.agent import verify_node
from shared.contracts.schemas import Decision, Interpretation

AS_OF = date(2026, 12, 15)


@pytest.fixture(autouse=True)
def synthetic_resolver(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)  # 셸에 접속 정보가 있어도 DB를 읽지 않습니다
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
        {
            "RAW_IRDNT_NM": "석류피",
            "RAW_IRDNT_ENG_NM": "Pomegranate Peel",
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
        "석류피": {"canonical_id": "ING-000005", "review_status": "APPROVED"},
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
        ("에보디아민 직구해도 되나요?", "ING-000001", 3),
        ("에보디아민 반입 가능한가요?", "ING-000001", 3),
        ("석류피 먹어도 되나요?", "ING-000005", 3),
        ("2026년 1월에 에보디아민 제품을 들여올 수 있었나요?", "ING-000001", 3),
        ("에보디아민은 2023년 6월 30일 기준 반입차단 대상이었나요?", "ING-000001", 3),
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
        "에보디아민을 먹으면 안 되나요?",
        "에보디아민 반입이 불가능한가요?",
        "에보디아민이 든 제품을 직구하면 안 되나요?",
        "에보디아민이 든 제품을 먹으면 안 되나요?",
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


def _search(question, **interpretation):
    state = {"question": question, "as_of": AS_OF}
    if interpretation:
        state["interpretation"] = Interpretation(**interpretation)
    return agent.search_node(state)["retrieval"]


@pytest.mark.parametrize(
    "tail",
    [
        " 직구 되나요?", " 되나요?", " 됨?", " 사도 돼요?", " 들여와도 되나요?", " 통관되나요?", " 차단인가요?",
        " 아직도 차단이에요?", " 막혔나요?", "은 왜 막혔나요?", " 요즘 풀렸나요?", " 직구 ㄱㄴ?? ㅠㅠ", " 되나요ㅋㅋㅠㅠ",
        " 해외에서 주문해도 괜찮아요?", "은 차단 성분인가요?",
    ],
)
def test_everyday_question_endings_confirm_the_ingredient(tail):
    retrieval = _search(f"에보디아민{tail}", included=["에보디아민"])

    assert retrieval.entities == ["ING-000001"]
    assert retrieval.unmatched_mentions == []


@pytest.mark.parametrize(
    "question",
    [
        "에보디아민 안 되나요?",
        "에보디아민 직구 안 되나요?",
        "에보디아민 없는 거 직구 되나요?",
        "에보디아민 말고 다른 거 되나요?",
        "에보디아민 유도체 되나요?",
        "에보디아민 염산염 직구 되나요?",
        "에보디아민산 되나요?",
        "디하이드로 에보디아민 직구 되나요?",
        "Dehydro evodiamine 되나요?",
        "에보디아민 되나요? 안 들어간 제품이요",
        "에보디아민 직구 되나요가 아니라 다른 성분이 궁금해요",
        "에보디아민 석류피 되나요?",
        "에보디아민 말고 석류피 되나요?",
    ],
)
def test_everyday_endings_do_not_confirm_negated_or_other_names(question):
    retrieval = _search(question)

    assert retrieval.entities == []
    assert retrieval.unmatched_mentions


@pytest.mark.parametrize(
    ("question", "name"),
    [
        ("에보디아민 때문에 통관이 막힌 근거를 알려 주세요", "에보디아민"),
        ("에보디아민은 무슨 조항으로 지정됐나요?", "에보디아민은"),
        ("Evo Test 관련 규정이 궁금해요", "Evo Test"),
    ],
)
def test_interpreted_name_confirms_an_approved_ingredient(question, name):
    retrieval = _search(question, included=[name])

    assert retrieval.entities == ["ING-000001"]
    assert retrieval.unmatched_mentions == []


@pytest.mark.parametrize(
    ("question", "name"),
    [
        ("Evodiamine 함유 캡슐 반입되나요?", "Evodiamine"),
        ("에보디아민인 제품 반입되나요?", "에보디아민"),
        ("2026년 1월에 에보디아민 제품을 들여올 수 있었나요?", "에보디아민"),
    ],
)
def test_interpreted_name_already_confirmed_by_text_is_not_left_unmatched(question, name):
    """해석이 뽑은 이름 뒤에 다른 말이 붙어도, 글자 매칭이 확정한 성분이면 확인 못 한 이름이 아닙니다."""
    retrieval = _search(question, included=[name])

    assert retrieval.entities == ["ING-000001"]
    assert retrieval.unmatched_mentions == []


@pytest.mark.parametrize(
    ("question", "interpretation"),
    [
        ("에보디아민 때문인지 모르겠어요", {"unclear": ["에보디아민"]}),
        ("에보디아민 빼고 나머지 근거는요?", {"excluded": ["에보디아민"]}),
        ("에보디아민 근거는요?", {"included": ["에보디아민"], "failed": True}),
        ("에보디아민이 안 들어간 제품 근거는요?", {"included": ["에보디아민"]}),
        ("그 성분 근거는요?", {"included": ["에보디아민"]}),
        ("에보디아민 염산염 근거는요?", {"included": ["에보디아민"]}),
        ("Evodiamine sulfate 근거는요?", {"included": ["Evodiamine"]}),
        ("에보디아민산 근거는요?", {"included": ["에보디아민"]}),
        ("에보디아민 수화물 근거는요?", {"included": ["에보디아민"]}),
        ("Dehydro Evodiamine 근거는요?", {"included": ["Evodiamine"]}),
        ("디하이드로 에보디아민 근거는요?", {"included": ["에보디아민"]}),
        ("에보디아민 유사체 근거는요?", {"included": ["에보디아민"]}),
        ("에보디아민(염산염) 근거가 궁금해요", {"included": ["에보디아민"]}),
        ("미검수성분 근거는요?", {"included": ["미검수성분"]}),
        ("에보디아민이랑 석류피 근거는요?", {"included": ["에보디아민", "석류피"]}),
        ("에보디아민이랑 처음보는물질 근거는요?", {"included": ["에보디아민", "처음보는물질"]}),
    ],
)
def test_interpretation_never_confirms_what_the_rules_must_hold(question, interpretation):
    retrieval = _search(question, **interpretation)

    assert not (retrieval.entities and not retrieval.unmatched_mentions)
    assert retrieval.unmatched_mentions


@pytest.mark.parametrize(
    "question",
    [
        "에보디아민은 어느 법 때문인지가 아니라 원료명 뜻이 궁금해요.",
        "디하이드로 에보디아민은 어느 법 몇 조 때문에 막혔나요?",
    ],
)
def test_law_question_rule_does_not_confirm_corrections_or_prefixed_names(question):
    retrieval = _search(question)

    assert retrieval.entities == []
    assert retrieval.unmatched_mentions


@pytest.mark.parametrize("question", ["에보디아민은 어느 법 몇 조 때문에 막혔나요?", "에보디아민은 어느 조문 때문인가요?"])
def test_rules_alone_confirm_a_which_law_question(question):
    retrieval = _search(question)

    assert retrieval.entities == ["ING-000001"]
    assert retrieval.unmatched_mentions == []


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


def test_empty_question_is_rejected():
    for question in ("", "   ", None):
        with pytest.raises(ValueError):
            agent.search_node({"question": question, "as_of": AS_OF})


def test_two_approved_ingredients_are_not_confirmed():
    # 한 질문에 승인 성분이 둘이면 어느 쪽인지 정할 수 없어 확정하지 않는다.
    question = "에보디아민과 라즈베리 케톤이 든 제품은요?"
    state = {"question": question, "as_of": AS_OF}
    state.update(agent.search_node(state))
    retrieval = state["retrieval"]

    assert retrieval.entities == retrieval.nodes == retrieval.paths == []
    assert retrieval.unmatched_mentions == [question]
    verdict = verify_node(state, today=AS_OF)["verdict"]
    assert (verdict.status, verdict.hold_reasons) == ("HOLD", ["R1"])


def test_ingredient_evidence_comes_from_source_row_only():
    state = {"question": "에보디아민", "as_of": AS_OF}
    node = agent.search_node(state)["retrieval"].nodes[0]

    assert node.source == "block_ingredient"
    assert node.evidence_id == "ING-000001"
    assert "지정일 2026-02-05" in node.text
    assert node.retrieved_at == date(2026, 12, 13)
    assert node.node_id is None  # 그래프 노드라고 주장하지 않는다


def test_product_evidence_does_not_carry_unreviewed_ingredient_text():
    node = agent.search_node({"question": "테스트 캡슐", "as_of": AS_OF})["retrieval"].nodes[0]

    assert node.source == "block_product"
    assert "Evodiamine" not in node.text
    assert "Unmatched" not in node.text


def test_search_node_does_not_write_other_state_fields():
    result = agent.search_node({"question": "에보디아민", "as_of": AS_OF})

    assert set(result) == {"retrieval"}


_DATA = Path(agent.__file__).parents[2] / "shared/data"
_SNAPSHOT_FILES = [
    _DATA / "raw/block/block_ingredient_2026-12-13.json",
    _DATA / "raw/block/block_product_2026-12-13.json",
    _DATA / "processed/ingredient_id_map.csv",
    _DATA / "golden_set.jsonl",
]
_APPROVED_GOLDEN_IDS = {"ING-000092", "ING-000163", "ING-000164", "ING-000200"}


@pytest.mark.skipif(
    not all(path.exists() for path in _SNAPSHOT_FILES),
    reason="원천 스냅샷은 git에 없어 CI에서는 건너뜀",
)
def test_real_snapshot_never_answers_blocked_without_a_graph_path(monkeypatch):
    """그래프 경로가 없는 동안 골든셋 어떤 문항도 BLOCKED·NOT_LISTED로 나가면 안 된다."""
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver.from_files())
    rows = [json.loads(line) for line in _SNAPSHOT_FILES[3].read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) >= 15

    for row in rows:
        # as_of가 없는 문항은 날짜가 질문 속에 있습니다. eval/pipelines.py처럼 있을 때만 State에 싣습니다.
        state = {"question": row["question"]}
        if "as_of" in row:
            state["as_of"] = date.fromisoformat(row["as_of"])
        state.update(agent.search_node(state))
        retrieval = state["retrieval"]

        ingredients = {entity for entity in retrieval.entities if entity.startswith("ING-")}
        assert ingredients <= _APPROVED_GOLDEN_IDS, row["id"]
        assert retrieval.paths == [], row["id"]
        if row["id"] == "g01":
            assert retrieval.entities == ["ING-000200"]
            assert retrieval.unmatched_mentions == []
        verdict = verify_node(state, today=state.get("as_of", date.today()))["verdict"]
        assert verdict.status in {"HOLD", "RETRY"}, (row["id"], verdict.status)


@pytest.mark.parametrize(
    "question",
    [
        "디하이드로 에보디아민 반입되나요?",
        "N-데스메틸 에보디아민 제품 반입되나요?",
        "하이드록시 에보디아민이 든 제품",
    ],
)
def test_chemical_prefix_before_a_name_is_held(question):
    retrieval = _search(question)

    assert retrieval.entities == []
    assert retrieval.unmatched_mentions


@pytest.mark.parametrize("question", ["해외직구로 에보디아민 반입되나요?", "이 제품에 에보디아민 있나요?"])
def test_ordinary_words_before_a_name_still_confirm(question):
    assert _search(question).entities == ["ING-000001"]


class _EmptyDriver:
    """경로가 없는 그래프를 흉내 냅니다."""

    def session(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **parameters):
        return []


@pytest.mark.parametrize("requested", ["graph", "vector", "hybrid"])
def test_retrieval_records_the_method_actually_used(monkeypatch, requested):
    """경로에 이어진 청크가 없으면 벡터 순위로 할 일이 없어, 무엇을 요청받았든 graph로 적습니다."""
    monkeypatch.setattr(agent, "_graph_driver", lambda: _EmptyDriver())
    decision = {"point": "first_search", "action": "search", "search_mode": requested}
    state = {"question": "에보디아민 반입되나요?", "decisions": [Decision(**decision)]}

    retrieval = agent.search_node(state)["retrieval"]

    assert (retrieval.search_mode, retrieval.fallback_used) == ("graph", False)


@pytest.mark.parametrize(
    ("actions", "expected"),
    [
        ([], False),
        (["search"], False),
        (["search", "fallback"], True),
        # 재작성 결정은 검색이 아니므로, 앞선 재검색 기록을 지우지 않습니다.
        (["search", "fallback", "rewrite"], True),
    ],
)
def test_graph_retrieval_records_whether_it_was_a_fallback(monkeypatch, actions, expected):
    monkeypatch.setattr(agent, "_graph_driver", lambda: _EmptyDriver())
    decisions = [
        Decision(
            point="first_search" if action == "search" else "gate1",
            action=action,
            search_mode=None if action == "rewrite" else "hybrid",
        )
        for action in actions
    ]
    state = {"question": "에보디아민 반입되나요?", "decisions": decisions}

    assert agent.search_node(state)["retrieval"].fallback_used is expected


def test_retrieval_without_a_graph_lookup_records_no_method():
    assert agent.search_node({"question": "에보디아민 반입되나요?"})["retrieval"].search_mode is None


@pytest.mark.parametrize(
    ("question", "hint"),
    [
        ("Melatonin 반입되나요?", "멜라토닌"),
        ("Melatonin 제품 반입되나요?", None),
        ("멜라토닌 반입되나요?", None),
    ],
)
def test_same_named_product_suggests_the_korean_ingredient_name(monkeypatch, question, hint):
    resolver = EntityResolver(
        [{"RAW_IRDNT_NM": "멜라토닌", "RAW_IRDNT_ENG_NM": "Melatonin"}],
        [{"SELF_IMPORT_SEQ": "1", "PRDT_NM": "Melatonin", "INGR_NM_LST": "Melatonin"}],
        {"멜라토닌": {"canonical_id": "ING-000001", "review_status": "APPROVED"}},
    )
    monkeypatch.setattr(agent, "_resolver", lambda: resolver)

    assert agent.same_name_product_hint(question) == hint


def test_date_with_as_of_wording_still_names_the_ingredient():
    assert agent._CLEAR_START.search("2023년 12월 1일 시점에 ")
