"""화면이 판정과 보류를 그대로 보여 주는지 확인합니다(LLM·Neo4j·원천 데이터 없이)."""

import json
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from integration import supervisor
from shared.contracts.schemas import Claim, Interpretation, Verdict

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "integration" / "app.py")
QUESTION = "에보디아민 제품 직구해도 되나요?"


@pytest.fixture(autouse=True)
def _no_real_supervisor_llm(monkeypatch):
    """화면이 Supervisor LLM을 부르는 시험이 실제 OpenAI를 부르지 않게 합니다. 호출이 실패한 것으로 보고 규칙표가 대신합니다."""
    from integration import app as screen
    from shared.llm import LLMUnavailable

    def unavailable(system, summary):
        raise LLMUnavailable("시험에서는 호출하지 않습니다")

    monkeypatch.setattr(screen, "llm_ask", unavailable)
    from integration import supervisor_policy

    monkeypatch.setattr(supervisor_policy, "llm_ask", unavailable)  # AppTest 스크립트는 이 모듈에서 가져옵니다
    # 질문 분해기(LLM)도 같습니다. 호출이 실패하면 원문 한 개로 진행합니다.
    monkeypatch.setattr("shared.llm.complete_json", lambda *args, **kwargs: unavailable("", {}))


def _run(monkeypatch, search):
    real = supervisor.default_nodes()
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": search})
    app = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in app.button if b.label == "에보디아민 제품 직구해도 되나요?").click().run()
    next(b for b in app.button if b.label == "확인").click().run()
    assert not app.exception
    return app


def test_no_path_is_shown_as_hold(monkeypatch):
    empty = {"entities": ["ING-000200"], "match_tier": 1, "chunks": [], "paths": []}
    app = _run(monkeypatch, lambda state: {"retrieval": empty})

    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"]
    assert any("R2" in c.value for c in app.caption)
    assert not app.success


def test_verdict_and_path_are_shown(monkeypatch):
    fixture = json.loads((ROOT / "shared/data/fixtures/state_after_search.json").read_text(encoding="utf-8"))
    app = _run(monkeypatch, lambda state: {"retrieval": fixture["retrieval"]})

    assert app.code[0].value == " → ".join(fixture["retrieval"]["paths"][0]["node_ids"])
    assert [e.value for e in app.error]  # 지정 중인 성분은 반입차단으로 표시


def test_answered_shows_the_answer_without_a_verdict_colour(monkeypatch):
    fixture = json.loads((ROOT / "shared/data/fixtures/state_after_reasoning.json").read_text(encoding="utf-8"))
    real = supervisor.default_nodes()
    nodes = {
        **real,
        "search": lambda state: {"retrieval": fixture["retrieval"]},
        "gate1": lambda state: {"verdict": None},
        "reasoning": lambda state: {"draft": fixture["draft"]},
        "gate2": lambda state: {"verdict": Verdict(status="ANSWERED")},
    }
    monkeypatch.setattr(supervisor, "default_nodes", lambda: nodes)
    app = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in app.button if b.label == "에보디아민 제품 직구해도 되나요?").click().run()
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert [i.value for i in app.info] == ["법령 근거 안내 (반입 가능 여부 판정 아님)"]
    from integration.display import readable

    assert readable(fixture["draft"]["answer"], {}) in [t.value for t in app.text]  # 번호는 이름·호 표기로 바뀌어 보입니다
    assert not app.error and not app.success


def test_product_evidence_does_not_claim_every_link_was_reviewed(monkeypatch):
    product = {
        "source": "block_product",
        "evidence_id": "MFDS-PRD-1",
        "text": "제품; 검수 승인 성분: 석류피(ING-000005)",
    }
    retrieval = {"entities": [], "match_tier": 1, "nodes": [product], "chunks": [], "paths": []}
    app = _run(monkeypatch, lambda state: {"retrieval": retrieval})

    assert "제품; 승인 성분: 석류피(ING-000005)" in [t.value for t in app.text]


def test_warning_shows_names_instead_of_internal_ids(monkeypatch):
    retrieval = {
        "entities": ["ING-000092"],
        "match_tier": 1,
        "nodes": [{"source": "block_ingredient", "evidence_id": "ING-000092", "text": "라즈베리 케톤; 지정"}],
        "chunks": [],
        "paths": [],
    }
    real = supervisor.default_nodes()
    nodes = {
        **real,
        "search": lambda state: {"retrieval": retrieval},
        "gate1": lambda state: {"verdict": None},
        "reasoning": lambda state: {"draft": {"answer": "답", "claims": []}},
        "gate2": lambda state: {"verdict": Verdict(status="ANSWERED", warnings=["성분 ING-000092은 지정 해제 상태입니다."])},
    }
    monkeypatch.setattr(supervisor, "default_nodes", lambda: nodes)
    app = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in app.button if b.label == "에보디아민 제품 직구해도 되나요?").click().run()
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert [w.value for w in app.warning] == ["성분 라즈베리 케톤은 지정 해제 상태입니다."]


@pytest.mark.parametrize("exc", [FileNotFoundError("secret-path"), RuntimeError("bolt://secret-host")])
def test_failure_shows_only_the_error_type(monkeypatch, exc):
    def search(state):
        raise exc

    app = _run(monkeypatch, search)

    assert type(exc).__name__ in app.error[0].value
    assert "secret" not in app.error[0].value


def test_label_turns_ids_into_names():
    from integration.app import label

    names = {"ING-000200": "에보디아민"}
    assert label("ING-000200", names) == "에보디아민"
    assert label("LAW-PHARM-제2조-ALL-20261112", names) == "약사법 제2조 (2026-11-12 시행)"
    assert label("LAW-NARCOTICS-제5조의2-ALL-20261112", names).startswith("마약류 관리에 관한 법률 제5조의2")
    assert label("44조의3①-2", names) == "시행규칙 44조의3①-2"
    assert label("LAW-UNKNOWN-제1조-ALL-20260101", names) == "LAW-UNKNOWN-제1조-ALL-20260101"


def test_chunks_are_folded_into_their_article(monkeypatch):
    fixture = json.loads((ROOT / "shared/data/fixtures/state_after_search.json").read_text(encoding="utf-8"))
    retrieval = fixture["retrieval"]
    article = next(n for n in retrieval["nodes"] if n["source"] == "law_article")
    chunk = {"source": "law_article", "text": "1호 원문", "url": "https://example.test/law"}
    retrieval["chunks"] = [
        {**chunk, "evidence_id": "DOC-A-001", "node_id": article["evidence_id"]},
        {**chunk, "evidence_id": "DOC-A-002", "node_id": article["evidence_id"]},
        {**chunk, "evidence_id": "DOC-ORPHAN-001", "node_id": None},
    ]

    app = _run(monkeypatch, lambda state: {"retrieval": retrieval})

    labels = [e.label for e in app.expander]
    assert "DOC-A-001" not in labels and "DOC-A-002" not in labels
    assert "DOC-ORPHAN-001" in labels  # 조문 노드가 없는 청크는 버리지 않습니다.
    assert any("원문 조각 2개" in c.value and "DOC-A-002" in c.value for c in app.caption)


@pytest.mark.parametrize(("use_llm", "status"), [(True, "ANSWERED"), (False, "HOLD")])
def test_law_writer_is_connected_only_with_llm(monkeypatch, use_llm, status):
    """법령 질문이 LLM을 켰을 때만 설명까지 이어지는지 봅니다. 해석·검색·Writer는 가짜입니다."""
    from integration import app as screen
    from members.reasoning import agent as reasoning
    from members.reasoning.tools import write_law
    from members.verify.tools import check_law

    chunk = {
        "evidence_id": "DOC-MOLEG-aaaaaaaaaaaa-001",
        "source": "law_article",
        "text": "지정을 해제할 수 있다.",
        "url": "https://example.test/law",
        "effective_date": "2024-01-01",
    }
    claim = Claim(
        claim_id="c1",
        text="지정이 해제될 수 있습니다.",
        kind="explanation",
        evidence_ids=[chunk["evidence_id"]],
        quote="지정을 해제할 수 있다.",
    )
    real = supervisor.default_nodes()
    retrieval = {"entities": [], "match_tier": None, "chunks": [chunk], "paths": []}
    search = {"search": lambda s: {"retrieval": retrieval}}
    monkeypatch.setattr(screen, "default_nodes", lambda: {**real, **search})
    monkeypatch.setattr(check_law, "approved_names", lambda: frozenset())
    monkeypatch.setattr(
        reasoning,
        "interpret_node",
        lambda s: {"interpretation": Interpretation(question_type="law"), "as_of": date(2026, 12, 21)},
    )
    monkeypatch.setattr(
        write_law,
        "llm_law_writer_node",
        lambda s: reasoning.law_writer_node(s, lambda state, found, as_of: [claim]),
    )

    monkeypatch.setattr(
        screen, "llm_ask", lambda system, summary: {"action": "search", "search_mode": "hybrid", "reason": "시험용 선택"}
    )

    result = screen.ask("지정 해제 기준이 뭐예요?", None, use_llm)

    assert result["verdict"].status == status, result["verdict"]
    # Supervisor는 LLM 사용 여부와 상관없이 켜져 있고, LLM을 켰을 때만 LLM이 고릅니다(끄면 규칙표, 외부 호출 없음).
    first = next(d for d in result["decisions"] if d.point == "first_search")
    # 결정 ④(질문 분해)는 LLM을 켠 실행에만 있습니다. 이 가짜 LLM은 ④에서 search를 골라 허용 목록 밖이므로 규칙표(keep)가 대신합니다.
    splits = [(d.action, d.source) for d in result["decisions"] if d.point == "split"]
    assert splits == ([("keep", "rule")] if use_llm else [])
    assert (first.point, first.source) == ("first_search", "llm" if use_llm else "rule")
    if use_llm:
        assert (first.action, first.search_mode, first.reason) == ("search", "hybrid", "시험용 선택")


def test_supervisor_llm_failure_falls_back_to_the_rule_table_on_screen(monkeypatch):
    """LLM 호출이 실패해도 화면 흐름은 규칙표로 이어지고, 결정 기록에 규칙표로 남습니다(자동 대체 fixture 사용)."""
    from integration import app as screen
    from members.reasoning import agent as reasoning

    real = supervisor.default_nodes()
    empty = {"entities": [], "match_tier": 0, "chunks": [], "paths": []}
    monkeypatch.setattr(screen, "default_nodes", lambda: {**real, "search": lambda s: {"retrieval": empty}})
    monkeypatch.setattr(
        reasoning,
        "interpret_node",
        lambda s: {"interpretation": Interpretation(included=["에보디아민"], question_type="status"), "as_of": date(2026, 12, 21)},
    )
    from members.reasoning.tools import write_law

    monkeypatch.setattr(write_law, "llm_law_writer_node", lambda s: {})

    result = screen.ask(QUESTION, None, True)

    assert result["decisions"], "결정이 기록돼야 합니다"
    assert {d.source for d in result["decisions"]} == {"rule"}


def test_r1_hold_shows_name_candidates_without_confirming(monkeypatch):
    from members.search import agent
    from members.search.tools.resolve_entity import EntityResolver

    typo = "에페드란 제품 직구해도 되나요?"
    rows = [{"RAW_IRDNT_NM": "에페드린", "RAW_IRDNT_ENG_NM": "Ephedrine", "RAW_IRDNT_ETC_NM": ""}]
    resolver = EntityResolver(rows, [], {"에페드린": {"canonical_id": "ING-000001", "review_status": "APPROVED"}})
    monkeypatch.setattr(agent, "_resolver", lambda: resolver)
    real = supervisor.default_nodes()
    empty = {"entities": [], "match_tier": 0, "chunks": [], "paths": []}
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": lambda state: {"retrieval": empty}})
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.text_input[0].set_value(typo)
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"]
    assert any("에페드린" in i.value and "다시 질문" in i.value for i in app.info)
    assert any("목록에서 확인되지 않은 성분" in i.value and "반입할 수 있다는 뜻은 아닙니다" in i.value for i in app.info)
    assert not app.error and not app.success


def test_multiple_listed_ingredients_get_one_at_a_time_guidance(monkeypatch):
    from members.reasoning import agent as reasoning_agent
    from members.search import agent
    from members.search.tools.resolve_entity import EntityResolver
    from shared.contracts.schemas import Interpretation

    question = "Evodiamine and Raspberry ketone in this product?"
    rows = [
        {"RAW_IRDNT_NM": "에보디아민", "RAW_IRDNT_ENG_NM": "Evodiamine", "RAW_IRDNT_ETC_NM": ""},
        {"RAW_IRDNT_NM": "라즈베리케톤", "RAW_IRDNT_ENG_NM": "Raspberry ketone", "RAW_IRDNT_ETC_NM": ""},
    ]
    resolver = EntityResolver(
        rows,
        [],
        {
            "에보디아민": {"canonical_id": "ING-000001", "review_status": "APPROVED"},
            "라즈베리케톤": {"canonical_id": "ING-000002", "review_status": "APPROVED"},
        },
    )
    monkeypatch.setattr(agent, "_resolver", lambda: resolver)
    monkeypatch.setattr(
        reasoning_agent,
        "interpret_node",
        lambda state: {
            "interpretation": Interpretation(
                question_type="status", included=["Evodiamine", "Raspberry ketone"]
            )
        },
    )
    real = supervisor.default_nodes()
    empty = {
        "entities": [], "match_tier": None, "chunks": [], "paths": [],
        "unmatched_mentions": [question],
    }
    monkeypatch.setattr(
        supervisor,
        "default_nodes",
        lambda: {**real, "search": lambda state: {"retrieval": empty}},
    )
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.toggle[0].set_value(True).run()
    app.text_input[0].set_value(question)
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert any("한 번에 한 성분씩" in text.value for text in app.text)
    assert not any("성분명을 확인하지 못했습니다" in text.value for text in app.text)
    assert not app.error and not app.success


def test_multiple_ingredient_check_is_off_without_source_files(monkeypatch):
    from members.search import agent

    def missing():
        raise FileNotFoundError("block_ingredient.json")

    monkeypatch.setattr(agent, "_resolver", missing)

    assert agent.has_multiple_ingredient_mentions("에보디아민이랑 석류씨") is False


def _show_script():
    """화면의 show()에 State를 직접 넣어 그리는 스크립트입니다(AppTest.from_function용, 그래프를 돌리지 않습니다)."""
    from datetime import date as _date

    from integration.app import show
    from shared.contracts.schemas import (
        Decision,
        Draft,
        Evidence,
        RetrievalResult,
        Verdict,
    )

    chunk = Evidence(
        evidence_id="DOC-MOLEG-aaaaaaaaaaaa-001",
        source="law_article",
        text="지정을 해제해야 한다.",
        url="https://www.law.go.kr/example",
        effective_date=_date(2026, 9, 30),
        node_id="LAW-IMPORT_RULE-제44조의3-ALL-20260930",
    )
    show(
        {
            "question": "해제 기준이 뭐예요?",
            "as_of": _date(2026, 12, 21),
            "verdict": Verdict(status="ANSWERED"),
            "draft": Draft(answer="답변 문장", claims=[], evidence_path=[chunk], as_of_used=_date(2026, 12, 21)),
            "retrieval": RetrievalResult(
                entities=[], match_tier=None, chunks=[chunk], paths=[], search_mode="hybrid", fallback_used=True
            ),
            "decisions": [
                Decision(point="first_search", action="search", search_mode="hybrid", reason="법·제도 질문", source="llm"),
                Decision(point="gate1", action="fallback", search_mode="vector", reason="근거 부족", source="rule"),
            ],
        }
    )


def _unlisted_script(question, read, status):
    """목록 밖 이름을 물은 결과를 그립니다. 목록에는 요힘빈 하나만 있습니다."""
    from datetime import date as _date

    from integration.app import show
    from members.search import agent
    from members.search.tools.resolve_entity import EntityResolver
    from shared.contracts.schemas import Draft, Interpretation, ReasonCode, Verdict

    row = {"RAW_IRDNT_NM": "요힘빈", "RAW_IRDNT_ENG_NM": "Yohimbine", "APPN_RELS_DVS": "Y", "APPN_DT": "2023-07-03"}
    agent._RESOLVER = EntityResolver([row], [], {"요힘빈": {"canonical_id": "ING-000001", "review_status": "APPROVED"}})
    day = _date(2026, 12, 27)
    held = Verdict(status="HOLD", hold_reasons=[ReasonCode.R1], message="입력하신 성분명을 확인하지 못했습니다.")
    show({
        "question": question, "as_of": day, "interpretation": Interpretation(**read),
        "verdict": held if status == "HOLD" else Verdict(status=status),
        "draft": None if status == "HOLD" else Draft(answer="차단된 제품입니다.", claims=[], evidence_path=[], as_of_used=day),
    })


def _unlisted_app(monkeypatch, question, status="HOLD", **read):
    from members.search import agent

    monkeypatch.setattr(agent, "_RESOLVER", None)  # 스크립트가 바꾼 대조표를 시험 뒤에 되돌립니다
    read = {"question_type": "status", **read}
    app = AppTest.from_function(_unlisted_script, args=(question, read, status), default_timeout=30).run()
    assert not app.exception
    return app


def test_unlisted_name_is_said_to_be_missing_from_the_list(monkeypatch):
    app = _unlisted_app(monkeypatch, "루테인이랑 비타민C 든 젤리 되나요?", included=["루테인", "비타민C"])

    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"] and not app.success
    [text] = [t.value for t in app.text if "찾지 못했습니다" in t.value]
    assert "2026-12-13 기준" in text and "루테인, 비타민C" in text and "반입할 수 있다는 뜻은 아닙니다" in text
    assert any("다른 원료" in i.value for i in app.info)


@pytest.mark.parametrize(
    ("question", "read"),
    [
        ("요힘빈산 되나요?", {"included": ["요힘빈산"]}),  # 목록의 이름이 적혀 있으면 "없다"고 하지 않습니다
        ("차단 성분이 식품첨가물 기준을 인정받으면요?", {"included": ["차단 성분", "식품첨가물"]}),
        ("ㅇㅎㅂ 되나요?", {"included": ["ㅇㅎㅂ"]}),
        ("이거 되나요?", {}),
    ],
)
def test_other_holds_keep_the_usual_message(monkeypatch, question, read):
    app = _unlisted_app(monkeypatch, question, **read)

    assert any(t.value == "입력하신 성분명을 확인하지 못했습니다." for t in app.text)


def test_unlisted_reason_is_noted_under_a_blocked_product(monkeypatch):
    """카페인 때문이라던 제품이 다른 성분으로 막혔으면, 카페인은 찾지 못했다고 함께 적습니다."""
    question = "Sample Focus가 카페인 때문에 막혔다던데요?"
    app = _unlisted_app(monkeypatch, question, "BLOCKED", included=["카페인"], products=["Sample Focus"], question_type="basis")

    assert any("카페인" in c.value and "찾지 못했습니다" in c.value for c in app.caption)


def test_screen_shows_search_method_decisions_and_cited_source_links():
    app = AppTest.from_function(_show_script, default_timeout=30).run()

    assert not app.exception
    assert any(c.value == "검색 방식: 결합 · 재검색(fallback) 사용" for c in app.caption)
    [table] = app.table
    assert table.value.to_dict("records") == [
        {"지점": "① 첫 검색", "행동": "검색", "방식": "결합", "이유": "법·제도 질문", "결정": "LLM"},
        {"지점": "② Gate 1 불통과", "행동": "재검색", "방식": "벡터", "이유": "근거 부족", "결정": "규칙표"},
    ]
    assert [s.value for s in app.subheader] == ["인용 근거", "근거 경로"]
    assert any(
        "[수입식품안전관리 특별법 시행규칙 제44조의3](https://www.law.go.kr/example) · 시행일 2026-09-30" in m.value
        for m in app.markdown
    )


def _show_hold_script():
    from datetime import date as _date

    from integration.app import show
    from shared.contracts.schemas import RetrievalResult, Verdict

    show(
        {
            "question": "x",
            "as_of": _date(2026, 12, 21),
            "verdict": Verdict(status="HOLD", hold_reasons=["R2"], message="근거 없음"),
            "retrieval": RetrievalResult(entities=[], match_tier=None, chunks=[], paths=[]),
        }
    )


def test_screen_says_when_there_are_no_decisions_and_no_cited_sources_for_a_hold():
    app = AppTest.from_function(_show_hold_script, default_timeout=30).run()

    assert not app.exception
    assert any(c.value == "검색 방식: 기록 없음" for c in app.caption)
    assert any(c.value == "결정 기록이 없습니다." for c in app.caption)
    assert not app.table
    assert "인용 근거" not in [s.value for s in app.subheader]


def test_split_questions_are_shown_separately_without_a_combined_verdict(monkeypatch):
    """LLM을 켠 화면에서 Supervisor가 나누면 하위 질문마다 따로 보이고 합친 판정은 없습니다. 분해기·해석·Supervisor는 가짜입니다."""
    from integration import supervisor_policy
    from members.reasoning import agent as reasoning_agent
    from members.reasoning.tools import decompose_question as decompose_module

    parts = ["해제 기준이 뭔가요?", "에보디아민은 지금 차단인가요?"]
    monkeypatch.setattr(decompose_module, "decompose_question", lambda q: parts)
    monkeypatch.setattr(
        reasoning_agent,
        "interpret_node",
        lambda state: {
            "interpretation": Interpretation(question_type="status", included=["에보디아민"]),
            "as_of": date(2026, 12, 22),
            "verdict": None,
        },
    )
    monkeypatch.setattr(
        supervisor_policy,
        "llm_ask",
        lambda system, summary: {
            "action": "split" if summary["point"] == "split" else "search",
            "search_mode": "none" if summary["point"] == "split" else "graph",
            "reason": "시험",
        },
    )
    real = supervisor.default_nodes()
    empty = {"entities": [], "match_tier": 0, "chunks": [], "paths": []}
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": lambda state: {"retrieval": empty}})
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.toggle[0].set_value(True).run()  # LLM 사용
    app.text_input[0].set_value("해제 기준이 뭔지, 그리고 에보디아민은 지금 차단인가요?")
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert [h.value for h in app.header] == [f"1. {parts[0]}", f"2. {parts[1]}"]
    assert any("2개로 나누어" in i.value for i in app.info)
    assert len(app.warning) == 2  # 하위 질문마다 판정 한 개, 합친 판정은 없습니다


def test_screen_has_no_split_toggle_any_more():
    """분해는 화면 토글이 아니라 Supervisor의 결정입니다."""
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not [t for t in app.sidebar.toggle if "질문 분해" in t.label]


def test_unconfirmed_name_offers_a_button_that_searches_that_ingredient(monkeypatch):
    from members.search.tools import suggest_names

    monkeypatch.setattr(suggest_names, "name_in_question", lambda question: ("에보디아민", True, False))
    monkeypatch.setattr(suggest_names, "suggest_for_question", lambda question: [])
    asked = []

    def search(state):
        included = state["interpretation"].included if state.get("interpretation") else []
        asked.append((state["question"], included))
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    app = _run(monkeypatch, search)
    next(b for b in app.button if b.label == "에보디아민 성분으로 확인하기").click().run()

    assert not app.exception
    assert asked[-1] == ("에보디아민 반입되나요?", ["에보디아민"])


def test_blocked_answer_shows_names_and_why(monkeypatch):
    raw = (ROOT / "shared/data/fixtures/state_after_reasoning.json").read_text(encoding="utf-8")
    fixture = json.loads(raw.replace("ING-TEST-001", "ING-000200").replace("샘플성분A, 상태", "샘플성분A; 상태"))
    real = supervisor.default_nodes()
    nodes = {
        **real,
        "search": lambda state: {"retrieval": fixture["retrieval"]},
        "gate1": lambda state: {"verdict": None},
        "reasoning": lambda state: {"draft": fixture["draft"]},
        "gate2": lambda state: {"verdict": Verdict(status="BLOCKED")},
    }
    monkeypatch.setattr(supervisor, "default_nodes", lambda: nodes)
    app = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in app.button if b.label == "에보디아민 제품 직구해도 되나요?").click().run()
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert "왜 안 되나요?" in [e.label for e in app.expander]
    answer = next(t.value for t in app.text if "샘플성분A은(는)" in t.value)
    assert "제44조의3 제1항 제2호" in answer
    assert "ING-" not in answer and "[c" not in answer
    assert "[c1]." in fixture["draft"]["answer"]  # 검증이 쓰는 원본에는 표시가 남습니다


def _released_app(monkeypatch, search, as_of=None):
    from members.search.tools import suggest_names

    monkeypatch.setattr(suggest_names, "name_in_question", lambda question: ("라즈베리 케톤", True, True))
    monkeypatch.setattr(suggest_names, "released_dates", lambda name: ("2023-07-03", "2024-04-15"))
    monkeypatch.setattr(suggest_names, "suggest_for_question", lambda question: [])
    real = supervisor.default_nodes()
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": search})
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.text_input[0].set_value("라즈베리 케톤 들어간 영양제 사도 돼요?")
    if as_of:
        app.date_input[0].set_value(as_of)
    next(b for b in app.button if b.label == "확인").click().run()
    assert not app.exception
    return app


def test_released_ingredient_shows_its_history_but_keeps_the_hold(monkeypatch):
    empty = {"entities": [], "match_tier": None, "chunks": [], "paths": []}
    app = _released_app(monkeypatch, lambda state: {"retrieval": empty})

    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"] and not app.success
    assert any("그 성분만 물으신 것인지 확실하지 않아" in t.value for t in app.text)
    assert not any("성분명을 확인하지 못했습니다" in t.value for t in app.text)
    guidance = next(i.value for i in app.info if "라즈베리 케톤" in i.value)
    assert "2023-07-03" in guidance and "2024-04-15에 해제" in guidance
    assert "라즈베리 케톤 성분에만 해당" in guidance and "다른 원료" in guidance
    assert "해제되기 전 날짜" not in guidance


@pytest.mark.parametrize(("as_of", "warned"), [(date(2024, 4, 15), True), (date(2024, 4, 16), False)])
def test_released_ingredient_button_checks_that_ingredient_on_the_same_date(monkeypatch, as_of, warned):
    asked = []

    def search(state):
        included = state["interpretation"].included if state.get("interpretation") else []
        asked.append((state["question"], included, state["as_of"]))
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    app = _released_app(monkeypatch, search, as_of)
    # 해제일 당일까지는 지정 중이라, 그날까지를 물으면 해제 이력만 보고 넘기지 않게 알립니다.
    assert any("해제되기 전 날짜" in i.value for i in app.info) is warned
    next(b for b in app.button if b.label == "라즈베리 케톤 성분만 확인하기").click().run()

    assert not app.exception
    assert asked[-1] == ("라즈베리 케톤 반입되나요?", ["라즈베리 케톤"], as_of)


@pytest.mark.parametrize(("as_of", "before"), [(date(2023, 7, 2), True), (date(2023, 7, 3), False)])
def test_date_before_designation_is_not_called_before_release(monkeypatch, as_of, before):
    empty = {"entities": [], "match_tier": None, "chunks": [], "paths": []}
    app = _released_app(monkeypatch, lambda state: {"retrieval": empty}, as_of)

    guidance = next(i.value for i in app.info if "라즈베리 케톤" in i.value)
    assert ("지정되기 전 날짜" in guidance) is before
    assert ("해제되기 전 날짜" in guidance) is not before
    # 지정 전 날짜는 눌러도 보류로 끝나므로 버튼을 두지 않습니다.
    assert bool([b for b in app.button if b.label.endswith("성분만 확인하기")]) is not before
    assert app.warning[0].value == "보류 (확정하지 않음)" and not app.success


@pytest.mark.parametrize(
    ("status", "entities", "shown"),
    [
        ("NOT_LISTED", ["ING-1"], True),
        ("NOT_LISTED", ["ING-2"], False),  # 해제 성분이 아님
        ("NOT_LISTED", ["ING-1", "ING-2"], False),
        ("BLOCKED", ["ING-1"], False),
    ],
)
def test_released_not_listed_result_says_it_covers_one_ingredient(monkeypatch, status, entities, shown):
    import integration.app as app_module

    monkeypatch.setattr(app_module, "released_dates", {"석류씨": ("2023-07-03", "2024-04-15")}.get)

    def page(status, entities):
        from integration.app import show

        nodes = [
            {"evidence_id": i, "source": "block_ingredient", "text": f"{name}; X", "url": None}
            for i, name in (("ING-1", "석류씨"), ("ING-2", "요힘빈"))
        ]
        show({
            "question": "석류씨 반입되나요?",
            "verdict": {"status": status, "hold_reasons": [], "warnings": []},
            "draft": {"answer": "답변", "claims": []},
            "retrieval": {"entities": entities, "nodes": nodes, "chunks": [], "paths": []},
        })

    app = AppTest.from_function(page, args=(status, entities), default_timeout=30).run()
    assert not app.exception
    assert any("이 판정은 석류씨 성분 하나에 대한 것입니다" in m.value for m in app.markdown) is shown


def test_date_input_is_tucked_away_and_still_passed_on(monkeypatch):
    asked = []

    def search(state):
        asked.append(state["as_of"])
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    real = supervisor.default_nodes()
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": search})
    app = AppTest.from_file(APP, default_timeout=30).run()

    assert "날짜 직접 지정 (선택)" in [e.label for e in app.expander]
    assert app.date_input[0].value is None  # 비워 두면 질문의 날짜나 오늘을 씁니다

    app.text_input[0].set_value(QUESTION)
    app.date_input[0].set_value(date(2024, 5, 1))
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert asked == [date(2024, 5, 1)]


def test_kept_date_is_shown_and_example_button_clears_it(monkeypatch):
    asked = []

    def search(state):
        asked.append(state["as_of"])
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    real = supervisor.default_nodes()
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": search})
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.text_input[0].set_value(QUESTION)
    app.date_input[0].set_value(date(2025, 6, 1))
    next(b for b in app.button if b.label == "확인").click().run()
    assert "날짜 직접 지정: 2025-06-01" in [e.label for e in app.expander]

    next(b for b in app.button if b.label == "에보디아민 제품 직구해도 되나요?").click().run()  # 첫 예시 버튼
    assert app.date_input[0].value is None
    assert "날짜 직접 지정 (선택)" in [e.label for e in app.expander]
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert asked[0] == date(2025, 6, 1) and asked[-1] != date(2025, 6, 1)


@pytest.mark.parametrize(("products", "buttons"), [(["Virnoux Sperm Health Support"], 1), (["a", "b", "c", "d"], 0)])
def test_partial_product_name_offers_choices_only_when_few(monkeypatch, products, buttons):
    from members.search.tools import suggest_names

    monkeypatch.setattr(suggest_names, "name_in_question", lambda question: (None, False, False))
    monkeypatch.setattr(suggest_names, "suggest_for_question", lambda question: [])
    monkeypatch.setattr(suggest_names, "products_for_question", lambda question: products)
    asked = []

    def search(state):
        read = state.get("interpretation")
        asked.append((state["question"], read.products if read else [], read.included if read else []))
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    app = _run(monkeypatch, search)
    offered = [b for b in app.button if b.label.endswith("제품으로 확인하기")]

    assert len(offered) == buttons
    if not buttons:
        assert any("4개라 고를 수 없습니다" in i.value for i in app.info)
        return
    offered[0].click().run()
    assert not app.exception
    assert asked[-1] == ("Virnoux Sperm Health Support 반입되나요?", ["Virnoux Sperm Health Support"], [])


def test_product_choices_do_not_hide_the_ingredient_typo_hint(monkeypatch):
    from members.search.tools import suggest_names

    monkeypatch.setattr(suggest_names, "name_in_question", lambda question: (None, False, False))
    monkeypatch.setattr(suggest_names, "suggest_for_question", lambda question: ["에보디아민"])
    monkeypatch.setattr(suggest_names, "products_for_question", lambda question: ["Sample Product"])
    empty = {"entities": [], "match_tier": None, "chunks": [], "paths": []}
    app = _run(monkeypatch, lambda state: {"retrieval": empty})

    assert any("에보디아민" in i.value and "혹시 이 중 하나" in i.value for i in app.info)
    assert [b.label for b in app.button if b.label.endswith("제품으로 확인하기")] == ["Sample Product 제품으로 확인하기"]


def _similar_name_app(monkeypatch, question, search=None, use_llm=False):
    """실제 이름 제안 코드를 합성 대조표로 돌립니다. (화면, 검색이 받은 (질문, 해석한 성분, 시작일, 기준일) 목록)을 돌려줍니다."""
    from members.search import agent
    from members.search.tools.resolve_entity import EntityResolver

    rows = [
        {"RAW_IRDNT_NM": name, "RAW_IRDNT_ENG_NM": name_en, "APPN_RELS_DVS": status, "APPN_DT": "2023-07-03"}
        for name, name_en, status in [
            ("테르미날리아 아르주나", "Terminalia arjuna", "Y"),
            ("석류피", "Pomegranate bark", "Y"),
            ("석류씨", "Pomegranate seed", "N"),
            ("골든실 루트(뿌리)", "Goldenseal", "Y"),
        ]
    ]
    id_map = {
        agent.normalize_name(row["RAW_IRDNT_NM"]): {"canonical_id": f"ING-00000{i}", "review_status": "APPROVED"}
        for i, row in enumerate(rows, 1)
    }
    monkeypatch.setattr(agent, "_RESOLVER", EntityResolver(rows, [], id_map))
    asked = []

    def hold(state):
        read = state.get("interpretation")  # LLM 없이 물은 첫 질문에는 없습니다
        included = Interpretation.model_validate(read).included if read else []
        asked.append((state["question"], included, state.get("as_of_start"), state.get("as_of")))
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    real = supervisor.default_nodes()
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": search or hold})
    app = AppTest.from_file(APP, default_timeout=30).run()
    if use_llm:
        app.toggle[0].set_value(True).run()
    app.text_input[0].set_value(question)
    next(b for b in app.button if b.label == "확인").click().run()
    assert not app.exception
    return app, asked


@pytest.mark.parametrize(
    ("button", "name"), [("석류피 성분으로 확인하기", "석류피"), ("석류씨 성분만 확인하기", "석류씨")]
)
def test_listed_name_beside_a_released_one_is_asked_back(monkeypatch, button, name):
    """걸린 이름을 보여 주고, 누른 이름으로 처음부터 다시 검사합니다. 누르기 전에는 보류입니다."""
    app, asked = _similar_name_app(monkeypatch, "석류피추출물이랑 석류씨 든 차예요. 석류씨 통관되나요?")

    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"] and not app.success
    assert any("**석류피**" in i.value and "들어 있나요?" in i.value for i in app.info)
    assert any("들어 있는지 확인할 때까지" in t.value for t in app.text)  # 보류한 이유가 아래에서 묻는 말과 같아야 합니다
    next(b for b in app.button if b.label == button).click().run()
    assert not app.exception
    assert asked[-1][:2] == (f"{name} 반입되나요?", [name])


@pytest.mark.parametrize(
    ("question", "asked_back"),
    [
        ("석류피랑 석류씨 든 차예요. 석류씨 통관되나요?", True),
        ("석류피랑 골든실 루트(뿌리) 든 차예요. 통관되나요?", False),  # 해제 성분을 묻지 않았습니다
    ],
)
def test_clearly_written_name_beside_a_released_one_is_asked_back_too(monkeypatch, question, asked_back):
    """두 이름이 모두 또렷해도 "한 번에 한 성분씩"이라고만 하지 않고, 걸린 이름을 보여 주고 되묻습니다."""
    app, _ = _similar_name_app(monkeypatch, question)

    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"]
    assert any("**석류피**" in i.value and "들어 있나요?" in i.value for i in app.info) is asked_back
    assert any("들어 있는지 확인할 때까지" in t.value for t in app.text) is asked_back
    assert any("한 번에 한 성분씩" in t.value for t in app.text) is not asked_back


def test_released_question_without_another_listed_name_is_not_asked_back(monkeypatch):
    app, _ = _similar_name_app(monkeypatch, "석류씨 들어간 영양제 사도 돼요?")

    assert not any("들어 있나요?" in i.value for i in app.info)
    assert "석류씨 성분만 확인하기" in [b.label for b in app.button]


def _reply(app, text, typed=False):
    if typed:
        app.chat_input[0].set_value(text).run()
    else:
        next(b for b in app.button if b.label == text).click().run()
    assert not app.exception


@pytest.mark.parametrize(("text", "typed"), [("예", False), ("네, 맞아요!", True)])
def test_similar_name_is_searched_after_the_follow_up_is_confirmed(monkeypatch, text, typed):
    app, asked = _similar_name_app(monkeypatch, "2025년 6월에 테르미날리아 직구해도 됐나요?")
    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"]  # 답하기 전에는 판정하지 않습니다
    assert any("테르미날리아 아르주나" in i.value and "Terminalia arjuna" in i.value for i in app.info)
    assert len(asked) == 1
    _reply(app, text, typed)

    assert asked[1:] == [
        ("2025년 6월에 테르미날리아 아르주나 직구해도 됐나요?", ["테르미날리아 아르주나"], date(2025, 6, 1), date(2025, 6, 30))
    ]
    assert not app.chat_input  # 같은 것을 다시 묻지 않습니다
    assert app.text_input[0].value == "2025년 6월에 테르미날리아 직구해도 됐나요?"
    assert any("확인하신 '테르미날리아 아르주나' 성분으로" in c.value for c in app.caption)


@pytest.mark.parametrize(("text", "typed"), [("아니요", False), ("모름", False), ("아뇨.", True), ("잘 모르겠어요", True)])
def test_follow_up_that_is_not_confirmed_stays_on_hold(monkeypatch, text, typed):
    app, asked = _similar_name_app(monkeypatch, "테르미날리아 직구해도 되나요?")
    _reply(app, text, typed)

    assert len(asked) == 1  # 다시 검색하지 않습니다
    assert [w.value for w in app.warning] == ["보류 (확정하지 않음)"]
    assert any("반입할 수 있다는 뜻은 아닙니다" in i.value for i in app.info)


@pytest.mark.parametrize("text", ["네?", "네 그런데 석류피는 되나요?", "석류피 직구해도 되나요?"])
def test_any_other_reply_is_a_new_question(monkeypatch, text):
    app, asked = _similar_name_app(monkeypatch, "테르미날리아 직구해도 되나요?")
    _reply(app, text, typed=True)

    assert asked[-1][:2] == (text, [])
    assert app.text_input[0].value == text


def test_follow_up_answer_can_be_retried_after_a_connection_error(monkeypatch):
    calls = []

    def search(state):
        calls.append(state["question"])
        if len(calls) == 2:
            raise ConnectionError
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    app, _ = _similar_name_app(monkeypatch, "테르미날리아 직구해도 되나요?", search)
    _reply(app, "예")
    assert any("ConnectionError" in e.value for e in app.error)
    _reply(app, "확인")  # 질문 칸에 원래 질문이 남아 있습니다
    _reply(app, "예")

    original, confirmed = "테르미날리아 직구해도 되나요?", "테르미날리아 아르주나 직구해도 되나요?"
    assert calls == [original, confirmed, original, confirmed]


@pytest.mark.parametrize(
    ("question", "asks"),
    [
        ("석류 껍질 직구해도 되나요?", False),  # 석류피와 해제된 석류씨 둘 다 비슷해 글로만 안내합니다
        ("골든실 루투 직구해도 되나요?", True),  # 부위까지 보여 주고 묻습니다
    ],
)
def test_follow_up_skips_released_names_and_shows_the_part(monkeypatch, question, asks):
    app, _ = _similar_name_app(monkeypatch, question)

    assert not [b.label for b in app.button if b.label.endswith("성분으로 확인하기")]
    assert bool(app.chat_input) is asks
    assert any(("골든실 루트(뿌리)" if asks else "혹시 이 중 하나") in i.value for i in app.info)


def test_split_question_does_not_ask_a_follow_up(monkeypatch):
    from integration import app as screen

    asked = []
    monkeypatch.setattr(screen, "follow_up_for_question", lambda *args: asked.append(args))
    state = {"question": QUESTION, "as_of": date(2026, 12, 25), "verdict": Verdict(status="HOLD", hold_reasons=["R1"])}
    screen.show(state, 1)
    assert not asked
    screen.show(state)
    assert len(asked) == 1


def _split_app(monkeypatch, parts, search=None):
    """LLM을 켠 화면에서 질문이 `parts`로 나뉜 결과입니다. 분해기·해석·Supervisor는 가짜입니다."""
    from integration import supervisor_policy
    from members.reasoning import agent as reasoning_agent
    from members.reasoning.tools import decompose_question as decompose_module

    names = ("석류피", "석류씨", "골든실 루트(뿌리)")
    monkeypatch.setattr(decompose_module, "decompose_question", lambda q: parts)
    monkeypatch.setattr(
        reasoning_agent,
        "interpret_node",
        lambda state: {
            "interpretation": Interpretation(question_type="status", included=[n for n in names if n in state["question"]]),
            "as_of": date(2026, 12, 25),
            "verdict": None,
        },
    )
    monkeypatch.setattr(
        supervisor_policy,
        "llm_ask",
        lambda system, summary: {
            "action": "split" if summary["point"] == "split" else "search",
            "search_mode": "none" if summary["point"] == "split" else "graph",
            "reason": "시험",
        },
    )
    app, asked = _similar_name_app(monkeypatch, " ".join(parts), search, use_llm=True)
    assert [h.value for h in app.header] == [f"{n}. {part}" for n, part in enumerate(parts, 1)]
    return app, asked


def test_confirm_button_in_a_split_question_replaces_only_that_part(monkeypatch):
    """나눈 질문에서 확인 버튼을 눌러도 다른 하위 결과가 남고, 남은 결과의 버튼도 이어서 누를 수 있습니다."""
    beside, other = "석류피추출물이랑 석류씨 든 차예요. 석류씨 통관되나요?", "골든실 루트(뿌리) 직구해도 되나요?"
    app, asked = _split_app(monkeypatch, [beside, other])
    searched = len(asked)

    _reply(app, "석류피 성분으로 확인하기")
    assert [h.value for h in app.header] == ["1. 석류피 반입되나요?", f"2. {other}"]
    assert [a[:2] for a in asked[searched:]] == [("석류피 반입되나요?", ["석류피"])]  # 다른 하위 질문은 다시 검사하지 않습니다
    assert any(beside in c.value and "'석류피' 성분" in c.value for c in app.caption)  # 무엇을 바꿨는지 보입니다
    assert app.text_input[0].value == f"{beside} {other}"

    _reply(app, "골든실 루트(뿌리) 성분으로 확인하기")
    assert [h.value for h in app.header] == ["1. 석류피 반입되나요?", "2. 골든실 루트(뿌리) 반입되나요?"]


def test_split_results_stay_when_the_confirmed_search_fails(monkeypatch):
    fail = []

    def search(state):
        if fail:
            raise ConnectionError
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    parts = ["석류씨 든 차 사도 되나요?", "골든실 루트(뿌리) 직구해도 되나요?"]
    app, _ = _split_app(monkeypatch, parts, search)
    fail.append(True)
    _reply(app, "석류씨 성분만 확인하기")
    assert any("ConnectionError" in e.value for e in app.error)
    assert [h.value for h in app.header] == [f"1. {parts[0]}", f"2. {parts[1]}"]

    fail.clear()
    _reply(app, "석류씨 성분만 확인하기")  # 그 자리에서 다시 누를 수 있습니다
    assert [h.value for h in app.header] == ["1. 석류씨 반입되나요?", f"2. {parts[1]}"]


def test_confirmed_part_may_become_the_same_question_as_another_part(monkeypatch):
    app, _ = _split_app(monkeypatch, ["석류씨 든 차 사도 되나요?", "석류씨 반입되나요?"])

    _reply(app, "석류씨 성분만 확인하기")
    assert [h.value for h in app.header] == ["1. 석류씨 반입되나요?", "2. 석류씨 반입되나요?"]


def test_confirm_button_keeps_the_asked_period(monkeypatch):
    from members.search.tools import suggest_names

    monkeypatch.setattr(suggest_names, "name_in_question", lambda question: ("에보디아민", True, False))
    monkeypatch.setattr(suggest_names, "suggest_for_question", lambda question: [])
    asked = []

    def search(state):
        asked.append((state.get("as_of_start"), state.get("as_of")))
        return {"retrieval": {"entities": [], "match_tier": None, "chunks": [], "paths": []}}

    real = supervisor.default_nodes()
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": search})
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.text_input[0].set_value("2025년 6월에 에보디아민 제품 직구해도 됐나요?")
    next(b for b in app.button if b.label == "확인").click().run()
    next(b for b in app.button if b.label == "에보디아민 성분으로 확인하기").click().run()

    assert not app.exception
    assert asked[0] == (date(2025, 6, 1), date(2025, 6, 30))
    assert asked[-1] == asked[0]


def test_articles_cited_only_as_exclusions_are_not_shown_as_basis():
    from integration.app import not_basis_nodes

    path = {"node_ids": ["ING-000200", "44조의3①-2", "LAW-FOOD_SANIT-제2조-ALL-20261008", "LAW-PHARM-제2조-ALL-20261112"]}

    assert not_basis_nodes({"paths": [path]}) == {"LAW-FOOD_SANIT-제2조-ALL-20261008"}
    assert not_basis_nodes({"paths": []}) == set()


@pytest.mark.parametrize("has_keys", [True, False])
def test_every_question_sends_a_trace_when_keys_exist(monkeypatch, has_keys):
    from integration import app as screen

    sent = []

    class Sink:
        def send(self, record):
            sent.append(record.input["question"])

    class Now(screen.Thread):
        def start(self):
            self.run()

    monkeypatch.setattr(screen, "default_sink", lambda: Sink() if has_keys else None)
    monkeypatch.setattr(screen, "Thread", Now)
    empty = {"entities": [], "match_tier": None, "chunks": [], "paths": []}
    real = supervisor.default_nodes()
    monkeypatch.setattr(screen, "default_nodes", lambda: {**real, "search": lambda state: {"retrieval": empty}})

    state = screen.ask(QUESTION, None, False)

    assert state["verdict"].status == "HOLD"
    assert sent == ([QUESTION] if has_keys else [])
