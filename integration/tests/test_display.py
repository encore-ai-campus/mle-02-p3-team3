"""화면 표시용 순수 함수 시험: 검색 방식 줄, Supervisor 결정 표, 인용 출처 목록. Streamlit과 LLM을 쓰지 않습니다."""

from datetime import date

from integration.display import cited_sources, decision_rows, search_label
from shared.contracts.schemas import Decision, Draft, Evidence, RetrievalResult

URL = "https://www.law.go.kr/example"


def chunk(**kw) -> Evidence:
    base = {
        "evidence_id": "DOC-MOLEG-aaaaaaaaaaaa-001",
        "source": "law_article",
        "text": "지정을 해제해야 한다.",
        "url": URL,
        "effective_date": date(2026, 9, 30),
        "node_id": "LAW-IMPORT_RULE-제44조의3-ALL-20260930",
    }
    return Evidence(**{**base, **kw})


def retrieval(**kw) -> RetrievalResult:
    return RetrievalResult(**{"entities": [], "match_tier": None, "chunks": [], "paths": [], **kw})


# ---- 검색 방식 줄


def test_search_label_names_each_mode():
    assert search_label(retrieval(search_mode="graph")) == "그래프"
    assert search_label(retrieval(search_mode="vector")) == "벡터"
    assert search_label(retrieval(search_mode="hybrid")) == "결합"


def test_search_label_reads_lexical_law_chunks_when_no_mode_is_recorded():
    # 글자 겹침은 search_mode 계약 값이 없어 기록되지 않습니다. 법령 청크만 있으면 글자 겹침으로 읽습니다.
    assert search_label(retrieval(chunks=[chunk()])) == "글자 겹침 (법령 조문 청크)"


def test_search_label_says_nothing_was_recorded_otherwise():
    assert search_label(retrieval()) == "기록 없음"


def test_search_label_adds_fallback():
    assert search_label(retrieval(search_mode="hybrid", fallback_used=True)) == "결합 · 재검색(fallback) 사용"


def test_search_label_without_retrieval_is_none():
    assert search_label(None) is None


def test_search_label_reads_dicts_too():
    assert search_label({"search_mode": "graph", "fallback_used": False, "chunks": []}) == "그래프"


# ---- Supervisor 결정 표


def test_decision_rows_translate_each_field():
    rows = decision_rows(
        [
            Decision(point="first_search", action="search", search_mode="hybrid", reason="법·제도 질문", source="llm"),
            Decision(point="gate2", action="rewrite", reason="인용 불일치", source="rule"),
        ]
    )
    assert rows == [
        {"지점": "① 첫 검색", "행동": "검색", "방식": "결합", "이유": "법·제도 질문", "결정": "LLM"},
        {"지점": "③ Gate 2 불통과", "행동": "재작성", "방식": "-", "이유": "인용 불일치", "결정": "규칙표"},
    ]


def test_decision_rows_cover_every_point_and_action():
    points = {"first_search": "① 첫 검색", "gate1": "② Gate 1 불통과", "gate2": "③ Gate 2 불통과"}
    actions = {"search": "검색", "fallback": "재검색", "rewrite": "재작성", "hold": "보류"}
    for point, point_text in points.items():
        for action, action_text in actions.items():
            [row] = decision_rows([Decision(point=point, action=action)])
            assert (row["지점"], row["행동"]) == (point_text, action_text)


def test_decision_rows_empty_and_missing_are_empty():
    assert decision_rows([]) == []
    assert decision_rows(None) == []


def test_decision_rows_read_dicts_too():
    rows = decision_rows([{"point": "gate1", "action": "fallback", "search_mode": "vector", "reason": "", "source": "rule"}])
    assert rows[0]["방식"] == "벡터" and rows[0]["이유"] == "-"


# ---- 인용 출처


def draft(evidence_path) -> Draft:
    return Draft(answer="x", claims=[], evidence_path=evidence_path, as_of_used=date(2026, 12, 21))


def test_cited_sources_lists_law_chunks_with_link_and_date():
    sources = cited_sources(draft([chunk()]))
    assert sources == [
        {"label": "제44조의3 (DOC-MOLEG-aaaaaaaaaaaa-001)", "url": URL, "effective_date": "2026-09-30"}
    ]


def test_cited_sources_marks_missing_url_and_date():
    [source] = cited_sources(draft([chunk(url=None, effective_date=None)]))
    assert source["url"] is None and source["effective_date"] is None


def test_cited_sources_skips_non_law_evidence_and_dedupes():
    node = chunk(evidence_id="LAW-X", source="block_ingredient")
    sources = cited_sources(draft([node, chunk(), chunk()]))
    assert [s["label"] for s in sources] == ["제44조의3 (DOC-MOLEG-aaaaaaaaaaaa-001)"]


def test_cited_sources_without_draft_is_empty():
    assert cited_sources(None) == []
