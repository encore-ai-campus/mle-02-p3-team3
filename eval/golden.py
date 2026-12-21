"""골든셋 포맷과 읽기. shared/data/golden_set.jsonl의 한 줄이 한 문항입니다.

필수 칸은 업무분장 PDF의 네 개(question, ground_truth, expected_status, expected_path)입니다.
수정본 평가 설계(사유 코드 정확도, 시점별 정답률)에 필요한 칸은 선택으로 더했습니다.
오타를 걸러내려고 모르는 칸은 거부합니다. 칸을 늘리려면 GoldenItem에 추가합니다.
"""

import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from shared.contracts.schemas import ReasonCode

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "shared" / "data" / "golden_set.jsonl"


class GoldenItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1)
    ground_truth: str
    # 최종 판정. ANSWERED는 법·제도 일반 질문에 인용 근거로 답한 경우입니다. RETRY는 중간 상태라 정답이 될 수 없습니다.
    expected_status: Literal["BLOCKED", "NOT_LISTED", "ANSWERED", "HOLD", "REFUSED"]
    # 정답 근거 경로의 ID(rule_id, 조문 ID 등). 근거 경로 정확도 비교용 [뜻 확정 필요: 12/15 CP1].
    expected_path: list[str] = Field(default_factory=list)

    # 선택 칸
    id: str | None = None
    qtype: str | None = None  # 예: single, variant, multihop, temporal, hold, refuse
    as_of: date | None = None  # 시점 문항의 기준일
    expected_reasons: list[ReasonCode] = Field(default_factory=list)  # 보류 문항에서 인정하는 대표 사유
    source: str | None = None  # 정답의 근거 원천(조문 ID, 지정 이력 ID 등). 검수자가 정답을 다시 확인하는 데 씁니다.
    holdout: bool = False  # 시험용 표시. 12/22 측정 전까지 지시문·프롬프트를 고칠 때 열어 보지 않는 문항입니다.

    @model_validator(mode="after")
    def _reasons_only_for_hold(self):
        if self.expected_reasons and self.expected_status != "HOLD":
            raise ValueError("expected_reasons는 expected_status가 HOLD일 때만 쓸 수 있습니다")
        return self


class GoldenSetError(ValueError):
    """골든셋의 잘못된 줄을 모두 모아 알립니다."""


def load_golden(path: Path = DEFAULT_PATH) -> list[GoldenItem]:
    """JSONL을 읽어 문항 목록을 돌려줍니다. 빈 줄은 건너뛰고, 잘못된 줄은 줄 번호와 함께 한 번에 보고합니다."""
    items: list[GoldenItem] = []
    problems: list[str] = []
    seen_ids: dict[str, int] = {}
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = GoldenItem.model_validate(json.loads(line))
        except json.JSONDecodeError as error:
            problems.append(f"{number}줄: JSON이 아닙니다 ({error.msg})")
            continue
        except ValidationError as error:
            detail = "; ".join(f"{'.'.join(map(str, e['loc'])) or '-'}: {e['msg']}" for e in error.errors())
            problems.append(f"{number}줄: {detail}")
            continue
        if item.id is not None:
            if item.id in seen_ids:
                problems.append(f"{number}줄: id '{item.id}'가 {seen_ids[item.id]}줄과 중복됩니다")
                continue
            seen_ids[item.id] = number
        items.append(item)
    if problems:
        raise GoldenSetError("\n".join(problems))
    return items
