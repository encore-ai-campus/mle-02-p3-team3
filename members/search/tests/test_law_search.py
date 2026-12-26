import json
from datetime import date
from functools import partial

import pytest

from integration.supervisor import build_graph, initial_state
from members.reasoning.agent import law_writer_node
from members.search import agent
from members.search.tools import law_search
from members.search.tools.law_search import search_law_chunks
from members.search.tools.resolve_entity import EntityResolver
from members.verify.agent import gate1_node, gate2_node
from members.verify.tools import check_law as check_law_module
from shared.contracts.schemas import Claim, Interpretation


@pytest.fixture
def articles(tmp_path, monkeypatch):
    """가짜 조문 2개짜리 원천 파일과 빈 대조표를 씁니다. 실제 원천 파일과 DB는 읽지 않습니다."""
    rows = [
        {
            "law_key": "T",
            "law": "시험법",
            "article": article,
            "effective_from": "20261008",
            "text": text,
            "url": "https://example.test",
            "observed_at": "2026-12-13",
        }
        for article, text in (
            ("제1조", "제1조(지정 해제) 성분 지정을 해제할 수 있다."),
            ("제2조", "제2조(과태료) 과태료를 부과한다."),
        )
    ]
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    monkeypatch.delenv("NEO4J_URI", raising=False)
    monkeypatch.setattr(agent, "_resolver", lambda: EntityResolver([], [], {}))
    monkeypatch.setattr(agent, "ARTICLES", path)
    return path


def test_overlapping_chunk_is_returned_with_load_id_and_effective_date(articles):
    [chunk] = search_law_chunks("지정 해제 기준이 뭐예요?", articles, k=1)

    assert chunk.evidence_id.startswith("DOC-MOLEG-")
    assert "지정 해제" in chunk.text
    assert chunk.source == "law_article"
    assert chunk.effective_date == date(2026, 10, 8)


def test_no_overlap_returns_nothing(articles):
    assert search_law_chunks("zzz", articles) == []


def test_law_question_gets_chunks(articles):
    state = {
        "question": "지정 해제 기준이 뭐예요?",
        "interpretation": Interpretation(question_type="law"),
    }

    retrieval = agent.search_node(state)["retrieval"]

    assert "지정 해제" in retrieval.chunks[0].text


@pytest.mark.parametrize(
    "interpretation",
    [
        Interpretation(question_type="status"),
        Interpretation(question_type="law", unclear=["어떤 성분"]),
    ],
)
def test_other_questions_get_no_law_chunks(articles, interpretation):
    state = {"question": "지정 해제 기준이 뭐예요?", "interpretation": interpretation}

    assert agent.search_node(state)["retrieval"].chunks == []


def test_searched_chunk_passes_law_gates(articles, monkeypatch):
    """실제 검색 노드와 관문을 잇고, 해석과 Writer(LLM)만 가짜입니다."""
    monkeypatch.setattr(check_law_module, "approved_names", lambda: frozenset())

    def write(state, retrieval, as_of):
        chunk = retrieval.chunks[0]
        return [
            Claim(
                claim_id="c1",
                text="지정이 해제될 수 있습니다.",
                kind="explanation",
                evidence_ids=[chunk.evidence_id],
                quote="성분 지정을 해제할 수 있다.",
            )
        ]

    graph = build_graph(
        {
            "interpret": lambda s: {
                "interpretation": Interpretation(question_type="law"),
                "as_of": date(2026, 12, 20),
            },
            "search": agent.search_node,
            "gate1": gate1_node,
            "reasoning": lambda s: {},
            "gate2": gate2_node,
            "law_writer": partial(law_writer_node, write=write),
        }
    )

    result = graph.invoke(initial_state("지정 해제 기준이 뭐예요?"))

    assert result["verdict"].status == "ANSWERED", result["verdict"]


@pytest.fixture
def numbered(tmp_path):
    """번호 지목 시험용: 두 법령에 같은 조 번호가 있고, 본문에는 조 번호가 없는 호가 있습니다."""
    rows = [
        {
            "law_key": key,
            "law": law,
            "article": "제3조의2",
            "effective_from": "20261008",
            "text": text,
            "url": "https://example.test",
            "observed_at": "2026-12-13",
        }
        for key, law, text in (
            (
                "A",
                "시험법",
                "제3조의2(정의) ① 다음과 같다.\n1. 첫째 원료\n2. 둘째 원료",
            ),
            (
                "B",
                "시험법 시행규칙",
                "제3조의2(기준) ① 다음과 같다.\n1. 셋째 원료\n2. 넷째 원료",
            ),
        )
    ]
    path = tmp_path / "numbered.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "question",
    [
        "시행규칙 제3조의2 제1항 제2호는 무엇인가요?",
        "시행규칙 3조의2 1항 2호는 무엇인가요?",
        "시행규칙 제3조의2의 제1항의 제2호는 무엇인가요?",
        "시행규칙 3조의2에서 1항 2호는 무엇인가요?",
    ],
)
def test_numbered_reference_comes_first(numbered, question):
    first = search_law_chunks(question, numbered)[0]

    assert first.text == "2. 넷째 원료"


def test_unknown_article_number_falls_back_to_overlap(numbered):
    found = search_law_chunks("제99조의 셋째 원료", numbered, k=1)

    assert found[0].text == "1. 셋째 원료"


def test_ingredient_name_misread_as_law_question_gets_no_law_chunks(articles, monkeypatch):
    """해석이 성분 질문을 law로 잘못 보고 이름까지 놓쳐도, 대조표에 있는 이름이면 일반 조문으로 답하지 않습니다."""
    resolver = EntityResolver(
        [{"RAW_IRDNT_NM": "에보디아민"}],
        [],
        {"에보디아민": {"canonical_id": "ING-000001", "review_status": "APPROVED"}},
    )
    monkeypatch.setattr(agent, "_resolver", lambda: resolver)
    state = {
        "question": "에보디아민 지정 해제됐나 궁금한데 먹을 수 있어요?",
        "interpretation": Interpretation(question_type="law"),
    }

    retrieval = agent.search_node(state)["retrieval"]

    assert retrieval.entities == []
    assert retrieval.chunks == []


def test_items_of_a_picked_paragraph_follow_the_top_k(tmp_path):
    text = "제1조(해제) ① 다음 각 호의 경우 지정을 해제할 수 있다.\n1. 고시된 원료\n2. 인정된 원료\n② 과태료를 부과한다."
    row = {
        "law_key": "T", "law": "시험법", "article": "제1조", "effective_from": "20261008",
        "text": text, "url": "https://example.test", "observed_at": "2026-12-13",
    }
    path = tmp_path / "articles.json"
    path.write_text(json.dumps([row], ensure_ascii=False), encoding="utf-8")

    found = search_law_chunks("지정 해제", path, k=1)

    assert [c.text.split()[0] for c in found] == ["제1조(해제)", "1.", "2.", "②"]


@pytest.fixture
def three_paragraphs(tmp_path):
    """질문과 겹치는 말이 첫 항에만 있는 조문과, 질문과 겹치지 않는 다른 조문입니다."""
    rows = [
        {
            "law_key": "T",
            "law": "시험법",
            "article": article,
            "effective_from": "20261008",
            "text": text,
            "url": "https://example.test",
            "observed_at": "2026-12-13",
        }
        for article, text in (
            (
                "제1조",
                "제1조(인정) ① 원료 인정 신청.\n1. 자료\n② 취소하여야 한다.\n③ 처장이 정한다.\n1. 방법",
            ),
            ("제2조", "제2조(과태료) ① 과태료.\n② 납부."),
        )
    ]
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return path


def test_other_paragraphs_of_a_picked_article_come_last(three_paragraphs):
    """덧붙인 항에 딸린 호(③의 1.)와 다른 조문의 항은 넣지 않습니다."""
    found = search_law_chunks("원료 인정 신청", three_paragraphs, k=1)

    assert [c.text.split()[0] for c in found] == ["제1조(인정)", "1.", "②", "③"]


def test_paragraphs_that_do_not_all_fit_are_left_out(three_paragraphs, monkeypatch):
    monkeypatch.setattr(law_search, "LAW_MAX_CHUNKS", 3)

    found = search_law_chunks("원료 인정 신청", three_paragraphs, k=1)

    assert [c.text.split()[0] for c in found] == ["제1조(인정)", "1."]
