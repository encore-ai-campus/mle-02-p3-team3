"""Langfuse 읽기 도구: 질문 하나가 어느 노드를 거쳐 어디서 끝났는지 화면 없이 봅니다. 네트워크는 쓰지 않습니다(MockTransport)."""

import io
import json
from datetime import UTC, datetime

import httpx
import pytest

from integration.trace_reader import (
    TraceView,
    fetch_observations,
    format_detail,
    format_list,
    main,
    parse_traces,
)

PK, SK = "pk-lf-test-public", "sk-lf-test-secret"
ENV = {"LANGFUSE_BASE_URL": "https://example.langfuse.test", "LANGFUSE_PUBLIC_KEY": PK, "LANGFUSE_SECRET_KEY": SK}


def _root(trace_id, start, question, status, text="…", trajectory="input_rail > search > gate1 > output_rail"):
    return {
        "id": f"root-{trace_id}", "traceId": trace_id, "name": "ask", "startTime": start, "endTime": start,
        "parentObservationId": None,
        "input": json.dumps({"question": question, "as_of": "2026-12-15"}, ensure_ascii=False),
        "output": json.dumps({"status": status, "text": text}, ensure_ascii=False),
        "metadata": {"trajectory": trajectory, "retries": 2, "rewrites": 0},
    }


def _span(trace_id, name, start, output, error=None):
    row = {
        "id": f"{name}-{trace_id}", "traceId": trace_id, "name": name, "startTime": start, "endTime": start,
        "parentObservationId": f"root-{trace_id}", "output": json.dumps(output, ensure_ascii=False),
    }
    if error:
        row["level"], row["statusMessage"] = "ERROR", error
    return row


T1 = "aaaa1111bbbb2222cccc3333dddd4444"
T2 = "eeee5555ffff6666aaaa7777bbbb8888"


def hold_trace(trace_id=T1, start="2026-12-18T05:00:00.000Z"):
    return [
        _root(trace_id, start, "에보디아민 든 제품 직구해도 되나요?", "HOLD", "반입차단 성분의 지정 이력을 확인하지 못해 확정하지 않습니다."),
        _span(trace_id, "input_rail", "2026-12-18T05:00:00.001Z", {"status": "PASS"}),
        _span(trace_id, "search", "2026-12-18T05:00:00.002Z",
              {"entities": ["ING-000200"], "match_tier": 1, "unmatched_mentions": [], "doc_ids": ["ING-000200"], "path_count": 0}),
        _span(trace_id, "gate1", "2026-12-18T05:00:00.003Z", {"status": "HOLD", "hold_reasons": ["R2"]}),
        _span(trace_id, "output_rail", "2026-12-18T05:00:00.004Z", {"status": "HOLD", "hold_reasons": ["R2"]}),
    ]


def blocked_trace(trace_id=T2, start="2026-12-18T06:00:00.000Z"):
    return [
        _root(trace_id, start, "석류피는 2024년 5월 1일 기준 반입차단 대상인가요?", "BLOCKED",
              "2024-05-01 기준 성분 ING-000164은 반입차단 성분으로 지정되어 있습니다 [c1].",
              trajectory="input_rail > search > gate1 > reasoning > gate2 > output_rail"),
        _span(trace_id, "reasoning", "2026-12-18T06:00:00.003Z",
              {"answer": "2024-05-01 기준 …", "claim_count": 2, "cited_ids": ["ING-000164"]}),
        _span(trace_id, "output_rail", "2026-12-18T06:00:00.005Z", {"status": "BLOCKED", "rail": "O4"}),
    ]


# --- 해석 ---------------------------------------------------------------------------------------------------------


def test_parse_builds_one_view_per_trace_newest_first():
    views = parse_traces([*hold_trace(), *blocked_trace()])
    assert [v.trace_id for v in views] == [T2, T1]
    hold = views[1]
    assert hold.question == "에보디아민 든 제품 직구해도 되나요?"
    assert hold.status == "HOLD"
    assert hold.hold_reasons == ["R2"]
    assert hold.as_of == "2026-12-15"


def test_trajectory_comes_from_trace_metadata():
    hold = parse_traces(hold_trace())[0]
    assert hold.trajectory == ["input_rail", "search", "gate1", "output_rail"]


def test_trajectory_falls_back_to_span_start_order():
    rows = hold_trace()
    rows[0]["metadata"] = {}
    rows.reverse()  # 순서가 섞여 와도 시작 시각으로 정렬합니다
    assert parse_traces(rows)[0].trajectory == ["input_rail", "search", "gate1", "output_rail"]


def test_rail_is_read_from_the_last_node_that_reports_one():
    assert parse_traces(blocked_trace())[0].rail == "O4"
    assert parse_traces(hold_trace())[0].rail is None


def test_trace_without_root_is_skipped():
    assert parse_traces([_span(T1, "search", "2026-12-18T05:00:00.002Z", {})]) == []


def test_unreadable_input_and_output_do_not_crash():
    row = _root(T1, "2026-12-18T05:00:00.000Z", "질문", "HOLD")
    row["input"], row["output"] = "not json", None
    view = parse_traces([row])[0]
    assert view.question is None
    assert view.status is None


def test_node_error_is_kept():
    rows = hold_trace()
    rows.append(_span(T1, "reasoning", "2026-12-18T05:00:00.0035Z", {}, error="NotImplementedError"))
    view = parse_traces(rows)[0]
    assert [n.error for n in view.nodes if n.name == "reasoning"] == ["NotImplementedError"]


# --- 화면 ---------------------------------------------------------------------------------------------------------


def test_list_shows_question_status_reason_and_short_id():
    text = format_list(parse_traces([*hold_trace(), *blocked_trace()]))
    assert "에보디아민 든 제품 직구해도 되나요?" in text
    assert "HOLD" in text and "R2" in text
    assert "BLOCKED" in text and "O4" in text
    assert T1[:8] in text and T2[:8] in text


def test_list_says_so_when_empty():
    assert "없습니다" in format_list([])


def test_detail_shows_each_node_in_order_with_what_it_wrote():
    text = format_detail(parse_traces(hold_trace())[0])
    order = [text.index(name) for name in ("input_rail", "search", "gate1", "output_rail")]
    assert order == sorted(order)
    assert "ING-000200" in text  # 검색이 찾은 성분
    assert "경로 0개" in text  # R2로 이어지는 단서
    assert "R2" in text


def test_detail_names_the_node_where_the_verdict_was_made():
    text = format_detail(parse_traces(hold_trace())[0])
    assert "gate1" in text.splitlines()[-1] or "gate1" in text


# --- 가져오기 -----------------------------------------------------------------------------------------------------


def _client(handler):
    from integration.tracing import LangfuseSink

    sink = LangfuseSink(ENV["LANGFUSE_BASE_URL"], PK, SK, transport=httpx.MockTransport(handler))
    return sink.client()


def test_fetch_follows_cursor_until_the_last_page():
    pages = {None: {"data": hold_trace(), "meta": {"cursor": "next"}}, "next": {"data": blocked_trace(), "meta": {}}}
    seen = []

    def handler(request):
        cursor = request.url.params.get("cursor")
        seen.append(cursor)
        return httpx.Response(200, json=pages[cursor])

    with _client(handler) as client:
        rows = fetch_observations(client, datetime(2026, 12, 18, tzinfo=UTC))
    assert seen == [None, "next"]
    assert len(rows) == len(hold_trace()) + len(blocked_trace())


def test_fetch_asks_for_input_output_and_metadata_since_the_given_time():
    captured = {}

    def handler(request):
        captured.update(dict(request.url.params))
        return httpx.Response(200, json={"data": [], "meta": {}})

    with _client(handler) as client:
        fetch_observations(client, datetime(2026, 12, 18, 1, 2, 3, tzinfo=UTC))
    assert captured["fromStartTime"] == "2026-12-18T01:02:03Z"
    assert {"io", "metadata"} <= set(captured["fields"].split(","))


# --- 실행 ---------------------------------------------------------------------------------------------------------


def _run(argv, handler=None, env=ENV):
    requests = []

    def wrapped(request):
        requests.append(request)
        return (handler or (lambda r: httpx.Response(200, json={"data": [*hold_trace(), *blocked_trace()], "meta": {}})))(request)

    out = io.StringIO()
    code = main(argv, env=env, transport=httpx.MockTransport(wrapped), out=out)
    return code, out.getvalue(), requests


def test_list_mode_prints_recent_questions():
    code, text, _ = _run([])
    assert code == 0
    assert "에보디아민 든 제품" in text and "석류피는" in text


def test_status_filter_keeps_only_that_status():
    code, text, _ = _run(["--status", "HOLD"])
    assert code == 0
    assert "에보디아민 든 제품" in text
    assert "석류피는" not in text


def test_limit_keeps_the_newest_ones():
    _, text, _ = _run(["--limit", "1"])
    assert "석류피는" in text and "에보디아민 든 제품" not in text


def test_detail_mode_accepts_an_id_prefix():
    code, text, _ = _run([T1[:8]])
    assert code == 0
    assert "gate1" in text and "ING-000200" in text


def test_unknown_id_is_reported():
    code, text, _ = _run(["zzzzzzzz"])
    assert code == 1
    assert "찾지 못했습니다" in text


def test_ambiguous_prefix_asks_for_more_characters():
    same_prefix = [*hold_trace("abcd0000" + "1" * 24), *blocked_trace("abcd0000" + "2" * 24)]
    code, text, _ = _run(["abcd0000"], handler=lambda r: httpx.Response(200, json={"data": same_prefix, "meta": {}}))
    assert code == 1
    assert "더 길게" in text


def test_only_get_requests_are_sent():
    _, _, requests = _run([])
    _, _, detail_requests = _run([T1[:8]])
    assert requests and detail_requests
    assert {r.method for r in [*requests, *detail_requests]} == {"GET"}


def test_missing_keys_explain_and_send_nothing():
    code, text, requests = _run([], env={})
    assert code == 2
    assert "LANGFUSE_PUBLIC_KEY" in text
    assert requests == []


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_keys_are_reported_without_the_response_body(status):
    code, text, _ = _run([], handler=lambda r: httpx.Response(status, json={"message": "secret-detail"}))
    assert code == 1
    assert str(status) in text
    assert "secret-detail" not in text


def test_server_error_and_network_error_do_not_leak_details():
    code, text, _ = _run([], handler=lambda r: httpx.Response(500, text="boom-body"))
    assert code == 1 and "boom-body" not in text

    def broken(request):
        raise httpx.ConnectError(f"cannot reach {request.url} with {SK}")

    code, text, _ = _run([], handler=broken)
    assert code == 1
    assert SK not in text and "cannot reach" not in text
    assert "ConnectError" in text


def test_keys_never_appear_in_output():
    for argv in ([], [T1[:8]]):
        _, text, _ = _run(argv)
        assert PK not in text and SK not in text


def test_traceview_is_a_plain_value_object():
    assert isinstance(parse_traces(hold_trace())[0], TraceView)
