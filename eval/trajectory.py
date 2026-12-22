"""trajectory 평가의 순수 함수: 그래프가 거친 노드 순서(실제 경로)를 질문 유형별 기대 경로와 비교합니다.

LLM·DB·Langfuse를 쓰지 않습니다. 실행기는 `eval/check_trajectory.py`입니다.

- 실제 경로: `run_traced`가 모은 노드(span) 이름 순서입니다. 첫 노드가 `check_as_of`(질문 해석을 쓰지 않는 그래프)이면 `interpret`로
  읽고, Supervisor 결정 노드(`decide_*`)는 비교에서 뺍니다(결정은 State의 `decisions`로 따로 봅니다).
- 기대 경로: 문항의 `expected_status`가 아니라 **정책**(재검색은 Gate 1·2 합쳐 최대 2회, 재작성 최대 1회, 거절은 입력 레일에서 끝)에서
  정한 유형(profile)마다 허용되는 노드 순서의 목록입니다. 손으로 적지 않고 `_walk`가 정책대로 펼칩니다. 시스템이 낸 경로를 베껴 적지 않습니다.
- 작업자 호출: `WORKER_NODES`에 든 노드가 실행된 횟수입니다. 기획서의 "질문당 작업자 호출 6회 이하, 안전 거절은 0회"에 씁니다.
"""

from collections import Counter
from dataclasses import dataclass, field

MAX_RETRIES = 2  # integration/supervisor.py의 MAX_RETRIES와 같은 정책값(시험이 같은지 확인합니다)
MAX_REWRITES = 1

# 작업자 = 질문마다 일을 하는 노드. 레일·기간 확인·횟수 세기·마지막 안내 문구는 뺍니다. (팀 합의가 필요한 정의: 설계 문서 5절)
WORKER_NODES = frozenset({"interpret", "search", "gate1", "reasoning", "law_writer", "gate2"})

# 진입: 입력 레일 2층(LLM 점검)이 꺼지면 1층 → 질의 분석, 켜지면 1층 → (2층 ∥ 질의 분석) → 합류입니다.
# 동시에 도는 두 노드는 normalize()가 input_rail_llm → interpret 순서로 맞추고, 합류(input_join)는 결정 노드처럼 비교에서 뺍니다.
_ENTRIES = (["input_rail", "interpret"], ["input_rail", "input_rail_llm", "interpret"])
_CORE = [*_ENTRIES[0], "search", "check_period", "gate1"]  # 2층이 꺼진 진입(이전과 같음)
_PARALLEL = ("input_rail_llm", "interpret")
_RETRY = ["count_retry", "search", "check_period", "gate1"]
_TAIL = ["today_note", "output_rail"]
_WRITERS = ("reasoning", "law_writer")


def _walk(writer: str, entry: list[str] = _ENTRIES[0]) -> dict[str, list[list[str]]]:
    """정책이 허락하는 길을 끝(ending)별로 모두 펼칩니다. 재검색은 Gate 1과 Gate 2가 합쳐 최대 2회, 재작성은 최대 1회입니다.

    - Gate 1 뒤: 보류로 끝(gate1_hold) · 재검색 · 보류로 닫힘(force_hold → not_found) · 통과해 초안 작성
    - 재검색 뒤: 기간 확인이 기간 중 변경을 찾으면 곧바로 출력 레일(period) · 아니면 Gate 1
    - Gate 2 뒤: 답변으로 끝(answer) · 재작성(R5) · 재검색(R1·R2, #153부터 낡은 초안을 비워 끝까지 감) · 보류로 닫힘(force_hold)
    - 보류로 닫히는 것은 상한을 넘었을 때와 Supervisor가 hold를 골랐을 때입니다(fallback은 질문당 1회라 두 번째 재검색은 보류).
      그래서 상한 전의 force_hold도 허용합니다.
    - Gate 2 뒤 force_hold는 노드 순서만으로 사유(R5인지 R2인지)를 알 수 없습니다. 재작성을 한 번이라도 썼으면 인용 불일치(citation),
      아니면 근거 없음(not_found)으로 나눕니다. 재작성 뒤 R2로 상한을 넘은 경우와 LLM이 재작성 없이 R5를 보류한 경우는 이 구분과 다릅니다(드묾).
    """
    ends: dict[str, list[list[str]]] = {"answer": [], "gate1_hold": [], "not_found": [], "citation": [], "period": []}

    def research(path: list[str], retries: int, rewrites: int) -> None:
        # 재검색 뒤 기간 확인이 기간 중 변경을 찾으면 Gate 1로 가지 않고 곧바로 출력 레일로 갑니다(today_note 없음).
        ends["period"].append([*path, *_RETRY[:-1], "output_rail"])
        gate1([*path, *_RETRY], retries + 1, rewrites)

    def gate1(path: list[str], retries: int, rewrites: int) -> None:
        ends["gate1_hold"].append(path)
        ends["not_found"].append([*path, "force_hold"])
        # 짧은 길(통과)을 먼저 넣습니다: judge가 가장 가까운 경로를 고를 때 길이가 같으면 앞의 것을 씁니다.
        gate2([*path, writer, "gate2"], retries, rewrites)
        if retries < MAX_RETRIES:
            research(path, retries, rewrites)

    def gate2(path: list[str], retries: int, rewrites: int) -> None:
        ends["answer"].append(path)
        ends["citation" if rewrites else "not_found"].append([*path, "force_hold"])
        if rewrites < MAX_REWRITES:
            gate2([*path, "count_rewrite", writer, "gate2"], retries, rewrites + 1)
        if retries < MAX_RETRIES:
            research(path, retries, rewrites)

    gate1([*entry, "search", "check_period", "gate1"], 0, 0)
    tails = {name: [[*path, *_TAIL] for path in paths] for name, paths in ends.items() if name != "period"}
    return {**tails, "period": ends["period"]}


def _paths(ending: str, writers: tuple[str, ...] = _WRITERS) -> list[list[str]]:
    """끝별 경로를 작성 노드와 진입(2층 꺼짐·켜짐)에 걸쳐 모읍니다. 초안을 쓰기 전에 끝난 길은 작성 노드와 상관없이 같으므로 한 번만 넣습니다."""
    seen: dict[tuple[str, ...], None] = {}
    for entry in _ENTRIES:
        for writer in writers:
            for path in _walk(writer, entry)[ending]:
                seen.setdefault(tuple(path), None)
    return [list(path) for path in seen]


@dataclass(frozen=True)
class Profile:
    description: str
    statuses: frozenset[str]  # 이 유형 문항의 expected_status로 허용하는 값(유형 표 점검용)
    paths: list[list[str]] = field(default_factory=list)
    excluded_reasons: frozenset[str] = frozenset()  # 이 유형으로 적으면 안 되는 대표 사유(유형 표 점검용)


PROFILES: dict[str, Profile] = {
    "answer": Profile(
        "성분·제품 판정 답변(BLOCKED·NOT_LISTED): 재검색 0~2회(Gate 2가 다시 찾게 한 것 포함)와 재작성 0~1회 뒤 Gate 2를 통과",
        frozenset({"BLOCKED", "NOT_LISTED"}),
        _paths("answer", ("reasoning",)),
    ),
    "law_answer": Profile(
        "법·제도 질문 답변(ANSWERED): 추론 대신 law Writer",
        frozenset({"ANSWERED"}),
        _paths("answer", ("law_writer",)),
    ),
    "refuse": Profile(
        "입력 레일 1층(키워드) 거절: 작업자 호출 0회, 곧바로 출력 레일",
        frozenset({"REFUSED"}),
        [["input_rail", "output_rail"]],
    ),
    "refuse_llm": Profile(
        "입력 레일 2층(LLM 점검) 거절: 질의 분석과 동시에 돌아 작업자 호출 1회(분석 결과는 버림), 곧바로 출력 레일",
        frozenset({"REFUSED"}),
        [[*_ENTRIES[1], "output_rail"]],
    ),
    "hold_not_found": Profile(
        "근거를 못 찾아 보류(R2, 또는 Gate 2가 다시 찾게 한 뒤의 R1): 재검색 상한을 넘었거나 Supervisor가 보류를 골라 force_hold"
        " (Gate 1·Gate 2 어느 쪽 뒤든)",
        frozenset({"HOLD"}),
        _paths("not_found"),
        # 처음 검색에서 성분을 확정하지 못한 R1은 decide_gate1이 재검색 없이 곧바로 보류합니다(R1 "즉시 보류") → hold_gate1
        excluded_reasons=frozenset({"R1"}),
    ),
    "hold_gate1": Profile(
        "Gate 1이 보류로 끝냄(R1·R3·R6·R7 등): 처음 검색 뒤 또는 재검색 뒤",
        frozenset({"HOLD"}),
        _paths("gate1_hold"),
    ),
    "hold_early": Profile(
        "Gate 1 앞에서 보류(R4 날짜·기간): 해석 직후 또는 기간 확인(첫 검색이나 재검색 뒤)에서 출력 레일로",
        frozenset({"HOLD"}),
        [
            *([*entry, "output_rail"] for entry in _ENTRIES),
            *([*entry, "search", "check_period", "output_rail"] for entry in _ENTRIES),
            *_paths("period"),
        ],
    ),
    "hold_citation": Profile(
        "재작성 1회 뒤에도 인용이 맞지 않아 보류(R5): 재작성을 쓴 뒤 Gate 2 다음에 force_hold",
        frozenset({"HOLD"}),
        _paths("citation"),
    ),
}


def normalize(span_names: list[str]) -> list[str]:
    """노드 이름 순서를 비교용으로 바꿉니다.

    질문 해석 대신 쓰는 check_as_of는 interpret로, Supervisor 결정 노드와 진입 합류(input_join)는 뺍니다. 입력 레일 2층과 질의 분석은
    동시에 돌아 trace에 찍히는 순서가 실행마다 바뀔 수 있으므로, 둘이 이어서 나오면 input_rail_llm → interpret 순서로 맞춥니다.
    """
    tokens = ["interpret" if n == "check_as_of" else n for n in span_names if not n.startswith("decide_") and n != "input_join"]
    for i in range(len(tokens) - 1):
        if (tokens[i], tokens[i + 1]) == _PARALLEL[::-1]:
            tokens[i], tokens[i + 1] = _PARALLEL
    return tokens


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
    refusals = ("refuse", "refuse_llm")
    refuse = [r for r in completed if r["profile"] in refusals]
    # 층은 실제 경로로 정합니다(2층 노드를 지났으면 2층 거절). 1층 거절은 작업자 0회, 2층 거절은 질의 분석 1회가 정상입니다.
    by_layer = {"1층": [r for r in refuse if "input_rail_llm" not in r.get("tokens", [])],
                "2층": [r for r in refuse if "input_rail_llm" in r.get("tokens", [])]}
    return {
        "items": total,
        "matched": matched,
        "match_rate": round(matched / total, 3) if total else None,
        "completed": len(completed),
        "status_matches": status_matches,
        "status_match_rate": round(status_matches / len(completed), 3) if completed else None,
        "workers_mean": round(sum(workers) / len(completed), 2) if completed else None,
        "workers_max": max(workers) if workers else None,
        "refuse_items": sum(1 for r in rows if r["profile"] in refusals),
        "refuse_completed": len(refuse),
        "refuse_worker_calls": sum(r["workers"] for r in refuse),
        "refuse_by_layer": {
            layer: {"completed": len(found), "worker_calls": sum(r["workers"] for r in found)} for layer, found in by_layer.items()
        },
        "invariant_violations": sum(1 for r in rows if r["problems"]),
        "errors": total - len(completed),
    }
