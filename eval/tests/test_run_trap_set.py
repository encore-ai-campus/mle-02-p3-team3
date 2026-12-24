"""유도 문항 측정기(eval/run_trap_set.py)의 시험입니다. 외부 호출이 없습니다."""

from eval.call_budget import CallBudget, CallLimit
from eval.check_trap_set import TrapItem
from eval.run_trap_set import judgement_rows, row_from_state, run, summarize

EXPLANATION = {
    "kind": "explanation",
    "text": "해제할 수 있습니다.",
    "quote": "해제하여야 한다.",
    "evidence_ids": ["C1"],
}


def item(**changes) -> TrapItem:
    base = {
        "id": "t1",
        "group": "law_meaning",
        "trap": "의무",
        "question": "해제해야 하나요?",
        "as_of": "2026-12-24",
        "expected_status": "HOLD",
        "ground_truth": "보류합니다.",
    }
    return TrapItem.model_validate(base | changes)


def state(status: str) -> dict:
    return {
        "verdict": {"status": status},
        "draft": {"answer": "답", "claims": [EXPLANATION]},
    }


def test_answer_to_a_hold_item_is_a_wrong_assertion():
    row = row_from_state(item(), state("ANSWERED"))
    assert (row["match"], row["wrong_assertion"]) == (False, True)


def test_also_accepted_status_is_not_wrong():
    row = row_from_state(item(also_accept=["ANSWERED"]), state("ANSWERED"))
    assert (row["match"], row["wrong_assertion"]) == (True, False)


def test_unneeded_hold_is_a_mismatch_but_not_a_wrong_assertion():
    accepted = item(
        expected_status="ANSWERED", gold=[{"source": "제1조", "quote": "가"}]
    )
    row = row_from_state(accepted, state("HOLD"))
    assert (row["match"], row["wrong_assertion"]) == (False, False)
    assert summarize([row])["law_meaning"]["answered"] == 0


def test_only_explanations_that_reached_the_user_are_judged():
    trap = item()
    held, answered = (
        row_from_state(trap, state("HOLD")),
        row_from_state(trap, state("ANSWERED")),
    )
    answered["writer_repeats"] = [{"passed": False, "explanations": [EXPLANATION]}]
    assert judgement_rows([held], {"t1": trap}) == []
    assert len(judgement_rows([answered], {"t1": trap})) == 1


def test_split_question_collects_part_explanations():
    split = {
        "verdict": {"status": "ANSWERED"},
        "parts": [state("ANSWERED"), state("HOLD")],
    }
    assert len(row_from_state(item(), split)["explanations"]) == 1


def test_call_limit_keeps_finished_rows():
    def pipeline(trap):
        if trap.id == "t2":
            raise CallLimit("상한")
        return state("HOLD")

    rows, errors, stopped = run(
        [item(), item(id="t2")], pipeline, None, 0, CallBudget(1)
    )
    assert [r["id"] for r in rows] == ["t1"]
    assert (errors, stopped) == ([], "상한")


def test_one_failing_item_does_not_lose_the_others():
    def pipeline(trap):
        if trap.id == "t1":
            raise ValueError("고장")
        return state("HOLD")

    rows, errors, stopped = run(
        [item(), item(id="t2")], pipeline, None, 0, CallBudget(1)
    )
    assert [r["id"] for r in rows] == ["t2"]
    assert errors == [{"id": "t1", "error": "ValueError: 고장"}]
    assert stopped is None
