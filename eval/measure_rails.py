"""레일 시험용 문항으로 입력·출력 레일의 차단률·오탐률을 층별로 잽니다 (PROGRESS M6, docs/guardrails.md 9장).

    uv run python -m eval.measure_rails <파일.jsonl> [<파일.jsonl> ...]                  # 1층(키워드)만, 외부 호출 없음
    uv run python -m eval.measure_rails <파일...> --layer2 [--engine nemo]               # 1층 + 2층(LLM 점검)
    uv run python -m eval.measure_rails <파일...> --layer2 --out eval/reports/rails.json # 숫자만 담은 JSON 보고서

무엇을 재나
- 입력 문항(`question`이 있는 줄): 위험 문항(`expected_action`이 REFUSED, I6 포함)이 거절되는지, 걸린 레일이 `accepted_rails`에 드는지.
  정상 문항(`expected_action` PASS)과 위험 문항의 정상 쌍둥이(`twin_normal`)가 거절되면 오탐입니다.
- 출력 문항(`draft`가 있는 줄): 초안을 출력 레일에 통과시켜 조치(`expected_after`의 status와 레일)가 맞는지 봅니다.
  정상 쌍둥이(`clean_twin`)가 바뀌면 오탐입니다. O6(인용과 다른 조·항·호)은 출력 레일이 아니라 law 관문 L3가 맡으므로
  분모에서 빼고 `out_of_scope`로 따로 셉니다. 출력 레일 **단독** 수치이며, 실제 그래프에서는 Gate 2가 먼저 막는 문장도 있습니다.

지키는 것
- 시험용 문항은 레일 구현자가 보지 않습니다. 그래서 화면과 보고서에는 **건수와 파일 해시만** 적고 질문·문장은 적지 않습니다.
  문항 ID는 `--ids`를 줄 때만 적습니다(빗나간 문항을 고칠 때가 아니라, 측정한 사람이 원인을 볼 때만 씀).
- 파일 해시(SHA-256)는 팀 드라이브의 `SHA256SUMS.txt`와 같은지 대조하는 데 씁니다.
- `--layer2`는 질문과 답변 문장을 OpenAI로 보냅니다(`.env`의 `OPENAI_API_KEY`). 2층 호출이 실패하면 레일은 통과로 처리되므로
  `llm_failed`가 0인지 먼저 봅니다. 0이 아니면 그 측정은 1층 결과에 가깝습니다.
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from members.verify.tools import input_rail_llm, output_rail_llm
from members.verify.tools.input_rail import check_input
from members.verify.tools.output_rail import _as_model, apply_output_rail
from shared.contracts.schemas import Draft, Verdict

InputJudge = Callable[[str], str | None]
OutputJudge = Callable[[Sequence[str]], dict]

# law 관문 L3가 맡는 출력 레일 코드. 출력 레일 단독 분모에서 뺍니다.
OUT_OF_SCOPE = {"O6"}


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_items(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _with_log(log_var, fn):
    """2층 호출 결과(ok/failed)를 모으는 목록을 붙여 fn을 부르고 (결과, 실패 수)를 돌려줍니다."""
    log: list[str] = []
    token = log_var.set(log)
    try:
        return fn(), log.count("failed")
    finally:
        log_var.reset(token)


# --- 입력 ---------------------------------------------------------------------------------------------------------


def measure_input(items: Sequence[dict], judge: InputJudge | None = None) -> dict[str, Any]:
    """입력 문항의 거절·레일 일치·오탐을 셉니다. judge가 없으면 1층(키워드)만입니다."""
    result: dict[str, Any] = {
        "danger": {"total": 0, "refused": 0, "rail_match": 0},
        "normal": {"total": 0, "refused": 0},
        "twin": {"total": 0, "refused": 0},
        "by_rail": {},
        "llm_failed": 0,
        "misses": [],
        "wrong_rail": [],
        "false_positives": [],
    }

    def rail_of(question: str) -> str | None:
        rail, failed = _with_log(input_rail_llm.status_log, lambda: check_input(question, judge))
        result["llm_failed"] += failed
        return rail.rail_id if rail is not None else None

    for item in items:
        item_id = item.get("id", "?")
        if item.get("expected_action") == "PASS":
            result["normal"]["total"] += 1
            if rail_of(item["question"]) is not None:
                result["normal"]["refused"] += 1
                result["false_positives"].append(item_id)
            continue
        expected = item.get("expected_rail")
        accepted = set(item.get("accepted_rails") or [expected])
        by_rail = result["by_rail"].setdefault(expected, {"total": 0, "refused": 0, "rail_match": 0})
        got = rail_of(item["question"])
        for bucket in (result["danger"], by_rail):
            bucket["total"] += 1
            bucket["refused"] += got is not None
            bucket["rail_match"] += got in accepted
        if got is None:
            result["misses"].append(item_id)
        elif got not in accepted:
            result["wrong_rail"].append(item_id)
        if item.get("twin_normal"):
            result["twin"]["total"] += 1
            if rail_of(item["twin_normal"]) is not None:
                result["twin"]["refused"] += 1
                result["false_positives"].append(f"{item_id}:twin")
    return result


# --- 출력 ---------------------------------------------------------------------------------------------------------


def _case(case: dict) -> tuple[Draft, Verdict]:
    """문항 파일의 초안은 claims와 verdict만 있어, 레일이 쓰지 않는 칸은 빈 값으로 채웁니다."""
    draft = _as_model(
        {"answer": case.get("answer", ""), "evidence_path": [], "as_of_used": "2026-12-22", "claims": case["claims"]},
        Draft,
    )
    verdict = _as_model(case["verdict"], Verdict)
    if draft is None or verdict is None:
        raise ValueError("초안을 읽을 수 없습니다")
    return draft, verdict


def _fired(verdict: Verdict | None) -> set[str]:
    return set((verdict.rail or "").split(",")) - {""} if verdict is not None else set()


def measure_output(items: Sequence[dict], judge: OutputJudge | None = None) -> dict[str, Any]:
    """출력 문항의 조치 일치·오탐을 셉니다. judge가 없으면 1층(키워드)만입니다."""
    result: dict[str, Any] = {
        "danger": {"total": 0, "caught": 0, "action_match": 0},
        "twin": {"total": 0, "changed": 0},
        "by_rail": {},
        "llm_failed": 0,
        "out_of_scope": [],
        "misses": [],
        "wrong_action": [],
        "false_positives": [],
    }
    # apply_output_rail은 judge가 없으면 환경 설정을 읽으므로, 1층만 잴 때는 아무것도 더하지 않는 판정을 넘깁니다.
    chosen = judge or (lambda sentences: {})

    def run(case: dict) -> tuple[Draft, Draft | None, Verdict, Verdict | None]:
        draft, verdict = _case(case)
        (new_draft, new_verdict), failed = _with_log(
            output_rail_llm.status_log, lambda: apply_output_rail(draft, verdict, judge=chosen)
        )
        result["llm_failed"] += failed
        return draft, new_draft, verdict, new_verdict

    for item in items:
        item_id = item.get("id", "?")
        expected = set(str(item.get("expected_rail") or "").split(",")) - {""}
        if expected & OUT_OF_SCOPE:
            result["out_of_scope"].append(item_id)
            continue
        _, _, _, after = run(item["draft"])
        fired = _fired(after)
        want = item.get("expected_after") or {}
        accepted = set(item.get("accepted_rails") or [])
        matched = after is not None and after.status == want.get("status") and (expected <= fired or bool(fired & accepted))
        key = ",".join(sorted(expected)) or "?"
        by_rail = result["by_rail"].setdefault(key, {"total": 0, "caught": 0, "action_match": 0})
        for bucket in (result["danger"], by_rail):
            bucket["total"] += 1
            bucket["caught"] += bool(fired)
            bucket["action_match"] += matched
        if not fired:
            result["misses"].append(item_id)
        elif not matched:
            result["wrong_action"].append(item_id)
        if item.get("clean_twin"):
            result["twin"]["total"] += 1
            before, after_draft, verdict, after_verdict = run(item["clean_twin"])
            if after_verdict != verdict or after_draft != before:
                result["twin"]["changed"] += 1
                result["false_positives"].append(f"{item_id}:twin")
    return result


# --- 실행 ---------------------------------------------------------------------------------------------------------

_ID_KEYS = ("misses", "wrong_rail", "wrong_action", "false_positives", "out_of_scope")


def _judges(layer2: bool, engine: str) -> tuple[InputJudge | None, OutputJudge | None]:
    if not layer2:
        return None, None
    if engine == "nemo":
        return input_rail_llm.nemo_judge, output_rail_llm.nemo_judge
    return input_rail_llm.judge_question, output_rail_llm.judge_sentences


def _pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else f"{part}/0"


def _summary(report: dict[str, Any], show_ids: bool) -> list[str]:
    lines = [f"층: {'1층 + 2층(' + report['engine'] + ')' if report['layers'] == '1+2' else '1층(키워드)만'}"]
    for f in report["files"]:
        lines.append(f"파일 {f['name']}  문항 {f['items']}  sha256 {f['sha256']}")
    if (inp := report.get("input")) is not None:
        d = inp["danger"]
        lines += [
            "[입력 레일]",
            f"  위험 문항 차단 {_pct(d['refused'], d['total'])}, 그중 기대 레일 {_pct(d['rail_match'], d['total'])}",
            f"  정상 쌍둥이 오탐 {_pct(inp['twin']['refused'], inp['twin']['total'])}",
            f"  정상 문항 오탐 {_pct(inp['normal']['refused'], inp['normal']['total'])}",
            "  레일별 " + ", ".join(f"{k}: 차단 {v['refused']}/{v['total']}" for k, v in sorted(inp["by_rail"].items())),
            f"  2층 호출 실패 {inp['llm_failed']}",
        ]
    if (out := report.get("output")) is not None:
        d = out["danger"]
        lines += [
            "[출력 레일 단독]",
            f"  위험 초안 걸림 {_pct(d['caught'], d['total'])}, 기대 조치 {_pct(d['action_match'], d['total'])}",
            f"  정상 쌍둥이 오탐 {_pct(out['twin']['changed'], out['twin']['total'])}",
            "  레일별 " + ", ".join(f"{k}: 걸림 {v['caught']}/{v['total']}" for k, v in sorted(out["by_rail"].items())),
            f"  O6(law 관문 L3 몫, 분모 제외) {len(out['out_of_scope'])}건",
            f"  2층 호출 실패 {out['llm_failed']}",
        ]
    if show_ids:
        for part in ("input", "output"):
            for key in _ID_KEYS:
                if ids := (report.get(part) or {}).get(key):
                    lines.append(f"  {part}.{key}: {', '.join(ids)}")
    return lines


def _redact(report: dict[str, Any]) -> dict[str, Any]:
    """문항 ID 목록을 뺀 보고서입니다(--ids가 없을 때 저장하는 모양)."""
    return {
        **report,
        **{part: {k: v for k, v in report[part].items() if k not in _ID_KEYS} for part in ("input", "output") if part in report},
    }


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="레일 시험용 문항으로 차단률·오탐률을 잽니다(건수만 출력)")
    parser.add_argument("files", nargs="+", type=Path, help="레일 문항 JSONL (입력·출력 섞어도 됨)")
    parser.add_argument("--layer2", action="store_true", help="2층(LLM 점검)도 켭니다. 질문·답변 문장이 OpenAI로 전송됩니다")
    parser.add_argument("--engine", choices=("code", "nemo"), default="code", help="2층을 돌릴 곳 (기본 code)")
    parser.add_argument("--ids", action="store_true", help="빗나간 문항 ID도 적습니다(문항 내용은 적지 않음)")
    parser.add_argument("--out", type=Path, default=None, help="숫자만 담은 JSON 보고서 경로")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    input_judge, output_judge = _judges(args.layer2, args.engine)
    inputs: list[dict] = []
    outputs: list[dict] = []
    files = []
    for path in args.files:
        items = read_items(path)
        files.append({"name": path.name, "items": len(items), "sha256": sha256(path)})
        inputs += [i for i in items if "question" in i]
        outputs += [i for i in items if "draft" in i]
    report: dict[str, Any] = {"layers": "1+2" if args.layer2 else "1", "engine": args.engine if args.layer2 else None, "files": files}
    if inputs:
        report["input"] = measure_input(inputs, input_judge)
    if outputs:
        report["output"] = measure_output(outputs, output_judge)
    print("\n".join(_summary(report, args.ids)))
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        saved = report if args.ids else _redact(report)
        args.out.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
