import json
from types import SimpleNamespace as NS

import pytest

from eval.check_routes import evaluate, format_table, load_cases, main
from eval.trajectory import PROFILES


def _run_as_expected(cases, used_override=None):
    """문항표의 기대대로 움직이는 가짜 실행 함수입니다. used_override는 {문항 id: 실제 방식}."""
    by_id = {item.id: (row, item) for row, item in cases}

    def run(item):
        row, _ = by_id[item.id]
        requested = {"status": "graph", "basis": "hybrid", "law": "hybrid", None: None}[row["question_type"]]
        state = {
            "interpretation": NS(question_type=row["question_type"]),
            "decisions": [NS(action="search", search_mode=requested)] if requested else [],
            "retrieval": NS(search_mode=(used_override or {}).get(item.id, row["used"])),
            "verdict": NS(status=item.expected_status, hold_reasons=item.expected_reasons[:1]),
        }
        return state, PROFILES[row["profile"]].paths[0], None

    return run


def test_committed_set_loads_and_covers_every_question_type():
    cases = load_cases()
    assert {row["question_type"] for row, _ in cases} == {"status", "basis", "law", None}
    assert all(item.expected_status in PROFILES[row["profile"]].statuses for row, item in cases)


def test_a_run_that_follows_the_policy_matches_every_row():
    cases = load_cases()
    results = evaluate(cases, _run_as_expected(cases))
    assert f"일치 {len(cases)}/{len(cases)} " in format_table(results)


def test_a_search_that_ran_in_another_mode_is_shown_as_expected_and_actual():
    cases = load_cases()
    [result] = [r for r in evaluate(cases, _run_as_expected(cases, {"mhi-01": "graph"})) if r["id"] == "mhi-01"]
    assert result["mismatched"] == ["used"]
    assert "hybrid → **graph**" in format_table([result])


def test_one_failing_question_does_not_stop_the_table(tmp_path):
    def run(item):
        raise RuntimeError("boom")

    out = tmp_path / "routes.md"
    assert main(["--out", str(out)], run=run) == 0
    assert "실행 실패: RuntimeError" in out.read_text(encoding="utf-8")


def test_a_failed_interpretation_is_an_error_not_a_route_mismatch():
    cases = load_cases()[:1]
    [result] = evaluate(cases, lambda item: ({"interpretation": NS(failed=True)}, [], None))
    assert result["error"] == "실행 실패: InterpretationFailed" and result["mismatched"] == []


def _check_one(item_id, spoil):
    """문항 하나를 기대대로 돌린 뒤 spoil로 State나 노드 순서를 망가뜨려, 어긋난 칸을 돌려줍니다."""
    cases = [case for case in load_cases() if case[1].id == item_id]
    follow = _run_as_expected(cases)

    def run(item):
        state, spans, trace_id = follow(item)
        spans = list(spans)
        spoil(state, spans)
        return state, spans, trace_id

    return evaluate(cases, run)[0]["mismatched"]


@pytest.mark.parametrize(("column", "spoil"), [
    ("question_type", lambda state, spans: setattr(state["interpretation"], "question_type", "law")),
    ("requested", lambda state, spans: setattr(state["decisions"][0], "search_mode", "vector")),
    ("fallback", lambda state, spans: state["decisions"].append(NS(action="fallback", search_mode="hybrid"))),
    ("status", lambda state, spans: setattr(state["verdict"], "status", "BLOCKED")),
    ("reason", lambda state, spans: setattr(state["verdict"], "hold_reasons", ["R1"])),
    ("path", lambda state, spans: spans.insert(3, "force_hold")),
])
def test_each_column_catches_its_own_wrong_value(column, spoil):
    assert _check_one("noe-05", spoil) == [column]


def test_an_errored_row_is_not_counted_as_a_match():
    def run(item):
        raise RuntimeError("boom")

    assert "일치 0/1 " in format_table(evaluate(load_cases()[:1], run))


def test_the_live_run_uses_the_llm_law_writer(tmp_path, monkeypatch):
    from members.reasoning.tools.write_law import llm_law_writer_node

    seen = {}

    def fake_make_run(kind, supervise, **options):
        seen.update(options, kind=kind, supervise=supervise)
        return _run_as_expected(load_cases())

    monkeypatch.setattr("eval.check_routes.make_run", fake_make_run)
    monkeypatch.setenv("NEO4J_URI", "bolt://fake")
    assert main(["--out", str(tmp_path / "r.md")]) == 0
    assert seen == {"kind": "graph", "supervise": True, "law_writer": llm_law_writer_node}


def test_the_live_run_needs_neo4j(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    assert main([]) == 1


@pytest.mark.parametrize(("name", "holdout"), [("q_test_x.jsonl", False), ("q_dev_x.jsonl", True)])
def test_holdout_questions_are_refused(tmp_path, name, holdout):
    questions = tmp_path / name
    question = {"id": "x", "question": "q", "ground_truth": "g", "expected_status": "HOLD", "holdout": holdout}
    questions.write_text(json.dumps(question) + "\n", encoding="utf-8")
    route_set = tmp_path / "set.jsonl"
    row = {"file": str(questions), "id": "x", "kind": "", "question_type": "status", "profile": "hold_gate1", "used": None}
    route_set.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="시험용"):
        load_cases(route_set)
