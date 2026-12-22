"""[오너 3] Langfuse 추적: 그래프 실행 한 번을 트레이스 하나로 남깁니다 (기획서 수정본 5장).

쓰는 법은 `graph.invoke(state)`를 `run_traced(graph, state)`로 바꾸는 것뿐입니다. Supervisor와 노드는 그대로입니다.
`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`이 다 있을 때만 보내고, 없으면 그냥 실행합니다.
값은 환경 변수에서 먼저 찾고, 없으면 저장소 루트의 `.env`에서 읽습니다(환경 변수가 우선). Langfuse 쪽 오류는 경고 로그만 남기고 답변에는 영향을 주지 않습니다.

남기는 것
- 루트 스팬: 질문·기준일 → 판정과 사용자에게 보인 문장, 노드 순서(trajectory), 재검색·재작성 횟수,
  Supervisor를 켰으면 결정 목록(decisions, "지점:행동:방식:출처")과 요청·실제 검색 방식(search_mode_requested·search_mode_used)
- 노드 스팬: 노드 이름과 시간, 노드가 쓴 값의 요약(검색 doc_id와 검색 방식·fallback 여부, 결정 노드가 고른 결정, 판정과 사유 코드, 레일 ID 등).
  근거 원문은 보내지 않음
- 점수: verdict_status, hold_reason(대표 사유), rail(거절한 레일), output_rail_llm·input_rail_llm(출력·입력 레일 LLM 점검 호출 결과: ok / failed, 점검을 켰을 때만),
  input_rail_layer(입력 레일 LLM 점검이 거절했을 때만 "llm"), input_rail_engine·output_rail_engine(RAIL_ENGINE=nemo일 때 입력·출력 2층을 돌린 곳: nemo / fallback),
  search_mode_match(Supervisor가 요청한 검색 방식과 실제로 쓴 방식: match / mismatch / unrecorded, 검색을 요청한 결정이 있을 때만.
  비교는 supervisor_policy.search_modes. 질문을 나눴으면 하위 질문마다 part_N_search_mode_match)
- 노드 오류: 예외 종류 이름만. 메시지에는 접속 정보가 들어 있을 수 있음

연결 확인: python -m integration.tracing
"""

import json
import logging
import os
import re
import secrets
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from members.verify.tools.input_rail_llm import status_log as _input_llm_status_log
from members.verify.tools.output_rail_llm import status_log as _llm_status_log

logger = logging.getLogger(__name__)

_DOTENV = Path(__file__).resolve().parents[1] / ".env"  # 시험에서 다른 경로로 바꿔 진짜 키가 섞이지 않게 합니다


@dataclass
class NodeSpan:
    name: str
    start_ns: int
    end_ns: int = 0
    output: dict = field(default_factory=dict)
    error: str | None = None


@dataclass
class TraceRecord:
    name: str
    trace_id: str
    start_ns: int
    end_ns: int = 0
    input: dict = field(default_factory=dict)
    output: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    scores: dict[str, str] = field(default_factory=dict)
    spans: list[NodeSpan] = field(default_factory=list)


class Sink(Protocol):
    def send(self, record: TraceRecord) -> None: ...


# --- State에서 남길 값 뽑기 --------------------------------------------------------------------------------------


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """pydantic 객체와 dict(직렬화된 State)를 같은 방식으로 읽습니다."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _verdict_summary(verdict: Any) -> dict:
    if verdict is None:
        return {"status": "PASS"}
    summary = {"status": _get(verdict, "status")}
    reasons = [str(r) for r in _get(verdict, "hold_reasons") or []]
    if reasons:
        summary["hold_reasons"] = reasons
    if _get(verdict, "rail"):
        summary["rail"] = _get(verdict, "rail")
    unsupported = list(_get(verdict, "unsupported_claims") or [])
    if unsupported:
        summary["unsupported_claims"] = unsupported
    return summary


def _retrieval_summary(retrieval: Any) -> dict:
    if retrieval is None:
        return {}
    evidence = [*(_get(retrieval, "chunks") or []), *(_get(retrieval, "nodes") or [])]
    return {
        "entities": list(_get(retrieval, "entities") or []),
        "match_tier": _get(retrieval, "match_tier"),
        "unmatched_mentions": list(_get(retrieval, "unmatched_mentions") or []),
        "doc_ids": sorted({_get(e, "evidence_id") for e in evidence}),
        "path_count": len(_get(retrieval, "paths") or []),
        "search_mode": _get(retrieval, "search_mode"),
        "fallback_used": bool(_get(retrieval, "fallback_used", False)),
    }


def _decision_row(decision: Any) -> str:
    return ":".join(str(_get(decision, k)) for k in ("point", "action", "search_mode", "source"))


def _decision_summary(decision: Any) -> dict:
    """결정 노드가 고른 결정입니다. 이유(reason)는 LLM이 쓴 한 줄이고 200자로 잘려 있습니다."""
    return {k: _get(decision, k) for k in ("point", "action", "search_mode", "source", "reason")}


def _mode_match(state: Any) -> tuple[str, str | None, str] | None:
    """(요청 방식, 실제 방식, match / mismatch / unrecorded). 비교는 `supervisor_policy.search_modes`가 정합니다(#148).

    실제 방식이 None이면(law 질문의 글자 겹침 검색처럼 계약 밖의 방식) "요청이 무시됨"과 구분해 unrecorded로 둡니다.
    """
    # 지연 import: 추적을 읽기만 하는 도구(trace_reader)는 그래프를 불러오지 않습니다.
    from integration.supervisor_policy import search_modes

    modes = search_modes(state)
    if modes is None:
        return None
    requested, used = modes
    return requested, used, "unrecorded" if used is None else "match" if used == requested else "mismatch"


def _draft_summary(draft: Any) -> dict:
    if draft is None:
        return {}
    claims = _get(draft, "claims") or []
    cited = {i for claim in claims for i in _get(claim, "evidence_ids") or []}
    return {"answer": _get(draft, "answer"), "claim_count": len(claims), "cited_ids": sorted(cited)}


def _node_output(update: Any) -> dict:
    """노드가 State에 쓴 값의 요약입니다. 노드 이름이 아니라 쓴 칸을 보므로 노드가 늘어도 고칠 것이 없습니다."""
    if not isinstance(update, Mapping):
        return {}
    summary: dict = {}
    if "retrieval" in update:
        summary.update(_retrieval_summary(update["retrieval"]))
    if "draft" in update:
        summary.update(_draft_summary(update["draft"]))
    if "verdict" in update:
        summary.update(_verdict_summary(update["verdict"]))
    if update.get("decisions"):
        # 결정 노드는 목록 전체를 다시 씁니다. 이 노드가 더한 것은 마지막 하나입니다.
        summary["decision"] = _decision_summary(update["decisions"][-1])
    for counter in ("retries", "rewrites"):
        if counter in update:
            summary[counter] = update[counter]
    if update.get("parts"):
        summary["parts"] = [
            {"question": _get(part, "question"), "status": _get(_get(part, "verdict"), "status")} for part in update["parts"]
        ]
    return summary


def _finish(record: TraceRecord, state: Mapping, error: BaseException | None) -> None:
    record.end_ns = time.time_ns()
    record.metadata = {
        "trajectory": " > ".join(span.name for span in record.spans),
        "retries": state.get("retries", 0),
        "rewrites": state.get("rewrites", 0),
    }
    if error is not None:
        record.output = {"status": "ERROR", "text": type(error).__name__}
        for span in record.spans:
            if not span.end_ns:
                span.end_ns, span.error = record.end_ns, type(error).__name__
        return

    if state.get("parts"):
        _finish_split(record, state)
        return
    verdict = state.get("verdict")
    status = _get(verdict, "status")
    answered = status in ("BLOCKED", "NOT_LISTED", "ANSWERED")
    text = _get(state.get("draft"), "answer") if answered else _get(verdict, "message")
    record.output = {"status": status, "text": text}
    if status:
        record.scores["verdict_status"] = status
    reasons = _get(verdict, "hold_reasons") or []
    if status == "HOLD" and reasons:
        record.scores["hold_reason"] = str(reasons[0])
    if _get(verdict, "rail"):
        record.scores["rail"] = _get(verdict, "rail")
    _law_scores(record, state, verdict)
    _decision_scores(record, state)


def _decision_scores(record: TraceRecord, state: Mapping) -> None:
    """결정 목록과, 요청한 검색 방식이 실제로 쓰였는지를 남깁니다. 기록만 하고 동작은 바꾸지 않습니다."""
    decisions = list(state.get("decisions") or [])
    if not decisions:
        return
    record.metadata["decisions"] = [_decision_row(d) for d in decisions]
    if (match := _mode_match(state)) is None:
        return
    record.metadata["search_mode_requested"], record.metadata["search_mode_used"], record.scores["search_mode_match"] = match


def _finish_split(record: TraceRecord, state: Mapping) -> None:
    """질문을 나눴으면 최상위 판정이 없으므로, 하위 질문마다 상태와 사용자에게 보인 문장을 남깁니다. 판정을 합치지 않습니다."""
    parts = state["parts"]
    outputs, statuses = [], []
    for number, part in enumerate(parts, start=1):
        verdict = _get(part, "verdict")
        status = _get(verdict, "status")
        answered = status in ("BLOCKED", "NOT_LISTED", "ANSWERED")
        text = _get(_get(part, "draft"), "answer") if answered else _get(verdict, "message")
        outputs.append({"question": _get(part, "question"), "status": status, "text": text})
        statuses.append(str(status))
        if status:
            record.scores[f"part_{number}_status"] = status
        if _get(verdict, "rail"):
            record.scores[f"part_{number}_rail"] = _get(verdict, "rail")
        if (match := _mode_match(part)) is not None:
            record.scores[f"part_{number}_search_mode_match"] = match[2]
    record.output = {"status": "SPLIT", "parts": outputs}
    record.scores["verdict_status"] = "SPLIT"
    record.scores["split_parts"] = str(len(parts))
    record.metadata["part_retries"] = [_get(part, "retries", 0) for part in parts]
    record.metadata["part_rewrites"] = [_get(part, "rewrites", 0) for part in parts]
    # 결정 목록: 부모의 결정(④ split)과 하위 질문별 결정을 check_trajectory와 같은 모양("part1/지점:행동:방식:출처")으로 남깁니다.
    rows = [_decision_row(d) for d in state.get("decisions") or []]
    for number, part in enumerate(parts, start=1):
        rows += [f"part{number}/{_decision_row(d)}" for d in _get(part, "decisions") or []]
    if rows:
        record.metadata["decisions"] = rows


_LAW_CODE = re.compile(r"\bL[1-8]\b")


def _law_scores(record: TraceRecord, state: Mapping, verdict: Any) -> None:
    """law 질문(법·제도 일반 질문)이면 `law_gate`(answered / retry / hold:R2 …)와 걸린 검사 ID `law_checks`(L1~L8)를 남깁니다."""
    if _get(state.get("interpretation"), "question_type") != "law" or not _get(verdict, "status"):
        return
    status = str(_get(verdict, "status"))
    reasons = _get(verdict, "hold_reasons") or []
    record.scores["law_gate"] = "hold:" + str(reasons[0]) if status == "HOLD" and reasons else status.lower()
    notes = " ".join(_get(c, "note") or "" for c in _get(verdict, "claim_checks") or [])
    if codes := sorted(set(_LAW_CODE.findall(notes))):
        record.scores["law_checks"] = ",".join(codes)


# --- 그래프 감싸기 -----------------------------------------------------------------------------------------------


def run_traced(graph: Any, state: Mapping, *, sink: Sink | None = None, name: str = "ask") -> dict:
    """`graph.invoke(state)`와 같은 값을 돌려주고, sink가 있으면 실행 기록을 보냅니다.

    sink를 주지 않으면 환경 변수로 만들고, 키가 없으면 기록 없이 실행합니다.
    노드가 예외를 내면 거기까지 기록해 보낸 뒤 같은 예외를 다시 올립니다.
    """
    sink = sink if sink is not None else default_sink()
    if sink is None:
        return graph.invoke(state)

    record = TraceRecord(name=name, trace_id=secrets.token_hex(16), start_ns=time.time_ns())
    as_of = state.get("as_of")
    record.input = {"question": state.get("question"), "as_of": str(as_of) if as_of else None}
    running: dict[str, NodeSpan] = {}
    final: dict = dict(state)
    error: BaseException | None = None
    llm_calls: list[str] = []
    input_llm_calls: list[str] = []
    status_token = _llm_status_log.set(llm_calls)
    input_status_token = _input_llm_status_log.set(input_llm_calls)
    try:
        for mode, event in graph.stream(state, stream_mode=["tasks", "values"]):
            if mode == "values":
                final = event
            elif "triggers" in event:
                span = NodeSpan(name=event["name"], start_ns=time.time_ns())
                running[event["id"]] = span
                record.spans.append(span)
            elif event["id"] in running:
                span = running.pop(event["id"])
                span.end_ns = time.time_ns()
                if event.get("error") is not None:
                    span.error = type(event["error"]).__name__
                else:
                    span.output = _node_output(event.get("result"))
        return final
    except BaseException as exc:
        error = exc
        raise
    finally:
        _llm_status_log.reset(status_token)
        _input_llm_status_log.reset(input_status_token)
        try:
            _finish(record, final, error)
            if llm_calls:  # 점검 층을 켠 채 호출이 실패하면 결과가 키워드만의 것이므로 점수로 남깁니다
                record.scores["output_rail_llm"] = "failed" if "failed" in llm_calls else "ok"
                output_engines = [call.split(":", 1)[1] for call in llm_calls if call.startswith("engine:")]
                if output_engines:  # RAIL_ENGINE=nemo로 돌렸을 때만(입력 레일 2층과 같음)
                    record.scores["output_rail_engine"] = output_engines[-1]
            if input_llm_calls:  # 입력 점검 층도 같습니다. LLM이 거절을 더했으면 층도 남깁니다
                record.scores["input_rail_llm"] = "failed" if "failed" in input_llm_calls else "ok"
                if "hit" in input_llm_calls:
                    record.scores["input_rail_layer"] = "llm"
                engines = [call.split(":", 1)[1] for call in input_llm_calls if call.startswith("engine:")]
                if engines:  # RAIL_ENGINE=nemo로 돌렸을 때만: nemo(NeMo가 판단) 또는 fallback(NeMo를 못 써 자체 코드 경로)
                    record.scores["input_rail_engine"] = engines[-1]
            sink.send(record)
        except Exception as exc:  # noqa: BLE001 추적 때문에 답변이 막히면 안 됩니다
            logger.warning("Langfuse 기록을 남기지 못했습니다 (%s)", type(exc).__name__)


# --- Langfuse로 보내기 -------------------------------------------------------------------------------------------


def _attribute(key: str, value: Any) -> dict:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return {"key": key, "value": {"stringValue": text}}


def _otel_payload(record: TraceRecord) -> dict:
    root_id = secrets.token_hex(8)
    root_attributes = [
        _attribute("langfuse.trace.name", record.name),
        _attribute("langfuse.observation.input", record.input),
        _attribute("langfuse.observation.output", record.output),
        *(_attribute(f"langfuse.trace.metadata.{key}", value) for key, value in record.metadata.items()),
    ]
    spans = [{
        "traceId": record.trace_id, "spanId": root_id, "name": record.name, "kind": 1,
        "startTimeUnixNano": str(record.start_ns), "endTimeUnixNano": str(record.end_ns),
        "attributes": root_attributes,
    }]
    for node in record.spans:
        attributes = [_attribute("langfuse.observation.output", node.output)]
        if node.error:
            attributes += [
                _attribute("langfuse.observation.level", "ERROR"),
                _attribute("langfuse.observation.status_message", node.error),
            ]
        spans.append({
            "traceId": record.trace_id, "spanId": secrets.token_hex(8), "parentSpanId": root_id,
            "name": node.name, "kind": 1,
            "startTimeUnixNano": str(node.start_ns), "endTimeUnixNano": str(node.end_ns or record.end_ns),
            "attributes": attributes,
        })
    return {"resourceSpans": [{
        "resource": {"attributes": [_attribute("service.name", "mle-02-p3-team3")]},
        "scopeSpans": [{"scope": {"name": "integration.tracing"}, "spans": spans}],
    }]}


class LangfuseSink:
    """기록을 Langfuse Cloud로 보냅니다. 스팬은 OpenTelemetry(JSON), 점수는 scores API입니다."""

    def __init__(self, base_url: str, public_key: str, secret_key: str, *, timeout: float = 5.0, transport: Any = None):
        self.base_url = base_url.rstrip("/")
        self._auth = (public_key, secret_key)
        self._timeout = timeout
        self._transport = transport

    def __repr__(self) -> str:
        return "LangfuseSink(keys=***)"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "LangfuseSink | None":
        env = os.environ if env is None else env
        values = [env.get(k, "") for k in ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")]
        return cls(*values) if all(values) else None

    def client(self):
        import httpx  # langgraph가 함께 설치하는 패키지

        return httpx.Client(base_url=self.base_url, auth=self._auth, timeout=self._timeout, transport=self._transport)

    def send(self, record: TraceRecord) -> None:
        import httpx

        requests = [("/api/public/otel/v1/traces", _otel_payload(record))]
        requests += [
            ("/api/public/scores", {"traceId": record.trace_id, "name": k, "value": v, "dataType": "CATEGORICAL"})
            for k, v in record.scores.items()
        ]
        with self.client() as client:
            for path, payload in requests:
                # 응답 본문과 예외 메시지는 로그에 쓰지 않습니다. 요청 내용이 되돌아올 수 있습니다.
                try:
                    status = client.post(path, json=payload).status_code
                except httpx.HTTPError as exc:
                    logger.warning("Langfuse 전송 실패: %s (%s)", path, type(exc).__name__)
                    return
                if status >= 400:
                    logger.warning("Langfuse 전송 실패: %s (HTTP %s)", path, status)


# --- 연결 확인: python -m integration.tracing --------------------------------------------------------------------


def _env_with_dotenv(path: Path) -> dict[str, str]:
    """환경 변수에 없는 LANGFUSE_* 값만 .env에서 읽습니다."""
    env = dict(os.environ)
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():  # 메모장 저장본의 BOM도 읽습니다
            key, sep, value = line.strip().partition("=")
            key = key.strip()
            if sep and key.startswith("LANGFUSE_") and not env.get(key):
                env[key] = value.strip().strip('"').strip("'")
    return env


def default_sink(dotenv: Path | None = None) -> LangfuseSink | None:
    """환경 변수와 저장소 루트 .env에서 키를 찾아 sink를 만듭니다. 세 값이 다 있어야 하고, 아니면 None입니다."""
    return LangfuseSink.from_env(_env_with_dotenv(_DOTENV if dotenv is None else dotenv))


def main() -> int:
    """가상 검색 결과로 그래프를 한 번 돌려 보내고, Langfuse에서 다시 읽히는지 확인합니다."""
    from integration.supervisor import build_graph, initial_state
    from members.reasoning.agent import reasoning_node
    from members.verify.agent import DEFAULT_FIXTURE, gate1_node, gate2_node, load_state

    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    sink = LangfuseSink.from_env(_env_with_dotenv(root / ".env"))
    if sink is None:
        print(".env에 LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL을 채운 뒤 다시 실행해 주세요.")
        return 2

    class Keep:
        record: TraceRecord

        def send(self, record: TraceRecord) -> None:
            self.record = record
            sink.send(record)

    fixture = load_state(DEFAULT_FIXTURE)
    graph = build_graph({
        "search": lambda state: {"retrieval": fixture["retrieval"]},
        "gate1": gate1_node, "reasoning": reasoning_node, "gate2": gate2_node,
    })
    keep = Keep()
    run_traced(graph, initial_state(fixture["question"], fixture["as_of"]), sink=keep, name="tracing-check")
    record = keep.record
    print(f"보냄: {record.metadata['trajectory']}  →  {record.output['status']}")

    expected = {record.name, *(span.name for span in record.spans)}
    params = {
        "traceId": record.trace_id,
        "fromStartTime": (datetime.now(UTC) - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
    }
    with sink.client() as client:
        for _ in range(12):
            time.sleep(5)
            spans = client.get("/api/public/v2/observations", params=params)
            scores = client.get("/api/public/v3/scores", params={"traceId": record.trace_id})
            if spans.status_code in (401, 403):
                print(f"키가 거부됐습니다 (HTTP {spans.status_code}).")
                return 1
            names = {row["name"] for row in spans.json().get("data", [])} if spans.status_code == 200 else set()
            found = {s["name"] for s in scores.json().get("data", [])} if scores.status_code == 200 else set()
            if names >= expected and found >= set(record.scores):
                print(f"Langfuse에 저장됨: 스팬 {len(names)}개, 점수 {sorted(found)}")
                print(f"화면에서 찾기: Tracing에서 이름 tracing-check, trace id {record.trace_id}")
                return 0
    print(f"60초 안에 다 읽히지 않았습니다. trace id {record.trace_id} 를 화면에서 확인해 주세요.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
