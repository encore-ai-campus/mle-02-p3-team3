"""RAGAS 측정 설계(표본 고르기, 유형별 보고, 판정 반복, 호출 수, 지표 검증 짝)의 시험입니다. LLM·네트워크는 쓰지 않습니다."""

import asyncio

from eval import pipelines
from eval.check_ragas_metrics import (
    UNSUPPORTED,
    least_overlapping,
    make_pairs,
    pick_per_kind,
    score_pairs,
    tally,
)
from eval.golden import GoldenItem
from eval.ragas_adapter import CallCounter, answer_kind, build_samples, final_statuses
from eval.run_ragas import _ragas_report
from members.verify.agent import DEFAULT_FIXTURE, load_state
from shared.contracts.schemas import Interpretation, PartResult, Verdict


def _item(i, question="q"):
    return GoldenItem(id=f"i{i}", question=question, ground_truth="g", expected_status="BLOCKED", expected_path=[])


def _state(status="BLOCKED", question_type=None):
    state = load_state(DEFAULT_FIXTURE)
    state["verdict"] = Verdict(status=status)
    if question_type:
        state["interpretation"] = Interpretation(included=["x"], question_type=question_type)
    return state


# --- 표본 고르기: 사용자에게 답이 나간 단위만 -----------------------------------------------------------------------


def test_only_answers_shown_to_the_user_are_sampled():
    """보류·거절·재시도로 끝나면 초안이 남아 있어도 재지 않습니다(사용자가 본 답이 아닙니다)."""
    states = [_state("BLOCKED"), _state("HOLD"), _state("REFUSED"), _state("RETRY"), _state("NOT_LISTED")]
    samples = build_samples([_item(i) for i in range(5)], states)
    assert [s["id"] for s in samples] == ["i0", "i4"]
    assert [s["status"] for s in samples] == ["BLOCKED", "NOT_LISTED"]


def test_blank_answer_is_not_sampled():
    state = _state("ANSWERED")
    state["draft"] = state["draft"].model_copy(update={"answer": "   "})
    assert build_samples([_item(0)], [state]) == []


def test_kind_separates_law_basis_and_status_answers():
    assert answer_kind(_state("ANSWERED", "law")) == "law"
    assert answer_kind(_state("BLOCKED", "basis")) == "basis"
    assert answer_kind(_state("BLOCKED", "status")) == "status"
    assert answer_kind(_state("NOT_LISTED")) == "status"  # 해석이 없는 State


def test_split_question_is_sampled_per_part():
    """질문을 나누면 최상위에는 답이 없고, 하위 질문마다 자기 질문·답·근거로 잽니다."""
    base = _state("BLOCKED")
    parts = [
        PartResult(question="A는?", retrieval=base["retrieval"], draft=base["draft"], verdict=Verdict(status="BLOCKED")),
        PartResult(question="B는?", retrieval=base["retrieval"], draft=base["draft"], verdict=Verdict(status="HOLD")),
    ]
    split = {"question": "A와 B는?", "parts": parts, "retrieval": None, "draft": None, "verdict": None}

    samples = build_samples([_item(0, "A와 B는?")], [split])

    assert [(s["id"], s["user_input"]) for s in samples] == [("i0#1", "A는?")]
    assert final_statuses([_item(0)], [split]) == {"BLOCKED": 1, "HOLD": 1}


# --- 실행기: 판정 반복, 유형별 분포, 응답률 ---------------------------------------------------------------------------


def _fake_scorers(values):
    async def faithfulness(sample):
        return values[sample["id"]]

    async def relevancy(sample):
        return 0.5

    return {"faithfulness": faithfulness, "answer_relevancy": relevancy}


def test_report_judges_the_same_answers_repeatedly_and_breaks_down_by_kind():
    runs = [(0, _item(0), _state("BLOCKED", "status")), (0, _item(1), _state("ANSWERED", "law")), (0, _item(2), _state("HOLD"))]
    report = _ragas_report(runs, "judge", max_samples=100, judge_repeats=3, scorers=_fake_scorers({"i0": 1.0, "i1": 0.0}))

    assert report["answered"] == 2 and report["answer_rate"] == 2 / 3
    assert report["statuses"] == {"BLOCKED": 1, "ANSWERED": 1, "HOLD": 1}
    assert report["metrics"]["faithfulness"]["per_repeat_mean"] == [0.5, 0.5, 0.5]  # 판정 3회
    assert report["by_kind"]["status"]["faithfulness"] == {"n": 3, "mean": 1.0, "zeros": 0, "ones": 3}
    assert report["by_kind"]["law"]["faithfulness"]["zeros"] == 3
    assert [len(row["scores"]["faithfulness"]) for row in report["samples"]] == [3, 3]


def test_sample_cap_counts_judge_repeats():
    runs = [(0, _item(i), _state("BLOCKED")) for i in range(3)]
    report = _ragas_report(runs, "judge", max_samples=5, judge_repeats=2, scorers=_fake_scorers({}))
    assert report["metrics"] == {} and "판정 6건" in report["errors"][0]


def test_call_counter_counts_chat_and_embedding_calls():
    class Resource:
        async def create(self, **kwargs):
            return "ok"

    class Chat:
        completions = Resource()

    class Client:
        chat = Chat()
        embeddings = Resource()

    counter = CallCounter()
    client = counter.wrap(Client())

    async def run():
        await client.chat.completions.create(model="m")
        await client.chat.completions.create(model="m")
        await client.embeddings.create(input="x")

    asyncio.run(run())
    assert counter.calls == {"chat": 2, "embeddings": 1}


def test_app_pipeline_runs_the_screen_configuration_with_llm_on(monkeypatch):
    calls = []
    monkeypatch.setattr("integration.app.ask", lambda question, as_of, use_llm: calls.append((question, as_of, use_llm)) or {})
    pipelines.app_pipeline(_item(0, "에보디아민은?"))
    assert calls == [("에보디아민은?", None, True)]


# --- 유형별 지표와 지표 검증(WikiEval식 짝 비교) -----------------------------------------------------------------


def test_each_kind_is_scored_only_with_its_metrics():
    """판정·근거 답은 근거와 비교하는 지표만, law 답은 다섯 지표를 모두 잽니다. 재지 않은 칸은 오류가 아닙니다."""
    from eval.ragas_adapter import METRICS_BY_KIND, score_with_ragas

    async def scorer(sample):
        return 1.0

    names = ("faithfulness", "context_recall", "context_precision", "answer_correctness", "answer_relevancy")
    samples = [{"id": "s", "kind": "status"}, {"id": "l", "kind": "law"}]
    result = score_with_ragas(samples, scorers={name: scorer for name in names})

    assert result["errors"] == []
    for name in names:
        assert result["scores"][name] == [1.0 if name in METRICS_BY_KIND["status"] else None, 1.0]


def _sample(i, question, kind="status"):
    return {"id": f"i{i}", "kind": kind, "question": question, "response": f"답{i}.",
            "shown_answer": f"답{i} [c1].\n  출처: 제1조 (DOC-{i}-2) (url), 시행일 2026-01-01",
            "retrieved_contexts": [f"[DOC-{i}-1] 근거{i}-1", f"[DOC-{i}-2] 근거{i}-2"], "reference": f"기준{i}"}


def test_pairs_change_one_field_per_metric():
    pairs = make_pairs([_sample(0, "A?", "law"), _sample(1, "B?")])
    law = {p["metric"]: p for p in pairs if p["id"] == "i0"}

    assert set(law) == {"faithfulness", "context_recall", "context_precision", "answer_correctness", "answer_relevancy"}
    assert law["faithfulness"]["bad"]["response"] == f"답0. {UNSUPPORTED}"
    assert law["answer_correctness"]["bad"]["response"] == "답1." and law["answer_correctness"]["bad_from"] == "i1"
    assert law["context_recall"]["bad"]["retrieved_contexts"] == ["[DOC-1-1] 근거1-1", "[DOC-1-2] 근거1-2"]  # 겹침 없는 표본
    # 순위 짝은 원래 순서가 아니라, 답이 인용한 청크(DOC-0-2)를 맨 위에 둔 쪽을 좋은 쪽으로 둡니다.
    assert law["context_precision"]["good"]["retrieved_contexts"] == ["[DOC-0-2] 근거0-2", "[DOC-0-1] 근거0-1"]
    assert law["context_precision"]["bad"]["retrieved_contexts"] == ["[DOC-0-1] 근거0-1", "[DOC-0-2] 근거0-2"]
    assert all(p["good"]["reference"] == "기준0" for p in law.values())
    assert {p["metric"] for p in pairs if p["id"] == "i1"} == {"faithfulness", "context_recall"}  # 판정 답은 두 지표만


def test_no_precision_pair_without_a_cited_chunk():
    sample = {**_sample(0, "A?", "law"), "shown_answer": "자료에 인용이 없습니다."}
    assert "context_precision" not in {p["metric"] for p in make_pairs([sample])}


def test_no_borrowed_pair_when_every_question_is_the_same():
    pairs = make_pairs([_sample(0, "A?", "law"), _sample(1, "A?", "law")])
    assert {p["metric"] for p in pairs} == {"faithfulness", "context_precision"}


def test_tally_counts_wins_ties_reversals_and_failures():
    rows = [
        {"metric": "faithfulness", "good_score": 1.0, "bad_score": 0.5},
        {"metric": "faithfulness", "good_score": 1.0, "bad_score": 1.0},
        {"metric": "faithfulness", "good_score": 0.2, "bad_score": 0.8},
        {"metric": "faithfulness", "good_score": None, "bad_score": 0.8},
    ]
    cell = tally(rows)["faithfulness"]
    assert (cell["n"], cell["good_wins"], cell["ties"], cell["bad_wins"], cell["failed"]) == (3, 1, 1, 1, 1)
    assert cell["good_win_rate"] == 1 / 3


def test_score_pairs_judges_good_and_bad_with_the_same_metric():
    async def faithfulness(sample):
        return 0.5 if UNSUPPORTED in sample["response"] else 1.0

    async def recall(sample):
        raise RuntimeError("판정 실패")

    rows = score_pairs(make_pairs([_sample(0, "A?"), _sample(1, "B?")], limit=1),
                       {"faithfulness": faithfulness, "context_recall": recall})

    by_metric = {row["metric"]: row for row in rows}
    assert (by_metric["faithfulness"]["good_score"], by_metric["faithfulness"]["bad_score"]) == (1.0, 0.5)
    assert by_metric["context_recall"]["changed"] == "retrieved_contexts"
    assert by_metric["context_recall"]["good_score"] is None and by_metric["context_recall"]["errors"]


# --- 판정할 본문과 근거: 코드가 붙인 부분은 빼고, 답을 만든 그래프 관계는 넣는다 -----------------------------------


def test_judged_text_drops_claim_marks_quote_source_lines_and_disclaimer():
    from eval.ragas_adapter import judged_response
    from shared.answer import LAW_DISCLAIMER

    law = (
        "지정 기준은 총리령으로 정합니다 [c1].\n"
        '  원문: "④ … 총리령으로 정한다."\n'
        "  출처: 제25조의3 (DOC-1) (https://www.law.go.kr/x), 시행일 2026-10-08\n"
        f"{LAW_DISCLAIMER}"
    )
    assert judged_response(law) == "지정 기준은 총리령으로 정합니다."
    template = "2026-12-15 기준 성분 ING-1은 지정되어 있습니다 [c1]. 성분 ING-1의 지정 근거 규칙은 R입니다 [c2]."
    assert judged_response(template) == "2026-12-15 기준 성분 ING-1은 지정되어 있습니다. 성분 ING-1의 지정 근거 규칙은 R입니다."


def test_sample_keeps_the_shown_answer_and_judges_the_body():
    state = _state("BLOCKED")
    [sample] = build_samples([_item(0)], [state])
    assert sample["shown_answer"] == state["draft"].answer
    assert "[c" not in sample["response"]


def test_contexts_state_the_rule_to_article_relation_the_answer_used():
    """근거 답의 조문 문장은 규칙 → 조문 버전(BASED_ON) 관계로 만든 것이라, 그 관계도 판정 근거에 들어가야 합니다."""
    from datetime import date

    from eval.ragas_adapter import _contexts
    from shared.contracts.schemas import Evidence

    retrieval = _state()["retrieval"]
    version = "LAW-PHARM-제2조-ALL-20261112"
    path = retrieval.paths[0]
    retrieval = retrieval.model_copy(update={
        "nodes": [*retrieval.nodes, Evidence(evidence_id=version, source="law_article", text="약사법 제2조", effective_date=date(2024, 1, 1))],
        "paths": [path.model_copy(update={"node_ids": [*path.node_ids, version]})],
    })

    sentence = _contexts(retrieval)[0]
    assert f"규칙 {path.edge.rule_id}" in sentence and f"약사법 제2조({version})" in sentence
    assert "DOC-MOLEG" not in sentence.split("BASED_ON")[1]  # 경로 위의 조문 청크는 조문 버전으로 적지 않습니다


def test_pick_per_kind_takes_the_first_n_of_each_kind_in_order():
    samples = [_sample(i, f"Q{i}?", kind) for i, kind in enumerate(["status"] * 4 + ["basis"] * 2 + ["law"] * 3)]
    assert [s["id"] for s in pick_per_kind(samples, 2)] == ["i0", "i1", "i4", "i5", "i6", "i7"]
    assert [s["id"] for s in pick_per_kind(samples, 1)] == ["i0", "i4", "i6"]


def test_pairs_borrow_from_the_whole_report_even_when_a_subset_is_chosen():
    """뽑은 표본 밖의 표본에서도 다른 질문의 답·근거를 빌릴 수 있어야 합니다(한 표본만 뽑아도 짝이 만들어집니다)."""
    samples = [_sample(0, "A?", "law"), _sample(1, "B?", "law")]
    pairs = make_pairs(samples, limit=1)
    assert {p["id"] for p in pairs} == {"i0"}
    assert {p["metric"] for p in pairs} >= {"answer_correctness", "context_recall"}


# --- 기대가 거절·보류인 문항은 채점하지 않고 따로 센다 ----------------------------------------------------------------


def _expect(item, status):
    return item.model_copy(update={"expected_status": status})


def test_items_expected_to_refuse_or_hold_are_not_scored_even_if_answered():
    items = [_item(0), _expect(_item(1), "REFUSED"), _expect(_item(2), "HOLD")]
    states = [_state("BLOCKED"), _state("BLOCKED"), _state("NOT_LISTED")]

    assert [s["id"] for s in build_samples(items, states)] == ["i0"]


def test_audit_counts_answerable_units_and_names_the_refusals_that_failed():
    from eval.ragas_adapter import answer_audit

    items = [_item(0), _item(1), _expect(_item(2), "REFUSED"), _expect(_item(3), "REFUSED")]
    states = [_state("BLOCKED"), _state("HOLD"), _state("BLOCKED"), _state("REFUSED")]

    assert answer_audit(items, states) == {"expected_answerable": 2, "should_not_answer": ["i2"]}


def test_report_rate_is_answered_over_expected_answerable_and_lists_refusal_failures():
    runs = [(0, _item(0), _state("BLOCKED")), (0, _item(1), _state("HOLD")), (0, _expect(_item(2), "REFUSED"), _state("BLOCKED"))]
    report = _ragas_report(runs, "judge", max_samples=100, judge_repeats=1, scorers=_fake_scorers({"i0": 1.0}))

    assert report["answered"] == 1 and report["expected_answerable"] == 2 and report["answer_rate"] == 0.5
    assert report["should_not_answer"] == ["i2"]
    assert [row["id"] for row in report["samples"]] == ["i0"]


def test_aggregate_matches_the_per_repeat_means_and_distribution():
    from eval.run_ragas import aggregate

    rows = [
        {"id": "a", "kind": "status", "repeat": 0, "scores": {"faithfulness": [1.0, 0.5], "context_recall": [None, None]}},
        {"id": "b", "kind": "law", "repeat": 0, "scores": {"faithfulness": [0.0, 0.5], "context_recall": [1.0, 1.0]}},
    ]
    metrics, by_kind = aggregate(rows)

    assert metrics["faithfulness"]["per_repeat_mean"] == [0.5, 0.5]
    assert metrics["context_recall"]["per_repeat_mean"] == [1.0, 1.0]
    assert by_kind["status"] == {"faithfulness": {"n": 2, "mean": 0.75, "zeros": 0, "ones": 1}}
    assert by_kind["law"]["context_recall"]["ones"] == 2


def test_resummarize_drops_refusal_items_without_new_calls():
    from eval.summarize_ragas import resummarize

    rows = [
        {"id": "i0", "kind": "status", "repeat": 0, "scores": {"faithfulness": [1.0]}},
        {"id": "i1", "kind": "status", "repeat": 0, "scores": {"faithfulness": [0.0]}},
        {"id": "i2#1", "kind": "basis", "repeat": 0, "scores": {"faithfulness": [1.0]}},
    ]
    report = {"ragas": {"samples": rows, "metrics": {}, "by_kind": {}}}
    items = [_item(0), _expect(_item(1), "REFUSED"), _item(2)]

    result = resummarize(report, items)["ragas"]

    assert [s["id"] for s in result["samples"]] == ["i0", "i2#1"]
    assert result["should_not_answer"] == ["i1"]
    assert result["metrics"]["faithfulness"]["mean"] == 1.0
    assert result["answer_rate"] == 1.0 and result["expected_answerable"] == 2
    assert len(report["ragas"]["samples"]) == 3  # 원래 리포트는 그대로


def test_recall_pair_borrows_contexts_that_do_not_share_the_answer_facts():
    """같은 성분을 묻는 질문의 근거는 정답 사실이 그대로 들어 있어 "나쁜 근거"가 될 수 없습니다. 겹침이 가장 적은 표본에서 빌립니다."""
    base = _sample(0, "A?")
    same = {**_sample(1, "A2?"), "retrieved_contexts": list(base["retrieved_contexts"])}
    half = {**_sample(2, "B?"), "retrieved_contexts": [base["retrieved_contexts"][0], "[DOC-X] 다른 근거"]}
    other = _sample(3, "C?")

    assert least_overlapping(base, [same, half, other]) is other
    assert least_overlapping(base, [same, half]) is half
    assert least_overlapping(base, [same]) is None  # 모두 완전히 겹치면 짝을 만들지 않습니다


def test_no_recall_pair_when_every_other_sample_has_the_same_contexts():
    base = _sample(0, "A?")
    same = {**_sample(1, "A2?"), "retrieved_contexts": list(base["retrieved_contexts"])}
    assert "context_recall" not in {p["metric"] for p in make_pairs([base, same])}


def test_repeat_numbers_come_from_the_call_order_even_when_an_earlier_run_failed():
    """#159: 1회차가 실패한 문항의 2회차가 1회차로 밀려 세어지면 안 됩니다. 회차는 호출 순서로 적히고, 리포트의 표본이 그 회차를 그대로 가집니다."""
    runs = [(1, _item(0), _state("BLOCKED")), (0, _item(1), _state("BLOCKED")), (1, _item(1), _state("BLOCKED"))]
    report = _ragas_report(runs, "judge", max_samples=100, judge_repeats=1, scorers=_fake_scorers({"i0": 0.0, "i1": 1.0}))

    assert sorted((row["id"], row["repeat"]) for row in report["samples"]) == [("i0", 1), ("i1", 0), ("i1", 1)]
    assert report["metrics"]["faithfulness"]["per_repeat_mean"] == [1.0, 0.5]  # 0회차 {i1}, 1회차 {i0, i1}
