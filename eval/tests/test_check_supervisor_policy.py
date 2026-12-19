"""Supervisor 정책 측정 도구를 가짜 LLM으로 확인합니다(키·네트워크 없음)."""

import json

from eval.check_question_type import load_set
from eval.check_supervisor_policy import (
    SCENARIOS,
    build_state,
    evaluate,
    format_report,
    main,
)
from integration.supervisor_policy import allowed_choices, rule_choice
from shared.contracts.schemas import Interpretation


def parse(system, question):
    return {
        "ingredients": [{"text": "에보디아민", "use": "포함"}],
        "products": [], "time": {"type": "none", "text": ""}, "question_type": "status",
    }


def ask_rule_like(system, summary):
    """상황 요약의 허용 목록 맨 앞 선택지 중 규칙표와 같을 법한 값을 고릅니다."""
    first = summary["allowed"][0]
    return {"action": first["action"], "search_mode": first["search_mode"], "reason": "첫 선택지"}


ROWS = [{"id": "t1", "question": "에보디아민 반입되나요?", "question_type": "status"}]


def test_every_scenario_state_gives_a_nonempty_allowed_list_and_a_rule_inside_it():
    interp = Interpretation(included=["에보디아민"], question_type="status")
    for s in SCENARIOS:
        state = build_state(s, "q", interp)
        point = {"first": "first_search", "gate1_limit": "gate1"}.get(s, s)
        assert rule_choice(point, state) in allowed_choices(point, state)
    assert allowed_choices("gate1", build_state("gate1_limit", "q", interp)) == [("hold", None)]


def test_evaluate_counts_agreement_and_out_of_list():
    def ask(system, summary):
        if summary["point"] == "gate1" and summary["retries"] == 2:  # 한도에서 목록 밖 값을 고집
            return {"action": "fallback", "search_mode": "vector", "reason": "x"}
        return {"action": "hold", "search_mode": "none", "reason": "보류"} if summary["point"] != "first_search" else {
            "action": "search", "search_mode": "graph", "reason": "규칙과 같음"}

    report = evaluate(ROWS, parse, ask, repeat=2)

    assert report["calls"] == len(SCENARIOS) * 2
    assert report["by_scenario"]["first"]["agree"] == 2
    assert report["by_scenario"]["gate1_limit"]["out_of_list"] == 2
    assert report["by_scenario"]["gate1_limit"]["agree"] == 0
    # gate1·gate2에서 hold는 목록 안이지만 규칙표(fallback/rewrite)와 다르다
    assert {r["scenario"] for r in report["differing"]} == {"gate1", "gate2"}
    assert report["fallback_rate"] == 2 / report["calls"]


def test_evaluate_counts_errors_as_fallback():
    def boom(system, summary):
        raise RuntimeError("키 없음")

    report = evaluate(ROWS, parse, boom)

    assert report["agreement"] == 0.0
    assert report["fallback_rate"] == 1.0
    assert all(r["status"] == "error" for r in report["failures"])


def test_report_and_main_write_a_file(tmp_path, capsys):
    out = tmp_path / "r.json"
    s = tmp_path / "set.jsonl"
    s.write_text(json.dumps(ROWS[0], ensure_ascii=False) + "\n", encoding="utf-8")

    assert main(["--set", str(s), "--out", str(out)], parse=parse, ask=ask_rule_like) == 0

    assert json.loads(out.read_text(encoding="utf-8"))["sentences"] == 1
    assert "규칙표와 일치" in capsys.readouterr().out
    assert "규칙표와 일치" in format_report(evaluate(ROWS, parse, ask_rule_like))


def test_the_shipped_set_loads():
    assert len(load_set()) >= 60
