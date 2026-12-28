"""읽은 행을 화면이 쓰는 타입으로 바꾸고 분류합니다(입출력 없음).

Run은 Langfuse의 질문 1건(최종 판정), Trial은 측정 1회(Gate 1까지)입니다. 뜻이 달라 서로 합치지 않습니다.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

# 이름 확정 규칙을 바꾼 65eb1ac(12/24 22:03) 직전입니다. 이 시각부터를 "새 자료"로 봅니다.
BASELINE = datetime.fromisoformat("2026-12-24T22:00:00+09:00")


class Purpose(StrEnum):
    APP = "app"
    EVAL = "eval"
    CHECK = "check"
    UNKNOWN = "unknown"


class JudgedBy(StrEnum):
    CODE = "code"
    LLM = "llm"
    LLM_BLOCKED = "llm_blocked"
    LLM_FAILED = "llm_failed"
    UNKNOWN = "unknown"


PURPOSE_NAMES = {Purpose.APP: "앱", Purpose.EVAL: "평가", Purpose.CHECK: "점검", Purpose.UNKNOWN: "구분 불가"}
JUDGE_NAMES = {
    JudgedBy.CODE: "코드", JudgedBy.LLM: "LLM", JudgedBy.LLM_BLOCKED: "LLM을 코드가 막음",
    JudgedBy.LLM_FAILED: "LLM 호출 실패", JudgedBy.UNKNOWN: "구분 불가(규칙표 또는 LLM 실패)",
}
POINT_NAMES = {"input_rail": "입력 레일 거절", "first_search": "첫 검색 결정", "split": "질문 나누기", "gate1": "Gate 1 뒤 이름 확정·재검색"}
_RAILS = {"input_rail": JudgedBy.CODE, "input_rail_llm": JudgedBy.LLM}


@dataclass(frozen=True)
class Judgement:
    point: str
    by: JudgedBy
    action: str


@dataclass(frozen=True)
class LlmCall:
    name: str
    seconds: float | None
    tokens_in: int
    tokens_out: int


@dataclass(frozen=True)
class Run:
    view: Any  # trace_reader.TraceView. 팀 코드 경로에 묶이지 않도록 타입을 불러오지 않습니다.
    started: datetime | None
    purpose: Purpose
    version: str | None
    judgements: tuple[Judgement, ...]
    llm_calls: tuple[LlmCall, ...]


@dataclass(frozen=True)
class Trial:
    question: str
    expected: str  # "정상" 또는 "함정"
    outcome: str  # Gate 1까지의 결과. 최종 판정이 아닙니다.
    leftover: tuple[str, ...]
    plain_words: tuple[str, ...]
    failed: bool

    @property
    def passed(self) -> bool:
        return self.outcome == "NOT_LISTED"


@dataclass(frozen=True)
class Batch:
    label: str
    stage: str
    version: str
    measured_at: datetime
    note: str
    trials: tuple[Trial, ...]


STATUSES = ("BLOCKED", "NOT_LISTED", "ANSWERED", "HOLD", "REFUSED")


@dataclass(frozen=True)
class Expected:
    """질문에 원래 나와야 할 대답입니다. reviewed가 거짓이면 사람이 확인하지 않은 초안입니다."""

    question: str
    status: str
    answer: str
    kind: str
    asof: str | None
    why: str
    source: str
    reviewed: bool


def expected(row: dict) -> Expected:
    """파일 한 줄입니다. 필요한 칸이 없거나 모르는 판정이면 예외를 냅니다."""
    if row["expected_status"] not in STATUSES:
        raise ValueError("expected_status")
    return Expected(
        row["question"].strip(), row["expected_status"], row["expected_answer"], row.get("kind") or "", row.get("asof"),
        row.get("why") or "", row["source"], row.get("reviewed") is True,
    )


def loads(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def moment(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def purpose_of(root: dict) -> Purpose:
    """기록에 적힌 용도, 없으면 이름과 환경입니다. 그 밖의 옛 기록은 추측하지 않습니다."""
    written = loads(root.get("metadata")).get("purpose")
    if written in list(Purpose):
        return Purpose(written)
    name = str(root.get("name") or "")
    if name.startswith("e2e-"):
        return Purpose.EVAL
    if name.startswith("tracing-"):
        return Purpose.CHECK
    return Purpose.APP if root.get("environment") == "personal" else Purpose.UNKNOWN


def judgements(view: Any) -> tuple[Judgement, ...]:
    """실행 안에서 누가 무엇을 정했는지입니다. source=rule은 LLM을 끈 실행과 LLM 실패가 섞여 있어 구분 불가로 둡니다."""
    found = []
    for node in view.nodes:
        if node.name in _RAILS and node.output.get("status") == "REFUSED":
            found.append(Judgement("input_rail", _RAILS[node.name], "거절"))
        decision = node.output.get("decision")
        if isinstance(decision, dict) and decision.get("point"):
            by = JudgedBy.LLM if decision.get("source") == "llm" else JudgedBy.UNKNOWN
            found.append(Judgement(str(decision["point"]), by, str(decision.get("action") or "-")))
    return tuple(found)


def _call(row: dict) -> LlmCall:
    usage = loads(row.get("output")).get("usage")
    usage = usage if isinstance(usage, dict) else {}
    start, stop = moment(row.get("startTime")), moment(row.get("endTime"))
    used = [v if isinstance(v := usage.get(k), int) else 0 for k in ("input", "output")]
    return LlmCall(str(row["name"])[4:], (stop - start).total_seconds() if start and stop else None, *used)


def runs(rows: list[dict], views: list) -> list[Run]:
    """관찰 행과 판독한 트레이스를 합쳐 실행 목록을 만듭니다."""
    roots, calls = {}, {}
    for row in rows:
        trace = str(row.get("traceId"))
        if not row.get("parentObservationId"):
            roots[trace] = row
        elif str(row.get("name") or "").startswith("llm:"):
            calls.setdefault(trace, []).append(_call(row))
    built = []
    for view in views:
        root = roots.get(view.trace_id, {})
        version = loads(root.get("metadata")).get("commit") or root.get("version")
        built.append(Run(
            view, moment(view.start), purpose_of(root), str(version) if version else None,
            judgements(view), tuple(calls.get(view.trace_id, ())),
        ))
    return built


def is_new(run: Run) -> bool:
    return run.started is not None and run.started >= BASELINE


def batch(info: dict, rows: list[dict]) -> Batch:
    """측정 파일 한 묶음입니다. 필요한 칸이 없거나 기대값이 다르면 예외를 냅니다."""
    trials = []
    for row in rows:
        if row["kind"] not in ("정상", "함정"):
            raise ValueError("kind")
        answer = row.get("answer") or {}
        trials.append(Trial(
            row["q"], row["kind"], row["final"], tuple(row.get("leftover") or ()),
            tuple(answer.get("plain_words") or ()), "error" in row,
        ))
    measured = datetime.fromisoformat(info["measured_at"])
    return Batch(info["label"], info["stage"], info["version"], measured, info.get("note", ""), tuple(trials))
