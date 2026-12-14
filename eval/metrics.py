"""지표 플러그인 읽기와 집계.

각 에이전트는 members/<이름>/eval.py에 아래를 둘 수 있습니다.
- METRICS: {지표 이름: 함수(item, state) -> float | None}. None은 이 문항에 해당 없음입니다.
- DERIVED(선택): {지표 이름: [구성 지표 이름, ...]}. 구성 지표의 평균을 다시 평균냅니다(예: 보류 정확도).
"""

import importlib
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field

from eval.golden import GoldenItem
from eval.pipelines import Pipeline
from shared.contracts.state import GraphState

MetricFn = Callable[[GoldenItem, GraphState], float | None]
PLUGIN_AGENTS = ("search", "reasoning", "verify")


@dataclass
class MetricSet:
    metrics: dict[str, MetricFn] = field(default_factory=dict)
    derived: dict[str, list[str]] = field(default_factory=dict)


def discover_metrics(agents: tuple[str, ...] = PLUGIN_AGENTS) -> MetricSet:
    """members/<에이전트>/eval.py가 있으면 지표를 모읍니다. 아직 없는 에이전트는 건너뜁니다."""
    found = MetricSet()
    for agent in agents:
        try:
            module = importlib.import_module(f"members.{agent}.eval")
        except ModuleNotFoundError as error:
            if error.name != f"members.{agent}.eval":
                raise
            continue
        for name, fn in getattr(module, "METRICS", {}).items():
            if name in found.metrics:
                raise ValueError(f"지표 이름이 겹칩니다: {name} (members.{agent}.eval)")
            found.metrics[name] = fn
        found.derived.update(getattr(module, "DERIVED", {}))
    return found


def _std(values: list[float]) -> float:
    return statistics.stdev(values) if len(values) >= 2 else 0.0


def evaluate(items: list[GoldenItem], pipeline: Pipeline, metric_set: MetricSet, repeats: int = 1) -> dict:
    """문항마다 파이프라인을 repeats번 돌려 지표를 계산하고, 반복 사이의 평균과 편차로 요약합니다.

    파이프라인이나 지표가 예외를 내면 그 문항·반복만 오류로 기록하고 계속합니다.
    """
    item_rows = []
    errors = 0
    per_metric: dict[str, list[list[float]]] = {name: [[] for _ in range(repeats)] for name in metric_set.metrics}

    for index, item in enumerate(items):
        scores: dict[str, list[float | None]] = {name: [] for name in metric_set.metrics}
        item_errors: list[str] = []
        for repeat in range(repeats):
            try:
                state = pipeline(item)
            except Exception as error:  # noqa: BLE001 - 한 문항의 실패가 전체 평가를 멈추지 않게 합니다
                errors += 1
                item_errors.append(f"반복 {repeat + 1}: 파이프라인 오류 {type(error).__name__}: {error}")
                for name in metric_set.metrics:
                    scores[name].append(None)
                continue
            for name, fn in metric_set.metrics.items():
                try:
                    value = fn(item, state)
                except Exception as error:  # noqa: BLE001
                    errors += 1
                    item_errors.append(f"반복 {repeat + 1}: 지표 {name} 오류 {type(error).__name__}: {error}")
                    value = None
                scores[name].append(value)
                if value is not None:
                    per_metric[name][repeat].append(value)
        item_rows.append({
            "index": index, "id": item.id, "question": item.question,
            "expected_status": item.expected_status, "scores": scores, "errors": item_errors,
        })

    summary: dict[str, dict] = {}
    for name, per_repeat in per_metric.items():
        applicable = [values for values in per_repeat if values]
        means = [statistics.fmean(values) for values in applicable]
        summary[name] = {
            "n": len(per_repeat[0]) if per_repeat and per_repeat[0] else 0,
            "mean": statistics.fmean(means) if means else None,
            "std": _std(means) if means else None,
            "total": statistics.fmean([sum(values) for values in applicable]) if applicable else None,
            "per_repeat_mean": means,
        }
    for name, components in metric_set.derived.items():
        parts = [summary[c] for c in components if c in summary and summary[c]["per_repeat_mean"]]
        if len(parts) != len(components):
            summary[name] = {"n": 0, "mean": None, "std": None, "total": None, "per_repeat_mean": []}
            continue
        repeat_count = min(len(p["per_repeat_mean"]) for p in parts)
        means = [statistics.fmean(p["per_repeat_mean"][r] for p in parts) for r in range(repeat_count)]
        summary[name] = {
            "n": sum(p["n"] for p in parts), "mean": statistics.fmean(means), "std": _std(means),
            "total": None, "per_repeat_mean": means, "components": components,
        }
    return {"items": item_rows, "summary": summary, "errors": errors}
