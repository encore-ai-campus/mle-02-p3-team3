"""trajectory 실행기 시험: 문항 짝짓기, 문항별 판정, 보고서 모양. 실제 그래프·LLM은 부르지 않고 실행 함수를 주입합니다."""

import json

import pytest

from eval.check_trajectory import (
    TrajectorySetError,
    debug_report,
    evaluate,
    format_report,
    load_profiles,
    main,
    paired_items,
)
from eval.golden import GoldenItem, load_golden
from eval.trajectory import PROFILES
from integration import supervisor
from integration.supervisor_policy import llm_ask
from shared.contracts.schemas import Decision, Verdict

ANSWER = ["input_rail", "interpret", "search", "check_period", "gate1", "reasoning", "gate2", "today_note", "output_rail"]
REFUSE = ["input_rail", "output_rail"]


def item(id, status="NOT_LISTED", **kw):
    return GoldenItem(id=id, question=f"{id} 질문", ground_truth="x", expected_status=status, **kw)


def runner(table):
    """문항 id → (최종 판정 상태, 노드 순서)를 돌려주는 가짜 실행 함수."""

    def run(it):
        status, tokens = table[it.id]
        return {"verdict": Verdict(status=status), "retries": tokens.count("count_retry"), "rewrites": 0, "decisions": []}, tokens, f"t-{it.id}"

    return run


# --- 문항 짝짓기 -------------------------------------------------------------------------------------------------


def test_the_shipped_set_covers_every_golden_item_with_a_known_profile():
    profiles = load_profiles()
    golden = {g.id for g in load_golden()}
    assert set(profiles) == golden and set(profiles.values()) <= set(PROFILES)
    assert len(paired_items(load_golden(), profiles)) == len(golden)


def test_profile_must_fit_the_expected_status():
    with pytest.raises(TrajectorySetError, match="g1.*refuse.*NOT_LISTED"):
        paired_items([item("g1", "NOT_LISTED")], {"g1": "refuse"})


def test_r1_hold_must_not_be_a_not_found_profile():
    # R1(성분 미확인)은 Gate 1이 재검색 없이 곧바로 보류합니다(decide_gate1). force_hold로 닫히는 hold_not_found가 아니라 hold_gate1입니다.
    r1 = item("g1", "HOLD", expected_reasons=["R1"])
    with pytest.raises(TrajectorySetError, match="g1.*hold_not_found.*R1"):
        paired_items([r1], {"g1": "hold_not_found"})
    assert paired_items([r1], {"g1": "hold_gate1"}) == [(r1, "hold_gate1")]


def test_unknown_profile_unknown_id_and_missing_item_are_all_reported():
    with pytest.raises(TrajectorySetError) as error:
        paired_items([item("g1"), item("g2")], {"g1": "nope", "zz": "answer"})
    text = str(error.value)
    assert "nope" in text and "zz" in text and "g2" in text


def test_load_profiles_rejects_a_duplicate_id(tmp_path):
    path = tmp_path / "set.jsonl"
    path.write_text('{"id":"g1","profile":"answer"}\n{"id":"g1","profile":"refuse"}\n', encoding="utf-8")
    with pytest.raises(TrajectorySetError, match="중복"):
        load_profiles(path)


# --- 평가 --------------------------------------------------------------------------------------------------------


def test_evaluate_reports_match_workers_and_status():
    items = [(item("a"), "answer"), (item("b", "REFUSED"), "refuse"), (item("c"), "answer")]
    wrong = ["input_rail", "interpret", "search", "check_period", "gate1", "today_note", "output_rail"]
    run = runner({"a": ("NOT_LISTED", ANSWER), "b": ("REFUSED", REFUSE), "c": ("HOLD", wrong)})
    report = evaluate(items, run)
    rows = {r["id"]: r for r in report["rows"]}
    assert rows["a"]["matched"] and rows["a"]["workers"] == 5 and rows["a"]["status_ok"]
    assert rows["b"]["matched"] and rows["b"]["workers"] == 0
    assert not rows["c"]["matched"] and rows["c"]["expected_node"] == "reasoning" and rows["c"]["actual_node"] == "today_note"
    assert not rows["c"]["status_ok"]
    summary = report["summary"]
    assert summary["match_rate"] == 0.667 and summary["refuse_worker_calls"] == 0
    assert rows["a"]["trace_id"] == "t-a"


def test_a_crash_is_a_failed_row_not_a_crash_of_the_run():
    def run(it):
        raise RuntimeError("boom")

    row = evaluate([(item("a"), "answer")], run)["rows"][0]
    assert not row["matched"] and "RuntimeError" in row["error"] and row["tokens"] == []


# --- 보고서 ------------------------------------------------------------------------------------------------------


def _report():
    run = runner({"a": ("NOT_LISTED", ANSWER), "c": ("HOLD", ["input_rail", "output_rail"])})
    return evaluate([(item("a"), "answer"), (item("c"), "answer")], run)


def test_format_report_lists_only_mismatches_with_the_divergence():
    text = format_report(_report())
    assert "일치율 0.5" in text and "c " in text and "interpret" in text
    assert "a 질문" not in text


def test_debug_report_leaves_blanks_for_cause_and_fix():
    text = debug_report(_report())
    assert "### c" in text and "재현 질문: c 질문" in text and "trace: t-c" in text
    assert "원인:" in text and "수정 후 결과:" in text and "### a" not in text


def test_debug_report_without_mismatch_says_so():
    run = runner({"a": ("NOT_LISTED", ANSWER)})
    assert "어긋난 문항이 없습니다" in debug_report(evaluate([(item("a"), "answer")], run))


# --- 실행 --------------------------------------------------------------------------------------------------------


def test_main_writes_the_json_and_markdown_reports(tmp_path, capsys):
    golden = tmp_path / "golden.jsonl"
    golden.write_text(json.dumps({"id": "a", "question": "q", "ground_truth": "x", "expected_status": "NOT_LISTED"}) + "\n", encoding="utf-8")
    profiles = tmp_path / "set.jsonl"
    profiles.write_text('{"id":"a","profile":"answer"}\n', encoding="utf-8")
    out = tmp_path / "out.json"
    code = main(["--golden", str(golden), "--set", str(profiles), "--out", str(out)], run=runner({"a": ("NOT_LISTED", ANSWER)}))
    assert code == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["summary"]["match_rate"] == 1.0
    assert out.with_suffix(".md").exists()
    assert "일치율 1.0" in capsys.readouterr().out


def test_failed_runs_are_counted_apart_from_rule_violations():
    def run(it):
        raise RuntimeError("boom")

    report = evaluate([(item("a"), "answer")], run)
    assert report["summary"]["errors"] == 1 and report["summary"]["invariant_violations"] == 0
    assert report["summary"]["workers_mean"] is None and report["summary"]["workers_max"] is None
    assert report["summary"]["status_match_rate"] is None
    assert "실행 실패: RuntimeError" in format_report(report) and "실행 실패" in debug_report(report)


def test_cli_reports_verdict_only_mismatch_and_excludes_crash_from_worker_mean(tmp_path, capsys):
    golden = tmp_path / "golden.jsonl"
    profiles = tmp_path / "set.jsonl"
    ids = ("wrong-verdict", "failed")
    golden.write_text("\n".join(json.dumps({
        "id": case, "question": case, "ground_truth": "x", "expected_status": "BLOCKED",
    }) for case in ids) + "\n", encoding="utf-8")
    profiles.write_text("\n".join(json.dumps({"id": case, "profile": "answer"}) for case in ids) + "\n", encoding="utf-8")
    out = tmp_path / "out.json"

    def run(it):
        if it.id == "failed":
            raise RuntimeError("fixture")
        return runner({"wrong-verdict": ("HOLD", ANSWER)})(it)

    assert main(["--golden", str(golden), "--set", str(profiles), "--out", str(out)], run=run) == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    row, failed = saved["rows"]
    assert row["matched"] and not row["status_ok"] and row["diverged_at"] is None
    assert failed["workers"] is None and failed["error"]
    s = saved["summary"]
    assert (s["completed"], s["items"], s["errors"]) == (1, 2, 1)
    assert s["workers_mean"] == s["workers_max"] == 5
    assert s["match_rate"] == 0.5 and s["status_match_rate"] == 0.0
    stdout = capsys.readouterr().out
    assert "완료 1/2문항 · 실행 실패 1문항" in stdout
    for report in (stdout, out.with_suffix(".md").read_text(encoding="utf-8")):
        assert "wrong-verdict" in report and "판정 불일치: 기대 BLOCKED / 실제 HOLD" in report


# --- 질문을 나눈 State(parts) -------------------------------------------------------------------------------------


def _split_run(it):
    from shared.contracts.schemas import Decision, PartResult

    parts = [
        PartResult(question="a1", verdict=Verdict(status="BLOCKED"), retries=1, rewrites=0,
                   decisions=[Decision(point="first_search", action="search", search_mode="graph")]),
        PartResult(question="a2", verdict=Verdict(status="HOLD"), retries=2, rewrites=1),
    ]
    state = {"verdict": None, "retries": 0, "rewrites": 0, "parts": parts,
             "decisions": [Decision(point="split", action="split")]}
    return state, ["input_rail", "interpret", "decide_split", "run_parts", "output_rail"], None


def test_split_state_is_read_from_parts_and_counts_as_a_status_mismatch():
    """나눈 State는 최상위 판정이 없어도 하위 판정으로 읽고, 한 판정을 기대한 문항과는 어긋난 것으로 셉니다."""
    row = evaluate([(item("a", "BLOCKED"), "answer")], _split_run)["rows"][0]
    assert row["actual_status"] == "SPLIT:BLOCKED,HOLD"
    assert not row["status_ok"]
    assert (row["retries"], row["rewrites"]) == (2, 1)  # 하위 질문 중 가장 큰 값으로 상한을 봅니다
    assert row["decisions"] == ["split:split:None:rule", "part1/first_search:search:graph:rule"]


# --- 작업자 호출을 노드 호출 수로 세기 (분해한 질문의 하위 질문 포함) -------------------------------------------------


def _split_nodes():
    from datetime import date

    from shared.contracts.schemas import Interpretation

    two = Interpretation(included=["에보디아민", "실데나필"], question_type="status")
    return {
        "interpret": lambda s: {"interpretation": two, "as_of": date(2026, 1, 15), "verdict": None},
        "search": lambda s: {"retrieval": None},
        "gate1": lambda s: {"verdict": None},
        "reasoning": lambda s: {"draft": None},  # 하위 질문 결과(PartResult)에 담기므로 초안은 비웁니다
        "gate2": lambda s: {"verdict": Verdict(status="NOT_LISTED")},
    }


def _graph_run(split):
    from eval.check_trajectory import counting_nodes, graph_run
    from integration.supervisor import build_graph

    nodes, calls = counting_nodes(_split_nodes())
    graph = build_graph(nodes, supervise=True, split=split, decompose=lambda q: ["에보디아민은?", "실데나필은?"])
    return graph_run(graph, calls, uses_interpret=True)


def test_worker_calls_add_up_the_sub_questions_that_the_trace_does_not_show():
    state, tokens, trace_id, workers = _graph_run(split=True)(item("a", "BLOCKED"))
    assert len(state["parts"]) == 2 and "run_parts" in tokens and trace_id is None
    # 부모: interpret 1. 하위 질문마다 interpret·search·gate1·reasoning·gate2 5회 → 1 + 2×5
    assert workers == 11
    row = evaluate([(item("a", "BLOCKED"), "answer")], _graph_run(split=True))["rows"][0]
    assert row["workers"] == 11 and row["parts"] == 2


def test_counted_workers_equal_the_trace_count_when_nothing_is_split():
    run = _graph_run(split=False)
    state, tokens, _, workers = run(item("a", "NOT_LISTED"))
    from eval.trajectory import normalize, worker_calls

    assert "parts" not in state or not state["parts"]
    assert workers == worker_calls(normalize(tokens)) == 5


def test_a_run_without_counts_falls_back_to_the_trace():
    row = evaluate([(item("a"), "answer")], runner({"a": ("NOT_LISTED", ANSWER)}))["rows"][0]
    assert row["workers"] == 5 and row["parts"] == 0


def test_split_option_turns_on_the_supervisor(tmp_path, monkeypatch):
    import eval.check_trajectory as ct

    seen = {}

    def fake_make_run(kind, supervise, langfuse=False, split=False, llm_supervisor=False):
        seen.update(kind=kind, supervise=supervise, split=split)
        return runner({"a": ("NOT_LISTED", ANSWER)})

    monkeypatch.setattr(ct, "make_run", fake_make_run)
    golden = tmp_path / "golden.jsonl"
    golden.write_text(json.dumps({"id": "a", "question": "q", "ground_truth": "x", "expected_status": "NOT_LISTED"}) + "\n", encoding="utf-8")
    profiles = tmp_path / "set.jsonl"
    profiles.write_text('{"id":"a","profile":"answer"}\n', encoding="utf-8")
    out = tmp_path / "out.json"
    assert ct.main(["--golden", str(golden), "--set", str(profiles), "--out", str(out), "--split"]) == 0
    assert seen == {"kind": "graph", "supervise": True, "split": True}
    meta = json.loads(out.read_text(encoding="utf-8"))["meta"]
    assert meta["split"] is True and meta["supervise"] is True


@pytest.mark.parametrize(
    "flags, expected",
    [([], None), (["--supervise"], None), (["--llm-supervisor"], llm_ask), (["--llm-supervisor", "--split"], llm_ask)],
)
def test_llm_supervisor_option_hands_the_llm_to_the_graph(tmp_path, monkeypatch, flags, expected):
    seen = {}

    def fake_build_graph(nodes, **kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(supervisor, "build_graph", fake_build_graph)
    golden = tmp_path / "golden.jsonl"
    golden.write_text(json.dumps({"id": "a", "question": "q", "ground_truth": "x", "expected_status": "NOT_LISTED"}) + "\n", encoding="utf-8")
    profiles = tmp_path / "set.jsonl"
    profiles.write_text('{"id":"a","profile":"answer"}\n', encoding="utf-8")
    out = tmp_path / "out.json"
    # 그래프를 만들지 않으므로 문항은 실행 실패로 남습니다. 여기서는 build_graph에 넘긴 값만 봅니다.
    assert main(["--golden", str(golden), "--set", str(profiles), "--out", str(out), *flags]) == 0
    assert seen["ask"] is expected and seen["supervise"] is bool(flags)
    assert seen["split"] is ("--split" in flags)
    assert json.loads(out.read_text(encoding="utf-8"))["meta"]["llm_supervisor"] is ("--llm-supervisor" in flags)


def test_decision_sources_are_counted_including_sub_questions():
    def run(_):
        state = {
            "decisions": [
                Decision(point="split", action="split", reason="r", source="llm"),
                Decision(point="first_search", action="search", search_mode="graph", reason="r", source="llm"),
            ],
            "parts": [{"decisions": [Decision(point="first_search", action="search", search_mode="graph", reason="규칙표", source="rule")]}],
        }
        return state, [], None

    report = evaluate([(item("a"), "answer")], run)
    assert report["summary"]["decision_sources"] == {"llm": 2, "rule": 1}
    assert "결정 출처 llm 2건, rule 1건" in format_report(report)


def test_report_line_names_the_sub_questions():
    report = evaluate([(item("a", "BLOCKED"), "answer")], _graph_run(split=True))
    assert "하위 질문 2개(작업자 호출 11회는 하위 질문 포함)" in format_report(report)
