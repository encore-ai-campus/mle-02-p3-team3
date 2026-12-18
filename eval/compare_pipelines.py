"""두 파이프라인을 같은 골든셋으로 돌려 문항별로 나란히 비교합니다.

가짜 경로와 실제 경로의 결과가 어디서 갈리는지 보려는 도구입니다. 점수를 매기지 않고 차이만 보여 줍니다.

예시:
    python -m eval.compare_pipelines --a eval.pipelines:fake_path_pipeline --b eval.pipelines:graph_pipeline
    python -m eval.compare_pipelines --a fixture --b eval.pipelines:fake_path_pipeline --only-diff

문항마다 판정(status), 보류 사유, 근거 경로 정확도(`expected_path` 중 초안에 담긴 비율), 정답 여부를 보입니다.
한쪽이라도 오류가 나면 그 문항에 오류를 적고 계속 돌립니다. 종료 코드는 차이가 있어도 0입니다(비교 도구라 실패로 보지 않습니다).
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from eval.golden import DEFAULT_PATH, GoldenItem, load_golden
from eval.pipelines import Pipeline, resolve_pipeline
from members.reasoning.eval import evidence_path_accuracy


@dataclass(frozen=True)
class Outcome:
    """한 문항을 한 파이프라인으로 돌린 결과 요약입니다."""

    status: str | None
    reasons: tuple[str, ...]
    path_accuracy: float | None
    error: str | None = None

    def label(self) -> str:
        if self.error:
            return f"오류({self.error})"
        reasons = f"({'+'.join(self.reasons)})" if self.reasons else ""
        return f"{self.status}{reasons}"


def run_item(pipeline: Pipeline, item: GoldenItem) -> Outcome:
    """문항 하나를 돌려 요약합니다. 오류는 던지지 않고 담아 둡니다."""
    try:
        state = pipeline(item)
    except Exception as error:  # noqa: BLE001  비교 중 한 문항이 죽어도 나머지를 봐야 합니다
        return Outcome(None, (), None, f"{type(error).__name__}: {str(error)[:60]}")
    verdict = state.get("verdict")
    status = getattr(verdict, "status", None)
    reasons = tuple(sorted(str(r) for r in getattr(verdict, "hold_reasons", []) or []))
    return Outcome(status, reasons, evidence_path_accuracy(item, state))


def differs(left: Outcome, right: Outcome) -> bool:
    """판정·사유·근거 경로 정확도 중 하나라도 다르면 True입니다."""
    return (left.status, left.reasons, left.path_accuracy, left.error) != (
        right.status,
        right.reasons,
        right.path_accuracy,
        right.error,
    )


def compare(items: list[GoldenItem], a: Pipeline, b: Pipeline) -> list[tuple[GoldenItem, Outcome, Outcome]]:
    return [(item, run_item(a, item), run_item(b, item)) for item in items]


def _fmt_accuracy(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _correct(item: GoldenItem, outcome: Outcome) -> str:
    return "O" if outcome.status == item.expected_status else "X"


def render(rows: list[tuple[GoldenItem, Outcome, Outcome]], names: tuple[str, str], only_diff: bool = False) -> str:
    lines = [f"A = {names[0]}", f"B = {names[1]}", ""]
    header = f"{'문항':<5}{'기대':<12}{'A 판정':<22}{'A경로':>6}{'정답':>4}  {'B 판정':<22}{'B경로':>6}{'정답':>4}  차이"
    lines.append(header)
    shown = 0
    for item, left, right in rows:
        diff = differs(left, right)
        if only_diff and not diff:
            continue
        shown += 1
        lines.append(
            f"{item.id or '-':<5}{item.expected_status:<12}"
            f"{left.label():<22}{_fmt_accuracy(left.path_accuracy):>6}{_correct(item, left):>4}  "
            f"{right.label():<22}{_fmt_accuracy(right.path_accuracy):>6}{_correct(item, right):>4}  "
            f"{'다름' if diff else ''}"
        )
    total_diff = sum(differs(left, right) for _, left, right in rows)
    right_a = sum(o.status == i.expected_status for i, o, _ in rows)
    right_b = sum(o.status == i.expected_status for i, _, o in rows)
    lines += [
        "",
        f"문항 {len(rows)}개, 표시 {shown}개, 서로 다른 문항 {total_diff}개",
        f"정답(판정이 기대값과 같음): A {right_a}/{len(rows)}, B {right_b}/{len(rows)}",
        "※ 가짜 경로가 낀 파이프라인의 점수는 배선 확인용이며 최종 성능이 아닙니다.",
    ]
    return "\n".join(lines)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="두 파이프라인을 문항별로 비교")
    parser.add_argument("--a", required=True, help="'fixture' 또는 '모듈:함수'")
    parser.add_argument("--b", required=True, help="'fixture' 또는 '모듈:함수'")
    parser.add_argument("--golden", type=Path, default=DEFAULT_PATH, help="골든셋 JSONL 경로")
    parser.add_argument("--only-diff", action="store_true", help="결과가 다른 문항만 보입니다")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    items = load_golden(args.golden)
    rows = compare(items, resolve_pipeline(args.a), resolve_pipeline(args.b))
    print(render(rows, (args.a, args.b), args.only_diff))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
