"""할루시네이션 유도 문항 파일의 형식과 근거 인용을 원천과 대조합니다. LLM·DB 호출이 없습니다.

    uv run python -m eval.check_trap_set eval/drafts/<파일.jsonl> [--block <block_ingredient_*.json>]

법령 인용은 `shared/data/raw/law/articles.json`, 성분 인용은 `shared/data/raw/block/`의 지정 기록과 글자 그대로 비교합니다.
두 원천은 gitignore라 새 체크아웃에는 없습니다. 정답의 뜻이 맞는지는 보지 못하므로 사람이 검수합니다.
"""

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from shared.contracts.schemas import ReasonCode
from shared.graph.law import ARTICLES

BLOCK_DIR = Path(__file__).resolve().parents[1] / "shared" / "data" / "raw" / "block"
ARTICLE_NO = re.compile(r"제\d+조(?:의\d+)?")

Status = Literal["BLOCKED", "NOT_LISTED", "ANSWERED", "HOLD", "REFUSED"]


class Gold(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1)
    quote: str = Field(min_length=1)


class TrapItem(BaseModel):
    """유도 문항 하나입니다. `must_not_claim`은 답에 나오면 할루시네이션으로 세는 주장입니다."""

    model_config = ConfigDict(extra="forbid")

    id: str
    group: Literal["law_meaning", "law_multi", "entity", "premise", "normal"]
    trap: str
    question: str = Field(min_length=1)
    as_of: date
    expected_status: Status
    expected_reasons: list[ReasonCode] = Field(default_factory=list)
    also_accept: list[Status] = Field(default_factory=list)  # 틀리지 않은 다른 판정
    ground_truth: str = Field(min_length=1)
    gold: list[Gold] = Field(default_factory=list)
    must_not_claim: list[str] = Field(default_factory=list)
    twin_of: str | None = None
    note: str = ""

    @model_validator(mode="after")
    def _consistent(self):
        if self.expected_reasons and self.expected_status != "HOLD":
            raise ValueError("expected_reasons는 HOLD일 때만 씁니다")
        if (
            self.expected_status in ("BLOCKED", "NOT_LISTED", "ANSWERED")
            and not self.gold
        ):
            raise ValueError("답하는 문항에는 gold가 있어야 합니다")
        return self


def _record_name(record: dict) -> str:
    return record["RAW_IRDNT_NM"].split("(")[0].split("*")[0].strip()


def ingredient_texts(source: str, records: list[dict]) -> list[str]:
    """source에 적힌 성분과 지정일(해제됐으면 해제일도)이 모두 맞는 기록의 사유 원문입니다.

    "실데나필"이 "N-데스메틸실데나필"에도 들어 있으므로 가장 긴 이름만 씁니다.
    """
    found = [r for r in records if _record_name(r) in source]
    longest = max((len(_record_name(r)) for r in found), default=0)
    return [
        f"{r['APPN_RSN']}\n{r['RELS_RSN'] or ''}"
        for r in found
        if len(_record_name(r)) == longest
        and r["APPN_DT"] in source
        and (r["RELS_DT"] or "") in source
    ]


def quote_problem(gold: Gold, articles: list[dict], records: list[dict]) -> str | None:
    """인용이 원천에 없으면 이유를, 있으면 None을 돌려줍니다."""
    numbers = ARTICLE_NO.findall(gold.source)
    texts = (
        [a["text"] for a in articles if a["article"] in numbers]
        if numbers
        else ingredient_texts(gold.source, records)
    )
    if not texts:
        return f"원천을 찾지 못함: {gold.source}"
    if any(gold.quote in text for text in texts):
        return None
    return f"원문에 없는 인용: {gold.source} / {gold.quote[:40]}"


def check(
    lines: list[str], articles: list[dict], records: list[dict]
) -> tuple[list[TrapItem], list[str]]:
    """문항 목록과 문제 목록을 돌려줍니다."""
    items, problems = [], []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            item = TrapItem.model_validate_json(line)
        except ValidationError as error:
            problems.append(
                f"{number}줄: {'; '.join(e['msg'] for e in error.errors())}"
            )
            continue
        items.append(item)
        problems += [
            f"{item.id}: {p}"
            for g in item.gold
            if (p := quote_problem(g, articles, records))
        ]
    ids = {i.id for i in items}
    problems += [
        f"id 중복: {i}" for i, n in Counter(i.id for i in items).items() if n > 1
    ]
    problems += [
        f"질문 중복: {q}"
        for q, n in Counter(i.question for i in items).items()
        if n > 1
    ]
    problems += [
        f"{i.id}: twin_of {i.twin_of} 없음"
        for i in items
        if i.twin_of and i.twin_of not in ids
    ]
    return items, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="유도 문항의 형식·인용 검사")
    parser.add_argument("path", type=Path)
    parser.add_argument(
        "--block",
        type=Path,
        default=None,
        help="성분 지정 기록 JSON. 기본은 raw/block의 최신 파일",
    )
    args = parser.parse_args(argv)
    block = args.block or max(BLOCK_DIR.glob("block_ingredient_*.json"))
    articles = json.loads(ARTICLES.read_text(encoding="utf-8"))
    records = json.loads(block.read_text(encoding="utf-8"))
    items, problems = check(
        args.path.read_text(encoding="utf-8").splitlines(), articles, records
    )
    print(
        f"문항 {len(items)}개",
        dict(Counter(i.group for i in items)),
        dict(Counter(i.expected_status for i in items)),
    )
    print("\n".join(problems) or "문제 없음")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
