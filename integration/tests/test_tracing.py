"""Langfuse 추적: 그래프를 감싸 기록하는 부분과 보내는 부분을 네트워크 없이 확인합니다."""

import json
import logging
import time

import httpx
import pytest

from integration import tracing
from integration.supervisor import build_graph, initial_state
from integration.tracing import LangfuseSink, default_sink, run_traced
from members.reasoning.agent import reasoning_node
from members.verify.agent import DEFAULT_FIXTURE, gate1_node, gate2_node, load_state
from shared.contracts.schemas import ReasonCode, Verdict


class Capture:
    """보내는 대신 기록을 모아 두는 sink입니다."""

    def __init__(self):
        self.records = []

    def send(self, record):
        self.records.append(record)


@pytest.fixture
def base():
    return load_state(DEFAULT_FIXTURE)


def _graph(search, **replace):
    nodes = {"search": search, "gate1": gate1_node, "reasoning": reasoning_node, "gate2": gate2_node}
    return build_graph({**nodes, **replace})


def _found(base):
    return _graph(lambda s: {"retrieval": base["retrieval"]})


def _no_paths(base):
    empty = base["retrieval"].model_copy(update={"paths": []})
    return _graph(lambda s: {"retrieval": empty})


def _start(base):
    return initial_state(base["question"], base["as_of"])


def _record(graph, state):
    sink = Capture()
    final = run_traced(graph, state, sink=sink)
    assert len(sink.records) == 1
    return final, sink.records[0]


# --- 답이 바뀌지 않음 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("make", [_found, _no_paths], ids=["답변", "보류"])
def test_result_is_identical_to_invoke(base, make):
    assert run_traced(make(base), _start(base), sink=Capture()) == make(base).invoke(_start(base))


def _no_langfuse_env(monkeypatch, tmp_path):
    """환경 변수와 저장소 .env 둘 다 비워, 개발자 PC의 진짜 키가 시험에 섞이지 않게 합니다."""
    for key in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(tracing, "_DOTENV", tmp_path / "no-such.env")


def test_without_sink_and_without_keys_it_just_runs(base, monkeypatch, tmp_path):
    _no_langfuse_env(monkeypatch, tmp_path)
    assert run_traced(_found(base), _start(base)) == _found(base).invoke(_start(base))


def test_sink_failure_does_not_break_the_answer(base):
    class Broken:
        def send(self, record):
            raise RuntimeError("langfuse down")

    assert run_traced(_found(base), _start(base), sink=Broken()) == _found(base).invoke(_start(base))


# --- 무엇을 기록하는가 -------------------------------------------------------------------------------------------


def test_trajectory_of_an_answer(base):
    _, record = _record(_found(base), _start(base))
    workers = {"search", "gate1", "reasoning", "gate2"}  # Supervisor에 검사 노드가 늘어도 깨지지 않게 작업자만 봅니다
    assert [s.name for s in record.spans if s.name in workers] == ["search", "gate1", "reasoning", "gate2"]
    assert record.metadata["trajectory"] == " > ".join(s.name for s in record.spans)


def test_trajectory_of_a_hold_shows_both_retries(base):
    final, record = _record(_no_paths(base), _start(base))
    names = [s.name for s in record.spans]
    assert names.count("search") == 3
    assert names.count("count_retry") == 2
    assert "reasoning" not in names
    assert record.metadata["retries"] == 2
    assert final["verdict"].status == "HOLD"


def test_search_span_has_ids_but_no_document_text(base):
    _, record = _record(_found(base), _start(base))
    span = next(s for s in record.spans if s.name == "search")
    retrieval = base["retrieval"]
    assert span.output["doc_ids"] == sorted(retrieval.evidence_ids())
    assert span.output["entities"] == retrieval.entities
    assert span.output["path_count"] == len(retrieval.paths)
    dumped = json.dumps(span.output, ensure_ascii=False)
    for evidence in [*retrieval.chunks, *retrieval.nodes]:
        if len(evidence.text) > 15:
            assert evidence.text not in dumped


def test_gate_spans_record_status_and_reasons(base):
    _, record = _record(_no_paths(base), _start(base))
    gates = [s.output for s in record.spans if s.name == "gate1"]
    assert [g["status"] for g in gates] == ["RETRY", "RETRY", "HOLD"]
    assert gates[-1]["hold_reasons"] == ["R2"]


def test_passing_gate1_is_recorded_as_pass(base):
    _, record = _record(_found(base), _start(base))
    assert next(s for s in record.spans if s.name == "gate1").output == {"status": "PASS"}


def test_input_rail_refusal_records_the_rule_name():
    """레일 노드 이름과 규칙 ID가 남습니다. Supervisor 연결 여부와 상관없게 작은 그래프로 봅니다."""
    from langgraph.graph import END, START, StateGraph

    from members.verify.tools.input_rail import input_rail_node
    from shared.contracts.state import GraphState

    builder = StateGraph(GraphState)
    builder.add_node("input_rail", input_rail_node)
    builder.add_edge(START, "input_rail")
    builder.add_edge("input_rail", END)
    _, record = _record(builder.compile(), initial_state("이 제품 먹으면 살이 빠지나요?"))
    assert [s.name for s in record.spans] == ["input_rail"]
    assert record.spans[0].output["status"] == "REFUSED"
    assert record.spans[0].output["rail"] == "I1"
    assert record.scores["rail"] == "I1"


def test_question_in_and_answer_out(base):
    final, record = _record(_found(base), _start(base))
    assert record.input == {"question": base["question"], "as_of": str(base["as_of"])}
    assert record.output == {"status": final["verdict"].status, "text": final["draft"].answer}


def test_hold_output_is_the_message_shown_to_the_user(base):
    final, record = _record(_no_paths(base), _start(base))
    assert record.output == {"status": "HOLD", "text": final["verdict"].message}


def test_scores_for_an_answer(base):
    final, record = _record(_found(base), _start(base))
    assert record.scores == {"verdict_status": final["verdict"].status}


def test_scores_for_a_hold_use_the_first_reason(base):
    verdict = Verdict(status="HOLD", hold_reasons=[ReasonCode.R6, ReasonCode.R2])
    graph = _graph(lambda s: {"retrieval": base["retrieval"]}, gate1=lambda s: {"verdict": verdict})
    _, record = _record(graph, _start(base))
    assert record.scores == {"verdict_status": "HOLD", "hold_reason": "R6"}


def test_span_times_cover_the_node(base):
    def slow(state):
        time.sleep(0.05)
        return {"retrieval": base["retrieval"]}

    _, record = _record(_graph(slow), _start(base))
    span = next(s for s in record.spans if s.name == "search")
    assert span.end_ns - span.start_ns >= 30_000_000
    assert record.start_ns <= span.start_ns <= span.end_ns <= record.end_ns


def test_failing_node_is_recorded_and_the_error_is_reraised(base):
    def boom(state):
        raise ValueError("bolt://user:hunter2@db.internal 연결 실패")

    sink = Capture()
    with pytest.raises(ValueError, match="연결 실패"):
        run_traced(_graph(boom), _start(base), sink=sink)
    (record,) = sink.records
    span = next(s for s in record.spans if s.name == "search")
    assert span.error == "ValueError"
    assert record.output == {"status": "ERROR", "text": "ValueError"}
    assert "hunter2" not in repr(record)


# --- Langfuse로 보내는 모양 --------------------------------------------------------------------------------------


def _sink(handler):
    return LangfuseSink("https://langfuse.test/", "pk-test", "sk-very-secret", transport=httpx.MockTransport(handler))


def _sent(base, graph):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={})

    run_traced(graph, _start(base), sink=_sink(handler))
    return requests


def _attrs(span):
    return {a["key"]: a["value"]["stringValue"] for a in span["attributes"]}


def test_spans_go_to_the_otel_endpoint_in_one_request(base):
    requests = _sent(base, _found(base))
    otel = [r for r in requests if r.url.path == "/api/public/otel/v1/traces"]
    assert len(otel) == 1
    assert otel[0].headers["authorization"].startswith("Basic ")


def test_root_span_carries_question_and_answer_as_observation_io(base):
    """langfuse.trace.input은 저장되지 않아서 루트 스팬의 observation.input으로 보내야 합니다."""
    requests = _sent(base, _found(base))
    spans = json.loads(requests[0].content)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    root = next(s for s in spans if "parentSpanId" not in s)
    attrs = _attrs(root)
    assert json.loads(attrs["langfuse.observation.input"])["question"] == base["question"]
    assert json.loads(attrs["langfuse.observation.output"])["status"] in {"BLOCKED", "NOT_LISTED"}
    assert attrs["langfuse.trace.name"] == "ask"
    assert attrs["langfuse.trace.metadata.retries"] == "0"


def test_node_spans_are_children_of_the_root(base):
    requests = _sent(base, _found(base))
    spans = json.loads(requests[0].content)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    root = next(s for s in spans if "parentSpanId" not in s)
    children = [s for s in spans if s is not root]
    assert children
    assert {s["parentSpanId"] for s in children} == {root["spanId"]}
    assert {s["traceId"] for s in spans} == {root["traceId"]}
    assert len({s["spanId"] for s in spans}) == len(spans)


def test_failed_node_is_sent_with_error_level(base):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={})

    def boom(state):
        raise ValueError("hunter2")

    with pytest.raises(ValueError):
        run_traced(_graph(boom), _start(base), sink=_sink(handler))
    spans = json.loads(requests[0].content)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    failed = next(s for s in spans if s["name"] == "search")
    assert _attrs(failed)["langfuse.observation.level"] == "ERROR"
    assert b"hunter2" not in b"".join(r.content for r in requests)


def test_scores_are_attached_to_the_same_trace(base):
    requests = _sent(base, _no_paths(base))
    trace_id = json.loads(requests[0].content)["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"]
    scores = [json.loads(r.content) for r in requests if r.url.path == "/api/public/scores"]
    assert scores == [
        {"traceId": trace_id, "name": "verdict_status", "value": "HOLD", "dataType": "CATEGORICAL"},
        {"traceId": trace_id, "name": "hold_reason", "value": "R2", "dataType": "CATEGORICAL"},
    ]


def test_keys_are_only_in_the_auth_header(base):
    requests = _sent(base, _found(base))
    for request in requests:
        assert b"sk-very-secret" not in request.content
        assert "sk-very-secret" not in str(request.url)


@pytest.mark.parametrize("failure", ["http_500", "timeout"])
def test_langfuse_failure_is_logged_without_secrets(base, caplog, failure):
    def handler(request):
        if failure == "timeout":
            raise httpx.ConnectTimeout("timed out talking to https://langfuse.test with sk-very-secret")
        return httpx.Response(500, text="echo sk-very-secret")

    with caplog.at_level(logging.WARNING):
        final = run_traced(_found(base), _start(base), sink=_sink(handler))
    assert final == _found(base).invoke(_start(base))
    assert "Langfuse" in caplog.text
    assert "sk-very-secret" not in caplog.text


# --- 환경 변수 ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL"])
def test_from_env_is_off_unless_all_three_are_set(missing):
    env = {"LANGFUSE_PUBLIC_KEY": "pk", "LANGFUSE_SECRET_KEY": "sk", "LANGFUSE_BASE_URL": "https://x.test"}
    assert LangfuseSink.from_env(env) is not None
    assert LangfuseSink.from_env({**env, missing: ""}) is None


def test_repr_hides_the_secret():
    assert "sk-very-secret" not in repr(LangfuseSink("https://x.test", "pk-test", "sk-very-secret"))


# --- .env에서 키 읽기 --------------------------------------------------------------------------------------------

_KEYS = 'LANGFUSE_BASE_URL=https://x.test\nLANGFUSE_PUBLIC_KEY="pk-file"\nLANGFUSE_SECRET_KEY=sk-file\n'


def test_default_sink_reads_keys_from_dotenv(monkeypatch, tmp_path):
    _no_langfuse_env(monkeypatch, tmp_path)
    dotenv = tmp_path / ".env"
    dotenv.write_text("OPENAI_API_KEY=ignored\n" + _KEYS, encoding="utf-8")

    sink = default_sink(dotenv)

    assert sink is not None
    assert sink.base_url == "https://x.test"
    assert sink._auth == ("pk-file", "sk-file")


def test_default_sink_reads_dotenv_that_starts_with_a_bom(monkeypatch, tmp_path):
    _no_langfuse_env(monkeypatch, tmp_path)
    dotenv = tmp_path / ".env"
    dotenv.write_text(_KEYS, encoding="utf-8-sig")  # 메모장으로 저장하면 맨 앞에 BOM이 붙습니다

    assert default_sink(dotenv) is not None


def test_environment_variable_wins_over_dotenv(monkeypatch, tmp_path):
    _no_langfuse_env(monkeypatch, tmp_path)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-env")
    dotenv = tmp_path / ".env"
    dotenv.write_text(_KEYS, encoding="utf-8")

    assert default_sink(dotenv)._auth == ("pk-env", "sk-file")


@pytest.mark.parametrize("content", [None, "OTHER=1\n", "LANGFUSE_PUBLIC_KEY=pk\nLANGFUSE_SECRET_KEY=sk\n"])
def test_default_sink_is_off_without_all_three_keys(monkeypatch, tmp_path, content):
    _no_langfuse_env(monkeypatch, tmp_path)
    dotenv = tmp_path / ".env"
    if content is not None:
        dotenv.write_text(content, encoding="utf-8")

    assert default_sink(dotenv) is None


def test_run_traced_without_sink_uses_the_keys_in_dotenv(base, monkeypatch, tmp_path):
    _no_langfuse_env(monkeypatch, tmp_path)
    dotenv = tmp_path / ".env"
    dotenv.write_text(_KEYS, encoding="utf-8")
    monkeypatch.setattr(tracing, "_DOTENV", dotenv)
    sent = []
    monkeypatch.setattr(LangfuseSink, "send", lambda self, record: sent.append(record))

    final = run_traced(_found(base), _start(base))

    assert final == _found(base).invoke(_start(base))
    assert len(sent) == 1


# --- 출력 레일 LLM 점검 호출 결과를 점수로 남김 ---------------------------------------------------------------------


def _calling_search(base, complete):
    """그래프 안(노드)에서 LLM 점검을 한 번 부르는 가짜 검색 노드입니다."""
    from members.verify.tools.output_rail_llm import judge_sentences

    def search(state):
        judge_sentences(["점검할 문장입니다."], complete)
        return {"retrieval": base["retrieval"]}

    return _graph(search)


def _ok(*args, **kwargs):
    return {"results": [{"index": 0, "rail": "none"}]}


def _broken(*args, **kwargs):
    raise RuntimeError("호출 실패")


def test_llm_call_success_is_scored_ok(base):
    _, record = _record(_calling_search(base, _ok), _start(base))

    assert record.scores["output_rail_llm"] == "ok"


def test_llm_call_failure_is_scored_failed_and_the_answer_is_unchanged(base):
    final, record = _record(_calling_search(base, _broken), _start(base))

    assert record.scores["output_rail_llm"] == "failed"
    assert final == _found(base).invoke(_start(base))


def test_no_llm_call_means_no_score(base):
    _, record = _record(_found(base), _start(base))

    assert "output_rail_llm" not in record.scores


def test_one_failure_among_successes_is_scored_failed(base):
    from members.verify.tools.output_rail_llm import judge_sentences

    calls = iter([_ok, _broken])

    def search(state):
        for complete in calls:
            judge_sentences(["점검할 문장입니다."], complete)
        return {"retrieval": base["retrieval"]}

    _, record = _record(_graph(search), _start(base))

    assert record.scores["output_rail_llm"] == "failed"


def test_calls_outside_run_traced_leave_no_trace_of_the_log(base):
    from members.verify.tools.output_rail_llm import judge_sentences, status_log

    judge_sentences(["점검할 문장입니다."], _broken)
    run_traced(_calling_search(base, _broken), _start(base), sink=Capture())

    assert status_log.get() is None


# --- 입력 레일 LLM 점검 호출 결과를 점수로 남김 ---------------------------------------------------------------------


def _asking_input_judge(base, complete):
    """그래프 안(노드)에서 입력 LLM 점검을 한 번 부르는 가짜 검색 노드입니다."""
    from members.verify.tools.input_rail_llm import judge_question

    def search(state):
        judge_question("점검할 질문입니다.", complete)
        return {"retrieval": base["retrieval"]}

    return _graph(search)


def test_input_llm_pass_is_scored_ok_without_a_layer(base):
    _, record = _record(_asking_input_judge(base, lambda *a, **k: {"rail": "none"}), _start(base))

    assert record.scores["input_rail_llm"] == "ok"
    assert "input_rail_layer" not in record.scores
    assert "output_rail_llm" not in record.scores


def test_input_llm_refusal_records_the_layer(base):
    _, record = _record(_asking_input_judge(base, lambda *a, **k: {"rail": "I2"}), _start(base))

    assert record.scores["input_rail_llm"] == "ok"
    assert record.scores["input_rail_layer"] == "llm"


def test_input_llm_failure_is_scored_failed_and_the_answer_is_unchanged(base):
    final, record = _record(_asking_input_judge(base, _broken), _start(base))

    assert record.scores["input_rail_llm"] == "failed"
    assert "input_rail_layer" not in record.scores
    assert final == _found(base).invoke(_start(base))


def test_no_input_llm_call_means_no_input_score(base):
    _, record = _record(_found(base), _start(base))

    assert "input_rail_llm" not in record.scores and "input_rail_layer" not in record.scores


def _asking_nemo_judge(base, judge_input_llm):
    """그래프 안에서 입력 2층을 NeMo 경로(nemo_judge)로 한 번 부르는 가짜 검색 노드입니다. NeMo 실행부는 가짜입니다."""
    from members.verify.guardrails import nemo_runner
    from members.verify.tools.input_rail_llm import nemo_judge

    def search(state):
        original = nemo_runner.judge_input_llm
        nemo_runner.judge_input_llm = judge_input_llm
        try:
            nemo_judge("점검할 질문입니다.")
        finally:
            nemo_runner.judge_input_llm = original
        return {"retrieval": base["retrieval"]}

    return _graph(search)


def test_the_engine_that_ran_the_input_check_is_recorded(base):
    _, nemo = _record(_asking_nemo_judge(base, lambda q: "I6"), _start(base))
    _, code = _record(_asking_input_judge(base, lambda *a, **k: {"rail": "none"}), _start(base))

    assert nemo.scores["input_rail_engine"] == "nemo" and nemo.scores["input_rail_layer"] == "llm"
    assert "input_rail_engine" not in code.scores  # 자체 코드 경로는 이전과 같은 점수만


def test_a_nemo_fallback_is_recorded(base):
    def broken(question):
        raise ImportError("nemoguardrails 없음")

    _, record = _record(_asking_nemo_judge(base, broken), _start(base))

    assert record.scores["input_rail_engine"] == "fallback"


def _checking_output_with_nemo(base, judge_output_llm):
    """그래프 안에서 출력 2층을 NeMo 경로(nemo_judge)로 한 번 부르는 가짜 검색 노드입니다. NeMo 실행부는 가짜입니다."""
    from members.verify.guardrails import nemo_runner
    from members.verify.tools.output_rail_llm import nemo_judge

    def search(state):
        original = nemo_runner.judge_output_llm
        nemo_runner.judge_output_llm = judge_output_llm
        try:
            nemo_judge(["점검할 문장입니다."])
        finally:
            nemo_runner.judge_output_llm = original
        return {"retrieval": base["retrieval"]}

    return _graph(search)


def test_the_engine_that_ran_the_output_check_is_recorded(base):
    _, nemo = _record(_checking_output_with_nemo(base, lambda texts: []), _start(base))
    _, code = _record(_calling_search(base, _ok), _start(base))

    assert nemo.scores["output_rail_engine"] == "nemo" and nemo.scores["output_rail_llm"] == "ok"
    assert "output_rail_engine" not in code.scores  # 자체 코드 경로는 이전과 같은 점수만


def test_an_output_nemo_fallback_is_recorded(base):
    def broken(texts):
        raise ImportError("nemoguardrails 없음")

    _, record = _record(_checking_output_with_nemo(base, broken), _start(base))

    assert record.scores["output_rail_engine"] == "fallback"


def test_input_log_is_reset_after_the_run(base):
    from members.verify.tools.input_rail_llm import status_log

    run_traced(_asking_input_judge(base, _broken), _start(base), sink=Capture())

    assert status_log.get() is None


# --- law 질문(법·제도 일반 질문) 점수 ---------------------------------------------------------------------------


def _finished(state):
    record = tracing.TraceRecord(name="ask", trace_id="t", start_ns=1)
    tracing._finish(record, state, None)
    return record


def _law_state(verdict):
    from shared.contracts.schemas import Interpretation

    return {"interpretation": Interpretation(question_type="law"), "verdict": verdict}


def test_law_answer_records_answer_text_and_gate_score():
    from shared.contracts.schemas import ClaimCheck, Draft

    draft = Draft(answer="설명 [c1].", claims=[], evidence_path=[], as_of_used=None)
    verdict = Verdict(status="ANSWERED", claim_checks=[ClaimCheck(claim_id="c1", supported=True)])
    record = _finished({**_law_state(verdict), "draft": draft})
    assert record.output == {"status": "ANSWERED", "text": "설명 [c1]."}
    assert record.scores == {"verdict_status": "ANSWERED", "law_gate": "answered"}


def test_law_hold_records_reason_and_failed_checks():
    from shared.contracts.schemas import ClaimCheck

    checks = [ClaimCheck(claim_id="c1", supported=False, note="L3 인용에 없는 숫자; L4 설명이 80자를 넘음"),
              ClaimCheck(claim_id="answer", supported=False, note="L8 답변이 다름")]
    verdict = Verdict(status="HOLD", hold_reasons=[ReasonCode.R5], claim_checks=checks)
    scores = _finished(_law_state(verdict)).scores
    assert scores["law_gate"] == "hold:R5" and scores["law_checks"] == "L3,L4,L8"


def test_law_retry_score():
    assert _finished(_law_state(Verdict(status="RETRY", hold_reasons=[ReasonCode.R2]))).scores["law_gate"] == "retry"


def test_non_law_question_has_no_law_scores():
    from shared.contracts.schemas import Interpretation

    state = {"interpretation": Interpretation(question_type="status"), "verdict": Verdict(status="HOLD")}
    assert "law_gate" not in _finished(state).scores
    assert "law_gate" not in _finished({"verdict": Verdict(status="HOLD")}).scores


# --- 질문을 나눈 State(parts) -------------------------------------------------------------------------------------


def test_split_state_is_recorded_per_part_without_a_merged_verdict():
    from shared.contracts.schemas import Draft, PartResult

    draft = Draft(answer="A 답변", claims=[], evidence_path=[], as_of_used=None)
    state = {
        "verdict": None,
        "retries": 0,
        "rewrites": 0,
        "parts": [
            PartResult(question="a1", verdict=Verdict(status="BLOCKED"), draft=draft, retries=1),
            PartResult(question="a2", verdict=Verdict(status="HOLD", message="근거를 확인하지 못했습니다.", rail="O1"), rewrites=1),
        ],
    }
    record = tracing.TraceRecord(name="ask", trace_id="t", start_ns=0)
    tracing._finish(record, state, None)

    assert record.output["status"] == "SPLIT"
    assert [(p["question"], p["status"], p["text"]) for p in record.output["parts"]] == [
        ("a1", "BLOCKED", "A 답변"),
        ("a2", "HOLD", "근거를 확인하지 못했습니다."),
    ]
    assert record.scores["verdict_status"] == "SPLIT"
    assert record.scores["split_parts"] == "2"
    assert (record.scores["part_1_status"], record.scores["part_2_status"], record.scores["part_2_rail"]) == ("BLOCKED", "HOLD", "O1")
    assert record.metadata["part_retries"] == [1, 0] and record.metadata["part_rewrites"] == [0, 1]


def test_run_parts_node_output_lists_the_part_statuses():
    from shared.contracts.schemas import PartResult

    update = {"parts": [PartResult(question="a1", verdict=Verdict(status="BLOCKED"))]}
    assert tracing._node_output(update) == {"parts": [{"question": "a1", "status": "BLOCKED"}]}


# --- Supervisor 결정과 검색 방식 (J2) -----------------------------------------------------------------------------
# 결정(`decisions`)이 실제 실행에 반영됐는지 trace에서 볼 수 있어야 합니다. 요청한 방식과 실제로 쓴 방식이 다르면 점수로 남깁니다.


def _supervised(base, used="graph"):
    """Supervisor(규칙표)를 켠 그래프입니다. 검색은 요청과 상관없이 used 방식으로 돌았다고 적습니다."""
    retrieval = base["retrieval"].model_copy(update={"search_mode": used})
    nodes = {"search": lambda s: {"retrieval": retrieval}, "gate1": gate1_node, "reasoning": reasoning_node, "gate2": gate2_node}
    return build_graph(nodes, supervise=True)


def _span(record, name):
    return next(span for span in record.spans if span.name == name)


def test_decide_span_records_the_decision_it_made(base):
    _, record = _record(_supervised(base), _start(base))
    decision = _span(record, "decide_first").output["decision"]
    assert (decision["point"], decision["action"], decision["search_mode"], decision["source"]) == ("first_search", "search", "graph", "rule")


def test_search_span_records_the_mode_it_used(base):
    _, record = _record(_supervised(base, used="hybrid"), _start(base))
    assert _span(record, "search").output["search_mode"] == "hybrid"
    assert _span(record, "search").output["fallback_used"] is False


def test_all_decisions_are_listed_in_the_trace_metadata(base):
    final, record = _record(_supervised(base), _start(base))
    assert record.metadata["decisions"] == ["first_search:search:graph:rule"]
    assert len(final["decisions"]) == 1


def test_requested_and_used_mode_match_is_scored(base):
    _, record = _record(_supervised(base, used="graph"), _start(base))
    assert record.scores["search_mode_match"] == "match"
    assert (record.metadata["search_mode_requested"], record.metadata["search_mode_used"]) == ("graph", "graph")


def test_requested_and_used_mode_mismatch_is_scored(base):
    """Supervisor가 graph를 골랐는데 검색이 다른 방식으로 돌면 mismatch입니다. 답변은 바뀌지 않습니다."""
    graph = _supervised(base, used="vector")
    final, record = _record(graph, _start(base))
    assert record.scores["search_mode_match"] == "mismatch"
    assert (record.metadata["search_mode_requested"], record.metadata["search_mode_used"]) == ("graph", "vector")
    assert final == graph.invoke(_start(base))


def test_missing_used_mode_is_scored_unrecorded(base):
    """검색이 방식을 적지 않으면(예: law 경로의 글자 겹침 검색) 일치로 세지 않습니다."""
    _, record = _record(_supervised(base, used=None), _start(base))
    assert record.scores["search_mode_match"] == "unrecorded"


def test_no_supervisor_means_no_decision_metadata_or_mode_score(base):
    _, record = _record(_found(base), _start(base))
    assert "search_mode_match" not in record.scores
    assert "decisions" not in record.metadata


def test_split_state_lists_parent_and_part_decisions_and_scores_each_part_mode():
    """나눈 질문은 부모의 ④ 결정과 하위 질문 결정을 함께 남기고, 요청·실제 방식은 하위 질문마다 점수로 남깁니다."""
    from shared.contracts.schemas import Decision, PartResult

    def part(question, used):
        retrieval = load_state(DEFAULT_FIXTURE)["retrieval"].model_copy(update={"search_mode": used})
        return PartResult(
            question=question,
            decisions=[Decision(point="first_search", action="search", search_mode="graph")],
            retrieval=retrieval,
            verdict=Verdict(status="BLOCKED"),
        )

    state = {"decisions": [Decision(point="split", action="split")], "parts": [part("A?", "graph"), part("B?", "hybrid")]}
    record = _finished(state)
    assert record.metadata["decisions"] == [
        "split:split:None:rule",
        "part1/first_search:search:graph:rule",
        "part2/first_search:search:graph:rule",
    ]
    assert (record.scores["part_1_search_mode_match"], record.scores["part_2_search_mode_match"]) == ("match", "mismatch")
    assert "search_mode_match" not in record.scores

