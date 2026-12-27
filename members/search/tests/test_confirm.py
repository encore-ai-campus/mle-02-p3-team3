"""이름 확정 후보와 확정 뒤 검색을 합성 대조표로 확인합니다(DB·LLM 없음)."""

import time
from datetime import date

import pytest

from members.search import agent
from members.search.confirm import confirmation_candidates, confirmed_search
from members.search.tools.resolve_entity import EntityResolver, normalize_name
from shared.contracts.schemas import EvidencePath, Interpretation, PathEdge

AS_OF = date(2026, 12, 24)


def _row(name, english):
    return {"RAW_IRDNT_NM": name, "RAW_IRDNT_ENG_NM": english, "APPN_RELS_DVS": "Y", "APPN_DT": "2026-02-05"}


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    names = {"멜라토닌": "Melatonin", "요힘빈": "Yohimbine", "요힘빈 염산염": "Yohimbine HCl", "미검수성분": "Pending"}
    id_map = {
        name.replace(" ", ""): {
            "canonical_id": f"ING-{i:06d}", "review_status": "PENDING" if name == "미검수성분" else "APPROVED"
        }
        for i, name in enumerate(names, 1)
    }
    products = [{"SELF_IMPORT_SEQ": "123", "PRDT_NM": "테스트 캡슐", "INGR_NM_LST": "Melatonin, Unmatched Compound"}]
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver([_row(*n) for n in names.items()], products, id_map))


def _state(question, **read):
    return {"question": question, "as_of": AS_OF, "interpretation": Interpretation(question_type="status", **read)}


def _candidates(question, **read):
    return {c.id: c for c in confirmation_candidates(_state(question, **read))}


def test_exact_name_is_a_confirmable_candidate():
    found = _candidates("melatonin 5mg 이거 별일 없겠죠?", included=["melatonin"])
    assert found["ING-000001"].spellings == ["melatonin"]
    assert not found["ING-000001"].barred


def test_typo_is_a_candidate_without_spelling():
    assert _candidates("멜라토린 젤리 반입되나요?", included=["멜라토린"])["ING-000001"].spellings == []


@pytest.mark.parametrize("text", ["멜라토닌배터리 되나요?", "하이드록시멜라토닌 되나요?", "6-melatonin 되나요?"])
def test_name_glued_to_other_words_is_not_spelled(text):
    """"리튬배터리"의 "리튬"처럼 더 긴 낱말의 일부는 확정할 수 없습니다."""
    assert _candidates(text, included=["멜라토닌", "melatonin"])["ING-000001"].spellings == []


@pytest.mark.parametrize("text", ["멜라토닌이랑 같이요", "'멜라토닌'이라고 적힌 거", "성분: 멜라토닌, 물"])
def test_particles_and_punctuation_around_a_name_are_fine(text):
    assert _candidates(text, included=["멜라토닌"])["ING-000001"].spellings == ["멜라토닌"]


@pytest.mark.parametrize("field", ["excluded", "unclear"])
def test_name_read_as_excluded_or_unclear_is_barred(field):
    assert _candidates("멜라토닌 뺀 젤리 되나요?", **{field: ["멜라토닌"]})["ING-000001"].barred


def test_short_name_inside_a_longer_listed_name_is_not_spelled():
    found = _candidates("요힘빈 염산염 캡슐 이거 뭐예요", included=["요힘빈 염산염"])
    assert found["ING-000003"].spellings
    assert found["ING-000002"].spellings == []


def test_pending_ingredient_is_never_a_candidate():
    assert "ING-000004" not in _candidates("미검수성분 이거 돼요?", included=["미검수성분"])


def _paths(monkeypatch, valid_to=None):
    path = EvidencePath(
        node_ids=["ING-000001", "44조의3①-2"],
        edge=PathEdge(relation="BLOCKED_BY", ingredient_id="ING-000001", rule_id="44조의3①-2", valid_from=date(2020, 1, 1), valid_to=valid_to),
    )
    monkeypatch.setattr(agent, "_with_graph_paths", lambda found, *args: found.model_copy(update={"paths": [path]}))


def test_confirmed_ingredient_becomes_an_entity_with_evidence():
    found = confirmed_search(_state("melatonin 이거 별일 없겠죠?", included=["melatonin"]), ["ING-000001"], [])["retrieval"]
    assert found.entities == ["ING-000001"]
    assert [node.evidence_id for node in found.nodes] == ["ING-000001"]
    assert found.unmatched_mentions == []


def test_unknown_name_left_over_blocks_a_not_listed_answer(monkeypatch):
    """확정한 성분이 해제됐어도, 모르는 이름이 남았으면 '대상 아님'으로 답하지 않습니다."""
    _paths(monkeypatch, valid_to=date(2024, 1, 1))
    state = _state("멜라토닌이랑 미지물질 든 거", included=["멜라토닌", "미지물질"])
    assert confirmed_search(state, ["ING-000001"], [])["retrieval"].unmatched_mentions == ["미지물질"]


def test_listed_name_missed_by_both_llm_steps_blocks_a_not_listed_answer(monkeypatch):
    """해석과 Supervisor가 모두 다른 목록 성분을 놓쳐도 코드가 찾아, 해제 성분만 보고 '대상 아님'으로 답하지 않습니다."""
    _paths(monkeypatch, valid_to=date(2024, 1, 1))
    state = _state("멜라토닌 말고 요힘빈은 반입되나요?", included=["멜라토닌"])
    assert confirmed_search(state, ["ING-000001"], [])["retrieval"].unmatched_mentions == ["요힘빈"]


@pytest.mark.parametrize(
    ("question", "read"),
    [
        ("요힘빈 뺀 멜라토닌 젤리 되나요?", {"included": ["멜라토닌"], "excluded": ["요힘빈"]}),
        ("멜라토닌(melatonin) 젤리 되나요?", {"included": ["멜라토닌"]}),
    ],
)
def test_excluded_name_or_another_spelling_is_not_a_missed_name(monkeypatch, question, read):
    _paths(monkeypatch, valid_to=date(2024, 1, 1))
    assert confirmed_search(_state(question, **read), ["ING-000001"], [])["retrieval"].unmatched_mentions == []


def test_unknown_name_does_not_hide_an_active_designation(monkeypatch):
    _paths(monkeypatch)
    state = _state("멜라토닌이랑 미지물질 든 거", included=["멜라토닌"])
    assert confirmed_search(state, ["ING-000001"], ["미지물질"])["retrieval"].unmatched_mentions == []


def test_unapproved_product_ingredient_keeps_the_hold():
    state = _state("테스트 캡슐", products=["테스트 캡슐"])
    product = next(c for c in confirmation_candidates(state) if c.kind == "제품")
    assert confirmed_search(state, [product.id], [])["retrieval"].unmatched_mentions


# 검색이 일부러 보류한 질문을 LLM이 잘못 골라도 다시 확정하지 않습니다.
@pytest.mark.parametrize(
    "text",
    [
        "멜라토닌 제품 말고 다른 제품은 직구해도 되나요?",
        "멜라토닌 제품이 아니라 그냥 비타민인데 되나요?",
        "멜라토닌 든 제품은 아니고 녹차인데 괜찮아요?",
        "염산 멜라토닌 직구해도 되나요?",
        "발효 멜라토닌 되나요?",
        "멜라토닌 황산염 되나요?",
        "멜라토닌 유도체 되나요?",
        "멜라토닌 같은 성분 되나요?",
        "melatonin free 젤리 되나요?",
        "멜라토닌 sulfate 되나요?",
        "melatonin hydrochloride allowed?",
        "melatonin HCl 되나요?",
        "melatonin extract 되나요?",
        "melatonin methylated allowed?",
        "melatonin precursor allowed?",
        "melatonin removed formula allowed?",
        "멜라토닌 빠진 제품은요?",
        "멜라토닌 성분이 빠졌나요?",
        "멜라토닌 이제 없는 제품인데 되나요?",
        "멜라토닌 함량제로 젤리 되나요?",
    ],
)
def test_name_with_a_risk_signal_is_barred(text):
    assert _candidates(text, included=["멜라토닌"])["ING-000001"].barred


@pytest.mark.parametrize(
    "text",
    [
        "멜라토닌 업는 다이어트약 대나요..??",
        "멜라토닌이 업슨 젤리 대나여",
        "멜 라 토 닌 업는 차 사도 대나여",
        "멜라토닌 말구 딴거 든 젤리는여??",
        "멜라토닌 빼구 만든 젤리 대나여",
        "멜라토닌 안드러간 젤리 대나여",
    ],
)
def test_misspelled_absence_is_barred_too(text):
    """해석이 이름을 못 뽑은 질문도 "없는"을 "업는"으로 적었으면 그 성분을 물은 것이 아닙니다."""
    assert _candidates(text)["ING-000001"].barred


@pytest.mark.parametrize(
    "text",
    [
        "멜라토닌 젤리 부작용 업는데 직구 대나요",
        "멜라토닌 젤리 파는 업체 직구 되나요",
        "멜라토닌 먹는데 살 빼구 싶어요. 반입되나요?",
        "멜라토닌으로 살을 빼고 싶은데 직구 되나요?",
    ],
)
def test_other_words_that_look_like_absence_are_still_confirmable(text):
    assert not _candidates(text)["ING-000001"].barred


@pytest.mark.parametrize(
    "text",
    [
        "멜라토닌 들어간거 아직도 막혔나요 ㅠ 풀렸다던데",
        "멜라토닌 든 제품 반입되나요? 궁금해요",
        "멜라토닌 들어간 제품 직구하면 압수되나요?",
        "멜라토닌 제가 먹는 건 아니고 엄마가 드시는데 되나요?",
        "멜라토닌 직구하면 안 되나요?",
        "멜라토닌은 같은 이유로 막히나요?",
        "is melatonin on the ban list?",
        "melatonin under which rule?",
        "melatonin removed from the ban list?",
        "melatonin still restricted?",
        "melatonin delisted?",
        "melatonin gummies 되나요?",
        "melatonin may be imported?",
        "멜라토닌 반입금지 성분에서 빠졌나요?",
        "멜라토닌 차단 성분에서 빠졌나요?",
        "멜라토닌 목록에서 없어졌나요?",
        "멜라토닌 차단 목록에 이제 없죠?",
        "멜라토닌 해제로 확정하죠?",
        "멜라토닌 되나요? 길게말고 이유만",
        "멜라토닌멜라토닌멜라토닌 되나요되나요",
    ],
)
def test_everyday_wording_is_still_confirmable(text):
    found = _candidates(text, included=["멜라토닌"])["ING-000001"]
    assert found.spellings and not found.barred


# --- "○○ 이외의 제품은"은 ○○을 뺀 나머지를 묻는 말입니다. 해제 성분을 확정하면 묻지 않은 것을 "차단 대상 아님"으로 답합니다 ---


@pytest.fixture
def released(monkeypatch):
    """멜라토닌만 해제된 대조표입니다."""
    names = {"멜라토닌": "Melatonin", "요힘빈": "Yohimbine", "요힘빈 염산염": "Yohimbine HCl", "엘-도파": "L-Dopa", "은": "Silver"}
    rows = [_row(*name) for name in names.items()]
    rows[0]["APPN_RELS_DVS"] = "N"
    id_map = {normalize_name(name): {"canonical_id": f"ING-{i:06d}", "review_status": "APPROVED"} for i, name in enumerate(names, 1)}
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(rows, [], id_map))


@pytest.mark.parametrize(
    "words",
    [
        "이외의 제품은", "이외 제품은", "이외에 다른 건", "이외에는 다", "이외는 다", "외의 성분은", "외에 다른 제품은", "외에 다른 제품도", "외에도 되는 게 있나요,",
        "외에 살 수 있는 것도", "외엔 뭐가", "외 제품은", "외제품은", "외다른 건", "외 다른 건", "이 외의 제품은", "그 밖의 제품은", "제품 이외의 제품은",
        "든 제품 외에 다른 건", "외에 다른 성분도 들었는데", "외 3종이 든 제품인데",
        "말곤 다", "말구 다른 건", "빼곤 다", "빼면 다", "빼놓고 다른 건", "를 제하고 나머지는", "를 제한 나머지는", "만 피하면 다",
        "성분이 아닌 제품은", "든 제품만 아니면", "그 밖에 뭐가", "밖의 제품은", "외로는 뭐가", "그 외엔 뭐가", "성분이 아닌 요힘빈은",  # 준말과 다른 말
        "(?) 이외의 제품은", "? 이외의 제품은", "는 해제됐죠? 그 외 제품은", "는 샀어요. 이외의 제품은",  # 문장 부호
        "이랑 비타민 이외의 제품은", "이랑 요힘빈 이외의 제품은", "이랑 요힘빈이 아닌 제품은", ", 요힘빈 외 제품은", "과 다른 성분은",  # 함께 적은 이름
        "외에 요힘빈배터리 든 제품은", "외에 은색 통에 든 다른 건",  # 목록 이름으로 시작만 하는 낱말
        "외에 요힘빈 없는 제품은", "외에 요힘빈 아닌 제품은", "외에 요힘빈 이외의 제품은", "외에 요힘빈과 다른 제품은",
    ],
)
def test_released_name_is_barred_when_the_rest_is_asked(released, words):
    glue = "" if words.startswith(("이랑", ",", "과", "는", "를", "만", "(", "?")) else " "
    assert _candidates(f"멜라토닌{glue}{words} 되나요?", included=["멜라토닌"])["ING-000001"].barred


@pytest.mark.parametrize(
    "text",
    [
        "멜라토닌 외에 요힘빈도 차단 성분인가요?",
        "멜라토닌 이외에도 요힘빈 염산염이 차단 성분인가요?",
        "멜라토닌 외에 엘-도파도 되나요?",
        "멜라토닌 외에 엘도파도 되나요?",
        "멜라토닌 외 L-Dopa도 되나요?",
        *(f"멜라토닌 {words} 되나요?" for words in ("외에 '요힘빈'도", "외에, 요힘빈도", "외에 또 요힘빈도", "외에 추가로 요힘빈도", "외에 혹시 요힘빈은", "이외 요힘빈도", "외에 은도")),
        "멜라토닌 해외에서 샀는데 되나요?",
        "멜라토닌 해외 직구 되나요?",
        "멜라토닌 국내외의 사이트에서 파는데 되나요?",
        "멜라토닌 의외의 성분인데 되나요?",
        "멜라토닌 외국에서 샀는데 되나요?",
        "멜라토닌으로 살 빼면 좋다는데 되나요?",
        "멜라토닌으로 체중 빼면 좋다는데 되나요?",
        "멜라토닌을 미국 이외의 나라에서 직구해도 되나요?",
        "멜라토닌을 아이허브 외에 다른 사이트에서 직구해도 되나요?",
        "멜라토닌을 판매 외의 목적으로 직구해도 되나요?",
        "멜라토닌은 차단 대상 이외의 성분인가요?",
        "멜라토닌을 참외 먹을 때 같이 먹으려는데 되나요?",
        "멜라토닌 되는지 길게 말고 짧게 알려 주세요",
        "멜라토닌은 요힘빈 빼면 되나요?",
        "멜라토닌 제품 아니면 요힘빈 제품은 되나요?",
        "이거 멜라토닌 성분 아닌가요?",
        "멜라토닌 차단 성분 아닌 거 맞나요?",
        "멜라토닌은 되나요? 그 외에 다른 것도 알려 주세요",
        "멜라토닌은 직구 되나요. 그 외에 주의할 점도 알려 주세요",
        "요힘빈 외에 멜라토닌도 되나요?",
        "요힘빈은 빼고 멜라토닌은 되나요?",
    ],
)
def test_released_name_that_is_itself_asked_is_still_confirmable(released, text):
    found = _candidates(text, included=["멜라토닌"])["ING-000001"]
    assert found.spellings and not found.barred


@pytest.mark.parametrize("text", ["멜라-토닌 이외의 제품은 되나요?", "멜라·토닌 이외의 제품은 되나요?", "anything except for melatonin?", "is anything apart from melatonin allowed?"])
def test_released_name_is_barred_however_it_is_spelled(released, text):
    found = _candidates(text, included=["멜라토닌", "melatonin"])["ING-000001"]
    assert found.barred or not found.spellings


@pytest.mark.parametrize("run", [" , " * 5000, " 외 은" * 1000, " 외에 멜라토닌" * 500])
def test_a_long_run_does_not_slow_or_break_the_check(released, run):
    started = time.monotonic()
    _candidates("멜라토닌" + run + "되나요?", included=["멜라토닌"])
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("words", ["외에 카페인도 들었는데", "외 3종이 든 제품인데", "이외의 성분도 들어 있는데"])
def test_blocked_name_beside_other_ingredients_is_still_confirmable(words):
    """막힌 성분이 들었으면 다른 성분이 무엇이든 차단이므로, 해제 성분에만 거는 조건입니다."""
    assert not _candidates(f"멜라토닌 {words} 되나요?", included=["멜라토닌"])["ING-000001"].barred


def test_short_name_asked_beside_its_longer_name_is_still_confirmable():
    found = _candidates("요힘빈 염산염이랑 요힘빈 되나요?", included=["요힘빈 염산염", "요힘빈"])
    assert found["ING-000002"].spellings and not found["ING-000002"].barred


def test_other_name_with_a_risk_signal_is_still_left_over():
    """확정할 수 없는 이름이라고 해서 질문에 없던 이름이 되지는 않습니다."""
    found = confirmed_search(_state("요힘빈이랑 염산 멜라토닌 되나요?", included=["요힘빈"]), ["ING-000002"], [])
    assert "멜라토닌" in found["retrieval"].unmatched_mentions
