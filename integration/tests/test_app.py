"""화면이 판정과 보류를 그대로 보여 주는지 확인합니다(LLM·Neo4j·원천 데이터 없이)."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from integration import supervisor
from shared.contracts.schemas import Verdict

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "integration" / "app.py")
QUESTION = "에보디아민 제품 직구해도 되나요?"


def _run(monkeypatch, search):
    real = supervisor.default_nodes()
    monkeypatch.setattr(supervisor, "default_nodes", lambda: {**real, "search": search})
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.button[0].click().run()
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
    app.button[0].click().run()
    next(b for b in app.button if b.label == "확인").click().run()

    assert not app.exception
    assert [i.value for i in app.info] == ["법령 근거 안내 (반입 가능 여부 판정 아님)"]
    assert fixture["draft"]["answer"] in [t.value for t in app.text]
    assert not app.error and not app.success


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
