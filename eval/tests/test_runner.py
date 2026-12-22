"""공통 실행기 테스트: 집계, 오류 격리, 플러그인 읽기, 명령줄."""

import json
from pathlib import Path

import pytest

from eval import run_ragas
from eval.golden import GoldenItem
from eval.metrics import MetricSet, discover_metrics, evaluate
from eval.ragas_adapter import RagasUnavailable, build_samples, score_with_ragas
from eval.run_ragas import main
from members.verify.agent import DEFAULT_FIXTURE, load_state
from shared.contracts.schemas import Verdict

SAMPLE = Path(__file__).parent / "fixtures" / "golden_sample.jsonl"


def _item(index=0) -> GoldenItem:
    return GoldenItem(id=f"i{index}", question="q", ground_truth="a", expected_status="BLOCKED")


def _state():
    return load_state(DEFAULT_FIXTURE)


def test_mean_and_deviation_are_taken_across_repeats():
    calls = iter([1.0, 0.0, 1.0])  # 반복 1·2·3에서 같은 문항의 점수
    metrics = MetricSet({"m": lambda item, state: next(calls)})

    result = evaluate([_item()], lambda item: _state(), metrics, repeats=3)

    row = result["summary"]["m"]
    assert row["per_repeat_mean"] == [1.0, 0.0, 1.0]
    assert row["mean"] == pytest.approx(2 / 3)
    assert row["std"] == pytest.approx(0.57735, abs=1e-4)
    assert row["n"] == 1


def test_none_scores_are_not_applicable_and_not_averaged():
    metrics = MetricSet({"m": lambda item, state: None if item.id == "i0" else 1.0})

    result = evaluate([_item(0), _item(1)], lambda item: _state(), metrics)

    assert result["summary"]["m"]["n"] == 1 and result["summary"]["m"]["mean"] == 1.0
    assert result["items"][0]["scores"]["m"] == [None]


def test_pipeline_error_is_isolated_to_that_item():
    def pipeline(item):
        if item.id == "i0":
            raise RuntimeError("검색 실패")
        return _state()

    result = evaluate([_item(0), _item(1)], pipeline, MetricSet({"m": lambda item, state: 1.0}))

    assert result["errors"] == 1
    assert "파이프라인 오류 RuntimeError" in result["items"][0]["errors"][0]
    assert result["summary"]["m"]["n"] == 1


def test_metric_error_is_isolated_to_that_metric():
    def broken(item, state):
        raise ValueError("깨짐")

    result = evaluate([_item()], lambda item: _state(), MetricSet({"ok": lambda i, s: 1.0, "bad": broken}))

    assert result["summary"]["ok"]["mean"] == 1.0
    assert result["summary"]["bad"]["mean"] is None and result["errors"] == 1


def test_derived_metric_averages_its_components():
    metrics = MetricSet(
        {"a": lambda item, state: 1.0 if item.id == "i0" else None,
         "b": lambda item, state: 0.0 if item.id == "i1" else None},
        {"ab": ["a", "b"]},
    )

    result = evaluate([_item(0), _item(1)], lambda item: _state(), metrics)

    assert result["summary"]["ab"]["mean"] == 0.5


def test_verify_metrics_are_discovered_and_missing_agents_are_skipped():
    found = discover_metrics()

    assert {"status_accuracy", "hold_on_hold", "citation_mismatch"} <= set(found.metrics)
    assert found.derived["hold_accuracy"] == ["hold_on_hold", "answer_on_confirmed"]


def test_cli_writes_report_with_fixture_pipeline(tmp_path, capsys):
    out = tmp_path / "report.json"

    code = main(["--golden", str(SAMPLE), "--pipeline", "fixture", "--out", str(out), "--repeats", "2"])

    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["meta"]["n_items"] == 3 and report["meta"]["repeats"] == 2
    assert report["summary"]["status_accuracy"]["mean"] == pytest.approx(1 / 3)
    assert "배선 확인용" in capsys.readouterr().out


def test_cli_limit_defaults_to_first_items_unless_full(tmp_path):
    out = tmp_path / "r.json"

    main(["--golden", str(SAMPLE), "--limit", "2", "--out", str(out)])
    assert json.loads(out.read_text(encoding="utf-8"))["meta"]["n_items"] == 2

    main(["--golden", str(SAMPLE), "--limit", "2", "--full", "--out", str(out)])
    assert json.loads(out.read_text(encoding="utf-8"))["meta"]["n_items"] == 3


def test_cli_reports_empty_missing_and_bad_inputs(tmp_path, capsys):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{깨짐", encoding="utf-8")

    assert main(["--golden", str(empty)]) == 2 and "비어 있습니다" in capsys.readouterr().out
    assert main(["--golden", str(tmp_path / "none.jsonl")]) == 2 and "파일이 없습니다" in capsys.readouterr().out
    assert main(["--golden", str(bad)]) == 2 and "1줄" in capsys.readouterr().out
    assert main(["--golden", str(SAMPLE), "--pipeline", "없는모듈:f"]) == 2
    assert "파이프라인을 읽지 못했습니다" in capsys.readouterr().out


def test_ragas_needs_a_judge_model(capsys):
    assert main(["--golden", str(SAMPLE), "--ragas"]) == 2
    assert "--judge-model" in capsys.readouterr().out
    with pytest.raises(RagasUnavailable):
        score_with_ragas([], judge_model=None)


def test_failed_judgement_is_recorded_and_the_rest_are_scored():
    async def scorer(sample):
        if sample["id"] == "i0":
            raise RuntimeError("판정 실패")
        return 0.5

    result = score_with_ragas([{"id": "i0"}, {"id": "i1"}], scorers={"faithfulness": scorer})

    assert result["scores"] == {"faithfulness": [None, 0.5]}
    assert len(result["errors"]) == 1


def test_ragas_samples_skip_items_without_a_draft():
    answered, held = _state(), _state()
    answered["verdict"] = Verdict(status="BLOCKED")
    held["verdict"] = Verdict(status="BLOCKED")
    held["draft"] = None

    samples = build_samples([_item(0), _item(1)], [answered, held])

    assert len(samples) == 1
    assert samples[0]["user_input"] == "q" and samples[0]["retrieved_contexts"]
    edge = answered["retrieval"].paths[0].edge
    assert any(edge.ingredient_id in c and edge.rule_id in c for c in samples[0]["retrieved_contexts"])
    assert samples[0]["shown_answer"] == answered["draft"].answer  # 화면 답은 그대로 남기고
    assert "[c" not in samples[0]["response"]  # 판정에는 주장 표시를 뺀 본문을 씁니다


def test_exclude_holdout_drops_test_items_before_running(tmp_path):
    rows = [_item(0), _item(1).model_copy(update={"holdout": True})]
    golden = tmp_path / "set.jsonl"
    golden.write_text("\n".join(row.model_dump_json() for row in rows), encoding="utf-8")
    out = tmp_path / "report.json"

    assert main(["--golden", str(golden), "--exclude-holdout", "--full", "--out", str(out)]) == 0
    assert [item["id"] for item in json.loads(out.read_text(encoding="utf-8"))["items"]] == ["i0"]


def test_ragas_repeats_keep_their_number_when_an_earlier_run_fails(tmp_path, monkeypatch):
    calls = []

    def pipeline(item):
        calls.append(item.id)
        if len(calls) == 1:  # 첫 문항의 1회차만 실패
            raise RuntimeError("실행 실패")
        state = _state()
        state["verdict"] = Verdict(status="BLOCKED")  # 답이 나간 상태만 채점합니다
        return state

    def score(samples, judge_model, scorers=None, counter=None):
        return {"scores": {"faithfulness": [float(len(samples))] * len(samples)}, "errors": []}

    monkeypatch.setattr(run_ragas, "resolve_pipeline", lambda name: pipeline)
    monkeypatch.setattr(run_ragas, "check_ragas", lambda judge_model: None)
    monkeypatch.setattr(run_ragas, "score_with_ragas", score)
    golden = tmp_path / "set.jsonl"
    golden.write_text("\n".join(_item(i).model_dump_json() for i in range(2)), encoding="utf-8")
    out = tmp_path / "report.json"

    args = ["--golden", str(golden), "--repeats", "2", "--ragas", "--judge-model", "m", "--out", str(out)]
    assert main(args) == 0

    # 판정 묶음 크기: 1회차는 성공한 문항 1개, 2회차는 2개
    report = json.loads(out.read_text(encoding="utf-8"))["ragas"]
    assert report["metrics"]["faithfulness"]["per_repeat_mean"] == [1.0, 2.0]
