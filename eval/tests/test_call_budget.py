"""호출 상한 카운터 시험. 가짜 전송만 쓰고 실제 OpenAI는 부르지 않습니다."""

import asyncio
import json

import httpx2
import pytest
from openai import AsyncOpenAI, OpenAI
from openai._base_client import AsyncHttpxClientWrapper, SyncHttpxClientWrapper

from eval import run_ragas
from eval.call_budget import CallBudget, CallLimit, check_consistency, counting
from eval.golden import GoldenItem
from members.verify.agent import DEFAULT_FIXTURE, load_state
from shared.contracts.schemas import Verdict

OK = {"id": "x", "object": "chat.completion", "created": 1, "model": "m", "choices": []}


def _client(handler, base_url="https://api.openai.com/v1") -> OpenAI:
    return OpenAI(
        api_key="x",
        base_url=base_url,
        http_client=SyncHttpxClientWrapper(transport=httpx2.MockTransport(handler)),
    )


def _ask(client) -> None:
    client.chat.completions.create(
        model="m", messages=[{"role": "user", "content": "hi"}]
    )


def _fail_twice_then_ok():
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        return (
            httpx2.Response(500, json={"error": {"message": "x"}})
            if state["n"] < 3
            else httpx2.Response(200, json=OK)
        )

    return handler


def test_retries_count_as_requests_but_not_as_logical_calls():
    budget = CallBudget(limit=10)
    with counting(budget):
        _ask(_client(_fail_twice_then_ok()))
    assert (budget.logical, budget.requests) == (1, 3)


def test_async_client_is_counted_the_same_way():
    budget = CallBudget(limit=10)

    async def run():
        client = AsyncOpenAI(
            api_key="x",
            base_url="https://api.openai.com/v1",
            http_client=AsyncHttpxClientWrapper(
                transport=httpx2.MockTransport(_fail_twice_then_ok())
            ),
        )
        await client.chat.completions.create(
            model="m", messages=[{"role": "user", "content": "hi"}]
        )

    with counting(budget):
        asyncio.run(run())
    assert (budget.logical, budget.requests) == (1, 3)


def test_request_over_the_limit_is_stopped_before_it_is_sent():
    sent = []
    budget = CallBudget(limit=2)

    def handler(request):
        sent.append(request)
        return httpx2.Response(200, json=OK)

    client = _client(handler)
    with counting(budget), pytest.raises(CallLimit):
        for _ in range(3):
            _ask(client)
    assert len(sent) == 2
    assert budget.logical == 2


def test_limit_is_not_an_exception_subclass_so_per_item_handlers_cannot_swallow_it():
    assert not issubclass(CallLimit, Exception)
    budget = CallBudget(limit=0)
    client = _client(lambda request: httpx2.Response(200, json=OK))
    swallowed = []
    with counting(budget), pytest.raises(CallLimit):
        try:
            _ask(client)
        except Exception as error:  # noqa: BLE001 - evaluate와 같은 모양의 처리기가 삼키지 못하는지 확인
            swallowed.append(error)
    assert swallowed == []


def test_other_hosts_are_not_counted_or_limited():
    budget = CallBudget(limit=0)
    with counting(budget):
        _ask(
            _client(
                lambda request: httpx2.Response(200, json=OK),
                base_url="https://example.test/v1",
            )
        )
    assert (budget.logical, budget.requests) == (0, 0)


def test_patch_is_removed_after_the_block_even_when_the_limit_stops_it():
    original = httpx2.Client.send
    original_async = httpx2.AsyncClient.send
    with pytest.raises(CallLimit), counting(CallBudget(limit=0)):
        _ask(_client(lambda request: httpx2.Response(200, json=OK)))
    assert httpx2.Client.send is original
    assert httpx2.AsyncClient.send is original_async


def test_parallel_threads_never_pass_the_limit():
    from concurrent.futures import ThreadPoolExecutor

    sent = []
    budget = CallBudget(limit=5)

    def handler(request):
        sent.append(1)
        return httpx2.Response(200, json=OK)

    client = _client(handler)

    def one(_):
        try:
            _ask(client)
        except CallLimit:
            return "stopped"
        return "ok"

    with counting(budget), ThreadPoolExecutor(8) as pool:
        results = list(pool.map(one, range(20)))
    assert results.count("ok") == 5 and len(sent) == 5


def test_zero_count_with_ragas_calls_is_a_failure():
    assert check_consistency(CallBudget(limit=10), {"chat": 4}) is not None


def test_count_below_ragas_creates_is_a_failure_and_matching_count_passes():
    budget = CallBudget(limit=10)
    budget.logical = 3
    assert check_consistency(budget, {"chat": 4}) is not None
    budget.logical = 4
    assert check_consistency(budget, {"chat": 3, "embeddings": 1}) is None


def test_no_ragas_calls_and_no_requests_is_fine():
    assert check_consistency(CallBudget(limit=10), {}) is None


# --- 실행기(run_ragas.main)에 연결 --------------------------------------------------------------------------------------


def _item(i):
    return GoldenItem(
        id=f"i{i}",
        question="q",
        ground_truth="g",
        expected_status="BLOCKED",
        expected_path=[],
    )


def _answered_state():
    state = load_state(DEFAULT_FIXTURE)
    state["verdict"] = Verdict(status="BLOCKED")
    return state


def _golden(tmp_path, n):
    path = tmp_path / "set.jsonl"
    path.write_text(
        "\n".join(_item(i).model_dump_json() for i in range(n)), encoding="utf-8"
    )
    return path


def _openai_pipeline():
    client = _client(lambda request: httpx2.Response(200, json=OK))

    def pipeline(item):
        _ask(client)
        return _answered_state()

    return pipeline


def test_main_stops_at_the_limit_saves_the_report_and_exits_with_3(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(run_ragas, "resolve_pipeline", lambda name: _openai_pipeline())
    out = tmp_path / "report.json"

    code = run_ragas.main(
        [
            "--golden",
            str(_golden(tmp_path, 3)),
            "--full",
            "--max-calls",
            "2",
            "--out",
            str(out),
        ]
    )

    assert code == 3
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["call_budget"]["stopped"] is True
    assert (report["call_budget"]["limit"], report["call_budget"]["logical"]) == (2, 2)
    assert "상한" in capsys.readouterr().out


def test_main_reports_the_counts_on_a_normal_run(tmp_path, monkeypatch):
    monkeypatch.setattr(run_ragas, "resolve_pipeline", lambda name: _openai_pipeline())
    out = tmp_path / "report.json"

    assert (
        run_ragas.main(
            ["--golden", str(_golden(tmp_path, 2)), "--full", "--out", str(out)]
        )
        == 0
    )

    budget = json.loads(out.read_text(encoding="utf-8"))["call_budget"]
    assert (
        budget["limit"],
        budget["logical"],
        budget["requests"],
        budget["stopped"],
    ) == (1500, 2, 2, False)


def test_main_tells_that_the_question_text_goes_to_openai_before_any_call(
    tmp_path, monkeypatch, capsys
):
    order = []
    monkeypatch.setattr(
        run_ragas,
        "resolve_pipeline",
        lambda name: (
            lambda item: order.append(capsys.readouterr().out) or _answered_state()
        ),
    )

    run_ragas.main(
        [
            "--golden",
            str(_golden(tmp_path, 1)),
            "--full",
            "--pipeline",
            "x:y",
            "--out",
            str(tmp_path / "r.json"),
        ]
    )

    assert order and "OpenAI" in order[0]


def test_main_fails_when_ragas_counted_calls_the_transport_never_saw(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(
        run_ragas, "resolve_pipeline", lambda name: lambda item: _answered_state()
    )
    monkeypatch.setattr(run_ragas, "check_ragas", lambda judge_model: None)
    monkeypatch.setattr(
        run_ragas, "_ragas_report", lambda *args, **kwargs: {"calls": {"chat": 5}}
    )
    monkeypatch.setattr(run_ragas, "format_ragas", lambda ragas: "")

    code = run_ragas.main(
        [
            "--golden",
            str(_golden(tmp_path, 1)),
            "--full",
            "--ragas",
            "--judge-model",
            "m",
            "--out",
            str(tmp_path / "r.json"),
        ]
    )

    assert code == 1
    assert "호출 수가 맞지 않습니다" in capsys.readouterr().out


def test_limit_during_judging_keeps_the_scores_already_collected():
    client = AsyncOpenAI(
        api_key="x",
        base_url="https://api.openai.com/v1",
        http_client=AsyncHttpxClientWrapper(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(200, json=OK)
            )
        ),
    )

    async def faithfulness(sample):
        await client.chat.completions.create(
            model="m", messages=[{"role": "user", "content": "hi"}]
        )
        return 1.0

    runs = [(0, _item(0), _answered_state())]
    budget = CallBudget(limit=2)
    with counting(budget):
        report = run_ragas._ragas_report(
            runs,
            "judge",
            max_samples=100,
            judge_repeats=3,
            scorers={"faithfulness": faithfulness},
        )

    assert report["stopped"] is True
    assert report["samples"][0]["scores"]["faithfulness"] == [1.0, 1.0]


def test_a_forged_retry_header_cannot_get_past_the_request_ceiling():
    sent = []

    def handler(request):
        sent.append(1)
        return httpx2.Response(200, json=OK)

    client = _client(handler)
    budget = CallBudget(limit=2)
    with counting(budget), pytest.raises(CallLimit):
        for _ in range(
            50
        ):  # 호출마다 주는 extra_headers는 SDK가 덮어쓰지 않아 재시도처럼 보이게 할 수 있습니다
            client.chat.completions.create(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                extra_headers={"x-stainless-retry-count": "7"},
            )
    assert len(sent) <= 2 * 3


def test_main_keeps_the_runs_finished_before_the_limit_in_the_report(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(run_ragas, "resolve_pipeline", lambda name: _openai_pipeline())
    out = tmp_path / "report.json"

    run_ragas.main(
        [
            "--golden",
            str(_golden(tmp_path, 3)),
            "--full",
            "--max-calls",
            "2",
            "--out",
            str(out),
        ]
    )

    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["completed_runs"] == [
        {"id": "i0", "repeat": 0, "status": "BLOCKED"},
        {"id": "i1", "repeat": 0, "status": "BLOCKED"},
    ]


def test_main_refuses_the_nemo_rail_engine_because_its_calls_are_not_counted(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RAIL_ENGINE", "nemo")
    monkeypatch.setattr(run_ragas, "resolve_pipeline", lambda name: pytest.fail("측정을 시작하면 안 됩니다"))
    out = tmp_path / "report.json"

    assert run_ragas.main(["--golden", str(_golden(tmp_path, 1)), "--out", str(out)]) == 2
    assert not out.exists()
    assert "RAIL_ENGINE=code" in capsys.readouterr().out

