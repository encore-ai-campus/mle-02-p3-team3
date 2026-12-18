"""파이프라인 비교 도구: 요약, 차이 판단, 오류 격리, 출력."""

from eval.compare_pipelines import Outcome, compare, differs, render, run_item
from eval.golden import GoldenItem
from members.verify.agent import DEFAULT_FIXTURE, load_state
from shared.contracts.schemas import Draft, Evidence, ReasonCode, Verdict


def _item(index: int, expected="BLOCKED", path=()) -> GoldenItem:
    return GoldenItem(id=f"g{index}", question="q", ground_truth="a", expected_status=expected, expected_path=list(path))


def _state(status: str, reasons=(), cited=()):
    state = load_state(DEFAULT_FIXTURE)
    state["verdict"] = Verdict(status=status, hold_reasons=[ReasonCode(r) for r in reasons])
    evidence = [Evidence(evidence_id=i, source="law_article", text="t") for i in cited]
    state["draft"] = Draft(answer="a", claims=[], evidence_path=evidence, as_of_used=None)
    return state


def test_run_item_summarises_status_reasons_and_path_accuracy():
    item = _item(1, "HOLD", path=["R", "L"])

    outcome = run_item(lambda i: _state("HOLD", ["R2", "R1"], cited=["R"]), item)

    assert outcome == Outcome("HOLD", ("R1", "R2"), 0.5)


def test_run_item_keeps_going_when_the_pipeline_raises():
    def broken(item):
        raise FileNotFoundError("원천 JSON 없음")

    outcome = run_item(broken, _item(1))

    assert outcome.error and outcome.error.startswith("FileNotFoundError")
    assert outcome.status is None


def test_differs_notices_each_part():
    base = Outcome("BLOCKED", (), 1.0)

    assert not differs(base, Outcome("BLOCKED", (), 1.0))
    assert differs(base, Outcome("HOLD", (), 1.0))
    assert differs(base, Outcome("BLOCKED", ("R4",), 1.0))
    assert differs(base, Outcome("BLOCKED", (), 0.5))
    assert differs(base, Outcome(None, (), None, "ValueError: x"))


def test_render_marks_differences_and_can_show_only_them():
    items = [_item(1, "BLOCKED"), _item(2, "NOT_LISTED")]
    a = lambda item: _state("BLOCKED") if item.id == "g1" else _state("NOT_LISTED")
    b = lambda item: _state("BLOCKED") if item.id == "g1" else _state("HOLD", ["R4"])

    rows = compare(items, a, b)
    full = render(rows, ("A", "B"))
    only = render(rows, ("A", "B"), only_diff=True)

    assert "서로 다른 문항 1개" in full
    assert "정답(판정이 기대값과 같음): A 2/2, B 1/2" in full
    assert "g1" in full and "g2" in full
    assert "g2" in only and "g1 " not in only.split("차이", 1)[1]
    assert "NOT_LISTED" in only and "HOLD(R4)" in only
