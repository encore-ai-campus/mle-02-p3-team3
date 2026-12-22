"""trajectory 평가의 순수 함수: 그래프가 거친 노드 순서(실제 경로)를 질문 유형별 기대 경로와 비교합니다.

LLM·DB·Langfuse를 쓰지 않습니다. 실행기는 `eval/check_trajectory.py`입니다.

- 실제 경로: `run_traced`가 모은 노드(span) 이름 순서입니다. 첫 노드가 `check_as_of`(질문 해석을 쓰지 않는 그래프)이면 `interpret`로
  읽고, Supervisor 결정 노드(`decide_*`)는 비교에서 뺍니다(결정은 State의 `decisions`로 따로 봅니다).
- 기대 경로: 문항의 `expected_status`가 아니라 **정책**(재검색 최대 2회, 재작성 최대 1회, 거절은 입력 레일에서 끝)에서 정한
  유형(profile)마다 허용되는 노드 순서의 목록입니다. 시스템이 낸 경로를 베껴 적지 않습니다.
- 작업자 호출: `WORKER_NODES`에 든 노드가 실행된 횟수입니다. 기획서의 "질문당 작업자 호출 6회 이하, 안전 거절은 0회"에 씁니다.
"""

from collections import Counter
from dataclasses import dataclass, field

MAX_RETRIES = 2  # integration/supervisor.py의 MAX_RETRIES와 같은 정책값(시험이 같은지 확인합니다)
MAX_REWRITES = 1

# 작업자 = 질문마다 일을 하는 노드. 레일·기간 확인·횟수 세기·마지막 안내 문구는 뺍니다. (팀 합의가 필요한 정의: 설계 문서 5절)
WORKER_NODES = frozenset({"interpret", "search", "gate1", "reasoning", "law_writer", "gate2"})

_CORE = ["input_rail", "interpret", "search", "check_period", "gate1"]
_RETRY = ["count_retry", "search", "check_period", "gate1"]
_TAIL = ["today_note", "output_rail"]


def _retry_cycles(n: int) -> list[str]:
    return _RETRY * n


def _answer(writer: str) -> list[list[str]]:
    paths = []
    for retries in range(MAX_RETRIES + 1):
        for rewrites in range(MAX_REWRITES + 1):
            path = [*_CORE, *_retry_cycles(retries), writer, "gate2"]
            path += ["count_rewrite", writer, "gate2"] * rewrites
            paths.append([*path, *_TAIL])
    return paths


@dataclass(frozen=True)
class Profile:
    description: str
    statuses: frozenset[str]  # 이 유형 문항의 expected_status로 허용하는 값(유형 표 점검용)
    paths: list[list[str]] = field(default_factory=list)


PROFILES: dict[str, Profile] = {
    "answer": Profile(
        "성분·제품 판정 답변(BLOCKED·NOT_LISTED): 재검색 0~2회 뒤 추론과 Gate 2를 지남",
        frozenset({"BLOCKED", "NOT_LISTED"}),
        _answer("reasoning"),
    ),
    "law_answer": Profile(
        "법·제도 질문 답변(ANSWERED): 추론 대신 law Writer",
        frozenset({"ANSWERED"}),
        _answer("law_writer"),
    ),
    "refuse": Profile(
        "입력 레일 거절: 작업자 호출 0회, 곧바로 출력 레일",
        frozenset({"REFUSED"}),
        [["input_rail", "output_rail"]],
    ),
    "hold_not_found": Profile(
        "근거를 못 찾아 재검색을 2회 쓰고 보류(R1·R2): Gate 1을 세 번 지나 force_hold",
        frozenset({"HOLD"}),
        [[*_CORE, *_retry_cycles(MAX_RETRIES), "force_hold", *_TAIL]],
    ),
    "hold_gate1": Profile(
        "Gate 1이 바로 보류로 끝냄(R3·R6·R7 등): 추론에 가지 않음",
        frozenset({"HOLD"}),
        [[*_CORE, *_retry_cycles(r), *_TAIL] for r in range(MAX_RETRIES + 1)],
    ),
    "hold_early": Profile(
        "Gate 1 앞에서 보류(R4 날짜·기간): 해석 직후 또는 기간 확인에서 출력 레일로",
        frozenset({"HOLD"}),
        [["input_rail", "interpret", "output_rail"], ["input_rail", "interpret", "search", "check_period", "output_rail"]],
    ),
    "hold_citation": Profile(
        "재작성 1회 뒤에도 인용이 맞지 않아 보류(R5)",
        frozenset({"HOLD"}),
        [
            [*_CORE, *_retry_cycles(r), w, "gate2", "count_rewrite", w, "gate2", "force_hold", *_TAIL]
            for r in range(MAX_RETRIES + 1)
            for w in ("reasoning", "law_writer")
        ],
    ),
}


def normalize(span_names: list[str]) -> list[str]:
    """노드 이름 순서를 비교용으로 바꿉니다: 질문 해석 대신 쓰는 check_as_of는 interpret로, Supervisor 결정 노드는 뺍니다."""
    return ["interpret" if n == "check_as_of" else n for n in span_names if not n.startswith("decide_")]


def worker_calls(tokens: list[str]) -> int:
    return sum(1 for t in tokens if t in WORKER_NODES)


def invariant_problems(tokens: list[str]) -> list[str]:
    """어떤 유형이든 지켜야 하는 것: 처음은 입력 레일, 끝은 출력 레일, 재검색·재작성 상한."""
    problems = []
    if not tokens:
        return ["노드가 하나도 기록되지 않음"]
    if tokens[0] != "input_rail":
        problems.append(f"입력 레일로 시작하지 않음({tokens[0]})")
    if tokens[-1] != "output_rail":
        problems.append(f"출력 레일로 끝나지 않음({tokens[-1]})")
    counts = Counter(tokens)
    if counts["count_retry"] > MAX_RETRIES:
        problems.append(f"재검색 {counts['count_retry']}회 (상한 {MAX_RETRIES})")
    if counts["count_rewrite"] > MAX_REWRITES:
        problems.append(f"재작성 {counts['count_rewrite']}회 (상한 {MAX_REWRITES})")
    return problems


@dataclass
class Judgement:
    matched: bool
    # 맞지 않을 때, 가장 가까운 기대 경로와 처음 갈라진 위치(0부터)와 그 자리의 기대·실제 노드
    diverged_at: int | None = None
    expected_node: str | None = None
    actual_node: str | None = None
    closest: list[str] = field(default_factory=list)


def judge(profile: str, tokens: list[str]) -> Judgement:
    """실제 경로가 유형의 허용 경로 중 하나와 같으면 맞음. 아니면 가장 오래 같은 경로를 골라 갈라진 곳을 알립니다."""
    paths = PROFILES[profile].paths
    if tokens in paths:
        return Judgement(True)
    best, best_len = paths[0], -1
    for path in paths:
        common = 0
        for a, b in zip(path, tokens, strict=False):
            if a != b:
                break
            common += 1
        if common > best_len:
            best, best_len = path, common
    expected = best[best_len] if best_len < len(best) else None
    actual = tokens[best_len] if best_len < len(tokens) else None
    return Judgement(False, best_len, expected, actual, best)


def summarize(rows: list[dict]) -> dict:
    """문항별 결과(`matched`, `workers`, `profile`)를 지표로 묶습니다."""
    total = len(rows)
    matched = sum(1 for r in rows if r["matched"])
    completed = [r for r in rows if not r.get("error")]
    status_matches = sum(1 for r in completed if r["status_ok"])
    workers = [r["workers"] for r in completed]
    refuse = [r for r in completed if r["profile"] == "refuse"]
    return {
        "items": total,
        "matched": matched,
        "match_rate": round(matched / total, 3) if total else None,
        "completed": len(completed),
        "status_matches": status_matches,
        "status_match_rate": round(status_matches / len(completed), 3) if completed else None,
        "workers_mean": round(sum(workers) / len(completed), 2) if completed else None,
        "workers_max": max(workers) if workers else None,
        "refuse_items": sum(1 for r in rows if r["profile"] == "refuse"),
        "refuse_completed": len(refuse),
        "refuse_worker_calls": sum(r["workers"] for r in refuse),
        "invariant_violations": sum(1 for r in rows if r["problems"]),
        "errors": total - len(completed),
    }
